#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a harness-launched subagent gets an anchor card at start) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""96c22e8de4ce — a harness-launched subagent gets an anchor card at start

WHY (operator 2026-12-13: see the child MID-through, inputs before outputs):
a harness-launched subagent has no registry `tool.call`, so no card was ever
bound — every live child frame died in `_subCall`/`_subProse` (`_subEnsure`
returns null without a card). The `subagent.start` frame is the anchor now:
the UI paints the call card (role + brief = input first) and binds it, so the
child's tool rows nest under it as they stream in. At `subagent.done` the UI
hangs the "Subagent activity" replay loader off the anchor (the done frame
carries the run id now). `_subTrace` also tolerates a missing run id — the
durable record is one fetch away by subagent id.

Run: python3 tests/acceptance/96c22e8de4ce_a_harness_launched_subagent_gets_an_anchor_card_at_start_and_a_trace_loader_at_done.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


SEND = _read("webui", "assets", "app", "08-slash-send.js")
CARDS = _read("webui", "assets", "app", "04-toolcards.js")

m = re.search(r'es\.addEventListener\("subagent\.start".*?_subStatus\(st, "live", "working"\); \}\);',
              SEND, re.DOTALL)
check("A0 the start handler exists", bool(m), "no subagent.start binding")
body = m.group(0) if m else ""
check("A1 the start frame anchors a call card when nothing is bound",
      'toolCard("subagent"' in body and "_subBind(card, d.subagent_id, true)" in body,
      "no anchor card painted")
check("A2 the anchor carries role + brief (input first)",
      '"aim": d.goal' in body or "aim: d.goal" in body,
      "anchor has no brief")
check("B1 the done frame hangs the replay loader off the anchor",
      '_subTrace(st.card, d.run_id)' in SEND,
      "no loader on done")
t = re.search(r"function _subTrace\(card, runId\) \{(.*?)\n\}",
              CARDS, re.DOTALL)
guard = t.group(1) if t else ""
check("C1 the loader needs only the card (no run id required)",
      "if (!card) return;" in guard and "if (!card || !runId) return;" not in guard,
      "run id still mandatory")
check("C2 the record fetch skips the run endpoint without an id",
      "if (runId) {" in CARDS,
      "always hits /api/agent/runs/")
check("C3 the tool-call router still nests child frames first",
      "_isChildFrame(d)" in SEND and "_subCall(d)" in SEND,
      "live child routing changed")

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
