#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (three WebUI reports (2026-11-29), pinned structurally.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""192ee327d91f — three WebUI reports (2026-11-29), pinned structurally.

Operator, verbatim: "Vedi immagini, non c'è continuità nelle linee degli antenati,
commit e merge. Nei tool c'è un namespace che toglie spazio; enabled invece potrebbe
stare sulla stessa riga. Goal verification non si vede ed ha troppo margine upper..in
mobile non e ottimizzato con spazi".

Contract:
  A) The commit graph is ONE unbroken line per lane: a graph row carries NO vertical
     padding (its SVG must reach both row edges), a ref chip never wraps to a second
     line, and `_gitLanes` emits the commit's OWN lane in `up` whenever the column
     already held its sha (the mid→bottom-only segment cut every ancestor line in half).
  B) The Tools group header lost the redundant `namespace` label, and `N/N enabled`
     sits on the SAME row (flex:0 0 auto) with the bulk-policy button pushed right.
  C) Settings ▸ Harness / Tools cards are compact and the header NEVER wraps (subtitle
     elided, one line), with a tighter rhythm on a phone (<=640px).

Run: python3 tests/acceptance/192ee327d91f_graph_continuity_tools_header_mobile.py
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

# ---- A. graph continuity -----------------------------------------------------
check("A1 a graph row keeps no vertical padding (the lane reaches both row edges)",
      ".gitsc .git-graph > .gitgrow { padding-top: 0; padding-bottom: 0; }" in UI)
check("A2 a ref chip stays on ONE line (a wrapped ref grew its row to 32px)",
      ".gitsc .gitref, #gitTip .gitref" in UI
      and bool(re.search(
          r"\.gitsc \.gitref, #gitTip \.gitref \{[^}]*white-space: nowrap;[^}]*"
          r"overflow: hidden;[^}]*text-overflow: ellipsis;", UI, re.S)))
_lanes = UI[UI.index("function _gitLanes(commits, maxLanes)"):UI.index("function _gitGraphRow")]
check("A3 the commit's OWN lane enters its dot from above when the column held it",
      "const above = lane >= 0;" in _lanes and "if (above) up.push(lane);" in _lanes)
check("A4 a brand-new column (branch tip / row 0) still has nothing above it",
      "if (above) up.push(lane);" in _lanes
      and _lanes.index("const above = lane >= 0;") < _lanes.index("if (above) up.push(lane);"))

# ---- B. the Tools group header -----------------------------------------------
_rt = UI[UI.index("function renderTools(el, d)"):UI.index('el.querySelectorAll("button[data-pol]")')]
check("B1 the redundant `namespace` label is gone from the group header",
      'style="margin-left:auto">namespace</span>' not in _rt
      and ">namespace</span>" not in _rt)
check("B2 `N/N enabled` sits on the same row (flex: 0 0 auto, not pushed down)",
      'class="remaining" style="flex:0 0 auto">${gOn}/${list.length} enabled</span>' in _rt)
check("B3 the bulk-policy button is pushed to the right of the same row",
      'class="ghost" style="margin-left:auto;' in _rt and 'data-gap="${gid}"' in _rt)
check("B4 the group name elides instead of wrapping the header",
      'font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(g)}</span>' in _rt)

# ---- C. Harness / Tools cards: compact + header never wraps ------------------
check("C1 the shared card rhythm is compact (padding 10/13, margin-bottom 8)",
      "border-radius: 12px; padding: 10px 13px; margin-bottom: 8px;" in UI)
check("C2 the header can never wrap to a second row",
      ".hcard-hd { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; flex-wrap: nowrap; }" in UI)
check("C3 the subtitle is elided to ONE line (the full text lives in the tooltip)",
      bool(re.search(
          r"\.hcard-hd \.hc-sub \{[^}]*overflow: hidden;[^}]*text-overflow: ellipsis;"
          r"[^}]*white-space: nowrap;", UI, re.S)))
check("C4 the title never shrinks below its own width",
      ".hcard-hd b { font-size: 13px; color: var(--txt); letter-spacing: .01em; flex: 0 0 auto; }" in UI)
check("C5 a phone gets a tighter card rhythm (<=640px)",
      "@media (max-width: 640px)" in UI
      and bool(re.search(
          r"@media \(max-width: 640px\) \{\s*"
          r"#swMain \.sw-cat\[data-cat=\"harness\"\] > \.card,\s*"
          r"#swMain \.sw-cat\[data-cat=\"tools\"\] > \.card \{ padding: 9px 11px; margin-bottom: 7px; \}",
          UI)))

# ---- D. the save button still ends the header row (3327d69a9405's format holds) ------
check("D1 the goal-verification save still targets its own handler",
      'data-call="saveGoalVerify"' in UI)
check("D2 the save button still ends the header row",
      ".hcard-hd .config-save { margin-left: auto; }" in UI)

print("\nv1331: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
