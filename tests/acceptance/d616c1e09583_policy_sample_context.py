#!/usr/bin/env python3
"""d616c1e09583 — a proposal's evidence starts at the text that MATCHED, and its title
names the entries a list delta changes (2026-12-05).

Live defect: two pending registry proposals reached the operator's inbox on
2026-12-05. The first quoted a repo-inspection command "that never touches the
API" — because the ledger keeps the FIRST 160 characters of the blocked input and
the loopback URL that made the control-API rule fire was cut away. The model then
invented a cause and proposed an `add` to a deny list (which can only block MORE).
The second card's title read `shell.exec.deny = null`, because a list change
carries `add`/`remove` and no `value`.

Contract:
  A a deny sample is clipped AROUND the matching text, not at the head
  B the sample stays bounded and marks each cut with an ellipsis
  C a pattern that does not compile / does not match keeps the old head behaviour
  D `classify` passes the firing rule's pattern into the sample
  E a list delta's proposal title names `add`/`remove`, never `= null`
  F a scalar delta keeps the `field = value` title

Deterministic: temp data/config dirs, no network, no model.
Run: python3 tests/acceptance/d616c1e09583_policy_sample_context.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1530-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_PROPOSALS_DIR"] = os.path.join(TMP, "proposals")
os.environ["LONGRUN_IMPROVEMENT_DIR"] = os.path.join(TMP, "improvement")
os.environ["LONGRUN_OPTIMIZER_LOG"] = os.path.join(TMP, "optimizer_runs.jsonl")
for _d in ("cfg", "data", "runs", "proposals", "improvement"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402,F401 — breaks the import cycle
from longrun.tools import registry as R         # noqa: E402
from longrun.evolve import optimizer as O       # noqa: E402
from longrun.util import improve as I           # noqa: E402

R._external_tools = lambda: {}                  # never start an MCP client in a test

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


CONTROL_API = (r"(?:127\.0\.0\.1|0\.0\.0\.0|\[::1\])[^\n]*"
               r"/api/(jobs|agents|teams|architect|tools|settings|docs|fs|edits|git)")
# The trigger sits far past the 160th character: this is the live shape that broke.
LONG = ("cd /home/jagones/Repositories/MyRepos/longrun && echo '=== HEAD ===' && "
        "git log --oneline -3 && " + ("echo padding-check && " * 20)
        + "curl -s http://127.0.0.1:8790/api/tools")


# ---- A) the sample follows the match ----------------------------------------
R._HITS = {}
_key = R.note_rule_hit("shell.exec", "deny", CONTROL_API, LONG)
_sample = (R._hits()[_key].get("samples") or [""])[0]
check("A1 the sample carries the loopback URL that matched",
      "127.0.0.1" in _sample and "/api/tools" in _sample, _sample)
check("A2 the sample is still bounded", len(_sample) <= R._SAMPLE_MAX,
      len(_sample))
check("A3 the cut is marked with an ellipsis", _sample.startswith("\u2026"), _sample)


# ---- B) both cut ends are marked -------------------------------------------
LONGER = "L" * 100 + " " + LONG + " " + "T" * 100
_key = R.note_rule_hit("shell.exec", "deny", CONTROL_API, LONGER)
_sample = (R._hits()[_key].get("samples") or [""])[-1]   # the newest of the two
check("B1 the head cut AND the tail cut are both marked",
      _sample.startswith("\u2026") and _sample.endswith("\u2026"), _sample)
check("B2 the bounded length still holds", len(_sample) <= R._SAMPLE_MAX,
      len(_sample))


# ---- C) a non-regex / non-matching pattern keeps the head ------------------
_r = R.note_rule_hit("t", "deny", "not-a-regex(", "x" * 400)
check("C1 an uncompilable pattern falls back to the head",
      R._hits()[_r]["samples"] == ["x" * R._SAMPLE_MAX], R._hits()[_r]["samples"])
_r = R.note_rule_hit("t", "deny", "never-present", "y" * 400)
check("C2 a pattern that does not match falls back to the head",
      R._hits()[_r]["samples"] == ["y" * R._SAMPLE_MAX], R._hits()[_r]["samples"])


# ---- D) classify wires the firing rule's pattern ---------------------------
CFG = {"tools": {"shell.exec": {"enabled": True, "approval": "auto",
                                "deny": [CONTROL_API], "always_ask": []}},
       "approvals": {"mode": "normal"}}
_orig_load = R.load_config
R.load_config = lambda reload=False: CFG
try:
    R._HITS = {}
    R.classify("shell.exec", {"command": LONG})
    _rec = R.policy_report()["firings"].get("shell.exec:deny:" + CONTROL_API) or {}
    check("D1 classify records the MATCHING text",
          "127.0.0.1" in ((_rec.get("samples") or [""])[-1]), _rec.get("samples"))
finally:
    R.load_config = _orig_load


# ---- E/F) the card's title --------------------------------------------------
DELTA = {"target": "shell.exec", "field": "deny",
         "add": ["(?:^|\\s)(?:--data|-d)\\b"],
         "remove": ["LONGRUN_TOKEN"],
         "reason": "narrow the token rule to reads"}
_pid = O._submit(DELTA, {}, "v1530-e")
_recp = I.get_proposal(_pid) or {}
_content = str(_recp.get("content") or "")
check("E1 the title names the ADDED entry", "add " in _content
      and "--data" in _content, _content)
check("E2 the title names the REMOVED entry", "remove " in _content
      and "LONGRUN_TOKEN" in _content, _content)
check("E3 the title never reads '= null'", "= null" not in _content, _content)
check("E4 the reason is still on the card", "narrow the token rule" in _content, _content)

DELTA2 = {"target": "shell.exec", "field": "approval", "value": "required",
          "reason": "the row was too permissive"}
_pid2 = O._submit(DELTA2, {}, "v1530-f")
_recp2 = I.get_proposal(_pid2) or {}
_content2 = str(_recp2.get("content") or "")
check("F1 a scalar delta keeps the 'field = value' title",
      'shell.exec.approval = "required"' in _content2, _content2)

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
