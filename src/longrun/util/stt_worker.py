"""A PERSISTENT whisper worker: the model is loaded ONCE and stays warm.

2026-12-05 (operator): "dura troppo tempo l'ascolto prima di chiudere... passa troppo
tempo da quando finisco di parlare a quando mi invii il messaggio".

MEASURED, not guessed. The old path spawned the whisper CLI per utterance:

    whisper tiny,  2 s of audio -> 2.70 s
    whisper tiny,  8 s of audio -> 2.60 s      <- CONSTANT, so it is not inference
    whisper small, 2 s of audio -> 4.62 s      <- the configured model

A constant cost regardless of audio length is a MODEL LOAD, paid on every single
phrase. With the model already warm in the same process:

    warm model, CPU          -> 0.45-0.66 s
    warm model, GPU (CUDA)   -> 0.10-0.18 s

and this machine HAS CUDA (`torch.cuda.is_available() == True`) while the old path
ran on CPU on purpose ("Performing inference on CPU when CUDA is available").

So the fix is NOT a smaller model — `tiny` on GPU is 95 ms and `small` on GPU is
106 ms, the network of the two is noise. The fix is to stop paying the load.

WHY A SEPARATE PROCESS. `whisper` lives in its own virtualenv
(`~/.local/bin/whisper` -> `yt-whisper-skill/.venv`), so it cannot be imported into
the harness process, and adding torch to the harness runtime is a dependency the
project rules forbid. A long-lived child on that interpreter gives us the warm model
with zero new dependencies.

PROTOCOL. One JSON object per line on stdin, one per line on stdout:
    request : {"id": "<any>", "wav": "/abs/path.wav", "lang": "it"}
    reply   : {"id": "<any>", "text": "..."} or {"id": "<any>", "error": "..."}
A blank line or EOF ends the worker. Anything the worker cannot do is an `error`,
never a silent hang: the caller falls back to the CLI.

This module is the PARENT side (spawn, talk, reuse). `stt_worker_main` is the child.
"""
import json
import os
import subprocess
import sys
import threading
import time

# One worker per process, guarded: the harness serves requests from several threads.
_LOCK = threading.Lock()
_WORKER = None          # the live _WarmWorker, or None after a failure
_DEAD_AT = 0.0          # last time a worker died, so we do not respawn in a storm
_RESPAWN_BACKOFF = 30.0  # seconds of quiet after a crash before trying again

# The interpreter that can `import whisper`. Resolved once; '' means no worker.
_VENV_PY_CACHE = None


def _venv_python():
    """The python that owns the whisper package, or '' when there is none.

    Derived from the whisper BINARY's shebang rather than hard-coded: the operator
    may have installed it anywhere, and a machine-specific path in the repo is
    forbidden by the project rules.
    """
    global _VENV_PY_CACHE
    if _VENV_PY_CACHE is not None:
        return _VENV_PY_CACHE
    _VENV_PY_CACHE = ""
    try:
        from longrun.util import voice
        bin_path = voice.resolve_bin()
    except Exception:
        return _VENV_PY_CACHE
    if not bin_path or not os.path.isfile(bin_path):
        return _VENV_PY_CACHE
    # Follow the symlink, then read the shebang of the real script.
    real = os.path.realpath(bin_path)
    try:
        with open(real, encoding="utf-8", errors="replace") as f:
            first = f.readline().strip()
    except OSError:
        return _VENV_PY_CACHE
    if not first.startswith("#!"):
        return _VENV_PY_CACHE
    cand = first[2:].strip().split()
    if not cand:
        return _VENV_PY_CACHE
    py = cand[0]
    if os.path.basename(py) == "env" and len(cand) > 1:
        py = cand[1]
    if os.path.isfile(py) and os.access(py, os.X_OK):
        _VENV_PY_CACHE = py
    return _VENV_PY_CACHE


class _WarmWorker:
    """One long-lived whisper child. Owns its pipes and its own lock."""

    def __init__(self, py, model, device):
        self.py = py
        self.model = model
        self.device = device
        self.proc = None
        self.lock = threading.Lock()
        self.seq = 0

    def start(self, timeout=180.0):
        env = dict(os.environ)
        # Keep the child from opening a browser/telemetry or rewriting its source.
        env.setdefault("PYTHONUNBUFFERED", "1")
        # 2026-12-05: `python -m longrun.util.stt_worker` must be able to FIND the
        # longrun package. The child runs on the whisper venv's interpreter, which
        # does not have longrun installed, and the service does not export
        # PYTHONPATH — so the first REAL start answered
        # "ModuleNotFoundError: No module named 'longrun'" and the warm path never
        # existed outside my own shell (where I had exported PYTHONPATH by hand).
        # A fix verified only under a hand-made environment is not verified.
        # Inherit an existing PYTHONPATH and PREPEND this package's root, derived
        # from the module's own location, so it works wherever the repo lives.
        pkg_root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))          # .../src
        prev = env.get("PYTHONPATH") or ""
        env["PYTHONPATH"] = pkg_root + (os.pathsep + prev if prev else "")
        self.proc = subprocess.Popen(
            [self.py, "-m", "longrun.util.stt_worker", "--child",
             "--model", self.model, "--device", self.device],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=env,
            cwd=pkg_root,
        )
        # The child prints {"ready": true, ...} once the model is loaded, or {"error"}.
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
        except Exception:
            return ""

    def transcribe(self, wav, lang, timeout=120.0):
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                raise RuntimeError("worker is not running")
            self.seq += 1
            rid = "r%d" % self.seq
            req = {"id": rid, "wav": wav, "lang": lang or ""}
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
                return msg.get("text", "")
            raise RuntimeError("worker timed out after %.0fs" % timeout)

    def stop(self):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.stdin.close()
                self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


def _get_worker(model, device="auto"):
    """The shared warm worker, started on first use. Raises when it cannot start."""
    global _WORKER, _DEAD_AT
    if _WORKER is not None:
        return _WORKER
    if _DEAD_AT and (time.time() - _DEAD_AT) < _RESPAWN_BACKOFF:
        raise RuntimeError("worker recently died; cooling down")
    py = _venv_python()
    if not py:
        raise RuntimeError("no python with the whisper package (set LONGRUN_WHISPER_PY)")
    w = _WarmWorker(py, model, device)
    try:
        w.start()
    except Exception:
        _DEAD_AT = time.time()
        try:
            w.stop()
        except Exception:
            pass
        raise
    _WORKER = w
    return w


def warm_transcribe(wav_path, lang="", model="", device="auto", timeout=120.0):
    """Transcribe with the WARM model. Returns {"text": ...} or {"error": ...}.

    Never raises: an unavailable worker is an `error` so the caller can fall back to
    the slow CLI instead of losing the operator's sentence.
    """
    global _WORKER, _DEAD_AT
    if not wav_path or not os.path.isfile(wav_path):
        return {"error": "wav path required"}
    # An explicit model is honoured, but it forces a restart of the worker: a warm
    # process can only hold one set of weights.
    with _LOCK:
        try:
            if _WORKER is not None and model and _WORKER.model != model:
                _WORKER.stop()
                _WORKER = None
            w = _get_worker(model or "")
        except Exception as e:
            return {"error": "worker unavailable: %s" % e}
        try:
            text = w.transcribe(wav_path, lang, timeout=timeout)
        except Exception as e:
            # The child is suspect: drop it so the next call starts clean, and let
            # the caller fall back now.
            _DEAD_AT = time.time()
            try:
                w.stop()
            except Exception:
                pass
            if _WORKER is w:
                _WORKER = None
            return {"error": "worker failed: %s" % e}
        return {"text": text}


def prewarm(model="", device="auto"):
    """Load the warm model NOW, in the background, without blocking the caller.

    2026-12-05: the FIRST utterance paid ~3 s to load the weights (measured: 3.12 s
    first call, 0.17 s after). That penalty lands exactly when the operator has just
    started talking — the worst possible moment. Starting the load when the voice
    routes are touched means the model is warm before the first sentence ends.
    Failures are swallowed: prewarming is an optimisation, never a requirement.
    """
    def _run():
        try:
            with _LOCK:
                _get_worker(model or "")
        except Exception:
            pass
    try:
        t = threading.Thread(target=_run, name="stt-prewarm", daemon=True)
        t.start()
        return {"started": True}
    except Exception as e:
        return {"started": False, "error": str(e)}


def shutdown():
    """Stop the shared worker (tests and service shutdown)."""
    global _WORKER
    with _LOCK:
        if _WORKER is not None:
            try:
                _WORKER.stop()
            finally:
                _WORKER = None


# =====================================================================
# The CHILD side. `python -m longrun.util.stt_worker --child ...`
# =====================================================================
def stt_worker_main(argv=None):
    """Load the model ONCE, then answer one JSON request per line on stdin."""
    import argparse
    ap = argparse.ArgumentParser(prog="stt_worker")
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--model", default="")
    ap.add_argument("--device", default="auto")
    a = ap.parse_args(argv)

    def reply(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    try:
        import whisper  # type: ignore
    except Exception as e:
        reply({"error": "whisper not importable here: %s" % e})
        return 2

    device = (a.device or "auto").lower()
    if device == "auto":
        device, fp16 = "cpu", False
        try:
            import torch  # type: ignore
            if torch.cuda.is_available():
                device, fp16 = "cuda", True
        except Exception:
            pass
    else:
        fp16 = device != "cpu"

    model = a.model or "small"
    try:
        m = whisper.load_model(model, device=device)
    except Exception as e:
        # A GPU that cannot actually run the model must not kill STT: retry on CPU.
        try:
            device, fp16 = "cpu", False
            m = whisper.load_model(model, device="cpu")
        except Exception as e2:
            reply({"error": "load_model failed: %s / cpu retry: %s" % (e, e2)})
            return 3

    reply({"ready": True, "device": device, "model": model})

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
        wav = req.get("wav") or ""
        lang = (req.get("lang") or "").strip()
        if not wav or not os.path.isfile(wav):
            reply({"id": rid, "error": "wav not found: %s" % wav})
            continue
        try:
            opts = {"fp16": fp16, "verbose": False}
            if lang:
                opts["language"] = lang
            r = m.transcribe(wav, **opts)
            reply({"id": rid, "text": (r.get("text") or "").strip()})
        except Exception as e:
            reply({"id": rid, "error": "transcribe failed: %s" % e})
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised as a subprocess
    sys.exit(stt_worker_main())
