#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (mobile free-chip wrap + thread-title matching (72e626dcba52, operator screenshots).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a7a58dfa0ecd — mobile free-chip wrap + thread-title matching (72e626dcba52, operator screenshots).

Three defects from the operator's phone screenshots:
  1. the Turn.N chip label never WRAPPED (.tglabel nowrap) — long titles ran out
     of the visible width;
  2. the Inspector's worktree rows cut the names ('evo…', 'lo…') and the
     worktree/nested tag covered them on touch;
  3. a rendered free group whose first item is a [harness] system message has
     NO user request, so the request-text match never fired and the group
     stayed untitled even though the ledger HAD its title.

  A  .tglabel wraps (no nowrap) and the summary rides its own row
  B  .gitrepo-name wraps (no nowrap/ellipsis) on touch
  C  .gitrepo-br wraps; on coarse pointers the tag drops below (order:10)
  D  applyThreadTitles: a rendered free group with NO user request still gets
     the ledger title (free-ordinal fallback), guarded by used[] and title

Deterministic: no model, no network, no server.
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

HTML = os.path.join(REPO, "webui", "index.html")
html = _read_spa(REPO)

FAIL = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        FAIL.append(name)


# ---- A: the Turn.N chip label wraps ------------------------------------------
fg = re.search(r"\.tgroup \.tglabel\{?[^}]*}", html)
tglabel_css = fg.group(0) if fg else ""
check("A1 .tglabel rule exists", bool(tglabel_css))
check("A2 .tglabel does NOT force nowrap", "white-space: normal" in tglabel_css)
check("A3 .tglabel can shrink and wrap (min-width + overflow-wrap)",
      "min-width: 0" in tglabel_css and "overflow-wrap" in tglabel_css)
check("A4 .tgsum hidden closed, visible ONLY when the group is open (todo's .tcwhy rule)",
      re.search(r"\.tgroup \.tgsum \{ display: none; \}", html) is not None
      and re.search(r"\.tgroup\[open\] \.tgsum \{ display: block", html) is not None)

# ---- B: the worktree repo name wraps ----------------------------------------
name_css = re.search(r"\.gitsc \.gitrepo-name \{[^}]*}", html)
name = name_css.group(0) if name_css else ""
check("B1 .gitrepo-name rule exists", bool(name))
check("B2 .gitrepo-name does NOT ellipsize/nowrap", name != "" and "text-overflow" not in name
      and "nowrap" not in name)
check("B3 .gitrepo-name wraps anywhere", "overflow-wrap: anywhere" in name)

# ---- C: branch wraps; tag drops below on touch -------------------------------
br_css = re.search(r"\.gitsc \.gitrepo-br \{[^}]*}", html)
br = br_css.group(0) if br_css else ""
check("C1 .gitrepo-br does NOT cap at 42%", "max-width: 42%" not in br)
check("C2 .gitrepo-br wraps", "white-space: normal" in br)
# 2026-12-05: the touch media query is now COMBINED with the phone breakpoint —
# `@media (pointer:coarse), (max-width: 640px) {` (c6136dc4, the phone Source
# Control fix). The behaviour these two pins assert is unchanged and shipped; the
# old regex required `pointer:coarse){` with no comma and no space, so it went red
# on a formatting-only difference. Match the shipped query, keep the assertion.
# 2026-12-06 (code review): anchor the selectors INSIDE that media block. The old
# `pointer:coarse\)[\s\S]*?…` could be satisfied by any later rule anywhere in the
# page, so moving the selectors out of the query kept the pin green. `media_block`
# extracts the block by balanced braces; a selector outside it no longer matches.
def media_block(query):
    start = html.find("@media " + query)
    if start < 0:
        return ""
    brace = html.find("{", start)
    if brace < 0:
        return ""
    depth = 0
    for i in range(brace, len(html)):
        if html[i] == "{":
            depth += 1
        elif html[i] == "}":
            depth -= 1
            if depth == 0:
                return html[brace + 1:i]
    return ""


coarse = media_block("(pointer:coarse)")
check("C0 the coarse-pointer media block exists", bool(coarse))
# 2026-12-08: the touch layout no longer sets `order: 10` on the tag. It achieves the SAME
# visible result with a full-width `::after` break (order 1): the name (default order 0)
# stays on line 1, the ordered badges (tag 2, branch 3) land on line 2 — the CSS comment
# says it outright: "on TOUCH the tag drops BELOW the name … line 1 is `name · count` and
# line 2 is exactly `tag · branch · ahead/behind`". Assert the shipped mechanism.
check("C3 coarse pointer: tag drops below the name (full-width break before the ordered badges)",
      re.search(r'\.gitsc \.gitrepo::after \{ content: ""; order: 1; flex: 0 0 100%', coarse) is not None
      and re.search(r"\.gitsc \.gitrepo-tag \{[^}]*order: 2", html) is not None
      and re.search(r"\.gitsc \.gitrepo-br \{[^}]*order: 3", html) is not None)
check("C4 coarse pointer: the row wraps",
      re.search(r"\.gitsc \.gitrepo \{ flex-wrap: wrap", coarse) is not None)

# ---- D: the free-ordinal fallback in applyThreadTitles -----------------------
check("D1 fallback comment names the operator defect", "TURN.2 stayed blank" in html)
check("D2 fallback filters the ledger to titled groups",
      re.search(r"turnLedger\[i \+ _turnNBase\];   // i = the i-th RENDERED turn group", html) is not None)
check("D3 fallback is guarded (used + title/summary)",
      re.search(r"cand && !used\[cand\.id\] && \(cand\.title \|\| cand\.summary\)\) lg = cand", html) is not None)

print()
print("a7a58dfa0ecd: %d failure(s)" % len(FAIL))
sys.exit(1 if FAIL else 0)
