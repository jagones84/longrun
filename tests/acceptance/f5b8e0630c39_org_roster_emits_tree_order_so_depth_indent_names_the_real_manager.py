#!/usr/bin/env python3
"""f5b8e0630c39 — org roster emits tree order so depth indent names the real manager

WHY: `## Your team` indented each agent by org DEPTH only while iterating the
registry/BFS order, so a depth-2 agent rendered under whatever depth-1 agent
preceded it. Live evidence (autodebug 20261230-1224): A43/A44/A45/A10/A2/A36
(all reports_to=A25) were indented under A16 Legal Lead. The roster must emit
tree order (DFS: each parent immediately followed by its own children) so the
existing depth indentation is truthful.

DETERMINISTIC: seeds its own org into a throwaway LONGRUN_DATA_DIR, mirroring
the live shape — A25 and A16 both report to A1, A25's reports follow A16 in
BFS order, A46 reports to A43 (depth 3).

Run: python3 tests/acceptance/f5b8e0630c39_org_roster_emits_tree_order_so_depth_indent_names_the_real_manager.py
"""
import json
import os
import re
import sys
import tempfile

_TMP = tempfile.mkdtemp(prefix="sf-roster-tree-")
for _k, _sub in (("LONGRUN_DATA_DIR", "data"),
                 ("LONGRUN_CONFIG_DIR", "cfg"),
                 ("LONGRUN_SESSIONS_DIR", "sessions"),
                 ("LONGRUN_ROLES_DIR", "roles"),
                 ("LONGRUN_GRAPH_DIR", "graphs"),
                 ("LONGRUN_RUNS_DIR", "runs")):
    _p = os.path.join(_TMP, _sub)
    os.makedirs(_p, exist_ok=True)
    os.environ[_k] = _p
os.environ.setdefault("LONGRUN_OFFLINE", "1")

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as _ag                 # noqa: E402
from longrun.model import prompt                        # noqa: E402

# Fixture mirrors the live misattribution: BFS emits A25, A16, then A25's
# reports (A43, A44), then A16's report (A17), then A43's report (A46).
_FIXTURE = {
    "seq": 46,
    "agents": {
        "architect": {"id": "A1", "n": 1, "session": "architect",
                      "name": "Architect", "reports_to": None, "kind": "session"},
        "s-a25": {"id": "A25", "n": 25, "session": "s-a25",
                  "name": "Codebase Update Lead", "reports_to": "A1", "kind": "team"},
        "s-a16": {"id": "A16", "n": 16, "session": "s-a16",
                  "name": "Legal Lead", "reports_to": "A1", "kind": "team"},
        "s-a43": {"id": "A43", "n": 43, "session": "s-a43",
                  "name": "Evolve Engineer 1", "reports_to": "A25", "kind": "team"},
        "s-a44": {"id": "A44", "n": 44, "session": "s-a44",
                  "name": "Docs Updater", "reports_to": "A25", "kind": "team"},
        "s-a17": {"id": "A17", "n": 17, "session": "s-a17",
                  "name": "Legal Counsel", "reports_to": "A16", "kind": "team"},
        "s-a46": {"id": "A46", "n": 46, "session": "s-a46",
                  "name": "Junior Engineer", "reports_to": "A43", "kind": "team"},
    },
}
os.makedirs(os.path.dirname(_ag.AGENTS_FILE), exist_ok=True)
with open(_ag.AGENTS_FILE, "w", encoding="utf-8") as _f:
    json.dump(_FIXTURE, _f)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def team_lines(sid):
    txt = prompt._provider_role({"id": sid}, {}, {}) or ""
    i = txt.find("## Your team")
    if i < 0:
        return []
    j = txt.find("## Your workspace", i)
    block = txt[i:j] if j >= 0 else txt[i:]
    out = []
    for line in block.splitlines():
        m = re.match(r"^(\s*)- (A\d+) \u2014 ", line)
        if m:
            out.append((len(m.group(1)), m.group(2)))
    return out


_PARENT = {"A25": "A1", "A16": "A1", "A43": "A25", "A44": "A25",
           "A17": "A16", "A46": "A43"}
lines = team_lines("architect")
ids = [aid for _ind, aid in lines]
indent = {aid: ind for ind, aid in lines}

check("A1 every fixture member rendered exactly once",
      sorted(ids) == sorted(_PARENT), ids)
check("A2 A43/A44 appear after their manager A25, not after A16",
      ids.index("A25") < ids.index("A43") < ids.index("A16")
      and ids.index("A25") < ids.index("A44") < ids.index("A16"), ids)
check("A3 A17 appears after its manager A16",
      ids.index("A16") < ids.index("A17"), ids)
check("A4 A46 (depth 3) appears after its manager A43",
      ids.index("A43") < ids.index("A46"), ids)
check("A5 indents are depth-true (2 spaces per level below scope)",
      indent.get("A25") == 0 and indent.get("A16") == 0
      and indent.get("A43") == 2 and indent.get("A44") == 2
      and indent.get("A17") == 2 and indent.get("A46") == 4, lines)


def _nearest_shallower(idx):
    ind = lines[idx][0]
    for k in range(idx - 1, -1, -1):
        if lines[k][0] < ind:
            return lines[k][1]
    return None


_bad = []
for _i, (_ind, _aid) in enumerate(lines):
    if _ind == 0:
        continue
    _want = _PARENT.get(_aid)
    _got = _nearest_shallower(_i)
    if _got != _want:
        _bad.append((_aid, _want, _got))
check("B1 each indented agent's nearest shallower line is its real manager",
      not _bad, _bad)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
