#!/usr/bin/env python3
"""8c41afb0fed2 — a failed tool row quotes its CAUSE, not a success-looking output head.

WHY (autodebug 20261231-0914-0996e7480d3f, live 2026-12-31): `observed_failures`
took the HEAD of a failed call's `output`. A `todo.update` that was REFUSED for a
failed delegated subagent journals the todo list it had just written as its output
and the refusal in `stderr` — so the register entry documented a normal-looking
list ("- [done] n1 Orient: …") as the evidence of a failure. The janitor reading
that entry cannot see the cause.

Locked here:
  A the cause line (ERROR:/stderr:/traceback/refus) is quoted, not the preamble;
  B a text with no cause marker keeps its head (the existing pins' 'boom: nope');
  C the register entry for such a failure names the real cause;
  D stderr is used when the output carries no cause line.

Deterministic and offline (pure module, no model).
Run: python3 tests/acceptance/8c41afb0fed2_a_failed_tool_row_quotes_its_error_cause_not_a_success_looking_output_head.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-8c41-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "DATA_HOME", "DATA_DIR"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import remains_reconcile as RR  # noqa: E402
from longrun.agent import agent as AG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


REFUSED = (
    "- [done] n1 Orient: read ARCHITECTURE webui section\n"
    "- [todo] n3 Write failing acceptance test\n"
    "! step n3: refusing 'done' — its delegated subagent FAILED "
    "(subagent interrupted by harness restart (parked))\n"
)

JOURNAL = [
    {"ts": 200, "kind": "tool.result",
     "data": {"tool": "todo.update", "ok": False, "exit_code": 1, "output": REFUSED}},
    {"ts": 201, "kind": "tool.result",
     "data": {"tool": "shell.exec", "ok": False, "exit_code": 1,
              "output": "PASS all checks\nFAIL A1 the row wraps :: overflow\n"}},
    {"ts": 202, "kind": "tool.result",
     "data": {"tool": "fs.edit", "ok": False, "exit_code": 1,
              "output": "", "stderr": "ERROR: edit 1: search text not found"}},
]
rows = RR.observed_failures(JOURNAL)
by_tool = {r["tool"]: r for r in rows}

# ---- A: the cause line is quoted, never the normal-looking preamble ----------
todo_err = by_tool.get("todo.update", {}).get("error", "")
check("A1 the refused todo.update row quotes the REFUSAL, not the todo list",
      "refus" in todo_err.lower() and not todo_err.startswith("- [done]"), todo_err)
shell_err = by_tool.get("shell.exec", {}).get("error", "")
check("A2 the failing shell row quotes the FAIL line, not the PASS preamble",
      shell_err.startswith("FAIL A1"), shell_err)

# ---- B: no cause marker -> the head is kept (existing contract) --------------
PLAIN = [{"ts": 300, "kind": "tool.result",
          "data": {"tool": "shell.exec", "ok": False, "exit_code": 1, "output": "boom: nope"}}]
check("B1 a text with no cause marker keeps its head",
      RR.observed_failures(PLAIN)[0]["error"].startswith("boom: nope"),
      RR.observed_failures(PLAIN)[0]["error"])

# ---- D: stderr is used when the output carries no cause line -----------------
edit_err = by_tool.get("fs.edit", {}).get("error", "")
check("D1 an empty output falls back to stderr",
      "search text not found" in edit_err, edit_err)

# ---- C: the register entry carries the real cause ----------------------------
rec = RR.reconcile("**REMAINS**\nnothing\n", rows)
reg = AG.register_unreported_failures("sess-pin-excerpt", rec)
body = open(reg, encoding="utf-8").read() if reg else ""
check("C1 the register entry names the refusal, not the todo list",
      "refus" in body.lower() and "- [done] n1 Orient" not in body.split("## Evidence", 1)[-1],
      body[:400])

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
