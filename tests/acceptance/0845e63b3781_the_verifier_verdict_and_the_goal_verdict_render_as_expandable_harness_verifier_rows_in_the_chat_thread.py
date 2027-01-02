#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the verifier verdict and the goal verdict render as expandable) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0845e63b3781 — the verifier verdict and the goal verdict render as expandable
harness Verifier rows in the chat thread

WHY: operator, 2026-12-13: "il verifier messag eno lo vedo nell hanress ci vuoel
un tag verifier (tipo harness) o meglio harness Verifier? il goal mi pare lo ha
nella webui in location apposita anceh quello andrebebmesso pure nella chat thread
secodno me espandingi conme harness messages credo. o meglio come verifier message
forse". Two gaps:
 (a) the INDEPENDENT post-turn verifier's CONTINUE text rendered as the generic
     collapsed `harness Verifier · user` chip, born closed — never seen;
 (b) the GOAL verdict (verified/unverified) lived only as the one-line
     `.goalverdict` inside the answer bubble, never as an expandable thread row.
Both now render as readable thread rows: the verifier's sentence as a
`.hnote.verifier` rail line carrying its tag, the goal verdict as an expandable
`details.verdictrow` ("harness Verifier") right after the turn's answer.

Static source pins: no browser, server or network.
Run: python3 tests/acceptance/0845e63b3781_the_verifier_verdict_and_the_goal_verdict_render_as_expandable_harness_verifier_rows_in_the_chat_thread.py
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


html = _read_spa(REPO)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# V1 — the per-turn verifier's verdict is a readable line, never the collapsed
# generic chip.
check("V1 the verifier verdict renders as a readable .hnote.verifier line",
      'if (kind === "verifier") {' in html
      and 'n.className = "hnote verifier";' in html
      and '<span class="vtag">harness Verifier</span>' in html
      and 'n.querySelector(".vtxt").textContent = body;' in html)
# V2 — the harness scope owns the tag, so any other harness chip reads "Verifier".
check("V2 the harness scope names the verifier",
      'verifier: "Verifier"' in html and "_HARNESS_SCOPE" in html)
# V3 — the goal verdict is an expandable `details.verdictrow` after the answer.
check("V3 the goal verdict is an expandable details.verdictrow after the answer",
      "function _goalVerdictRow(el, ok, detail) {" in html
      and 'det.className = "verdictrow " + (ok ? "ok" : "warn");' in html
      and '<summary><span class="vtag">harness Verifier</span><span class="vstate"></span></summary>'
          in html
      and "el.parentNode.insertBefore(det, el.nextSibling);" in html)
# V4 — the live events paint the row with their detail.
check("V4 the live goal events paint the row with the event detail",
      '_goalVerdictRow([...document.querySelectorAll("#log .msg.ai")].pop(), true, d);' in html
      and '_goalVerdictRow([...document.querySelectorAll("#log .msg.ai")].pop(), false, d);' in html)
# V5 — the reload rebuilds the row from the persisted meta, detail included
# (2026-12-16: the boolean alone left the row's body void after a reload).
check("V5 the reload rebuilds the row from the persisted verdict",
      'const _gv = m.goal_verdict || (m.meta && m.meta.goal_verdict);' in html
      and 'const _gvDetail = (m.meta && m.meta.goal_verdict_detail) || null;' in html
      and 'if (_gv) _goalVerdictRow(d, _gv === "verified", _gvDetail);' in html)
# V6 — one row per answer, never two (live event AND reload both reach it).
check("V6 one verdict row per answer (dedup)",
      'if (_next && _next.classList && _next.classList.contains("verdictrow")) return null;' in html)
# V7 — CSS: the readable line and the expandable row.
check("V7 CSS renders the readable line and the expandable row",
      ".hnote.verifier { display: block;" in html
      and ".verdictrow > summary { list-style: none;" in html
      and ".verdictrow .vbody {" in html)
# V8 — the renderer is exported for both call sites.
check("V8 _goalVerdictRow is exported",
      "_turnFoot, _goalVerdictRow, _applyFinalReply" in html)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
