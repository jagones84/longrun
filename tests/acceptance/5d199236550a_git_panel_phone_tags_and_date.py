#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control on a phone: the nested `*`, chips that stay inside the) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5d199236550a — Source Control on a phone: the nested `*`, chips that stay inside the
row, and the DATE of a clicked commit.

Operator, 2026-12-05, phone screenshot (390px wide), verbatim:
  *"quel nested mettilo altrove piccolino … oppure mettici l'asterisco … perché
  guarda che non mi fa leggere il testo della repository"*,
  *"guarda come sbordano tutti i tag … dalla finestra"*,
  *"leggo un c*** dove sta la data del commit … come faccio a sapere quando un commit
  è stato fatto … cliccandoci sopra al commit deve esserci scritto la data"*.

Three defects, three pins:
  A) the `NESTED` chip sat inline in the repository row and never shrank, so the
     repository NAME was the element that collapsed to `M…`. It is now a single
     `*` whose whole sentence lives in `title`;
  B) two ref chips that cannot shrink added up past the panel width and the window
     sliced the last one. A row is now a CLOSED box (`overflow: hidden`) and on a
     phone the chips may give width back (a `38vw` floor keeps a real name legible);
  C) clicking a commit opens its files, and that block now PRINTS the commit's own
     date and author — the hover card needs a dwell (mouse) or a 220ms hold
     (finger), neither of which is a click, and the sha·date column is hidden
     below 640px.

Run: python3 tests/acceptance/5d199236550a_git_panel_phone_tags_and_date.py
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
    """The declaration body of the FIRST rule whose selector is exactly this."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", UI)
    return m.group(1) if m else ""


# ---- A. the nested marker is one character, never a chip -------------------
check("A1 a nested repository is marked with a single asterisk, not the NESTED chip",
      'gitrepo-ast' in UI and '<span class="gitrepo-tag">nested</span>' not in UI)
check("A2 the asterisk carries the whole sentence in its title and an aria label",
      bool(re.search(r'gitrepo-ast"[^>]*title="nested[^"]*"[^>]*aria-label="nested repository"', UI)))
_ast = block(".gitsc .gitrepo-ast")
check("A3 the asterisk costs the name almost nothing (no border, no padding box)",
      "border: 0" in _ast and "padding: 0 1px" in _ast, _ast.strip()[:80])
check("A4 the repository NAME is the elastic element (it never collapses to `M…`)",
      "flex: 1 1 auto" in block(".gitsc .gitrepo-name")
      and "min-width: 0" in block(".gitsc .gitrepo-name"),
      block(".gitsc .gitrepo-name").strip()[:90])
_tag = block(".gitsc .gitrepo-tag")
check("A5 the remaining tag never shrinks and never wraps",
      "flex: 0 0 auto" in _tag and "white-space: nowrap" in _tag, _tag.strip()[:110])

# ---- B. a row is a closed box; on a phone the chips give width back -------
_row = block(".gitsc .gitgrow")
check("B1 a graph row can never overflow the panel (the window used to slice a chip)",
      "overflow: hidden" in _row and "max-width: 100%" in _row, _row.strip()[:120])
check("B2 the row box does not grow past the panel", "box-sizing: border-box" in _row)
_media = re.search(r"@media \(max-width: 640px\) \{[^@]*?"
                   r"\.gitsc \.git-graph > \.gitgrow \{[^}]*\}[^@]*?"
                   r"\.gitsc \.git-graph > \.gitgrow \.gitgmeta \{[^}]*\}(.*?)\n  \}", UI, re.S)
check("B3 a phone keeps the 640px block e6c1653c85ca pinned", bool(_media))
# The reconciled (concurrent) fix scopes the shrinking chip to the graph rows; the
# branch's own `.gitsc .gitref { max-width: 38vw }` was superseded by that grammar.
_mobile_ref = re.search(r"@media \(max-width: 640px\) \{[^@]*?\.gitsc \.git-graph > \.gitgrow \.gitref \{([^}]*)\}", UI, re.S)
check("B4 on a phone a ref chip MAY shrink instead of being clipped by the window",
      bool(_mobile_ref) and "flex: 0 1 auto" in _mobile_ref.group(1)
      and "min-width: 0" in _mobile_ref.group(1),
      (_mobile_ref.group(1).strip()[:110] if _mobile_ref else "missing"))
# 2026-12-26 (operator: *"show all data … may go newline"*): the 40vw cap is gone —
# a branch name wraps WHOLE on a phone instead of ellipsizing at the cap.
check("B5 ... and a real branch name wraps whole (max-width: none, 2026-12-26)",
      bool(_mobile_ref) and "max-width: none" in _mobile_ref.group(1))

# ---- C. a CLICKED commit prints its own date ------------------------------
check("C1 the opened commit prints a when/author line",
      "gitcwhen" in UI and "_gitCommitFilesHtml" in UI)
# 2026-12-09: the renderer now also receives the row + lane width, so the block
# can paint the lanes the commit continues through its file list. The CLAIMS
# below are unchanged; the extractor accepts the extended signature.
_m = re.search(r"function _gitCommitFilesHtml\(repo(?:, row, width)?\) \{(.*?)\n\}", UI, re.S)
_body = _m.group(1) if _m else ""
check("C2 that line reads the commit from the server's own record (`bySha`)",
      "GIT_STATE.bySha" in _body and "rec.date" in _body, _body.strip()[:120])
check("C3 it shows the ABSOLUTE date (the one that answers \"when was it made\")",
      "_gitAbs(rec.date)" in _body)
check("C4 it also shows the relative time and the author when the server has them",
      "_gitRel(rec.date)" in _body and "rec.author" in _body)
check("C5 a commit without a server date says so instead of printing an empty gap",
      "reported no date" in _body)
check("C6 the when line is rendered BEFORE the file list (it is the block's header)",
      _body.find("cwhen") < _body.find("files · ") if "cwhen" in _body else False)
check("C7 a phone keeps that line on an OPENED row (`.sel` is exempt from the meta drop)",
      bool(re.search(r"\.gitsc \.git-graph > \.gitgrow\.sel \.gitgmeta \{\s*display: inline", UI)))
_cw = block(".gitsc .gitcwhen")
check("C8 the when line reads as a fact, not as an uppercase list header",
      "text-transform: none" in _cw and "white-space: normal" in _cw, _cw.strip()[:100])

# ---- D. nothing here changed the geometry 192ee327d91f/e6c1653c85ca depend on -----------
check("D1 the row height constant is the ONE geometry authority", "const _GIT_ROW_H = 44" in UI)
check("D2 a graph row still keeps no vertical padding",
      ".gitsc .git-graph > .gitgrow { padding-top: 0; padding-bottom: 0; }" in UI)
check("D3 the lane SVG still never shrinks", "flex: 0 0 auto" in block(".gitsc .gitg"))

failed = [i for i, ok in enumerate(results) if not ok]
print("\nv1636: %d/%d PASS" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
