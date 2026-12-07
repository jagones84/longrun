#!/usr/bin/env python3
"""c29df57eb4d4 — the warm worker must start in the SERVICE's environment, not only in mine.

2026-12-05: `stt-fast-turn` (the warm GPU worker, 4.6 s -> 0.18 s) was committed and
merged, and it worked in every test I ran. It did NOT work in production.

The child is spawned as `python -m longrun.util.stt_worker` on the whisper VENV's
interpreter. That venv does not have `longrun` installed, and the service exports no
PYTHONPATH (`/proc/<MainPID>/environ` shows PWD only). The real start answered:

    ModuleNotFoundError: No module named 'longrun'
    worker exited before ready: ...

so the warm path never existed outside a shell where PYTHONPATH had been exported by
hand. A fix verified only under a hand-made environment is NOT verified — this test
exists so that mistake cannot pass silently again.

It runs the REAL start() with `PYTHONPATH` REMOVED from the environment (exactly what
the service gives it) and requires a working warm transcription.

Run: python tests/acceptance/c29df57eb4d4_stt_worker_env.py
"""
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
WORKER = os.path.join(SRC, "longrun", "util", "stt_worker.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


worker = open(WORKER, encoding="utf-8").read() if os.path.isfile(WORKER) else ""

# =====================================================================
# A. the fix is in the source, and it derives the root instead of hard-coding it
# =====================================================================
check("A1 stt_worker.py exists", bool(worker), WORKER)
start_fn = ""
i = worker.find("def start(")
if i >= 0:
    j = worker.find("def _err(", i)
    start_fn = worker[i:(j if j > i else len(worker))]
check("A2 _WarmWorker.start was found", bool(start_fn), start_fn[:60])
check("A3 it sets PYTHONPATH for the child", "PYTHONPATH" in start_fn)
check("A4 the root is DERIVED from __file__, not hard-coded",
      "os.path.abspath(__file__)" in start_fn)
check("A5 no home path is baked in", re.search(r"/home/[a-z]+/", start_fn) is None)
check("A6 an EXISTING PYTHONPATH is preserved, not clobbered",
      'env.get("PYTHONPATH")' in start_fn and "os.pathsep" in start_fn)
check("A7 the child runs with cwd=the package root", "cwd=pkg_root" in start_fn)

# =====================================================================
# B. the REAL thing: start the worker with NO PYTHONPATH in the environment
# =====================================================================
if not os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(SRC)),
                                   "src", "longrun", "util", "stt_worker.py")):
    pass

# A tiny wav so the transcription is real but instant.
wav = os.path.join(tempfile.gettempdir(), "v1616_probe.wav")
try:
    import math
    import struct
    import wave
    rate = 16000
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            struct.pack("<h", int(2500 * math.sin(2 * math.pi * 220 * k / rate)))
            for k in range(int(rate * 1.0))))
    check("B1 a probe wav was written", os.path.isfile(wav), wav)
except Exception as e:
    check("B1 a probe wav was written", False, e)

probe = r'''
import json, os, sys, time
sys.path.insert(0, %r)
from longrun.util import stt_worker
out = {"venv": stt_worker._venv_python()}
try:
    r = stt_worker.warm_transcribe(%r, "it")
    out["result"] = r
except Exception as e:
    out["result"] = {"error": "exception: %%s" %% e}
try:
    stt_worker.shutdown()
except Exception:
    pass
print(json.dumps(out))
''' % (SRC, wav)

with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
    tf.write(probe)
    probe_py = tf.name

# THE POINT: PYTHONPATH is deliberately REMOVED, mirroring the service.
env = dict(os.environ)
env.pop("PYTHONPATH", None)
env.pop("LONGRUN_STT_WARM", None)
try:
    r = subprocess.run([sys.executable, probe_py], capture_output=True, text=True,
                       timeout=300, env=env, cwd="/")
    tail = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
    import json as _json
    data = _json.loads(tail) if tail.startswith("{") else {}
    check("B2 the probe ran", bool(data), (r.stderr or "")[-300:])
    check("B3 a venv python with whisper was found",
          bool(data.get("venv")), data.get("venv"))
    res = data.get("result") or {}
    check("B4 the worker STARTED with no PYTHONPATH (the bug that shipped)",
          "error" not in res, str(res.get("error"))[:300])
    check("B5 it returned a transcription key, not an exception",
          "text" in res, list(res.keys()))
    check("B6 no ModuleNotFoundError anywhere",
          "ModuleNotFoundError" not in (r.stderr or "") + str(res))
finally:
    try:
        os.unlink(probe_py)
    except OSError:
        pass

print()
passed = sum(1 for r in RESULTS if r)
print("c29df57eb4d4: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
