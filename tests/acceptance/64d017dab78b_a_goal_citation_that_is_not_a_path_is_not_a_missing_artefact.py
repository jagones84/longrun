#!/usr/bin/env python3
"""64d017dab78b — a goal citation that is not a path is not a missing artefact

Defect (proven live, 2026-12-12, goal `architect`, POST /api/goal action=verify):
`plan.goal._check_artifacts` (the L2 "artefacts" layer of the goal verifier) judged
EVERY `node.evidence[].sources[].path` as a FILESYSTEM PATH and reported
`<id> cites <path> (not found)` when `os.path.exists()` was false. The model fills
that field with a COMMAND or a FACT at least as often as a file:

    "n67 cites git log -1 --format='%h %ci %s' (not found)"
    "n66 cites self.info version 1.3.1+g9fa9fcc8 (not found)"
    "n70 cites systemctl --user show longrun.service -p ActiveEnterTimestamp --value (not found)"

Because any such citation kept the artefact layer red, and `verify()` runs the judge
ONLY when there is no artefact gap (`not art_missing`), the goal could NEVER flip to
`verified` no matter how correct the work was. A citation written as a REAL file plus a
line range (`config/routing.yaml:46-47`) was also mis-reported as missing.

The fix: a citation is judged ONLY when it really CLAIMS a path — `_path_candidate()`
returns "" for a command/fact/sentence, and strips a trailing `:12` / `:12-30` / `#L12`
line reference so a line reference cannot turn a real file into a missing one.

Deterministic, offline, no model, no network, no server. Run:
    python3 tests/acceptance/64d017dab78b_a_goal_citation_that_is_not_a_path_is_not_a_missing_artefact.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The store addresses (goals/, graphs/) are computed at IMPORT time from the
# `LONGRUN_*` env vars, so they must be set BEFORE the modules are imported
# (repo convention — see a7b70e11b0a4 / ed0fc41bb5d0).
TMP = tempfile.mkdtemp(prefix="sf-64d017dab7-")
for _k in ("DATA_DIR", "GRAPH_DIR", "GOALS_DIR", "SESSIONS_DIR", "CONFIG_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.makedirs(_p, exist_ok=True)
    os.environ["LONGRUN_" + _k] = _p
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import goal  # noqa: E402
from longrun.plan import taskgraph  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- A: commands / facts are NOT path claims (the live false-failures) ---------
check("A1 a git command is not a path claim",
      goal._path_candidate("git log -1 --format='%h %ci %s'") == "",
      goal._path_candidate("git log -1 --format='%h %ci %s'"))
check("A2 a systemctl command is not a path claim",
      goal._path_candidate("systemctl --user show longrun.service -p "
                           "ActiveEnterTimestamp --value") == "")
check("A3 a version fact is not a path claim",
      goal._path_candidate("self.info version 1.3.1+g9fa9fcc8") == "")
check("A4 a prose sentence is not a path claim",
      goal._path_candidate("the merge landed on the trunk") == "")
check("A5 a bare flag is not a path claim", goal._path_candidate("--force") == "")
check("A6 an empty / whitespace citation is not a claim",
      goal._path_candidate("") == "" and goal._path_candidate("   ") == "")

# --- B: a real path IS a claim ------------------------------------------------
check("B1 a relative path is a claim",
      goal._path_candidate("src/longrun/plan/goal.py")
      == "src/longrun/plan/goal.py")
check("B2 a dotted file name is a claim",
      goal._path_candidate("config/tools.yaml") == "config/tools.yaml")
check("B3 an absolute path is a claim",
      goal._path_candidate("/etc/hosts") == "/etc/hosts")

# --- C: a line reference must not turn a real file into a missing one ---------
check("C1 a :46-47 line range is stripped",
      goal._path_candidate("config/routing.yaml:46-47") == "config/routing.yaml")
check("C2 a :12 line number is stripped",
      goal._path_candidate("config/routing.yaml:12") == "config/routing.yaml")
check("C3 a #L12 line number is stripped",
      goal._path_candidate("src/longrun/core/events.py#L12")
      == "src/longrun/core/events.py")
check("C4 a #L10-20 span is stripped",
      goal._path_candidate("src/longrun/core/events.py#L10-20")
      == "src/longrun/core/events.py")

# --- D: end-to-end through the REAL store — commands/facts leave NO gap -------
ws = os.path.join(TMP, "ws")
os.makedirs(ws, exist_ok=True)
sid = "artefact-probe"


def _graph(nodes):
    g = taskgraph.ensure(sid, session_id=sid, goal="probe")
    g["nodes"] = nodes
    taskgraph.save(g)


# A plan whose DONE step cites ONLY a command and a fact: no artefact gap.
_graph([{
    "id": "n1", "label": "check", "status": "done", "plan": 1,
    "evidence": [{"ts": 1.0, "text": "ran the check",
                  "sources": [{"path": "git log -1 --format='%h %ci %s'"},
                              {"path": "self.info version 1.3.1+g9fa9fcc8"}]}],
}])
ok, miss = goal._check_artifacts(sid, ws)
check("D1 commands/facts leave NO artefact gap (the defect)", ok and not miss,
      "missing=%s" % miss)

# A DONE step citing a REAL file (present in the workspace) still passes.
open(os.path.join(ws, "out.txt"), "w", encoding="utf-8").write("done")
_graph([{
    "id": "n1", "label": "check", "status": "done", "plan": 1,
    "evidence": [{"ts": 1.0, "text": "wrote it",
                  "sources": [{"path": "out.txt"}]}],
}])
ok, miss = goal._check_artifacts(sid, ws)
check("D2 a cited real path present in the workspace passes", ok and not miss,
      "missing=%s" % miss)

# A DONE step citing a path that does NOT exist is STILL a gap (the contract holds).
_graph([{
    "id": "n1", "label": "check", "status": "done", "plan": 1,
    "evidence": [{"ts": 1.0, "text": "wrote it",
                  "sources": [{"path": "ghost.md"}]}],
}])
ok, miss = goal._check_artifacts(sid, ws)
check("D3 a cited-but-missing path is still reported (not over-suppressed)",
      (not ok) and any("ghost.md" in m for m in miss), "missing=%s" % miss)

# A real file WITH a line range is not turned into a missing file.
_graph([{
    "id": "n1", "label": "check", "status": "done", "plan": 1,
    "evidence": [{"ts": 1.0, "text": "read a line",
                  "sources": [{"path": "out.txt:1-2"}]}],
}])
ok, miss = goal._check_artifacts(sid, ws)
check("D4 a real file with a :1-2 line range is not a missing artefact",
      ok and not miss, "missing=%s" % miss)

shutil.rmtree(TMP, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
