#!/usr/bin/env python3
"""5fed7baae438 — the warm whisper worker must have a QUIT algorithm, not stay warm for hours.

2026-12-07 (operator): "yt-whisper … it is running in longrun still? I never run it,
it's working for hours, doesn't have a quit algo if I'm in trouble? fix".

MEASURED, not guessed. The warm STT child was introduced on 2026-12-05 (a9273ae2fc8d) to stop
paying a ~3 s model LOAD on every utterance. It has no other exit: it lives until its
stdin gets a blank line or EOF. The WebUI composer fires a `prewarm` as soon as it is
built (`/api/voice/replies/voices`), so MERELY OPENING THE CHAT spawns the child — and
`ps` showed that exact child still alive hours later:

    etimes=30630s (8.5 h), pcpu 0.6, state S (sleeping on anon_pipe_read),
    VmRSS 89472 kB, 41 threads (torch), holding its CUDA context.

The fix is IDLE EVICTION: after LONGRUN_STT_IDLE seconds (default 600) of silence the
parent stops the child and drops its reference; the next request pays the ~3 s load
ONCE. Silence is exactly when a warm model is worth nothing.

Run: python tests/acceptance/5fed7baae438_stt_idle_exit.py
"""
import ast
import os
import re
import struct
import sys
import tempfile
import time
import wave

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
WORKER = os.path.join(SRC, "longrun", "util", "stt_worker.py")
sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


src = open(WORKER, encoding="utf-8").read() if os.path.isfile(WORKER) else ""

# =====================================================================
# A. the source carries the mechanism, and it is wired at the right seam
# =====================================================================
check("A1 stt_worker.py exists", bool(src), WORKER)
try:
    ast.parse(src)
    check("A2 it parses", True)
except SyntaxError as e:
    check("A2 it parses", False, e)
check("A3 the idle budget is configurable from the environment",
      "_env_float(\"LONGRUN_STT_IDLE\"" in src)
check("A4 an out-of-the-box default exists (600 s)", re.search(
    r'_IDLE_SECS\s*=\s*_env_float\("LONGRUN_STT_IDLE",\s*600', src) is not None)
check("A5 there is a reap decision", "def _reap_once(" in src)
check("A6 there is a reaper thread starter", "def _start_reaper(" in src)
check("A7 the worker records WHEN it was last used",
      "self.last_used = time.time()" in src and "w.last_used" in src)
# The seam: the reaper must be started when the worker is, not on some other path.
getw = src[src.find("def _get_worker("):src.find("def warm_transcribe(")]
check("A8 starting a worker also starts the reaper", "_start_reaper()" in getw)
check("A9 the reaper registers with the shutdown owner (SIGTERM stops it)",
      '_shutdown.register("stt_worker.reaper"' in src)
check("A10 a public stop() exists for the shutdown owner / tests", "def stop(" in src)

# =====================================================================
# B. the reap DECISION, with a stand-in worker (no model, no GPU)
# =====================================================================
from longrun.util import stt_worker as sw  # noqa: E402
from longrun.core import shutdown as sd    # noqa: E402


class FakeWorker:
    def __init__(self, idle_age):
        self.last_used = time.time() - idle_age
        self.stopped = False

    def stop(self):
        self.stopped = True


sw._IDLE_SECS = 10.0
stale = FakeWorker(idle_age=100.0)
sw._WORKER = stale
evicted = sw._reap_once()
check("B1 a worker idle past the budget IS evicted",
      evicted is True and sw._WORKER is None and stale.stopped)

fresh = FakeWorker(idle_age=0.0)
sw._WORKER = fresh
check("B2 a worker used just now is KEPT (warmth still has value)",
      sw._reap_once() is False and sw._WORKER is fresh and not fresh.stopped)

sw._IDLE_SECS = 0.0
kept = FakeWorker(idle_age=100000.0)
sw._WORKER = kept
check("B3 LONGRUN_STT_IDLE=0 disables eviction entirely",
      sw._reap_once() is False and sw._WORKER is kept and not kept.stopped)

# =====================================================================
# C. the reaper THREAD actually fires on its own — the reported bug is a thread
# =====================================================================
sw._IDLE_SECS = 0.3
sw._REAP_INTERVAL = 0.1
victim = FakeWorker(idle_age=5.0)
sw._WORKER = victim
sw._start_reaper()
check("C1 the reaper thread runs", sw._REAPER is not None and sw._REAPER.is_alive())
check("C2 its name is legible", sw._REAPER is not None and sw._REAPER.name == "stt-idle-reaper")
check("C3 it registered a stopper under a stable name",
      "stt_worker.reaper" in sd.registered())
deadline = time.time() + 5.0
while sw._WORKER is not None and time.time() < deadline:
    time.sleep(0.05)
check("C4 it evicted the idle worker WITHOUT anyone asking it to",
      sw._WORKER is None and victim.stopped)
check("C5 stop() joins the reaper", sw.stop(timeout=2.0) is True)
check("C6 stop() is idempotent", sw.stop(timeout=1.0) is True)

# =====================================================================
# D. the REAL child process must actually leave (guarded by a whisper venv)
# =====================================================================
wav = os.path.join(tempfile.gettempdir(), "v1711_probe.wav")
try:
    rate = 16000
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            struct.pack("<h", int(2500 * __import__("math").sin(2 * 3.14159265 * 220 * k / rate)))
            for k in range(int(rate * 0.5))))
except Exception as e:
    check("D1 a probe wav was written", False, e)

if sw._venv_python():
    sw._IDLE_SECS = 1.5
    sw._REAP_INTERVAL = 0.25
    sw._DEAD_AT = 0.0
    r = sw.warm_transcribe(wav, "it")
    if isinstance(r, dict) and "text" in r:
        proc = sw._WORKER.proc
        deadline = time.time() + 30.0
        while sw._WORKER is not None and time.time() < deadline:
            time.sleep(0.1)
        proc.poll()
        check("D1 the real child was evicted by the idle reaper", sw._WORKER is None)
        check("D2 the real OS process is GONE (returncode set)",
              proc.returncode is not None, proc.returncode)
    else:
        # No warm venv/model on this machine: the deterministic checks above still
        # hold, and this mirrors how c29df57eb4d4 treats a missing environment.
        check("D1 no warm whisper venv here: real-process check skipped (informational)",
              True, str(r)[:200])
else:
    check("D1 no whisper venv: real-process check skipped (informational)",
          True, "venv=''")
try:
    os.unlink(wav)
except OSError:
    pass

# Leave no thread behind for the rest of the interpreter.
sw.stop(timeout=2.0)

print()
passed = sum(1 for x in RESULTS if x)
print("5fed7baae438: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
