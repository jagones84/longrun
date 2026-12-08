#!/usr/bin/env python3
"""301e50d16855 — importing the memory store must NOT load the embedding model.

2026-12-08 (boot-failure repair, watchdog rollback at 17:45:22): the commit
`206d1027` was HEALTHY but was rolled back after a cold start. The unit journal
shows why: `GET /` answered only at ~14 s because `longrun/memory/memory.py`
ended with `init()` — a module-level call that built the vector index, which
loads sentence-transformers and its weights, AT IMPORT TIME. The server imports
that module before it binds :8790, so the whole model load sat on the boot path,
inside the watchdog's 15 s health grace. A second healthy boot could tip over it
and be rolled back again.

The contract this pins: the module is importable in milliseconds and does NOT
load the model; the index is warmed in the BACKGROUND by `warm_async()`, and
`semantic_query` still builds it on demand for a caller that never warms.

A1 importing `memory` never constructs the embedder
A2 the import is fast (the model load is what cost 12.9 s here)
A3 `warm_async()` returns immediately and builds the index off the caller's thread
A4 the warm-up keeps semantic search working (an index, and real hits)
A5 a process that never warms still answers: `semantic_query` rebuilds on demand

Run: python3 tests/acceptance/301e50d16855_memory_import_never_loads_the_embedding_model_on_the_boot_path.py
"""
import os
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-bootmem-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_MEMORY_DIR"] = os.path.join(TMP, "data", "memory")
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A1/A2: a FRESH interpreter imports the module without the model ---------
# A child process is the only honest way to observe import-time behaviour: this
# one already has the module loaded, so its cost was paid before A2 could measure.
probe = (
    "import os,sys,time\n"
    "t=time.time()\n"
    "from longrun.memory import memory as mem\n"
    "el=time.time()-t\n"
    "print('%r|%r|%r' % (el, mem._EMBEDDER, mem._EMBEDDER_READY))\n"
)
env = dict(os.environ)
env["PYTHONPATH"] = os.path.join(REPO, "src")
r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                   env=env, timeout=120)
line = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
try:
    elapsed_s, embedder, ready = [p.strip() for p in line.split("|")]
    elapsed = float(elapsed_s)
except (ValueError, IndexError):
    elapsed, embedder, ready = -1.0, "?", "?"
check("A1 importing memory does not construct the embedder",
      embedder == "None", "returncode=%s out=%r err=%r"
      % (r.returncode, (r.stdout or "")[-200:], (r.stderr or "")[-200:]))
# 3 s is a generous ceiling: the measured model load alone was 12.9 s, so a
# regression that puts it back on the import path blows through this.
check("A2 the import stays fast (model load was 12.9 s)", 0 <= elapsed < 3.0,
      "%.3fs" % elapsed)

from longrun.memory import memory as mem  # noqa: E402

mem.DATA_DIR = os.environ["LONGRUN_MEMORY_DIR"]
mem.CORE_PATH = os.path.join(mem.DATA_DIR, "core.md")
os.makedirs(mem.DATA_DIR, exist_ok=True)
mem._vector_db = None            # simulate a process that has not warmed yet
mem._EMBEDDER = None
mem._EMBEDDER_READY = False
mem._ENDPOINT_DISABLED = True    # no router call: this test is about the thread
mem.store("memory.store", "the watchdog rolls back a commit that cannot boot")
mem.store("memory.store", "alpha beta gamma lesson about boot timing")

# ---- A3: warm_async is asynchronous ----------------------------------------
before = {t.name for t in threading.enumerate()}
seen = {}
orig = mem._rebuild_index


def _spy():
    seen["thread"] = threading.current_thread().name
    return orig()


mem._rebuild_index = _spy
t0 = time.time()
th = mem.warm_async()
returned = time.time() - t0
check("A3a warm_async returns immediately", returned < 1.0, "%.3fs" % returned)
check("A3b the warm-up runs on its own daemon thread",
      isinstance(th, threading.Thread) and th.daemon and th is not threading.current_thread(),
      "name=%r daemon=%r" % (th.name, th.daemon))
th.join(timeout=180)
mem._rebuild_index = orig
check("A3c the warm-up finished", not th.is_alive(), "alive=%r" % th.is_alive())
check("A3d the rebuild ran on the warm-up thread, not the caller",
      seen.get("thread") == "memory.warm", seen.get("thread"))

# ---- A4: the warm-up actually builds the index and search works ------------
check("A4a the vector index is built after the warm-up", bool(mem._vector_db),
      "kinds=%r" % (list(mem._vector_db or {}),))
hits = mem.semantic_query("boot timing lesson", None, 5, 0.0)
check("A4b semantic_query uses the warmed index", len(hits) >= 1,
      "hits=%d" % len(hits))

# ---- A5: on-demand rebuild still covers a never-warmed process -------------
mem._vector_db = None
hits = mem.semantic_query("watchdog boot", None, 5, 0.0)
check("A5 semantic_query rebuilds on demand when nobody warmed it",
      len(hits) >= 1 and mem._vector_db is not None, "hits=%d" % len(hits))

ok = sum(results)
print("\n301e50d16855: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
