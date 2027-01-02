#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (turn group: ONE collapsible Turn.N header with the Worked-for timer, answer in-group) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""240133e36fcf — turn group: ONE collapsible Turn.N header with the Worked-for timer, answer in-group

WHY: operator, 2026-12-13: "I want to say worked for x minutes that shall be collapsable
with all agent work underneath, not thought." 2026-12-14 SUPERSEDE (operator: one header
per turn — the Turn.N group IS the turn): the separate `details.turnhead` fold is gone.
The Turn.N group's OWN summary carries "Worked for X" + tally, and `.tg-kids` nests every
work item under it — the FINAL answer bubble is appended to the group itself, so the reply
reads while the turn is collapsed.

Static source pins: no browser, server or network.
Run: python3 tests/acceptance/240133e36fcf_turn_fold_collapsible_worked_for_header_wrapping_agent_work_answer_outside.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (same helper the
    turn-activity pin uses: the asset list is parsed from index.html itself)."""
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


html = _read_spa(REPO)
RESULTS = []


def _fn(src, sig):
    i = src.find(sig)
    assert i >= 0, sig
    j = src.find("\nfunction ", i + 1)
    return src[i:j if j > 0 else len(src)]


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# B1 — ONE header per turn: the Turn.N group, opened by default.
check("B1 turn group is a details group, opened by default",
      'det.className = "tgroup"; det.open = true;' in html)
# B2 — the group summary carries the timer slots (no second fold anywhere).
check("B2 group summary carries the Worked-for timer slots",
      '<span class="twork"></span><span class="tally"></span>' in html
      and 'className = "turnhead"' not in html
      and 'class="turnhead"' not in html)
# B3 — the turn body container exists on the group.
check("B3 turn body is .tg-kids", '<div class="tg-kids"></div>' in html)
# B4 — the accessor returns the group's body only while the turn is open.
check("B4 _turnKids() exposes the open turn body",
      "function _turnKids() {" in html
      and 'return _turnHeadEl.querySelector(".tg-kids");' in html)
# B5 — the FINAL answer (a non-think `.msg.ai`) is routed OUTSIDE the fold; all other
# work items (tool cards, harness rows, the chain-of-thought, the model's NARRATION)
# fold under the header. 2026-12-13: the model's interleaved NARRATION ("gli stream")
# is WORK, not the reply — the narration call sites mark it so it folds WITH the cards
# instead of clumping below the whole fold.
# 2026-12-14 SUPERSEDE (operator: TRAE-style batches): the answer classifier is
# replaced by the work classifier — work rows fold into batches inside the turn,
# the answer (and narration, a prose row) lands in the turn itself, outside the
# batches. Same guarantee: reply always readable without expanding.
check("B5 answer stays outside the batches, work folds in",
      "_isSeqWork(el)" in html
      and "_seqAppend(el)" in html
      and "_turnGroupKids()" in html
      and "const _answer = " not in _fn(html, "function _logAppend("))
# B10 — the one-shot NARRATION mark: defined and consumed BEFORE any early return (a
# hint must never leak to a later, unrelated row).
check("B10 narration mark is one-shot and consumed at the top of _logAppend",
      "let _sayWork = false;" in html
      and "function _markSayWork() { _sayWork = true; }" in html
      and "function _takeSayWork() { const v = _sayWork; _sayWork = false; return v; }" in html
      and "const _sayWork = _takeSayWork();" in html)
# B11 — the two narration call sites (live + reload) set the mark right before the row.
check("B11 both narration sites mark the row as work",
      'if (d.say) { _markSayWork(); who("ai", d.say, null); }' in html
      and 'if (v.say) { _markSayWork(); who("ai", v.say, null); }' in html)
# B12 — a turn with no time and no counted tool shows NO clock: the timer spans are
# cleared instead of printing "Worked for 0s", while the group (prompt + work) stays.
check("B12 an untimed turn clears its timer spans, never deletes work",
      '_turnHeadEl.querySelectorAll(".twork,.tally")' in html
      and ".textContent = \"\";" in html.replace("'", '"'))
# 2026-12-14 SUPERSEDE (operator: no todo grouping in chat): the section record
# is registered but never appended to the chat — the invariant is now the
# NEGATIVE: no chat wrapper is born anywhere.
check("B13 no todo section is ever born into the chat",
      "$(\"log\").appendChild(det)" not in _fn(html, "function _mkSection(")
      and "_turnGroupKids" not in _fn(html, "function _mkSection("))
check("B14 turn groups are ALWAYS top-level (the tree cannot invert)",
      "function _logParent() {" in html
      and 'return $("log");' in html)
check("B15 the timer binds the turn's OWN group (head excluded)",
      "_turnHeadEl = _turnGroup" in html
      and 'contains("head")' in html)
# B16 — 2026-12-14 SUPERSEDE (operator: no todo grouping in chat): the mover is
# gone — `_openSection` tracks the node id only; work always appends in stream
# order, so there is no section to reuse/move/dupe.
check("B16 the step mover is gone (id tracking only, no chat wrapper)",
      "_mkSection" not in _fn(html, "function _openSection(")
      and "_activeScope = null" in _fn(html, "function _openSection("))
# B17 — the reload's chain-of-thought is WORK too, placed by the SAME owner as the live
# `ensureThink` (read BEFORE `_turnEnd` closes the fold). 2026-12-14 (operator: a
# finished turn showed its Thought AFTER the answer): the old shape appended to the
# turn body's last batch or the body itself, and once the reply sat last in that SAME
# container the CoT landed under it. The owner now folds the row into the last batch
# that still PRECEDES the reply, and anchors it before the reply otherwise.
check("B17 reload CoT goes through the ONE placement owner",
      "_placeWork(t, d)" in html
      and "_placeWork(" in _fn(html, "async function loadHistory("))
# B6 — the group header freezes at turn end (finished turns keep their number).
check("B6 finished turn group is marked .frozen",
      '_turnHeadEl.classList.add("frozen");' in html)
# B7 — the chain-of-thought nests WITH the work, ABOVE its reply: the ONE owner prefers
# the last sequential batch, but only while that batch still sits above the answer;
# without one it anchors the row immediately before the answer. Never a plain append
# (that is what put the Thought below the reply and its `turnfoot`).
check("B7 the CoT placement owner folds the work above the answer, never appends after it",
      "_placeWork(d, curAns)" in html
      and "grp.compareDocumentPosition(answer)" in _fn(html, "function _placeWork(")
      and "answer.parentNode.insertBefore(el, answer)" in _fn(html, "function _placeWork(")
      and "_fk.appendChild(d)" not in html
      and "_fk.appendChild(t)" not in html)
# B8 — CSS: the Turn.N summary row carries the timer; empty spans take no space.
check("B8 CSS renders the in-header timer (.twork/.tally, frozen cue)",
      ".tgroup > summary .twork" in html
      and ".tgroup > summary .tally" in html
      and ".tgroup.frozen > summary .twork" in html)
# B9 — the fold accessor AND the narration mark are exported for the transcript funnel
# (`_logAppend`) and the narration call sites.
check("B9 _turnKids + the narration mark are exported",
      "_turnHeadPing, _turnKids, _markSayWork, _takeSayWork, _turnTallyText" in html)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
