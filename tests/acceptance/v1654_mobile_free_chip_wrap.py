#!/usr/bin/env python3
"""v1654 — mobile free-chip wrap + thread-title matching (v611, operator screenshots).

Three defects from the operator's phone screenshots:
  1. the Free.N chip label never WRAPPED (.fglabel nowrap) — long titles ran out
     of the visible width;
  2. the Inspector's worktree rows cut the names ('evo…', 'lo…') and the
     worktree/nested tag covered them on touch;
  3. a rendered free group whose first item is a [harness] system message has
     NO user request, so the request-text match never fired and the group
     stayed untitled even though the ledger HAD its title.

  A  .fglabel wraps (no nowrap) and the summary rides its own row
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
HTML = os.path.join(REPO, "webui", "index.html")
html = open(HTML, encoding="utf-8").read()

FAIL = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        FAIL.append(name)


# ---- A: the Free.N chip label wraps ------------------------------------------
fg = re.search(r"\.fgroup \.fglabel\{?[^}]*}", html)
fglabel_css = fg.group(0) if fg else ""
check("A1 .fglabel rule exists", bool(fglabel_css))
check("A2 .fglabel does NOT force nowrap", "white-space: normal" in fglabel_css)
check("A3 .fglabel can shrink and wrap (min-width + overflow-wrap)",
      "min-width: 0" in fglabel_css and "overflow-wrap" in fglabel_css)
check("A4 .fgsum hidden closed, visible ONLY when the group is open (todo's .tcwhy rule)",
      re.search(r"\.fgroup \.fgsum \{ display: none; \}", html) is not None
      and re.search(r"\.fgroup\[open\] \.fgsum \{ display: block", html) is not None)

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
check("C3 coarse pointer: tag drops below the name (order)",
      re.search(r"pointer:coarse\)[\s\S]*?\.gitsc \.gitrepo-tag \{ order: 10", html) is not None)
check("C4 coarse pointer: the row wraps",
      re.search(r"pointer:coarse\)[\s\S]*?\.gitsc \.gitrepo \{ flex-wrap: wrap", html) is not None)

# ---- D: the free-ordinal fallback in applyThreadTitles -----------------------
check("D1 fallback comment names the operator defect", "FREE.2 stayed blank" in html)
check("D2 fallback filters the ledger to titled groups",
      re.search(r"freeLedger\[i\];   // i = the i-th RENDERED free group", html) is not None)
check("D3 fallback is guarded (used + title/summary)",
      re.search(r"cand && !used\[cand\.id\] && \(cand\.title \|\| cand\.summary\)\) lg = cand", html) is not None)

print()
print("v1654: %d failure(s)" % len(FAIL))
sys.exit(1 if FAIL else 0)
