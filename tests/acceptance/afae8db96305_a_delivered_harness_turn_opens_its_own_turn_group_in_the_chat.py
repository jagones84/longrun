#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a delivered harness turn opens its own Turn.N group.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""afae8db96305 — a delivered harness turn opens its own Turn.N group.

WHY (operator, 2027-01-02, screenshot of the Janitor thread): "non si vedono
più i raggruppatori di turno — chi li ha fatti sparire?" Nobody removed them:
a turn group opens on a user message, and the WebUI painter `who()` returns
the harness branch (any "[harness] …" user message) as a flat notice BEFORE
the group-opening code — so a turn DELIVERED by the harness (a remains
continuation, an internal round, a peer handoff) never opened a group. A
resident session driven by injects (Janitor: 3 operator messages in 470)
rendered as one flat wall. The durable ledger (`threads._feed`) already
opens a turn group for the same delivery — the painter was the dissenter.

The rule now, in the ONE painter both live feed and reload share (`who()`):
a harness delivery carrying a RECORDED SENDER (remains / internal / a peer)
and not steered opens its own Turn.N group, notice first, exactly like an
operator request. A sender-less harness row (an in-turn notice) and a steer
keep nesting — a steer is never a boundary (pin 1663f06ec000).

  L1 the ledger parity this matches: `_feed` opens one turn group per
     delivered round and nests a steer inside the running turn;
  S1 the painter's harness branch opens the group gated on
     `sender && !steered` (source wiring — the WebUI has no other painter);
  S2 the operator branch's group opening is untouched.

Deterministic, offline: temp dirs, source reads, no server, no network.
Run: python3 tests/acceptance/afae8db96305_a_delivered_harness_turn_opens_its_own_turn_group_in_the_chat.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="pin-harness-group-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "WORKSPACES_ROOT"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import threads as TH  # noqa: E402

# ---- L1: the ledger already groups delivered rounds ---------------------------
doc = {"groups": []}
TH._feed(doc, None, "user", "[harness] from internal: ROUND ONE", 0)
TH._feed(doc, None, "assistant", "working…", 1)
TH._feed(doc, None, "user", "[harness] from internal: ROUND TWO", 2)
turns = [g for g in doc["groups"] if g.get("kind") == "turn"]
check("L1.1 the ledger opens one turn group per delivered round",
      len(turns) == 2, [g.get("kind") for g in doc["groups"]])
doc2 = {"groups": []}
TH._feed(doc2, None, "user", "operator request", 0)
TH._feed(doc2, None, "user", "steer text", 1, steer=True)
turns2 = [g for g in doc2["groups"] if g.get("kind") == "turn"]
check("L1.2 a steer still nests inside the running turn (no new group)",
      len(turns2) == 1 and turns2[0].get("items") == 2,
      [(g.get("kind"), g.get("items")) for g in doc2["groups"]])

# ---- S1/S2: the painter (who) — one home for live + reload --------------------
src = open(os.path.join(REPO, "webui", "assets", "app", "03-pwa.js"),
           encoding="utf-8").read()
i0 = src.index("function who(")
i1 = src.index("function _retryTurn")
who = src[i0:i1]
harness_seg = who.split("const d = document.createElement")[0]
check("S1.1 the harness branch gates group-opening on a recorded sender, unsteered",
      "_opensTurn" in harness_seg and "!!sender && !_steered" in harness_seg)
check("S1.2 the harness branch places its row through the group opener",
      "_place(card)" in harness_seg and "_place(n)" in harness_seg
      and "_turnGroupAppend(el, chapter)" in harness_seg)
check("S1.3 the notice no longer bypasses the grouper via a raw root append",
      "_logAppend(card)" not in harness_seg and "_logAppend(n)" not in harness_seg)
check("S2 the operator branch still opens its own group per request",
      "_turnGroupClose(); _turnGroupAppend(d, chapter);" in who)

print("afae8db96305: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
