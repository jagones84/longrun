"""A PERSISTENT Coqui XTTS v2 worker: the model is loaded ONCE and stays warm.

2026-12-19 (operator: "instead, coqui ... voices in Italian and English, very quality ...
Used by Voxta ... The technical details are now to download, and on board"). Voxta ships
this engine as *XTTS (Coqui)*: multilingual (Italian + English), very high quality, and it
CLONES a voice from a short reference clip.

MEASURED on this box (GB10, torch 2.11.0+cu128, coqui-tts 0.29.0):

    XTTS v2 cold load (weights -> GPU)   -> 44.8 s
    Italian sentence, warm               ->  2.18 s
    English sentence, warm               ->  0.94 s

The LOAD dominates, exactly as it did for whisper (`stt_worker`): spawning the engine per
reply would pay ~45 s on EVERY reply, which is unusable in a chat. So the weights are
loaded once in a long-lived child and a reply costs only the synthesis.

WHY A SEPARATE PROCESS. XTTS needs torch, and torch must never enter the harness runtime
(the project rules forbid it). The worker is therefore a child on the COQUI venv's
interpreter and the harness talks to it over a pipe. That interpreter cannot be derived
from a binary shebang (there is no XTTS CLI on PATH), so it is resolved from
`LONGRUN_XTTS_PY` (the service EnvironmentFile) or the `xtts_python` config key — never a
machine path baked into this file.

PROTOCOL. One JSON object per line on stdin, one per line on stdout:
    request : {"id": "...", "text": "...", "lang": "it", "speaker": "", "ref_wav": "", "out": "/abs.wav"}
    reply   : {"id": "...", "wav": "/abs.wav"} or {"id": "...", "error": "..."}
A blank line or EOF ends the worker. Anything it cannot do is an `error`, never a silent
hang: the caller falls back to the Piper pack. The PARENT also evicts an IDLE child
(`LONGRUN_TTS_IDLE`, default 600 s; 0 disables) so it cannot hold VRAM for hours.

This module is the PARENT side (spawn, talk, reuse). `tts_worker_main` is the child.
"""
import json
import os
import subprocess
import sys
import threading
import time

# The multilingual checkpoint: Italian + English in ONE set of weights, ~1.8 GB on disk.
XTTS_MODEL = os.environ.get("LONGRUN_XTTS_MODEL",
                            "tts_models/multilingual/multi-dataset/xtts_v2")

# One worker per process, guarded: the harness serves requests from several threads.
_LOCK = threading.Lock()
_WORKER = None           # the live _WarmWorker, or None
_DEAD_AT = 0.0           # last time a worker died, so we do not respawn in a storm
_RESPAWN_BACKOFF = 30.0  # seconds of quiet after a crash before trying again


def _env_float(name, default):
    """A float env var, or `default` when unset/blank/unparseable (never raises)."""
    try:
        return float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return float(default)


def _wav_info(path):
    """(basename, seconds) of a wav, best effort — the caller's {file, seconds} shape."""
    import wave
    try:
        with wave.open(path, "rb") as w:
            rate = w.getframerate() or 0
            n = w.getnframes()
        return os.path.basename(path), (round(n / float(rate), 2) if rate else 0.0)
    except Exception:  # noqa: BLE001 — a wav we cannot measure still plays; report 0 s
        return os.path.basename(path), 0.0


# IDLE EVICTION — same rule and the same reason as the whisper worker: a warm child that
# nobody talks to must not hold VRAM and a CUDA context forever. A 50 s load is only paid
# once, so evicting on silence (when warmth has no value) is free.
_IDLE_SECS = _env_float("LONGRUN_TTS_IDLE", 600.0)         # <=0 disables eviction
_REAP_INTERVAL = max(1.0, min(30.0, _IDLE_SECS / 4.0)) if _IDLE_SECS > 0 else 30.0
_REAP_STOP = threading.Event()
_REAPER = None


def xtts_python():
    """The interpreter that owns the `TTS` package, or '' — resolved by `voice`.

    ONE resolver: `voice.xtts_python` reads `LONGRUN_XTTS_PY` then the `xtts_python`
    config key, so the Settings picker and the worker cannot disagree about which python
    is being asked to speak.
    """
    try:
        from longrun.util import voice
        return voice.xtts_python()
    except Exception:  # noqa: BLE001 — no resolver means no engine, never an exception
        return ""


def available():
    """True when an interpreter able to load XTTS is configured. Never raises."""
    # LONGRUN_OFFLINE=1 is the local-model killswitch (the battery sets it): a multi-GB
    # local model must never be loaded there, so "offline" also means "no XTTS".
    if os.environ.get("LONGRUN_OFFLINE", "") not in ("", "0", "false", "False"):
        return False
    py = xtts_python()
    return bool(py and os.path.isfile(py))


class _WarmWorker:
    """One long-lived XTTS child. Owns its pipes and its own lock."""

    def __init__(self, py, model, device):
        self.py = py
        self.model = model
        self.device = device
        self.proc = None
        self.lock = threading.Lock()
        self.seq = 0
        self.last_used = time.time()

    def start(self, timeout=300.0):
        env = dict(os.environ)
        env.setdefault("PYTHONUNBUFFERED", "1")
        # The XTTS weights carry the Coqui Public Model License (non-commercial); the
        # package prompts for acceptance on a TTY and cannot prompt a pipe, so the child
        # is told the operator already agreed (the operator: "its not commercial longrun
        # so use coqui").
        env.setdefault("COQUI_TOS_AGREED", "1")
        # `python -m longrun.util.tts_worker` must FIND the longrun package. The child runs
        # on the COQUI venv's interpreter, which does not have longrun installed and the
        # service does not export PYTHONPATH — so prepend this package's root, derived from
        # the module's own location (the fix the whisper worker needed, learned the hard way).
        pkg_root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))          # .../src
        prev = env.get("PYTHONPATH") or ""
        env["PYTHONPATH"] = pkg_root + (os.pathsep + prev if prev else "")
        self.proc = subprocess.Popen(
            [self.py, "-m", "longrun.util.tts_worker", "--child",
             "--model", self.model, "--device", self.device],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=env, cwd=pkg_root,
        )
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("worker exited before ready: " + self._err())
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("ready"):
                return msg
            if msg.get("error"):
                raise RuntimeError(msg["error"])
        raise RuntimeError("worker did not become ready in %.0fs" % timeout)

    def _err(self):
        try:
            return (self.proc.stderr.read() or "")[-800:] if self.proc else ""
        except Exception:  # noqa: BLE001 — diagnostics must never mask the failure
            return ""

    def speak(self, text, lang, speaker, ref_wav, out_path, timeout=300.0):
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                raise RuntimeError("worker is not running")
            self.seq += 1
            rid = "r%d" % self.seq
            req = {"id": rid, "text": text, "lang": lang or "",
                   "speaker": speaker or "", "ref_wav": ref_wav or "", "out": out_path}
            try:
                self.proc.stdin.write(json.dumps(req) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                raise RuntimeError("worker pipe closed: %s" % e)
            deadline = time.time() + timeout
            while time.time() < deadline:
                line = self.proc.stdout.readline()
                if not line:
                    raise RuntimeError("worker died: " + self._err())
                try:
                    msg = json.loads(line.strip())
                except ValueError:
                    continue
                if msg.get("id") != rid:
                    continue
                if msg.get("error"):
                    raise RuntimeError(msg["error"])
                self.last_used = time.time()
                return msg.get("wav", "")
            raise RuntimeError("worker timed out after %.0fs" % timeout)

    def stop(self):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.stdin.close()
                self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001 — kill is last-resort cleanup; stop() must not raise
                pass


def _reap_once():
    """Stop the warm worker after `_IDLE_SECS` of silence. True when it was evicted."""
    global _WORKER
    if _IDLE_SECS <= 0:
        return False
    with _LOCK:
        w = _WORKER
        if w is None or (time.time() - w.last_used) < _IDLE_SECS:
            return False
        try:
            w.stop()
        finally:
            _WORKER = None
    return True


def _start_reaper():
    """Start the single idle-eviction thread (idempotent, best effort)."""
    global _REAPER
    if _IDLE_SECS <= 0 or (_REAPER is not None and _REAPER.is_alive()):
        return
    _REAP_STOP.clear()

    def loop():
        while not _REAP_STOP.wait(_REAP_INTERVAL):
            try:
                _reap_once()
            except Exception:  # noqa: BLE001 — eviction must never kill the loop
                pass

    t = threading.Thread(target=loop, daemon=True, name="tts-idle-reaper")
    _REAPER = t
    t.start()
    try:
        from longrun.core import shutdown as _shutdown
        _shutdown.register("tts_worker.reaper", stop)
    except Exception:  # noqa: BLE001 — registration is best-effort
        pass


def stop(timeout=5.0):
    """Stop the idle reaper AND the warm worker; join the thread within `timeout`."""
    global _REAPER
    _REAP_STOP.set()
    t = _REAPER
    _REAPER = None
    alive = bool(t is not None and t.is_alive())
    if alive:
        t.join(timeout=max(0.1, float(timeout)))
        alive = t.is_alive()
    shutdown()
    return not alive


def shutdown():
    """Stop the shared worker (tests and service shutdown)."""
    global _WORKER
    with _LOCK:
        if _WORKER is not None:
            try:
                _WORKER.stop()
            finally:
                _WORKER = None


def _get_worker(model, device="auto"):
    """The shared warm worker, started on first use. Raises when it cannot start."""
    global _WORKER, _DEAD_AT
    if _WORKER is not None:
        return _WORKER
    if _DEAD_AT and (time.time() - _DEAD_AT) < _RESPAWN_BACKOFF:
        raise RuntimeError("worker recently died; cooling down")
    py = xtts_python()
    if not py:
        raise RuntimeError("no python with the Coqui TTS package "
                           "(set LONGRUN_XTTS_PY or the xtts_python config key)")
    w = _WarmWorker(py, model, device)
    try:
        w.start()
    except Exception:
        _DEAD_AT = time.time()
        try:
            w.stop()
        except Exception:  # noqa: BLE001 — cleanup must not mask the start failure re-raised below
            pass
        raise
    _WORKER = w
    _start_reaper()
    return w


def _language(text, lang):
    """The language handed to XTTS. The TEXT is the best evidence, then the operator's
    standing choice (`voice.resolve_language`), then its pinned default. Never guesses by
    omission the way the old STT path did."""
    if lang:
        return str(lang).strip().lower()
    try:
        from longrun.util import tts_voices
        guessed = tts_voices.guess_lang(text)
        if guessed:
            return guessed
    except Exception:  # noqa: BLE001 — a failed guess falls through to the operator's choice
        pass
    try:
        from longrun.util import voice
        return voice.resolve_language(None)
    except Exception:  # noqa: BLE001 — keep a working default if the resolver is absent
        return "it"


def synthesise(text, lang="", speaker="", ref_wav="", out_dir=""):
    """Speak `text` with the WARM XTTS model. Returns {"wav": path} or {"error": ...}.

    Never raises: an unavailable worker is an `error` so the caller falls back to the
    Piper pack instead of losing the reply. `speaker` names one of the model's built-in
    voices; `ref_wav` (a ~6 s clip) makes XTTS CLONE that voice and wins over `speaker`.
    """
    global _WORKER, _DEAD_AT
    if not text or not str(text).strip():
        return {"error": "text required"}
    out_dir = out_dir or os.path.expanduser("~/.longrun/data")
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as e:
        return {"error": "output dir: %s" % e}
    import uuid
    out_path = os.path.join(out_dir, "tts-%s.wav" % uuid.uuid4().hex[:8])
    with _LOCK:
        try:
            w = _get_worker(XTTS_MODEL, "auto")
        except Exception as e:
            return {"error": "worker unavailable: %s" % e}
        try:
            wav = w.speak(str(text), _language(text, lang), speaker, ref_wav, out_path)
        except Exception as e:
            _DEAD_AT = time.time()
            try:
                w.stop()
            except Exception:  # noqa: BLE001 — cleanup must not mask the worker error returned below
                pass
            if _WORKER is w:
                _WORKER = None
            return {"error": "worker failed: %s" % e}
    if not wav or not os.path.isfile(wav):
        return {"error": "worker produced no audio"}
    fname, seconds = _wav_info(wav)
    return {"wav": wav, "file": fname, "seconds": seconds}


def prewarm(model="", device="auto"):
    """Load the warm model NOW, in the background, without blocking the caller.

    The load is ~45 s, so starting it when the Voice settings are opened means the first
    reply does not pay it. Failures are swallowed: prewarming is an optimisation.
    """
    def _run():
        try:
            with _LOCK:
                _get_worker(model or XTTS_MODEL, device or "auto")
        except Exception:  # noqa: BLE001 — prewarming is an optimisation, never a requirement
            pass
    try:
        threading.Thread(target=_run, name="tts-prewarm", daemon=True).start()
        return {"started": True}
    except Exception as e:
        return {"started": False, "error": str(e)}


# =====================================================================
# The CHILD side. `python -m longrun.util.tts_worker --child ...`
# =====================================================================
def tts_worker_main(argv=None):
    """Load XTTS ONCE, then answer one JSON request per line on stdin."""
    import argparse
    ap = argparse.ArgumentParser(prog="tts_worker")
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--model", default=XTTS_MODEL)
    ap.add_argument("--device", default="auto")
    a = ap.parse_args(argv)

    def reply(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    try:
        from TTS.api import TTS  # type: ignore
    except Exception as e:
        reply({"error": "the Coqui TTS package is not importable here: %s" % e})
        return 2

    device = (a.device or "auto").lower()
    auto_device = device == "auto"
    if auto_device:
        device = "cpu"
        try:
            import torch  # type: ignore
            if torch.cuda.is_available():
                device = "cuda"
        except Exception:  # noqa: BLE001 — no torch keeps the cpu default already set
            pass

    used = device
    try:
        tts = TTS(a.model).to(device)
    except Exception as e:
        # A GPU that cannot actually hold the model must not silence replies: retry on CPU
        # (slow but working) rather than failing the whole engine.
        try:
            used = "cpu"
            tts = TTS(a.model).to("cpu")
        except Exception as e2:
            reply({"error": "load failed: %s / cpu retry: %s" % (e, e2)})
            return 3

    reply({"ready": True, "engine": "xtts", "model": a.model, "device": used})

    # XTTS v2 answers only when given a reference clip OR a speaker name. With neither,
    # pick the model's OWN first built-in speaker so a bare reply (no ref, no speaker)
    # still speaks in a consistent voice — no vendor speaker name hardcoded here.
    try:
        _speakers = [str(s) for s in (getattr(tts, "speakers", None) or []) if str(s).strip()]
    except Exception:  # noqa: BLE001 — no speaker list only drops the fallback, not the engine
        _speakers = []

    for line in sys.stdin:
        line = line.strip()
        if not line:
            break
        try:
            req = json.loads(line)
        except ValueError:
            reply({"id": None, "error": "bad json"})
            continue
        rid = req.get("id")
        text = str(req.get("text") or "").strip()
        out = str(req.get("out") or "").strip()
        if not text:
            reply({"id": rid, "error": "text required"})
            continue
        if not out:
            reply({"id": rid, "error": "out path required"})
            continue
        lang = str(req.get("lang") or "").strip() or "en"
        speaker = str(req.get("speaker") or "").strip()
        ref = str(req.get("ref_wav") or "").strip()
        kwargs = {"text": text, "file_path": out, "language": lang, "split_sentences": True}
        bg = {}
        if ref and os.path.isfile(ref):
            kwargs["speaker_wav"] = ref
        elif speaker:
            kwargs["speaker"] = speaker
            bg = {"speaker": speaker}
        elif _speakers:
            kwargs["speaker"] = _speakers[0]
            bg = {"speaker": _speakers[0]}
        try:
            tts.tts_to_file(**kwargs)
            if not os.path.isfile(out):
                reply({"id": rid, "error": "engine produced no audio"})
                continue
            reply({"id": rid, "wav": out, "lang": lang, **bg})
        except Exception as e:
            reply({"id": rid, "error": "synthesis failed: %s" % str(e)[:300]})
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised as a subprocess
    sys.exit(tts_worker_main())
