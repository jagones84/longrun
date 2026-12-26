#!/usr/bin/env python3
"""05930f892082 — served page never versions type=module scripts so each app module instantiates once

WHY (measured 2026-12-27, Chrome DevTools on the live tab): the server appended
`?v=<build>` to EVERY `<script src="/assets/…js">` (`httpapi.py`), including the ES
modules. But every app module imports its siblings with a BARE relative specifier
(`import … from "./09-sessions.js"`), so the browser saw two distinct module URLs for the
SAME file — `/assets/app/09-sessions.js?v=<build>` (the rewritten `<script>`) and
`/assets/app/09-sessions.js` (the import). `performance.getEntriesByType("resource")`
listed BOTH for 23 modules, i.e. each app module was fetched AND executed twice. The
duplicate ran its body against the shared registry `R`, so the second
`Object.defineProperty(R, …)` threw `Cannot redefine property: _agents / _showJobDetail /
esc / _attr` on every load (the 4 console errors), with silent double state for the rest.
`/sw.js` already precaches those modules at the BARE path, so dropping the module query is
both correct and free: module freshness rides the import graph (`no-cache` → 304).

Pins:
  A: httpapi's script-rewrite regex SKIPS `<script type="module">` (the fix).
  B: applying the REAL regex to index.html leaves every module `<script>` bare.
  C: the regex still busts a classic (non-module) script — the CSS/classic win is kept.
  D: sw.js precaches the app modules at the bare path (the parity the fix relies on).

Deterministic: source contracts only. No browser, no server, no model.
Run: python3 tests/acceptance/05930f892082_served_page_never_versions_type_module_scripts_so_each_app_module_instantiates_once.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

with open(os.path.join(REPO, "webui", "index.html"), encoding="utf-8") as _f:
    HTML = _f.read()
with open(os.path.join(REPO, "webui", "sw.js"), encoding="utf-8") as _f:
    SW = _f.read()
with open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8") as _f:
    API = _f.read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# The EXACT regex the server applies in `httpapi.py` (kept in sync by pin A).
_SCRIPT_BUST = re.compile(r'(<script(?![^>]*\btype="module")[^>]* src="(/assets/[^"?]+\.js))"')

# --- A: the server's script rewrite carries the module exclusion ---------------------
check("A1 httpapi skips module scripts in the JS cache-buster (negative lookahead present)",
      r'<script(?![^>]*\btype="module")[^>]* src="(/assets/[^"?]+\.js)' in API, "")

# --- B: serving the page leaves every module <script> bare (ONE instance per file) ---
_served = _SCRIPT_BUST.sub(lambda m: m.group(1) + "?v=TESTVER" + '"', HTML)
_mod_busted = re.findall(r'<script[^>]*\btype="module"[^>]*\?v=', _served) \
    + re.findall(r'<script[^>]*\?v=[^>]*\btype="module"', _served)
check("B1 no `type=\"module\"` script gains a `?v=` query", len(_mod_busted) == 0,
      str(_mod_busted))
_mod_srcs = [re.search(r' src="(/assets/[^"?]+\.js)"', tag).group(1)
             for tag in re.findall(r'<script[^>]*>', HTML)
             if 'type="module"' in tag and re.search(r' src="/assets/[^"?]+\.js"', tag)]
_bare = all(('?v=' not in s) for s in _mod_srcs)
check("B2 every module <script src> is still bare after the rewrite (>=20 app modules)",
      _bare and len(_mod_srcs) >= 20, "%d modules, bare=%s" % (len(_mod_srcs), _bare))

# --- C: a classic (non-module) <script src> is STILL versioned (don't lose that win) --
_classic = re.findall(r'<script(?![^>]*type="module")[^>]* src="(/assets/[^"?]+\.js)"', HTML)
_served_classic_busted = re.findall(r'<script(?![^>]*type="module")[^>]* src="/assets/[^"?]+\.js\?v=TESTVER"',
                                    _served)
check("C1 at least one classic <script src> is versioned by the same regex",
      len(_classic) >= 1 and len(_served_classic_busted) >= 1,
      "classic=%d busted=%d" % (len(_classic), len(_served_classic_busted)))

# --- D: /sw.js precaches the app modules at the BARE path (parity with the fix) -------
_sw_bare = re.findall(r'"/assets/app/[^"?]+\.js"', SW)
check("D1 sw.js precaches app modules at the bare path (no ?v=)",
      len(_sw_bare) >= 20 and not re.search(r'"/assets/app/[^"]+\.js\?', SW),
      "%d bare module paths" % len(_sw_bare))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
