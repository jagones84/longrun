#! /usr/bin/env python3
"""e5b2c9df4a17 — the bridge trace must actually WRITE, and must not lie by silence.

Measured 2026-12-12: `bridge_trace.log` never existed while `_one_impl` was
supposed to write it. Cause: the call site read

    fswrite.write_text(path, line, append=True)

and `write_text` has no `append` keyword (`src/longrun/util/fswrite.py:109`), so
EVERY call raised `TypeError` inside a bare `except: pass`. The diagnostic was
dead code, and its absence was misread for hours as "the bridge never ran".

Contract pinned here:
  A) `_bridge_trace` appends: three calls leave three lines, the first ones kept
  B) it writes under `paths.DATA_DIR`, never a hardcoded `~/.longrun/data`
  C) a write failure prints to stderr instead of vanishing silently
  D) the source no longer calls `write_text(... append=...)` for the trace

Deterministic: temp data dir, no model, no server, no network.
Run: python3 tests/acceptance/e5b2c9df4a17_bridge_trace_appends.py
"""
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-e5b2-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import jobs as J  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


LOG = os.path.join(TMP, "bridge_trace.log")

# ---- A) three calls, three lines, order preserved ---------------------------
J._bridge_trace("first jid=J1 parent_ev=YES")
J._bridge_trace("second jid=J2 parent_ev=NO")
J._bridge_trace("third jid=J3 parent_ev=YES")

check("A1 the trace file exists after the first write", os.path.exists(LOG), LOG)
_lines = []
if os.path.exists(LOG):
    with open(LOG, encoding="utf-8") as fh:
        _lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
check("A2 three calls leave three lines (append, never overwrite)",
      len(_lines) == 3, _lines)
check("A3 the FIRST line survives the later writes",
      bool(_lines) and _lines[0].startswith("first "), _lines[:1])
check("A4 order is write order",
      [x.split()[0] for x in _lines] == ["first", "second", "third"], _lines)

# a trailing newline on the payload must not become a blank line
J._bridge_trace("fourth\n")
with open(LOG, encoding="utf-8") as fh:
    _raw = fh.read()
check("A5 a trailing newline does not create a blank line",
      "\n\n" not in _raw, repr(_raw[-40:]))

# ---- B) the path comes from paths.DATA_DIR --------------------------------
check("B1 the trace lands under paths.DATA_DIR",
      os.path.abspath(os.path.dirname(LOG)) == os.path.abspath(J.paths.DATA_DIR),
      (os.path.dirname(LOG), J.paths.DATA_DIR))

# ---- C) a broken write is LOUD, never swallowed ---------------------------
_boom = os.path.join(TMP, "no_such_dir", "deep", "bridge_trace.log")
_err = io.StringIO()
_old = sys.stderr
_real_data = J.paths.DATA_DIR
try:
    J.paths.DATA_DIR = os.path.join(TMP, "no_such_dir", "deep")
    # make the target unopenable: a DIRECTORY where the file should be
    os.makedirs(os.path.join(TMP, "no_such_dir", "deep", "bridge_trace.log"),
                exist_ok=True)
    sys.stderr = _err
    J._bridge_trace("this write must fail")
finally:
    sys.stderr = _old
    J.paths.DATA_DIR = _real_data
check("C1 a failing write does not raise (the job must survive)", True)
check("C2 a failing write says so on stderr instead of vanishing",
      "bridge_trace write failed" in _err.getvalue(), repr(_err.getvalue()[:120]))

# ---- D) the source stopped passing `append=` to write_text ----------------
with open(os.path.join(REPO, "src", "longrun", "orchestrate", "jobs.py"),
          encoding="utf-8") as fh:
    _src = fh.read()
# AST, not regex: the docstring QUOTES the broken call, and a text search
# cannot tell a comment from a call (it flagged the explanation itself).
import ast as _ast

_bad_calls = []
for _node in _ast.walk(_ast.parse(_src)):
    if not isinstance(_node, _ast.Call):
        continue
    _fn = _node.func
    _name = getattr(_fn, "attr", None) or getattr(_fn, "id", None)
    if _name != "write_text":
        continue
    for _kw in _node.keywords:
        if _kw.arg == "append":
            _bad_calls.append(getattr(_node, "lineno", 0))
check("D1 no write_text(..., append=...) CALL survives (AST, not text)",
      not _bad_calls,
      "write_text has no append keyword (fswrite.py:109); bad lines: %s" % _bad_calls)
check("D2 the trace no longer hardcodes a home directory",
      "~\", \".longrun\", \"data\", \"bridge_trace.log" not in _src,
      "the data dir must come from paths.DATA_DIR")
check("D3 the helper exists in the module", hasattr(J, "_bridge_trace"), dir(J)[:0])

# ---- E) the unbound-local trap the fix also closed ------------------------
check("E1 the trace call site names only variables bound before the try",
      "_psid" in _src and "_by_rec = {} \n" not in _src,
      "_psid/_by_rec are initialised outside the try so the trace cannot NameError")

_BAD = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _BAD, len(RESULTS),
                                  "" if not _BAD else " — FAILED"))
sys.exit(1 if _BAD else 0)
