#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the phone topbar fits OnePlus 15R, and an image link carries ONE truth.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f965e3f1383b — the phone topbar fits OnePlus 15R, and an image link carries ONE truth.

Operator (2026-11-20): *"on mobile la barra superiore è satura e non si vede tutta, i
tre dot accanto all'icona LONGRUN vanno avvicinati all'icona per risparmiare horizontal
space. Devi essere visualizzato in modalità mobile OnePlus 15R."*

Measured with headless Chrome mobile emulation (dpr 2, touch), approvals chip VISIBLE:
at 363 and 380 wide the bar carried 388 px of content — 25/8 px OVER — so the header
scroller clipped the right end (the gear). The 361–480 band is exactly where a OnePlus
15R lands (~363 CSS px at dpr 3.5). The fix: the ⋮ is part of the BRAND, so it hugs
the wordmark (the logo's 6 px padding and the bar gap were dead space), every target
loses 1–2 px. Re-measured: overflow 0 at 412/400/380/363/360, ⋮ 0 px from the logo.

Also: `a.imglink` used to carry `_rawUrl(p)` in `data-u` on ONE path and the bare path
on the other, so `_inlineImages` wrapped the URL a SECOND time and the preview 404'd.
One truth: `data-u` is always the PATH; the two readers build the URL.

Deterministic and offline: static pins on webui/index.html.
"""
import os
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

HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:220]) if detail and not ok else ""))


# ---- A: the 361..480 phone band fits ---------------------------------------
_BAND = HTML.split("@media (max-width: 480px) and (min-height: 501px)")[1].split("}")[0:1]
# 2027-01-01: the band's rules grew past the old 1400-char slice (a comment was added
# above the bar rule) — the slice must cover the WHOLE band or A2/A3 read past it.
_band = HTML.split("@media (max-width: 480px) and (min-height: 501px)")[1][:2600]
# 2026-11-22 ROUND 173: one 30x30 anatomy (the 3px/27px band had six different sizes).
# INTENT CHANGE 2026-12-31 (operator, mobile screenshot: "top bar in mobile is not
# fully visible, reduce space waste horizontal between icons and normalize it"):
# measured live at 390/360/320 the bar ended 5-7px from the edge, so the band
# tightens further — gap 3px, padding 6px — and the tab strip drops from its 52px
# base height to the bar's own 30px box (the waste was 22px of vertical air per tab
# plus the 4px gap on nine items). The ONE-box contract is unchanged; the box is
# now the bar's height for tabs too.
# INTENT CHANGE 2027-01-01 (operator: "Issue occupa troppo spazio nella top bar …
# ristretto spazio tra icone per farlo entrare in mobile senza scroll"): with the issue
# badge ON the row measured 6px over at 360 and 320, so the band tightens once more —
# gap 2px, padding 4px, and the zero-width `.u-f1` spacer stops costing a gap on phones.
check("A1 the band exists and tightens the bar padding + gap",
      "#topbar { gap: 2px; padding: 8px 4px; }" in _band
      and "#topbar .u-f1 { display: none; }" in HTML, _band[:300])
check("A2 the ⋮ hugs the wordmark (logo padding gone, brand pulled in)",
      "#topbar .logo { padding-right: 0; }" in _band
      and "#topbar .brand-wrap { margin-left: -3px; }" in _band)
check("A3 the tabs and the icon buttons share ONE box in the band",
      "#topbar #topTabs .ttab { width: 30px; height: 30px; }" in _band
      and "#topbar .topTabs { height: 30px; gap: 1px; }" in _band
      and "width: 30px; min-width: 30px; height: 30px;" in _band)
check("A4 the tighter tiers still come LAST (480 before 360)",
      HTML.index("@media (max-width: 480px) and (min-height: 501px)")
      < HTML.index("@media (max-width: 360px) and (min-height: 501px)"))

# ---- B: one truth for an image link ---------------------------------------
# 2026-12-04: the text-scan path (linkifyNodes) mints .imglink for an image URL or
# path ONLY when the bubble asked for previews (wantPreview) — the hyperlink default
# stays plain. The stored value is still the RAW match (u), never a rebuilt URL.
check("B1 the text-scan path stores the RAW match, minting imglink only for previews",
      'if (_isImage(u) && wantPreview) { a.href = "#"; a.className = "imglink"; a.dataset.u = u; }' in HTML)
check("B2 the click reader builds the raw URL itself",
      "showImage(_rawUrl(a.dataset.u))" in HTML)
check("B3 no second wrap: the old `_rawUrl(p)` assignment is gone",
      "a.dataset.u = _rawUrl(p)" not in HTML)
check("B4 the inline preview builds the URL from the path",
      "const src = /^https?:\\/\\//i.test(u) ? u : _rawUrl(u);" in HTML)

print("\n---")
print("f965e3f1383b: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
