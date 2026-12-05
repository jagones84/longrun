#!/usr/bin/env python3
"""v1536 — Stop targets THE CHAT it is pressed in, not every running session.

Operator, 2026-12-05: *"the stop acts on all the sessions thats wrong"* — the
composer's Stop button sent `{all: true}` to /api/chat/abort (the JAG-431q panic
button), so pressing it in one chat killed every parallel agent's turn.

The server already owns the scoped path (httpapi.py /api/chat/abort: `session=`
aborts that session's turn, its processes and its runs, nothing else) — the client
simply never used it. Pinned here:
  A) stopRun() sends `{session: sessionId}` — the scoped request;
  B) stopRun() NEVER sends `all: true` (the old panic is gone);
  C) with no chat focused it refuses client-side instead of wiping the board;
  D) the SSE handle is still re-attached after the abort (the interruption renders).

Run: python3 tests/acceptance/v1536_stop_scoped.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


with open(os.path.join(REPO, "webui", "index.html"), encoding="utf-8") as f:
    UI = f.read()


_i = UI.index("function stopRun()")
_stop = UI[_i:UI.index("/* JAG-431o", _i)]
_stop_code = re.sub(r"//[^\n]*|/\*.*?\*/", "", _stop, flags=re.S)   # code, not comments

# ---- A. the scoped request ---------------------------------------------------
check("A1 stopRun posts the per-session abort",
      'api("POST", "/api/chat/abort", { session: sessionId })' in _stop)
check("A2 stopRun NEVER sends the all:true panic",
      "all: true" not in _stop_code)

# ---- B. the refusal without a focused chat -----------------------------------
check("B1 no focused chat refuses the request client-side",
      "if (!sessionId)" in _stop and "return;" in _stop)

# ---- C. the SSE handle is still re-attached ----------------------------------
check("C1 the live stream is re-attached after the abort (the interruption renders)",
      "attachIfRunning(sessionId)" in _stop)

# ---- D. the server side keeps its scoped path (defence in depth) -------------
with open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
          encoding="utf-8") as f:
    SRV = f.read()
_ia = SRV.index('if path == "/api/chat/abort":')
_ab = SRV[_ia:_ia + 3000]
check("D1 the server still aborts ONLY the named session on the scoped path",
      "push_abort(sid)" in _ab and "abort_session_processes(sid)" in _ab
      and "abort_all_runs(only_session=sid)" in _ab)
check("D2 the server's all:true path is still reachable (the ⋮ menu keeps a panic)",
      'body.get("all")' in _ab)

failed = [i for i, ok in enumerate(results) if not ok]
print("\nv1536: %d/%d PASS" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
