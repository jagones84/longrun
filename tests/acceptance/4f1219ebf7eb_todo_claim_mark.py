#!/usr/bin/env python3
"""4f1219ebf7eb — `todo.update` marks a word-only close as a CLAIM, in the tool's own result (R-4).

Measured 2026-12-01 over the live plan store (`.agent/tools/perf/plan_claim_share.py`):
51% of `done` steps were claim-only (104/204 across 21 of 42 plans) — the model closes
steps on its word far more often than it attaches a `sources`. The `todo.update` result
renders the whole list; it now appends `(CLAIM: no source …)` to every `done` step that
carries no `sources`/`observed`, so the model sees the signal WHILE it is in the loop
(cheapest place to fix), not only at the closing read-back. Text only — no extra round.

Contract:
  A a done step with no source is marked CLAIM in the tool result
  B a done step WITH a source is not marked
  C the render still lists every current step (ids + labels)
  D the marker is the one predicate the graph owns (`taskgraph.claim_only_nodes`)
  E the seam is wired

Deterministic: temp home + local graph store, no model, no network, no server.
Run: python3 tests/acceptance/4f1219ebf7eb_todo_claim_mark.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1353-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graph")
for _d in ("cfg", "data", "graph"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                  # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent as A             # noqa: E402
from longrun.plan import taskgraph as TG         # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _run(sid, steps):
    """Drive `_apply_chat_todo_updates` and return the tool.result output text."""
    evs = []

    def on_event(name, **kw):
        evs.append((name, kw))

    A._apply_chat_todo_updates({"id": sid}, {"action": "todo.update", "steps": steps},
                               on_event)
    outs = [kw.get("output") or "" for name, kw in evs if name == "tool.result"]
    return outs[0] if outs else ""


# ---- A/B/C) a claim is marked, a sourced close is not ------------------------
SID = "4f1219ebf7eb"
_g = TG.ensure(SID, session_id=SID)
TG.begin_plan(_g)
TG.add_node(_g, "read the inputs", node_id="n1")
TG.update_node(_g, "n1", status="done", evidence="read 3 tables", sources=["in.csv:1"])
TG.add_node(_g, "compare the averages", node_id="n2")
TG.update_node(_g, "n2", status="done", evidence="the averages match")   # claim
TG.save(_g)

out = _run(SID, [{"id": "n1", "status": "doing"}])
_lines = {}
for ln in out.splitlines():
    if ln.startswith("- ["):
        _parts = ln.split()
        if len(_parts) >= 3:
            _lines[_parts[2]] = ln            # "- [status] <id> <label> …"
check("A1 a word-only done step is marked CLAIM", bool(out) and "CLAIM" in out,
      out[:300])
check("A2 the marker is on the claim-only step (n2)",
      "CLAIM" in _lines.get("n2", ""), _lines)
check("B1 the sourced step (n1) is NOT marked", "CLAIM" not in _lines.get("n1", ""),
      _lines.get("n1"))
check("C1 the render lists every current step with its id",
      all(x in out for x in ("n1", "n2")), out[:300])

# ---- control: a fully sourced plan carries no marker ------------------------
SID2 = "v1353-ok"
_g2 = TG.ensure(SID2, session_id=SID2)
TG.begin_plan(_g2)
TG.add_node(_g2, "read", node_id="k1")
TG.update_node(_g2, "k1", status="done", evidence="read it", sources=["in.csv:1"])
TG.save(_g2)
out2 = _run(SID2, [{"id": "k1", "status": "done", "evidence": "x", "sources": ["in.csv:1"]}])
check("B2 a sourced plan shows no CLAIM marker", "CLAIM" not in out2, out2[:200])

# ---- D) the predicate is the graph's own ------------------------------------
check("D1 claim_only_nodes agrees with what the render marked",
      TG.claim_only_nodes(TG.load(SID)) == ["n2"]
      and TG.claim_only_nodes(TG.load(SID2)) == [])

# ---- E) the seam is wired ---------------------------------------------------
with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as f:
    SRC = f.read()
_seg = SRC.split("def _apply_chat_todo_updates")[1]
check("E1 the render consults claim_only_nodes",
      "_cl = set(taskgraph.claim_only_nodes(graph))" in _seg)
check("E2 the marker text is the response-only note",
      "CLAIM: no source" in _seg)

print("---")
ok = sum(RESULTS)
print("4f1219ebf7eb: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
