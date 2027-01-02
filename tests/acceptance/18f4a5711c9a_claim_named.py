#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a plan step closed on the model's WORD is named even when no file was written (R-3).) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""18f4a5711c9a — a plan step closed on the model's WORD is named even when no file was written (R-3).

Sources: arXiv:2608.01964 (LongHorizon-Harness) — task state must be updated only with facts
VERIFIED from the environment, never self-assessed; arXiv:2604.25850 (AHE) — decision
observability. Longrun already records the difference (`taskgraph.claim_only_nodes`: a `done`
node whose evidence carries no `sources`/`observed` is a claim) and NAMED the claims in the
read-back — but ONLY when the turn also wrote a file. A turn that closed steps on its word with
NO artifact heard nothing. `claim_only_nodes` is now computed before the file review, so the
block is produced with or without a written file and survives the `own_verified` early return.

Contract:
  A a claim-only plan + no written file still produces the claim block
  B a plan of SOURCED steps + no written file stays silent (no false positive)
  C a claim-only plan WITH a written file keeps its read-back AND names the claims
  D the predicate is the graph's own (`taskgraph.claim_only_nodes`)
  E the seam is wired: the check runs before the file review and gates the early return

Deterministic: temp home + local graph store, no model, no network, no server.
Run: python3 tests/acceptance/18f4a5711c9a_claim_named.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1352-")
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


# ---- A) a claim-only plan, NO file written ----------------------------------
SID = "v1352-claims"
_g = TG.ensure(SID, session_id=SID)
TG.begin_plan(_g)
TG.add_node(_g, "read the inputs", node_id="n1")
TG.update_node(_g, "n1", status="done", evidence="read 3 tables",
               sources=["in.csv:1"])
TG.add_node(_g, "compare the averages", node_id="n2")
TG.update_node(_g, "n2", status="done", evidence="the averages match")   # claim
TG.save(_g)

WS = os.path.join(TMP, "ws")
os.makedirs(WS, exist_ok=True)                    # EMPTY: no deliverable was written
sess = {"id": SID, "messages": [], "workspace": WS}
txt = A._deliverable_review_text(sess, "compare the averages", 0.0, {"left": 3})
check("A1 a claim-only plan with no file still produces a read-back", bool(txt),
      repr(txt)[:200])
check("A2 it names the claim count and the word CLAIM",
      bool(txt) and "CLOSED STEPS WITH NO SOURCE" in txt and "CLAIM" in txt,
      (txt or "")[:200])
check("A3 it names the offending step id", bool(txt) and "n2" in txt, (txt or "")[:200])
check("A4 it does NOT pretend a file was written",
      bool(txt) and "READ-BACK of what you WROTE" not in txt, (txt or "")[:200])

# ---- B) sourced steps, NO file -> silent (no false positive) ----------------
SID2 = "v1352-ok"
_g2 = TG.ensure(SID2, session_id=SID2)
TG.begin_plan(_g2)
TG.add_node(_g2, "read the inputs", node_id="k1")
TG.update_node(_g2, "k1", status="done", evidence="read it", sources=["in.csv:1"])
TG.save(_g2)
WS2 = os.path.join(TMP, "ws2")
os.makedirs(WS2, exist_ok=True)
sess2 = {"id": SID2, "messages": [], "workspace": WS2}
check("B1 a plan of sourced steps stays silent without a file",
      A._deliverable_review_text(sess2, "do it", 0.0, {"left": 3}) is None)

# ---- C) claim-only plan WITH a written file -> read-back + claims -----------
WS3 = os.path.join(TMP, "ws3")
os.makedirs(WS3, exist_ok=True)
with open(os.path.join(WS3, "report.csv"), "w", encoding="utf-8") as f:
    f.write("a,b\n1,2\n")
sess3 = {"id": SID, "messages": [], "workspace": WS3}
txt3 = A._deliverable_review_text(sess3, "compare the averages", 0.0, {"left": 3})
check("C1 the file read-back is still produced",
      bool(txt3) and "READ-BACK of what you WROTE" in txt3, (txt3 or "")[:200])
check("C2 and the claims are still named beside it",
      bool(txt3) and "CLOSED STEPS WITH NO SOURCE" in txt3, (txt3 or "")[:200])

# ---- D) the predicate is the graph's own ------------------------------------
_claims = TG.claim_only_nodes(TG.load(SID))
check("D1 a sourced done step is proof, not a claim", "n1" not in _claims, _claims)
check("D2 the word-only done step is the one claim", _claims == ["n2"], _claims)
check("D3 a fully sourced plan has no claim",
      TG.claim_only_nodes(TG.load(SID2)) == [])

# ---- E) the seam is wired ---------------------------------------------------
with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as f:
    SRC = f.read()
_seg = SRC.split("def _deliverable_review_text")[1][:4000]
check("E1 the claim set is computed before the file review",
      "_claims = _tg.claim_only_nodes" in _seg
      and _seg.index("_claims = _tg.claim_only_nodes") < _seg.index("_art.review"),
      _seg[:200])
check("E2 the block is applied OUTSIDE the `if text:` guard",
      "if _claims:" in _seg
      and "graph already knows which (taskgraph.claim_only_nodes). Naming them" not in SRC)
check("E3 the own_verified early return is gated on no claims",
      'not _chk_text and not _claims:' in SRC)

print("---")
ok = sum(RESULTS)
print("18f4a5711c9a: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
