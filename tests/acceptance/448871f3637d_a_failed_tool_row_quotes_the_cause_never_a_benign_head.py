#!/usr/bin/env python3
"""448871f3637d — a failed tool row quotes its CAUSE, never a benign head.

WHY (autodebug 20270101-0727-telegram / 20270101-0731-architect, open 2027-01-02):
the register entry for a refused `todo.update` read

    - todo.update: no step changed

— the tool's SUCCESS-LOOKING first output line — while the real reason sat in
`stderr` ("step 'n1' not found — this session has no plan yet …"). Two holes let
that happen, and both are fixed here:

  A `_excerpt` accepted `exit=0` as a cause (a substring match on `exit=`), so a
    normal preamble line ("sub-command exit=0 ok") became the evidence;
  B the row took the output's HEAD and never consulted `stderr`, where the
    harness writes the refusal (`todo.update` journals `output` + `stderr`).

Locked here:
  1 a refused todo.update quotes the REFUSAL (the `! step …` line, or the
    stderr text), never "no step changed" / the todo list;
  2 a benign "exit=0" line is NOT a cause marker;
  3 a text with no cause marker keeps its head AND gains the non-zero exit;
  4 stderr is used when the output carries no cause line;
  5 a healthy row is unchanged (no invented reason on a success path).

Deterministic and offline (pure module, no model, no network).
Run: python3 tests/acceptance/448871f3637d_a_failed_tool_row_quotes_the_cause_never_a_benign_head.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-4488-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "DATA_HOME", "DATA_DIR"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import remains_reconcile as RR  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- the LIVE shape (autodebug 20270101-0727-telegram / -0731-architect) -----
LIVE = [
    {"ts": 500, "kind": "tool.result",
     "data": {"tool": "todo.update", "ok": False, "exit_code": 1,
              "output": "no step changed\n! step 'n1' not found — this session has "
                        "no plan yet: write the steps first with todo.write",
              "stderr": "step 'n1' not found — this session has no plan yet"}},
    {"ts": 501, "kind": "tool.result",
     "data": {"tool": "shell.exec", "ok": False, "exit_code": 1,
              "output": "=== receipts in diagram html? ===\n"}},
]
rows = RR.observed_failures(LIVE)
by_tool = {r["tool"]: r for r in rows}

# ---- 1. the refusal is quoted, not the benign first line --------------------
todo_err = by_tool.get("todo.update", {}).get("error", "")
check("1 the refused todo.update row quotes the REFUSAL, not 'no step changed'",
      "not found" in todo_err and not todo_err.startswith("no step changed"),
      todo_err)

# ---- 2. `exit=0` is not a cause marker -------------------------------------
_cause = getattr(RR, "_cause", None)   # absent before the fix: FAIL, never crash
check("2 the cause helper exists", callable(_cause))
check("2 exit=0 is not read as a cause marker",
      callable(_cause) and _cause("preamble\nsub-command exit=0 ok\nERROR: the real cause") ==
      "ERROR: the real cause",
      _cause("preamble\nsub-command exit=0 ok\nERROR: the real cause") if callable(_cause) else "no helper")
check("2b a non-zero exit IS a cause marker",
      callable(_cause) and _cause("boom: nope (exit=1)") != "",
      _cause("boom: nope (exit=1)") if callable(_cause) else "no helper")

# ---- 3. no cause marker -> the head is kept, with the non-zero exit --------
plain = RR.observed_failures(
    [{"ts": 502, "kind": "tool.result",
      "data": {"tool": "shell.exec", "ok": False, "exit_code": 1,
               "output": "boom: nope"}}])[0]["error"]
check("3 a text with no cause marker keeps its head and names the exit",
      plain.startswith("boom: nope") and "exit=1" in plain, plain)

# ---- 4. stderr carries the reason when the output carries none -------------
edit = RR.observed_failures(
    [{"ts": 503, "kind": "tool.result",
      "data": {"tool": "fs.edit", "ok": False, "exit_code": 1,
               "output": "", "stderr": "ERROR: edit 1: search text not found"}}])[0]
check("4 an empty output falls back to stderr",
      "search text not found" in edit["error"], edit["error"])

# ---- 5. the row records the exit code and blocked flag as before -----------
check("5 the row keeps its exit_code and blocked fields",
      by_tool["todo.update"]["exit_code"] == 1
      and by_tool["todo.update"]["blocked"] is False, by_tool["todo.update"])

# ---- 6. a success row is never a failure row ------------------------------
check("6 an ok=True row is still dropped",
      RR.observed_failures(
          [{"ts": 504, "kind": "tool.result",
            "data": {"tool": "fs.read", "ok": True, "output": "fine"}}]) == [])

# ---- 7. an UNMARKED stderr reason outranks the benign output head ----------
# (evolve.review 2027-01-02: 'step n1 not found' carries NO marker)
unmarked = RR.observed_failures(
    [{"ts": 505, "kind": "tool.result",
      "data": {"tool": "todo.update", "ok": False, "exit_code": 1,
               "output": "no step changed",
               "stderr": "step 'n1' not found — this session has no plan yet"}}])[0]
check("7 an unmarked stderr reason beats the output head",
      "not found" in unmarked["error"] and "no step changed" not in unmarked["error"],
      unmarked["error"])

# ---- 8. empty output AND stderr: the row is still never empty --------------
nothing = RR.observed_failures(
    [{"ts": 506, "kind": "tool.result",
      "data": {"tool": "shell.exec", "ok": False, "exit_code": 2,
               "output": "", "stderr": ""}}])[0]
check("8 an empty output+stderr row still names the exit code",
      "exit=2" in nothing["error"], nothing["error"])

# ---- 9. a negated / benign marker line is not a cause --------------------
if callable(_cause):
    check("9 'no exception' is not a cause, the real ERROR below it is",
          _cause("build ok: no exception raised\nERROR: real cause") ==
          "ERROR: real cause",
          _cause("build ok: no exception raised\nERROR: real cause"))
    check("9b a markdown image line is not a cause",
          _cause("![diagram](x.png)\nTraceback: boom") == "Traceback: boom",
          _cause("![diagram](x.png)\nTraceback: boom"))
    # the OLD regex `exit=\s*[1-9-]` missed a padded code: exit=01 IS exit 1
    check("9c exit=01 is a NON-zero exit (a cause); exit=00 is not",
          _cause("preamble exit=01\n") == "preamble exit=01"
          and _cause("preamble exit=00 ok\nERROR: real") == "ERROR: real",
          (_cause("preamble exit=01\n"), _cause("preamble exit=00 ok\nERROR: real")))

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
