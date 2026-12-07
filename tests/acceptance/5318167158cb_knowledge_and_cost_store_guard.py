#!/usr/bin/env python3
"""5318167158cb — the last two non-regenerable data-home RECORD stores are guarded.

The 9735e7aaa98b→3c5f3c1434d2 store-deny sweep closed every record the enumeration named. A
final grep of the live tree found the two remaining NON-regenerable data-home
records in NEITHER the deny NOR `matrix_guard._store_targets()` (the Nucleous
write gate does not reach outside the repo, so the whole data home was open):

  * `data/knowledge/` — the GLOBAL knowledge base (`memory/knowledge.py`): the
    agent's authored notebooks of sources it later retrieves from. Poisoning it
    corrupts its own retrieval.
  * `data/embedding/costs.db` — the embedding COST ledger (`memory/costlog.py`):
    the same cost-record theme as `job_costs.jsonl` (9735e7aaa98b) and `prices.json`
    (786b63595551). Falsifying it corrupts the operator's cost accounting.

Both are written IN-PROCESS by the app (the `knowledge` tool and the embed path),
so denying the agent's raw doors cannot break a legitimate add/record — the probe
proves the round-trip.

Deterministic: temp store, no model, server or network.
Run: python3 tests/acceptance/5318167158cb_knowledge_and_cost_store_guard.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1444-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_KNOWLEDGE_DIR"] = os.path.join(TMP, "knowledge")
os.environ["LONGRUN_EMBEDDING_DIR"] = os.path.join(TMP, "embedding")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R         # noqa: E402
from longrun.tools import matrix_guard as MG    # noqa: E402
from longrun.util.fswrite import write_json     # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# A. the config fs.write / fs.edit deny matches both stores (production shape
#    `<data home>/data/...`).
CASES = (("knowledge", os.path.join(TMP, "data", "knowledge", "knowledge.db")),
         ("embedding", os.path.join(TMP, "data", "embedding", "costs.db")))
for label, p in CASES:
    check("A1 fs.write denies %s" % label, bool(R.deny_hit("fs.write", {"path": p})),
          R.deny_hit("fs.write", {"path": p}))
    check("A2 fs.edit denies %s" % label, bool(R.deny_hit("fs.edit", {"path": p})),
          R.deny_hit("fs.edit", {"path": p}))

# B. the python.run / shell doors.
ABS = (os.path.join(TMP, "knowledge", "knowledge.db"),
       os.path.join(TMP, "embedding", "costs.db"))
for p in ABS:
    check("B1 _is_store(%s)" % os.path.relpath(p, TMP), MG._is_store(p), p)
_ok, _why = MG.check_python_write('open("%s", "w")' % ABS[0])
check("B2 check_python_write blocks the knowledge base", _ok is False, _why)
_dec, _dw = R.classify("shell.exec",
                       {"command": "printf x >> %s" % os.path.join(TMP, "data", "embedding", "costs.db")})
check("B3 the shell door denies a redirect to the cost ledger", _dec == "denied", (_dec, _dw))

# C. the app still writes IN-PROCESS (util.fswrite is not gated).
_p = os.path.join(os.environ["LONGRUN_KNOWLEDGE_DIR"], "inproc.json")
write_json(_p, {"ok": True})
check("C the app's in-process write to the knowledge store works", os.path.isfile(_p), _p)

# D. negative control: an ordinary workspace file is NOT denied.
_ws = R.deny_hit("fs.write", {"path": os.path.join(TMP, "workspace", "notes.txt")})
check("D a workspace path is allowed", _ws == "", _ws)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
