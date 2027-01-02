#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the served stylesheet carries a build query so a merged CSS change reaches the tab.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""bc4304726264 — the served stylesheet carries a build query so a merged CSS change reaches the tab.

WHY (measured 2026-12-12): `webui/index.html` linked the two stylesheets with NO version
(`<link rel="stylesheet" href="/assets/app.css">`). A merged CSS fix therefore never landed in
an already-loaded tab / installed PWA — the browser (and the service worker) kept the copy it
had cached under that URL while the server already served the tightened `.gb-verdict` rule
(server rule correct on the wire, the operator's box still bloated). The fix appends the build
id `shell_version()` produces (the SAME value `/sw.js` names its cache with) as `?v=` to every
stylesheet `<link>` when the SERVER serves the page. The on-disk hrefs stay version-less on
purpose — the ~40 `_read_spa()` pins in the suite parse them and a query would hide the sheets.

Pins:
  A: httpapi defines `shell_version` (one build id) and reuses it for `/sw.js` and the page.
  B: the served index.html gets `?v=<build>` on BOTH stylesheet links (apply the real regex).
  C: the on-disk index.html keeps version-less hrefs (the `_read_spa()` parser contract).
  D: sw.js precaches the stylesheet under the SAME `?v=` placeholder so offline still matches.

Deterministic: source contracts only. No browser, no server, no model.
Run: python3 tests/acceptance/bc4304726264_the_served_stylesheet_carries_a_build_query_so_a_merged_css_change_reaches_the_tab.py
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


# --- A: ONE build id, two consumers (worker cache name AND the stylesheet query) -----
check("A1 httpapi defines `shell_version`, derived from `shell_build`",
      "def shell_version(index_path=None):" in API
      and "hashlib.sha1(shell_build(index_path)" in API,
      "")
check("A2 /sw.js and the served page reuse it (no second scheme)",
      "shell_version(_sw_idx)" in API and "shell_version(_ui_path)" in API, "")

# --- B: the SERVED page busts the stylesheets (apply the SAME regex the server uses) --
_BUST = re.compile(r'(<link rel="stylesheet" href="(/assets/[^"?]+\.css))"')
_served = _BUST.sub(lambda m: m.group(1) + "?v=TESTVER" + '"', HTML)
_busted = re.findall(r'<link rel="stylesheet" href="(/assets/[^"]+\.css\?v=TESTVER)"',
                     _served)
check("B1 the served HTML carries `?v=` on every stylesheet link",
      len(_busted) == 2, str(_busted))
check("B2 the server really applies that regex + appends the build id",
      r'(<link rel="stylesheet" href="(/assets/[^"?]+\.css))"' in API
      and '"?v=" + _ui_ver' in API, "")

# --- C: the on-disk hrefs stay version-less — the `_read_spa()` pins parse them ------
check("C1 the on-disk stylesheet links carry NO version query",
      '<link rel="stylesheet" href="/assets/app.css">' in HTML
      and '<link rel="stylesheet" href="/assets/filtersort.css">' in HTML
      and not re.search(r'href="/assets/[^"]+\.css\?', HTML), "")

# --- D: the SW precaches the stylesheet under the same placeholder (offline parity) --
check("D1 sw.js precaches app.css with the SAME `?v=` build placeholder",
      '"/assets/app.css?v=__SHELL_VERSION__"' in SW, "")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
