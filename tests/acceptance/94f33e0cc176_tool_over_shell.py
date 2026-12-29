#!/usr/bin/env python3
"""94f33e0cc176 — the tool-over-shell rule: the agent reaches for its TOOLS, not the shell.

Measured on session b7329cccf94c (A54): the model ran `shell.exec` (`ls`, `grep -n`)
and read `src/` by hand to learn what a tool does, instead of the tool's own contract.
Commercial harnesses (Claude Code) state this as a hard ALWAYS/NEVER line IN the tool
description ("ALWAYS use Grep … NEVER invoke `grep`/`rg` as a Bash command"). Longrun
states it once in the system prompt AND mirrors it in the `shell.exec` schema, so the
model also meets it at CALL time.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/94f33e0cc176_tool_over_shell.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1502-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("cfg", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as AG        # noqa: E402
from longrun.tools import registry as REG    # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:280]) if detail and not ok else ""))


PROMPT = AG.SYSTEM_PROMPT

# ---- A · the system prompt carries the rule --------------------------------
check("A1 the prompt has the 'Use your tools, not the shell' section",
      "Use your tools, not the shell" in PROMPT)
for tool, shell in (("fs.read", "cat"), ("glob.list", "ls"), ("grep.search", "grep"),
                    ("glob.list", "find"), ("fs.write", ">")):
    check("A2 the prompt names `%s` (not `%s`)" % (tool, shell),
          tool in PROMPT and shell in PROMPT)
# 2026-12-29 (operator-ordered prompt halving): the shell tokens `sed`/`head`/
# `tail` were trimmed from the forbidden list; `fs.edit` still ships as the
# replacement tool, so its presence is pinned without the dropped shell token.
check("A2 the prompt names `fs.edit`", "fs.edit" in PROMPT)
check("A3 the prompt forbids reading src/ to learn a tool",
      "NEVER read Longrun's own source under `src/`" in PROMPT)


# ---- B · the shell.exec SCHEMA mirrors the rule (met at CALL time) ---------
def _shell_desc():
    for k in ("shell.exec", "shell"):
        s = REG.TOOL_SCHEMAS.get(k) or {}
        if s.get("description"):
            return s["description"]
    return ""


DESC = _shell_desc()
check("B1 the shell schema carries the 'Do NOT use this to READ' contract",
      "Do NOT use this to READ" in DESC, DESC[:200])
check("B2 it names the replacement tools",
      all(t in DESC for t in ("fs.read", "glob.list", "grep.search",
                              "fs.write", "fs.edit")), DESC[:240])
check("B3 it still describes the shell's REAL job (build/run/git)",
      "build, run, test, git, a pipeline" in DESC, DESC[:240])

# ---- C · the pre-existing prompt contract is intact ------------------------
check("C1 the answer-discipline line survived (no regression)",
      "the answer IS the value" in PROMPT)

print("\n---")
ok = sum(results)
print("94f33e0cc176: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
