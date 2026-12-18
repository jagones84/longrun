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
never a silent hang: the caller falls back to the CLI. The PARENT also evicts an IDLE
child (`LONGRUN_STT_IDLE`, default 600 s; 0 disables) so it cannot hold RAM and a CUDA
context for hours after the last utterance.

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


# IDLE EVICTION (2026-12-07). A warm worker nobody talks to must not hold RAM and a
# CUDA context FOREVER. Measured: the WebUI composer calls `/api/voice/replies/voices`
# and that fires a `prewarm`, so merely OPENING the chat spawns the child; with no idle
# rule the same child was found alive 8.5 h later at 0.6% CPU and 89 MB RSS ("non ha un
# algoritmo di uscita"). After LONGRUN_STT_IDLE seconds of silence the child is
# STOPPED and the next request starts a fresh one (a one-off ~3 s load) — silence is
# exactly when warmth has no value. 0 disables the eviction.
def _env_float(name, default):
    """A float env var, or `default` when unset/blank/unparseable (never raises)."""
    try:
        return float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return float(default)


_IDLE_SECS = _env_float("LONGRUN_STT_IDLE", 600.0)         # <=0 disables eviction
# Wake often enough that the child is never kept much past the budget, rarely enough to
# be invisible: one timer per interval, each a single timestamp comparison.
_REAP_INTERVAL = max(1.0, min(30.0, _IDLE_SECS / 4.0)) if _IDLE_SECS > 0 else 30.0
_REAP_STOP = threading.Event()
_REAPER = None          # the idle-eviction thread, or None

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


def whisper_python():
    """PUBLIC accessor for the interpreter that owns the whisper package.

    2026-12-09: `voice.cuda_available()` needs to ask THAT interpreter whether CUDA is
    usable (it is the one that loads the weights). Reaching the private `_venv_python`
    from another module tripped the encapsulation ratchet, and rightly so — one module
    owns the resolution, the others go through its public door.
    """
    return _venv_python()


class _WarmWorker:
    """One long-lived whisper child. Owns its pipes and its own lock."""

    def __init__(self, py, model, device):
        self.py = py
        self.model = model
        self.device = device
        self.proc = None
        self.lock = threading.Lock()
        self.seq = 0
        # When this worker last produced a reply; the idle reaper evicts it after
        # `_IDLE_SECS` of silence (set in transcribe(), so it counts COMPLETED work).
        self.last_used = time.time()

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
                # A real reply: restart the idle clock from the moment it is delivered.
                self.last_used = time.time()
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
            except Exception:  # noqa: BLE001 — kill is last-resort cleanup; stop() must not raise
                pass


def _reap_once():
    """Stop the warm worker after `_IDLE_SECS` of silence. True when it was evicted.

    Takes `_LOCK`, so it never runs while a transcription holds the worker — that
    in-flight call is what `last_used` records.
    """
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
        # wait() returns True the moment it is stopped, so a stop is immediate, and
        # False on each interval so the eviction is checked on the cadence.
        while not _REAP_STOP.wait(_REAP_INTERVAL):
            try:
                _reap_once()
            except Exception:  # noqa: BLE001 — eviction must never kill the loop
                pass

    t = threading.Thread(target=loop, daemon=True, name="stt-idle-reaper")
    _REAPER = t
    t.start()
    try:  # 5fed7baae438: the shutdown owner stops the reaper (and the child) on SIGTERM.
        from longrun.core import shutdown as _shutdown
        _shutdown.register("stt_worker.reaper", stop)
    except Exception:  # noqa: BLE001 — registration is best-effort
        pass


def stop(timeout=5.0):
    """Stop the idle reaper AND the warm worker; join the thread within `timeout`.

    Returns True when the reaper is gone (or was never started). Called by the service
    shutdown owner (`core/shutdown.run_all`) and safe to call twice.
    """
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
        except Exception:  # noqa: BLE001 — cleanup must not mask the start failure re-raised below
            pass
        raise
    _WORKER = w
    _start_reaper()   # 5fed7baae438: an idle child must be evicted, not kept for hours.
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
            if _WORKER is not None and (
                    (model and _WORKER.model != model)
                    or (device and _WORKER.device != device)):
                # a warm process holds ONE set of weights on ONE device: a Settings ▸
                # Models change (model OR device) must restart it, or the new choice
                # would silently not apply.
                _WORKER.stop()
                _WORKER = None
            w = _get_worker(model or "", device or "auto")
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
            except Exception:  # noqa: BLE001 — cleanup must not mask the worker error returned below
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
        except Exception:  # noqa: BLE001 — prewarming is an optimisation, never a requirement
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
# 2026-12-18 MEASURED (operator: "la trascrizione non funziona piu"): with another
# process holding 23.6 GB of the GB10, `whisper.load_model(large-v3-turbo,
# device="cuda")` did not fail fast — it took MINUTES before the CPU fallback even
# started (the same clip: 258.3 s on a busy GPU, 4.9 s ready + 0.0 s per request on a
# free one). `torch.cuda.is_available()` answers "a CUDA device exists", never "it has
# room", so `device=auto` must ask for the FREE bytes before committing to CUDA.
_GPU_WEIGHTS_OVERHEAD = 1.5   # empirical: weights + activations as a factor of the .pt size
_HEADROOM_WARNED = False


def _weights_file(model):
    """The weights file a requested model actually means, or '' when unjudgeable.

    A PATH is taken literally. A BARE whisper name is looked up in the standard cache
    (`WHISPER_CACHE`) for THAT name — never another model's file. No name at all (the
    default invocation) means the model `voice` would pick for this device.
    """
    import os as _os
    path = str(model or "")
    if path and _os.path.isfile(path):
        return path
    if path and ("/" in path or _os.sep in path):
        return ""            # an unknown PATH is unjudgeable: never another model's size
    try:
        from longrun.util import voice as _voice
        if path:
            cache = _os.path.expanduser(_os.environ.get("WHISPER_CACHE", "~/.cache/whisper"))
            cand = _os.path.join(cache, path if path.endswith(".pt") else path + ".pt")
            if _os.path.isfile(cand):
                return cand
        return _voice.resolve_model() or ""
    except Exception:  # noqa: BLE001 — no resolution available: judge nothing
        return ""


def _cuda_has_headroom(torch_mod, model):
    """True when CUDA can really hold this model here.

    Unknowns answer True (a probe that cannot run must never block CUDA), and the one
    number involved — the 1.5 overhead factor — is an EMPIRICAL margin over the .pt size
    measured on this box, not a memorised absolute: the absolute is read from the file.
    """
    import os as _os
    global _HEADROOM_WARNED
    try:
        path = _weights_file(model)
        size = _os.path.getsize(path) if path else 0
        if size <= 0:
            return True          # cannot judge the weights: let the load decide
        need = int(size * _GPU_WEIGHTS_OVERHEAD)
        try:
            free, _total = torch_mod.cuda.mem_get_info()
        except Exception:  # noqa: BLE001 — an older torch has no mem_get_info; assume room
            return True
        return int(free) >= need
    except Exception as e:  # noqa: BLE001 — a probe failure must never break voice
        if not _HEADROOM_WARNED:
            _HEADROOM_WARNED = True
            try:
                sys.stderr.write("stt_worker: cuda headroom probe failed (%s) — assuming room\n" % e)
            except Exception:  # noqa: BLE001 — stderr is best effort
                pass
        return True


def _is_cuda_sized(model):
    """True when this model IS the CUDA-sized default (by name), not an operator choice."""
    import os as _os
    name = _os.path.basename(str(model or "")).replace(".pt", "")
    if not name:
        return True          # no name at all: the default IS the CUDA-sized one
    try:
        from longrun.util import voice as _voice
        return name == _voice.default_model_name(cuda=True)
    except Exception:  # noqa: BLE001 — no resolver: do not touch the caller's choice
        return False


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
    auto_device = (a.device or "auto").lower() == "auto"
    if auto_device:
        device, fp16 = "cpu", False
        try:
            import torch  # type: ignore
            if torch.cuda.is_available() and _cuda_has_headroom(torch, a.model):
                device, fp16 = "cuda", True
        except Exception:  # noqa: BLE001 — no torch/GPU keeps the CPU fallback already set
            pass
    else:
        fp16 = device != "cpu"

    # 2026-12-09: this literal was the SECOND copy of the default model (the first
    # lived in `voice.resolve_model`'s cache order) and the two could drift apart
    # silently. There is now ONE owner: `voice.default_model_name()`, which prefers
    # `large-v3-turbo` on CUDA and `small` on CPU. The child asks the parent's module
    # for it, so a change of default is a change in ONE place.
    model = a.model
    # `device=auto` means "the best model for the device you GET": when the GPU has no
    # room the child lands on cpu, and asking cpu for the CUDA-sized weights is the
    # 118-second path this whole change exists to escape. An EXPLICIT --device keeps the
    # caller's model choice untouched.
    if not model or (auto_device and device == "cpu" and _is_cuda_sized(model)):
        try:
            from longrun.util import voice as _voice
            model = _voice.default_model_name(cuda=(device == "cuda"))
        except Exception:
            model = "small"   # last-ditch: keep voice working if the import fails
    # `device=auto` means "the best model for the device you GET". The caller usually
    # passes the CUDA-sized default explicitly (`voice.warm_transcribe(..., model=
    # resolve_model())`), so the substitution below is keyed on the MODEL being that same
    # CUDA default: an operator's explicit CHOICE of another model is never overridden.
    if auto_device and device == "cpu" and model and not _is_cuda_sized(model):
        try:
            sys.stderr.write(
                "stt_worker: no cuda headroom — keeping the requested model %r on cpu\n"
                % os.path.basename(str(model)))
        except Exception:  # noqa: BLE001 — stderr is best effort
            pass

    used = model
    try:
        m = whisper.load_model(model, device=device)
    except Exception as e:
        # A GPU that cannot actually run the model must not kill STT. Retry on CPU with
        # the CPU-SIZED default: 2026-12-18 MEASURED on this box (GB10 busy, so the cuda
        # load raised) `large-v3-turbo` on CPU paid 31.9 s to load and 118.6 s for the
        # FIRST utterance, while `small` on CPU loaded in 18.3 s and answered at once.
        # Retrying the SAME big model on CPU is what turned "the mic works" into "the
        # mic hangs two minutes". `voice.default_model_name(cuda=False)` is the one
        # owner of the CPU default, so ask it instead of keeping the CUDA name.
        try:
            device, fp16 = "cpu", False
            try:
                from longrun.util import voice as _voice
                used = _voice.default_model_name(cuda=False)
            except (ImportError, AttributeError):
                # The CPU default is a TINY name; keeping the CUDA one here would
                # re-enter the exact path this fallback exists to escape.
                used = "small"
            m = whisper.load_model(used, device="cpu")
        except Exception as e2:
            reply({"error": "load_model failed: %s / cpu retry: %s" % (e, e2)})
            return 3

    # The model/device this child REALLY ended up with, not the ones it was asked for:
    # a silent CPU downgrade that still reports `cuda` is indistinguishable from the
    # healthy path (exactly the "it does not work any more" report).
    # `model` is the EFFECTIVE name (a short whisper name on the CPU fallback), and
    # `requested_model` keeps what was asked for so a downgrade is visible, not silent.
    reply({"ready": True, "device": device, "model": used,
           "requested_model": model, "fallback": bool(used != model)})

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
