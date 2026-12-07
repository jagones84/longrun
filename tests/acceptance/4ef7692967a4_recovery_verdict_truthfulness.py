#!/usr/bin/env python3
"""4ef7692967a4 — the trace-tree verdict states the observed signal, never a recovery.

Commit `c3ad1e65` replaced "recovered" with "later same-tool success" in the two
surfaces it saw (the `self.failures` line in `tools.py` and `_repair_md` in
`util/skills_miner.py`) — but it missed the ORIGIN of that semantics:
`util/runtree._verdict`, which the same module cites by name
(`skills_miner.py:1321` "the trace tree's own (`runtree.onset`: same tool, same
node)"). The trace tree still printed

    ... — recovered by a later shell.exec that succeeded

i.e. it claimed a RECOVERY from a mere later same-tool success — exactly the
claim the 2026-11-30 arXiv pass disowns (S-2026-11-30-007, SecondChance Table 7:
a recovery needs a witness for the ORIGINAL effect, not a later tool success).
`forge.py sessions tree` prints this verdict as the LEADING line, so the operator
reads the false claim on the main diagnostic surface.

  A  the positive branch states the signal, never the word "recovered"
  B  the negative branch states no later same-tool success
  C  the structured key stays `recovered` (one key name per signal), True/False
  D  the onset fields the panels read are unchanged
  E  the two surfaces `c3ad1e65` fixed stay honest (no second truth regressed)
  F  the docstrings match the code they describe

Deterministic: no model, no network, no server.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v1343-")
for _k in ("SESSIONS_DIR", "DATA_DIR", "CONFIG_DIR", "GRAPH_DIR", "DB", "HELDOUT_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k.lower())
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import runtree as RT  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                       "" if ok else "  -> %r" % (detail,)))


def card(tool, ok=True, error="", exit_code=None, node=None, after=0):
    return {"tool": tool, "ok": ok, "error": error, "exit_code": exit_code,
            "node": node, "after": after, "ts": after}


# --------------------------------------------------- A: the positive branch ---
D = RT.build({"id": "sA", "tool_cards": [
    card("shell.exec", ok=False, error="boom", exit_code=1, node="n1", after=2),
    card("shell.exec", node="n1", after=4),          # a later same-tool success
]}, {"nodes": [{"id": "n1", "label": "run it", "status": "doing"}]})
pos = D["verdict"]
check("A1 a later same-tool success is described as the SIGNAL",
      "later same-tool success in this stage" in pos, pos)
check("A2 the verdict never claims a recovery in words",
      "recovered" not in pos and "recovery" not in pos.lower(), pos)
check("A3 it says the original operation was NOT verified",
      "does not verify the original operation" in pos, pos)
check("A4 the step position, tool and stage are still named",
      pos.startswith("first failure at step 1 of 2 in 'run it': shell.exec (exit 1)"),
      pos)

# --------------------------------------------------- B: the negative branch ---
N = RT.build({"id": "sB", "tool_cards": [
    card("fs.read", after=1),
    card("shell.exec", ok=False, error="x", exit_code=1, after=2),
]})
neg = N["verdict"]
check("B1 an unrecovered failure says there was NO later same-tool success",
      "no later same-tool success in this stage" in neg, neg)
check("B2 the negative branch does not claim a recovery either",
      "recovered" not in neg, neg)
check("B3 the two branches are not the same string",
      pos != neg and "no later same-tool success" not in pos, (pos, neg))

# ------------------------------------------- C: the structured key is kept ---
ond = D["onset"]
notrec = RT.onset(RT.steps({"tool_cards": [
    card("fs.read", after=1),
    card("shell.exec", ok=False, error="x", exit_code=1, after=2)]}))
check("C1 the key stays `recovered`, True for a later same-tool success",
      ond is not None and ond.get("recovered") is True, ond)
check("C2 and False when there was none", notrec is not None
      and notrec["recovered"] is False, notrec)


# ---------------------------------------------- D: the onset fields are kept ---
check("D1 the onset still names the first failure's position and tool",
      ond and ond["i"] == 1 and ond["tool"] == "shell.exec", ond)
check("D2 the retry count and totals are unchanged",
      ond and ond["retries"] == 1 and ond["failed_total"] == 1
      and ond["steps_total"] == 2, ond)
check("D3 no failure means no verdict, honestly empty",
      RT.build({"id": "sD", "tool_cards": [card("fs.read", after=1)]})["verdict"] == "",
      RT.build({"id": "sD", "tool_cards": [card("fs.read", after=1)]})["verdict"])

# ------------------------- E: the two surfaces c3ad1e65 fixed stay honest ---
SE = open(os.path.join(REPO, "src/longrun/util/skills_miner.py"), encoding="utf-8").read()
TOOLS = open(os.path.join(REPO, "src/longrun/tools", "tools.py"), encoding="utf-8").read()
check("E1 _repair_md keeps the 'does not verify the original operation' clause",
      "it does not verify the original operation" in SE, "selfevolve")
check("E2 the tools.py failures line keeps its 'later same-tool success' label",
      "later same-tool success" in TOOLS, "tools.py")

# ------------------------------------------------------- F: the docstrings ---
RT_SRC = open(os.path.join(REPO, "src/longrun/util/runtree.py"), encoding="utf-8").read()
check("F1 the module docstring no longer says a later call 'recovered' the step",
      "whether a later call recovered it" not in RT_SRC, "module docstring")
check("F2 the code and its docstrings share the honest vocabulary",
      "later same-tool success" in RT_SRC, "runtree source")

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.stdout.flush()
sys.exit(0 if all(results) else 1)
