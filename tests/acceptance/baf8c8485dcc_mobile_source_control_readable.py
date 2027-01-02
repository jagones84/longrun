#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Source Control panel at phone width: readable names, no chip painted) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""baf8c8485dcc — the Source Control panel at phone width: readable names, no chip painted
past the edge, a subject that is never squeezed to `merg…`, and a hint that teaches
the gesture the DEVICE can perform.

Operator, 2026-12-05, phone screenshots (390 px), verbatim:
  *"Guarda attentamente le immagini esteticamente in formato mobile è orribile.
  Risolvi i bug ed estetismi grafici che riscontri"* — three screenshots: the
  Repositories list read `evo…`, `lo…`, `M…`; every ref chip was sliced by the
  panel's right edge; the review hint was two lines of `ctrl-click` / `shift-click`;
  and the Plan head read `run architec`.

Measured on the real CSS at 390 px (Chromium, device metrics override):
  BEFORE  repo names 48/93/94/40 px · 1 chip painted 88 px past the panel edge ·
          subject 0–4 px on two rows
  AFTER   repo names 242/274/274/246 px · nothing past the edge · subject 125+ px

Run: python3 tests/acceptance/baf8c8485dcc_mobile_source_control_readable.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

HTML = os.path.join(ROOT, "webui", "index.html")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


UI = _read_spa(ROOT)


def block(selector):
    """The declaration body of the FIRST rule whose selector is exactly this."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", UI)
    return m.group(1) if m else ""


def media_body(source, header):
    """Every block for this exact `@media` header, brace-matched and joined.

    The sheet holds several `max-width: 640px` blocks (the phone header, the log
    gutter, this panel), so anchoring on the FIRST one pinned the wrong block.
    """
    out = []
    for m in re.finditer(re.escape(header) + r" \{", source):
        i = source.index("{", m.start())
        depth, start = 0, i
        while i < len(source):
            if source[i] == "{":
                depth += 1
            elif source[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        out.append(source[start:i])
    return "\n".join(out)


_ph = media_body(UI, "@media (max-width: 640px)")
_coarse = media_body(UI, "@media (pointer:coarse), (max-width: 640px)")


# ---- A. Repositories: the NAME is the elastic element ----------------------
_nm = block(".gitsc .gitrepo-name")
check("A1 the repository name is elastic and never collapses to `M…`",
      "flex: 1 1 auto" in _nm and "min-width: 0" in _nm, _nm.strip()[:90])
check("A2 the name still WRAPS (72e626dcba52) instead of being cut on one line",
      "overflow-wrap: anywhere" in _nm and "white-space: normal" in _nm)
_tag = block(".gitsc .gitrepo-tag")
check("A3 the badge is a hint, never a claimant: it cannot shrink and never wraps",
      "flex: 0 0 auto" in _tag and "white-space: nowrap" in _tag, _tag.strip()[:90])
check("A4 the phone gives the badges their OWN line (a pseudo break item)",
      re.search(r"\.gitsc \.gitrepo::after \{[^}]*flex: 0 0 100%", _coarse) is not None)
check("A5 ...and the `flex:1 !important` utility spacer leaves the flow there",
      bool(re.search(r"\.gitsc \.gitrepo \.u-f1 \{ display: none;", _coarse)))
# 2026-12-07: this pin was ALREADY red on the base commit — it still demanded an
# ellipsis, but the CSS intentionally changed to WRAPPING (app.css: an ellipsis
# printed `evo/readme-ba…`, hiding exactly the part that tells two worktrees
# apart; operator: *"quando width decresce si deve lo stesso vedere tutto"*).
# The expectation is updated to the intended behaviour: wrap, never cut.
check("A6 the phone branch WRAPS instead of pushing the row wider (never elided)",
      re.search(r"\.gitsc \.gitrepo-br \{[^}]*overflow-wrap: anywhere; white-space: normal",
                _coarse) is not None
      and re.search(r"\.gitsc \.gitrepo-br \{[^}]*text-overflow: ellipsis", _coarse) is None)

# ---- B. Graph rows: a closed box, one chip, a readable subject ------------
_row = block(".gitsc .gitgrow")
check("B1 a graph row is a CLOSED box — nothing painted inside it escapes",
      "overflow: hidden" in _row and "max-width: 100%" in _row
      and "box-sizing: border-box" in _row, _row.strip()[:130])
check("B2 the refs live in ONE container (the phone wraps the whole set)",
      'class="gitgrefs"' in UI and ".gitsc .gitgrefs" in UI)
# 2026-12-26 (operator: *"show all data … may go newline"*): the subject no longer
# defends a third of a squeezed line — it wraps WHOLE, so nothing is `merg…`.
# 2026-12-31 (operator: *"They shall be equal"*): that rule is the graph's BASE rule now
# (the wrap is the default at every width), so the assertion reads it where it lives.
check("B3 the subject wraps whole instead of truncating",
      re.search(r"\.gitsc \.gitgsub \{[^}]*white-space: normal", UI) is not None,
      "the `merg…` defect")
check("B4 on a phone a chip may SHRINK instead of being sliced by the edge",
      re.search(r"\.gitsc \.git-graph > \.gitgrow \.gitref \{[^}]*flex: 0 1 auto", _ph) is not None)
check("B5 ...and EVERY chip is shown (2026-12-26: no sibling hidden; the tail refs "
      "render as `.gitref-tail` text and the `+N` chip yields)",
      re.search(r"\.gitgrefs \.gitref ~ \.gitref \{ display: none;", _ph) is None
      and re.search(r"\.gitgrefs \.gitref-tail \{ display: inline;", _ph) is not None
      and re.search(r"\.gitgrefs \.gitref-more \{ display: none;", _ph) is not None)
check("B6 the hidden refs stay reachable in the container's tooltip",
      "title=" in UI and 'class="gitgrefs" title=' in UI)
check("B7 a chip carries its whole ref in `title` (it can now be elided)",
      bool(re.search(r'<span class="gitref[^>]*title="\' \+ _attr\(name\)', UI)))
check("B8 the tags list is the same closed box (twin surface, one vocabulary)",
      "overflow: hidden" in block(".gitsc .git-tag"))

# ---- C. The hint teaches a gesture the DEVICE can perform ----------------
check("C1 the desktop sentence and the touch sentence both exist",
      "hint-pointer" in UI and "hint-touch" in UI)
check("C2 a pointer device keeps the exact desktop keys",
      "ctrl-click one by one, shift-click for a range" in UI)
check("C3 a touch device is told to TAP",
      "tap a commit to review it" in UI)
check("C4 CSS picks one of the two by capability, not by width",
      bool(re.search(r"@media \(hover: none\) \{[^}]*\.hint-pointer \{ display: none;", UI, re.S))
      and ".gitsc .gitmsel-hint .hint-touch { display: none; }" in UI)

# ---- D. The Plan head names the run instead of slicing it ---------------
check("D1 the run id is no longer SLICED to 8 characters",
      'graph.run_id || "").slice(0, 8)' not in UI, "that read `run architec`")
check("D2 it is printed whole, in a unit that elides",
      'class="gh-run" title="\' + _attr(_rid)' in UI)
check("D3 the elision rule exists and keeps the id on one line",
      "text-overflow: ellipsis" in block("#inspector #graphHead .gh-run"))

# ---- E. Nothing here changed the geometry the graph depends on ----------
# 2026-12-07: two-line GitLens row -> 44 by intent; geometry still centralised.
check("E1 the row height constant is the ONE geometry authority", "const _GIT_ROW_H = 44" in UI)
check("E2 a graph row still keeps no vertical padding (lane continuity)",
      ".gitsc .git-graph > .gitgrow { padding-top: 0; padding-bottom: 0; }" in UI)
check("E3 the lane SVG still never shrinks", "flex: 0 0 auto" in block(".gitsc .gitg"))

failed = [i for i, ok in enumerate(results) if not ok]
print("\nv1635: %d/%d PASS" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
