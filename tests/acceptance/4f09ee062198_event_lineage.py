#!/usr/bin/env python3
"""4f09ee062198 — HD-4: typed provenance relations on the event log.

The event store was `(id, ts, kind, data)` with NO relation between rows, so the
harness could answer "what happened" but never "which recorded events does this one
derive from". This adds ONE typed edge — a child event names its parent with
`caused_by` (a positive event id) — validated at the single `publish` choke point,
and a read-only walker `lineage(event_id)` that follows it.

  A  publish keeps a valid `caused_by` (int, or a numeric string coerced) and drops
     a garbage one (0 / negative / non-numeric / None) — never an un-walkable edge
  B  `event_by_id` returns the event, or None for an invalid / absent id
  C  `lineage` walks newest-first through a 3-link chain, stopping at the root
  D  the depth cap truncates with `truncated_by="depth"`
  E  a cycle is detected (`truncated_by="cycle"`), never an infinite loop
  F  a pruned/absent parent ends the walk (`truncated_by="missing"`)
  G  invalid / non-existent roots are reported, not raised
  H  the walk is READ-ONLY (no row written) and an independent event has no chain
  I  the `gated_call` producer links its result to its call (no orphan rows)
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1346-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import events as E  # noqa: E402

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


# ---- A. the publish guard ---------------------------------------------------
a = E.publish("t.a", n=1)
b = E.publish("t.b", caused_by=a["id"])
c = E.publish("t.c", caused_by=b["id"])
check("A1 publish returns an event with an int id", isinstance(a.get("id"), int))
check("A2 a valid caused_by is kept as an int", b.get("caused_by") == a["id"])
check("A3 a numeric-string caused_by is coerced to int",
      E.publish("t.s", caused_by=str(a["id"])).get("caused_by") == a["id"])
for _bad in (0, -3, "x", None, ""):
    _ev = E.publish("t.bad", caused_by=_bad)
    check("A4 a garbage caused_by (%r) is dropped" % (_bad,), "caused_by" not in _ev)

# ---- B. event_by_id ---------------------------------------------------------
got = E.event_by_id(b["id"])
check("B1 event_by_id returns the row", bool(got) and got.get("kind") == "t.b")
check("B2 event_by_id exposes payload keys", got.get("caused_by") == a["id"])
for _bad in ("x", 0, -1, None, ""):
    check("B3 event_by_id(%r) is None" % (_bad,), E.event_by_id(_bad) is None)
check("B4 a missing id is None", E.event_by_id(987654321) is None)

# ---- C. the chain, newest-first --------------------------------------------
lin = E.lineage(c["id"])
check("C1 chain newest-first", [e.get("kind") for e in lin["chain"]] == ["t.c", "t.b", "t.a"])
check("C2 depth is the number of hops", lin["depth"] == 2)
check("C3 a full walk reports no truncation", lin["truncated_by"] is None)
check("C4 root echoes the requested id", lin["root"] == c["id"])

# ---- D. the depth cap -------------------------------------------------------
short = E.lineage(c["id"], depth=1)
check("D1 depth cap truncates the chain", [e.get("kind") for e in short["chain"]] == ["t.c", "t.b"])
check("D2 truncation is named", short["truncated_by"] == "depth")
check("D3 depth=0 keeps only the root", len(E.lineage(c["id"], depth=0)["chain"]) == 1)

# ---- E. a cycle is detected, never an infinite loop ------------------------
E.db().execute("UPDATE events SET data=? WHERE id=?",
               (json.dumps({"n": 1, "caused_by": b["id"]}), a["id"]))
E.db().commit()
cyc = E.lineage(b["id"])
check("E1 the cycle is detected", cyc["truncated_by"] == "cycle")
check("E2 the chain stops at the repeated node",
      [e.get("kind") for e in cyc["chain"]] == ["t.b", "t.a"])
# restore A so later checks see a clean chain
E.db().execute("UPDATE events SET data=? WHERE id=?", (json.dumps({"n": 1}), a["id"]))
E.db().commit()

# ---- F. a missing parent ends the walk -------------------------------------
d = E.publish("t.d", caused_by=987654321)
miss = E.lineage(d["id"])
check("F1 a pruned/absent parent stops the walk", miss["truncated_by"] == "missing")
check("F2 the root is still in the chain", len(miss["chain"]) == 1)

# ---- G. bad roots are reported, not raised ---------------------------------
check("G1 an invalid root is reported",
      E.lineage("x")["truncated_by"] == "invalid" and E.lineage("x")["chain"] == [])
check("G2 a non-existent root is reported",
      E.lineage(987654321)["truncated_by"] == "no-event")
check("G3 depth is clamped, not raised", E.lineage(c["id"], depth=9999)["truncated_by"] is None)

# ---- H. read-only + isolation ----------------------------------------------
_n_before = len(E.query_events(limit=5000))
E.lineage(c["id"]); E.lineage(b["id"]); E.lineage("x")
_n_after = len(E.query_events(limit=5000))
check("H1 lineage writes nothing", _n_before == _n_after)
solo = E.publish("t.solo", n=9)
check("H2 an independent event has no chain",
      len(E.lineage(solo["id"])["chain"]) == 1 and E.lineage(solo["id"])["truncated_by"] is None)

# ---- I. the producers link their result (end-to-end coverage) --------------
# `gated_call` is the second `tool.result` producer (the external doors). It must
# publish its own `tool.call` and name it from the result, or its rows are orphans.
from longrun.core import api_v02 as A  # noqa: E402

A.gated_call("harness", {"action": "status"}, run_id="v1346-prov",
             announce=True, wait=False)
_rows = E.query_events(limit=400)
def _runs_of(kind):
    return [r for r in _rows
            if r.get("kind") == kind and (r.get("data") or {}).get("run") == "v1346-prov"]
_calls, _res = _runs_of("tool.call"), _runs_of("tool.result")
check("I1 gated_call publishes a tool.call", len(_calls) == 1)
check("I2 and a tool.result", len(_res) == 1)
check("I3 the result names its call",
      bool(_calls) and bool(_res) and _res[0]["data"].get("caused_by") == _calls[0]["id"])
if _res:
    _lin = E.lineage(_res[0]["id"])
    check("I4 its lineage walks back to the call",
          [e.get("kind") for e in _lin["chain"]] == ["tool.result", "tool.call"])

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
