#!/usr/bin/env python3
"""240133e36fcf — turn fold: collapsible worked-for header wrapping agent work, answer outside

WHY: operator, 2026-12-13: "I want to say worked for x minutes that shall be collapsable
with all agent work underneath, not thought." The per-turn "Worked for X" header used to be
a flat one-line `div` with the turn's tool cards / harness rows / chain-of-thought scattered
BELOW it as siblings. The header is now a `<details>` FOLD: its summary carries the dot +
"Worked for X" + tally, and `.turn-kids` nests every work item under it — the FINAL answer
bubble is routed OUTSIDE the fold, so the reply reads while the fold is collapsed.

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


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# B1 — the header is a `<details>` fold, opened by default so live work stays visible.
check("B1 header is a details fold, opened by default",
      'const head = document.createElement("details");' in html
      and "head.open = true;" in html)
# B2 — the header row (dot + label + tally) moved into the fold's summary.
check("B2 summary carries dot/label/tally",
      '<summary><span class="tdot"></span><span class="twork"></span>'
      '<span class="tally"></span></summary>' in html)
# B3 — the fold body container exists.
check("B3 fold body is .turn-kids", '<div class="turn-kids"></div>' in html)
# B4 — the accessor returns the body only while the turn is open.
check("B4 _turnKids() exposes the open fold body",
      "function _turnKids() {" in html
      and 'return _turnHeadEl.querySelector(".turn-kids");' in html)
# B5 — the FINAL answer (a non-think `.msg.ai`) is routed OUTSIDE the fold; all other
# work items (tool cards, harness rows, the chain-of-thought) fold under the header.
check("B5 answer stays outside the fold, work folds in",
      "const _answer = !!(el && el.classList && el.classList.contains(\"msg\")" in html
      and "if (!_answer) { const _tk = _turnKids(); if (_tk) { _tk.appendChild(el); return; } }"
          in html
      and '&& el.classList.contains("ai") && !el.classList.contains("think"));' in html)
# B6 — an EMPTY fold (work landed in task sections, or none) renders as a plain line,
# never a collapsible with nothing inside.
check("B6 empty fold is marked .nofold",
      'if (_kids && !_kids.children.length) _turnHeadEl.classList.add("nofold");' in html)
# B7 — the chain-of-thought nests WITH the work when a fold is open; the old
# "anchor above the answer" fallback stays for the no-fold path.
check("B7 thought nests in the fold, anchor kept as fallback",
      "const _fk = _turnKids();" in html
      and "if (_fk) _fk.appendChild(d);" in html
      and "else if (curAns && curAns.parentNode) curAns.parentNode.insertBefore(d, curAns);" in html)
# B8 — CSS: `.turnhead` is now a `<details>`; the flex row is on its summary, the fold
# body is indented, and `.nofold` hides the marker.
check("B8 CSS renders the fold (summary flex, .turn-kids, .nofold)",
      ".turnhead > summary { display: flex;" in html
      and ".turnhead .turn-kids {" in html
      and ".turnhead.nofold > summary::before { display: none; }" in html)
# B9 — the accessor is exported for the transcript funnel (`_logAppend`).
check("B9 _turnKids is exported",
      "_turnHeadPing, _turnKids, _turnTallyText" in html)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
