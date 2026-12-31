#!/usr/bin/env python3
"""55bd118c79be — dense mode hides the session-provenance code and the WIP agent code.

Operator (2026-12-31): in the Source Control graph, a COMMIT row prints the worker's
ORIGIN SESSION id as a GREEN short code (e.g. `0f3d55228d16`, `_gitActorChip` on
`.gitgactor`), and a WIP row prints the AGENT code (`A25`, `A1`, `A36`, the owner
chip's `A<n>` on `.gitwc-owner`). Order: *"in DENSE mode the graph row shows NEITHER
the session-provenance code NOR the agent code — they eat the row's scarce horizontal
space and truncate every row."* In every NON-dense mode (wrap, one-line) BOTH codes
stay visible.

Contract:
  D · in DENSE the commit worker/session code (`.gitgactor`) and the WIP agent code
      (`.gitwc-owner`) are HIDDEN — CSS `display: none` scoped to `#gitPanel.git-dense`.
  F · EVERY non-dense mode keeps them: the row builder always EMITS both chips (the
      mode is a CLASS toggle on `#gitPanel` with no re-render, so the chips must stay
      in the DOM and be hidden by CSS, never dropped by the template), and NO non-dense
      rule hides them.

Deterministic: source contracts + the CSS dense slice (the marker the other pins use).
Run: python3 tests/acceptance/55bd118c79be_dense_graph_mode_hides_the_commit_session_provenance_code_and_the_wip_agent_code_every_non_dense_mode_keeps_both.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R = []


def check(name, ok, detail=""):
    R.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:320]) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


def _strip_js(src):
    out, i, n = list(src), 0, len(src)
    while i < n:
        c = src[i]
        if c in ('"', "'", "`"):
            q = c
            i += 1
            while i < n and src[i] != q:
                if src[i] == "\\":
                    out[i] = " "
                    i += 1
                    if i < n:
                        out[i] = " "
                        i += 1
                    continue
                out[i] = " "
                i += 1
            i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                out[i] = " "
                i += 1
            i += 2
            continue
        i += 1
    return "".join(out)


def fn(src, name):
    m = re.search(r"(?:async\s+)?function\s*\*?\s+" + re.escape(name)
                  + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    clean, i = _strip_js(src), m.end() - 1
    dep = 0
    for j in range(i, len(clean)):
        dep += (clean[j] == "{") - (clean[j] == "}")
        if dep == 0 and j > i:
            return src[i:j + 1]
    return ""


GIT = read("webui", "assets", "app", "20-git.js")
CSS = read("webui", "assets", "app.css")

# ------------------------------------------------ the two code spans, in the template
# F · the row builder for a COMMIT emits the worker/session code (`_gitActorChip`) —
#     it is present in the FULL (non-dense) row and must stay in the DOM in every mode.
_row = fn(GIT, "_gitGraphRow")
check("F1 the COMMIT row template emits the worker/session code (`_gitActorChip(c.actor)`)",
      "_gitActorChip(c.actor)" in _row, _row[-400:])
# F · the WIP row builder emits the agent code (the owner chip `A<n>` on `.gitwc-owner`).
_wc = fn(GIT, "_gitGraphWcRow")
check("F2 the WIP row template emits the agent code (`gitwc-owner`)",
      'class="gitwc-owner' in _wc, _wc[-500:])

# ------------------------------------------------- dense HIDES both spans, via CSS
_DMI = CSS.find(".gitsc.git-dense")
_DME = CSS.find("/* ── end of the graph DENSE mode rules", _DMI) if _DMI != -1 else -1
_dense = CSS[_DMI:_DME] if _DMI != -1 and _DME != -1 else ""
check("D0 the dense block was found (the pin is not vacuous)", bool(_dense),
      "%d chars" % len(_dense))
check("D1 dense hides the session-provenance code (`.gitgactor { display: none; }`)",
      ".gitgactor { display: none; }" in _dense, _dense[:300])
check("D2 dense hides the WIP agent code (`.gitwc-owner { display: none; }`)",
      ".gitwc-owner { display: none; }" in _dense, _dense[:300])

# ------------------------------------------------ ONLY dense hides them (non-dense keeps)
# Every `display: none` on either code class must sit INSIDE the dense slice — a hide
# outside it would remove the code in wrap/one-line (or the phone block) too.
for _cls in ("gitgactor", "gitwc-owner"):
    _hits = [m.start() for m in re.finditer(re.escape(_cls) + r"\s*\{[^}]*display:\s*none",
                                            CSS)]
    check("only dense hides `.%s` (every display:none is inside the dense slice)" % _cls,
          bool(_hits) and all(_DMI <= h < _DME for h in _hits),
          "positions=%s dense=[%d,%d]" % (_hits, _DMI, _DME))

print("\n---\n55bd118c79be: %d/%d PASS" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
