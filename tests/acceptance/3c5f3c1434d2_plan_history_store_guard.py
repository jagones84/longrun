#!/usr/bin/env python3
"""3c5f3c1434d2 — the harness's plan/history RECORD dirs are not agent-writable.

The store deny in `config/tools.yaml` + `matrix_guard._store_targets()` is a
hand-maintained ENUMERATION, and the v1437-3e2ec5d94cc6 sweep proved the class recurs
("the next new store is missed the same way"). A grep of the live tree found FOUR
data-home RECORD dirs in NEITHER the deny NOR `_store_targets()` (the Nucleous
gate does not reach outside the repo), so a raw `fs.write`/`fs.edit`/`python.run`
could rewrite them:

  * `data/graphs/`      — the task GRAPH (`plan/taskgraph.py`): the plan/task
    state the completion gate and the claim read-back (`claim_only_nodes`) read,
    so a raw write could forge a `done` step with fabricated `sources`.
  * `data/checkpoints/` — the rollback snapshots (`memory/checkpoints.py`).
  * `data/blackboard/`  — the team board (`agent/swarm.py`).
  * `data/edits/`       — the edit journal (`tools/edits.py`, the undo evidence).

Each is written IN-PROCESS by the app, so denying the agent's doors cannot break
a legitimate plan/checkpoint/edit — proven by the round-trip below.

Deterministic: temp store, no model, server or network.
Run: python3 tests/acceptance/3c5f3c1434d2_plan_history_store_guard.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1443-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_GRAPH_DIR"] = TMP            # so graphs = <TMP>/graphs
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R         # noqa: E402
from longrun.tools import matrix_guard as MG    # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


DIRS = ("graphs", "checkpoints", "blackboard", "edits")

# A. the config fs.write / fs.edit deny matches each new dir (production shape
#    `<data home>/data/<dir>/…` — the pattern is `(^|/)data/<dir>(/|$)`).
for d in DIRS:
    p = os.path.join(TMP, "data", d, "x.json")
    hit_w = R.deny_hit("fs.write", {"path": p})
    hit_e = R.deny_hit("fs.edit", {"path": p})
    check("A1 fs.write denies data/%s" % d, bool(hit_w), hit_w)
    check("A2 fs.edit denies data/%s" % d, bool(hit_e), hit_e)

# B. the python.run door: `_store_targets()` covers the new dirs (absolute).
for d in DIRS:
    p = os.path.join(TMP, d, "x.json")
    check("B1 _is_store(data/%s)" % d, MG._is_store(p), p)
_ok_py, _why = MG.check_python_write(
    'open("%s", "w")' % os.path.join(TMP, "graphs", "x.json"))
check("B2 check_python_write blocks the task graph", _ok_py is False, _why)
_dec, _dwhy = R.classify("shell.exec",
                         {"command": "printf x >> %s" % os.path.join(TMP, "data", "graphs", "x.json")})
check("B3 the shell door denies a redirect to the task graph",
      _dec == "denied", (_dec, _dwhy))

# C. the app still writes the store IN-PROCESS (the deny did not break it): the
#    app uses `util.fswrite`, which is NOT gated — only the tool doors are.
from longrun.util.fswrite import write_json                    # noqa: E402
_p = os.path.join(os.environ["LONGRUN_GRAPH_DIR"], "graphs", "inproc.json")
write_json(_p, {"ok": True})
check("C the app's in-process write to the graph store works", os.path.isfile(_p), _p)

# D. negative control: an ordinary workspace file is NOT denied.
_ws = R.deny_hit("fs.write", {"path": os.path.join(TMP, "workspace", "notes.txt")})
check("D a workspace path is allowed", _ws == "", _ws)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
