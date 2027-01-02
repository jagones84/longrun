#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: the graph survives a PHONE (ref chips + merge lanes).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""e6c1653c85ca — Source Control: the graph survives a PHONE (ref chips + merge lanes).

Operator, 2026-12-05, phone screenshot (390px wide): *"ma guarda lo screenshot perché
gli sono i rami sono tagliati quelli afferenti ai merge in versione mobile … poi
aggiustarlo cortesemente a livello grafico"* — the branch/ref chips rendered as
`Experm…`, `origin/Expe…`, `evo/rule-placement-p…` and the lanes were cut.

Measured on the real markup (headless chromium, 390px frame, real CSS + real
`_gitGraphHtml`): 20 of 30 chips elided, and every lane SVG was drawn at 32px inside
a 26px box (the row squeezed the flex item), so the rightmost columns — the merge
curves — were clipped away.

Pinned here, structurally (deterministic, no browser needed):
  A) the lane SVG is a flex item that NEVER shrinks (`flex: 0 0 auto`) — clipping it
     is exactly what cut the merge lanes;
  B) a ref chip never shrinks either: the SUBJECT absorbs the pressure, because a
     branch name elided to `Experm…` names nothing;
  C) the sha·date meta column yields on a phone (<=640px) so the branch name fits;
  D) the row still measures 26px — the lane continuity of 192ee327d91f depends on the fixed
     `_GIT_ROW_H` geometry, so no fix may change it;
  E) the row still carries no vertical padding and the chip still never wraps.

Run: python3 tests/acceptance/e6c1653c85ca_gitref_mobile_chips.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


UI = _read_spa(REPO)


def block(selector):
    """The declaration body of the FIRST rule whose selector list is exactly this."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", UI)
    return m.group(1) if m else ""


# ---- A. the lane SVG never shrinks ------------------------------------------
_g = block(".gitsc .gitg")
check("A1 the lane SVG is a flex item that never shrinks",
      "flex: 0 0 auto" in _g, _g.strip()[:80])

# ---- B. on a WIDE panel a ref chip never shrinks (the subject gives way) -----
# 2026-12-05 (baf8c8485dcc) refines this ON A PHONE only: with two chips the subject fell
# to 0–4 px (`merg…`), so at <=640 px a chip MAY shrink. (2026-12-26: a phone no longer
# hides the other chips either — every ref shows and wraps; see section C's contract.)
# The base rule below is untouched, so this suite still holds above 640 px.
_ref = block(".gitsc .gitref, #gitTip .gitref")
check("B1 a ref chip never shrinks below its own text",
      "flex: 0 0 auto" in _ref, _ref.strip()[:120])
check("B2 a ref chip still stays on ONE line (192ee327d91f A2 / the 32px row regression)",
      "white-space: nowrap" in _ref and "text-overflow: ellipsis" in _ref)
check("B3 a pathological ref is still bounded",
      "max-width:" in _ref)

# ---- C. the sha·date meta column yields on a phone -------------------------
_media = re.search(r"@media \(max-width: 640px\) \{[^@]*?"
                   r"\.gitsc \.git-graph > \.gitgrow \{([^}]*)\}[^@]*?"
                   r"\.gitsc \.git-graph > \.gitgrow \.gitgmeta \{([^}]*)\}", UI)
check("C1 a phone gives the row a tighter gap", bool(_media), (_media.group(0)[:90] if _media else "missing"))
# 2026-12-26 (operator: *"show all data without loosing information"*): SUPERSEDED —
# the meta column is no longer dropped on a phone; the row wraps and grows instead,
# so the branch name AND the sha·date both fit, on separate wrapped lines.
check("C2 the sha·date column SHOWS at <=640px (2026-12-26: nothing is hidden)",
      bool(_media) and "display: none" not in _media.group(2)
      and "display: inline-flex" in _media.group(2),
      (_media.group(2).strip() if _media else "missing"))
_meta = block(".gitsc .gitgmeta")
check("C3 the meta column never shrinks on a wide panel either",
      "flex: 0 0 auto" in _meta, _meta.strip()[:80])

# ---- D. the row geometry is untouched --------------------------------------
check("D1 a graph row still keeps no vertical padding (the lane reaches both edges)",
      ".gitsc .git-graph > .gitgrow { padding-top: 0; padding-bottom: 0; }" in UI)
# 2026-12-07: the row is now TWO lines (GitLens anatomy: avatar+subject /
# chips·sha·author·time), so the constant is 44 by INTENT. Lane continuity still
# holds because every row and its SVG draw from this ONE constant.
check("D2 the row height constant is the ONE geometry authority (two-line row)",
      "const _GIT_ROW_H = 44" in UI)
_row = block(".gitsc .gitgrow")
check("D3 no fix raised the row height",
      "height:" not in _row and "min-height:" not in _row, _row.strip()[:80])

# ---- E. the subject is still the elastic one -------------------------------
_sub = block(".gitsc .gitgsub")
_mode_sub = block(".gitsc.git-oneline .git-graph > .gitgrow .gitgsub")
# 2026-12-31 (operator: *"Why is the wrap commit button only present in the mobile version
# and not the desktop? They shall be equal"*): the graph wraps by default at EVERY width,
# so the WRAP is the base rule and the ELLIPSIS belongs to the one-line mode (the graph
# bar's toggle). The subject is still the elastic, least-critical label on the row.
check("E1 the subject stays elastic; the one-line mode is what ellipsizes it",
      "flex: 1" in _sub and "min-width: 0" in _sub
      and "text-overflow: ellipsis" in _mode_sub,
      (_sub.strip()[:100], _mode_sub.strip()[:100]))
# 2026-12-07: the chips moved to the SECOND line (GitLens), so they follow the
# two-line block instead of the subject; they are still emitted by the same row.
check("E2 the markup still emits the chips in the row (now on the meta line)",
      bool(re.search(r'class="gitgsub".*?class="gitgl2">\' \+ .*?refs', UI, re.S)))

failed = [i for i, ok in enumerate(results) if not ok]
print("\nv1534: %d/%d PASS" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
