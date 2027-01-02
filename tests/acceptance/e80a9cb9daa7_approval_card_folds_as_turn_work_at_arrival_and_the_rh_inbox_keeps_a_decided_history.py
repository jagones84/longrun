#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (approval card folds as turn work at arrival and the RH inbox keeps a decided history) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""e80a9cb9daa7 — approval card folds as turn work at arrival and the RH inbox keeps a decided history

WHY: operator, 2026-12-13 (screenshot): "perché approval sono alla fine del chat
thread invece che nel chat thread stesso al momento dell approve? perché non
compaiono nel RH panel anche nella session approval?". Two defects:
 (a) the in-chat approval card is a `.msg.ai` row, so `_logAppend` classed it as
     the final ANSWER and routed it OUTSIDE the turn fold — every gate sank to
     the thread's end regardless of when it fired;
 (b) the RH approvals inbox fetched `status=pending` only, so a decided approval
     vanished from the panel the instant it was decided.
Both fixed: the card is marked as WORK before appending (it folds where the
approval happened), and the inbox fetches pending+decided in ONE call, splitting
client-side, keeping a read-only decided history under the pending cards.

Static source pins: no browser, server or network.
Run: python3 tests/acceptance/e80a9cb9daa7_approval_card_folds_as_turn_work_at_arrival_and_the_rh_inbox_keeps_a_decided_history.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    with io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


spa = _read_spa(REPO)
card = spa[spa.index("function approvalCard(d) {"):spa.index("/* JAG-127f: at end of turn")]
inbox = spa[spa.index("async function loadApprovals()"):spa.index("async function decide(id, decision)")]

# (a) the card is WORK, so it folds at arrival time — the one-shot mark is set
# before _logAppend consumes it (the same mark narration uses).
check("A1 approvalCard marks the row as work before appending",
      "_markSayWork();" in card and "_logAppend(card)" in card
      and card.index("_markSayWork();") < card.index("_logAppend(card)"))
check("A2 _markSayWork is imported by the approvals module",
      "import { _markSayWork } from './04-toolcards.js';" in spa)
# ...and the mark really means "fold" in the funnel: _logAppend consumes it and
# routes marked rows into the turn fold.
check("A3 the mark routes marked rows into the fold",
      # 2026-12-14 (operator: TRAE-style, no todo grouping): the fold is now the
      # Turn.N group itself. The mark is still consumed at the top of `_logAppend`;
      # a marked `.msg.ai` card is NOT seq work, so it lands directly in the turn
      # group (below the user bubble) — the reply/answer and the gate share the
      # same container, so the card can never sink to the thread's end.
      "const _sayWork = _takeSayWork();" in spa
      and "if (_isSeqWork(el)) { _seqAppend(el); return; }" in spa
      and "const k = _turnGroupKids();\n  if (k) { k.appendChild(el); return; }" in spa)

# (b) the inbox keeps decided rows: one fetch, client-side split, read-only
# decided fold under the pending cards; the badge still counts the QUEUE.
check("B1 inbox fetches pending+decided in one call",
      'api("GET", "/api/approvals?limit=200")' in inbox
      and 'const pend = rows.filter(a => a.status === "pending");' in inbox
      and 'const dec = rows.filter(a => a.status !== "pending");' in inbox
      and '"/api/approvals?status=pending"' not in inbox)
check("B2 the pending cards render exactly as before (same inbox markup)",
      "approvalCardHTML(a, esc)" in inbox
      and "a.can_approve === false" in inbox
      and '_setRailBadge("apprBtn", pend.length);' in inbox)
_decided_block = inbox[inbox.index("if (dec.length) {"):]
check("B3 a read-only decided history hangs under the pending cards",
      "decided (" in _decided_block and 'det.className = "imp-card"' in _decided_block
      and 'dbox.className = "imp-ledger"' in _decided_block
      and 'esc(a.status || "")' in _decided_block
      and "decide(a.id" not in _decided_block)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
