#!/usr/bin/env python3
"""faa9ec838044 — `self.info` names the top staged undeclared arguments (agent reach).

The terminal (`tools ls`, 2da5bdb179af/0640f1f3befb) names the R4 staging (an undeclared argument
that still runs and only warns); the AGENT-facing `self.info` carried only the COUNT
(`unknown_args`). This adds the top staged arguments in a SHORT form (tool + the
wrong argument + the count) so the self-report says WHAT the model keeps getting
wrong, not just how many.

Contract:
  A) `self.info.policy.unknown_args_top` names the top 3, most-frequent first;
  B) each entry is `tool 'arg' xN` (the wrong argument, extracted from the key);
  C) the count `unknown_args` still rides the block (not regressed);
  D) an empty staging adds no `unknown_args_top`.

Deterministic: `policy_report` stubbed, no server, no model, no network.
Run: python3 tests/acceptance/faa9ec838044_self_info_staged_args.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1433-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402,F401 — breaks the import cycle
from longrun.tools import registry              # noqa: E402
from longrun.tools import tools as T            # noqa: E402

registry._external_tools = lambda: {}           # never start an MCP client in a test

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def base_rep(unknown):
    return {"configured_rules": 5, "fired_rules": 4,
            "never_fired": [], "never_fired_unproven": [], "retired_rules": [],
            "invalid_rules": [], "shadowed_rules": [], "proof_unresolved": [],
            "unknown_args": unknown}


def policy_of(unknown):
    registry.policy_report = lambda: base_rep(unknown)
    return (T.execute("self", {"action": "info"}) or {}).get("policy") or {}


# ---- A/B: the top three, most-frequent first, short form ---------------------
TOP = policy_of({
    "shell.exec:unknown_arg:unknown argument 'timeout' (did you mean 'timeout_secs'?) — shell.exec accepts: action, command, timeout_secs": {"n": 10},
    "fs.write:unknown_arg:unknown argument 'timeout_secs' — fs.write accepts: content, path": {"n": 17},
    "glob.list:unknown_arg:unknown argument 'path' — glob.list accepts: limit, pattern, root": {"n": 5},
    "python.run:unknown_arg:unknown argument 'tool' — python.run accepts: code, timeout_secs": {"n": 6},
})
top = TOP.get("unknown_args_top") or []
check("A1 unknown_args_top is present", len(top) == 3, TOP.get("unknown_args_top"))
check("A2 the most-frequent is FIRST (fs.write 'timeout_secs' x17)",
      top[:1] == ["fs.write 'timeout_secs' x17"], TOP.get("unknown_args_top"))
check("A3 the SECOND is shell.exec 'timeout' x10",
      len(top) >= 2 and top[1] == "shell.exec 'timeout' x10", TOP.get("unknown_args_top"))
check("A4 the third is python.run 'tool' x6 (glob.list x5 dropped)",
      len(top) == 3 and top[2] == "python.run 'tool' x6", TOP.get("unknown_args_top"))
check("B1 the wrong ARGUMENT (not the tool) is named",
      bool(top) and all("'" in e for e in top) and "'path'" not in top, top)

# ---- C: the count still rides the block --------------------------------------
check("C1 the count key is unchanged", TOP.get("unknown_args") == 4, TOP.get("unknown_args"))

# ---- D: empty staging -> no top list -----------------------------------------
EMPTY = policy_of({})
check("D1 an empty staging adds no unknown_args_top",
      "unknown_args_top" not in EMPTY and EMPTY.get("unknown_args") == 0, EMPTY)

print("\nv1433: %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
