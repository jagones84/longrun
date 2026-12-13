#!/usr/bin/env python3
"""97f349176ef3 — the rail's fold/switch are LOCAL paints and the tool catalogue is cached.

Operator, 2026-12-12: "WebUI is very slow sluggish … especially when changing chat
sessions and collapsing/expanding sessions in left panel."

Measured on the operator's rail (173 sessions, 13 groups): collapsing one group called
`loadSessions()` — a `/api/sessions` + `/api/agents` round trip (0.3–0.7 s each) AND a
full 155 KB innerHTML rebuild — to toggle `display:none` on rows already in the DOM.
Selecting a chat paid the same refetch. The server side compounded it: `/api/status`
is polled every 5 s and rebuilt the promoted-tool catalogue from scratch (all 157
modules re-exec'd, 2.7 s cold / 0.2 s warm), because `discover_promoted_tools` had no
stamp cache while `discover_tools` had one.

This pin locks the four fixes:
  A. a group fold paints the section + persists the open list, never refetches;
  B. selecting a session marks the active row in place (`_sessMarkActive`), no refetch;
  C. the 4–5 s pollers skip a tick while their previous request is still in flight;
  D. `discover_promoted_tools` reuses its map when no promoted file changed.
"""
import importlib.util
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


SESS = _read("webui/assets/app/09-sessions.js")
BOOT = _read("webui/assets/app/23-layout-boot.js")


def _fn(src, name):
    """Body of `function name(...) {...}` by brace matching (nested braces included)."""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    i = m.end() - 1
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    return ""


# --- A: a fold is a local paint ------------------------------------------------
toggle = _fn(SESS, "_toggleGroup")
allg = _fn(SESS, "_setAllGroups")
check("A1 _toggleGroup no longer refetches the rail",
      toggle and "loadSessions" not in toggle)
check("A2 it paints the folded section and remembers the open list",
      "_paintGroupOpen(sec, willOpen)" in toggle and "_rememberGroupOpen(key, willOpen)" in toggle)
check("A3 the paint flips the collapsed class + the chevron",
      "classList.toggle(\"collapsed\", !willOpen)" in _fn(SESS, "_paintGroupOpen")
      and "\\u25be" not in _fn(SESS, "_paintGroupOpen")  # no stray escape
      and "\"▾\"" in _fn(SESS, "_paintGroupOpen"))
check("A4 collapse/expand-all is local too", allg and "loadSessions" not in allg
      and "_paintGroupOpen" in allg)

# --- B: a chat switch is a local paint -----------------------------------------
select = _fn(SESS, "selectSession")
check("B1 selectSession does not refetch the list",
      select and "loadSessions()" not in select)
check("B2 it marks the active row (and reveals its group) in place",
      "_sessMarkActive(s.id)" in select)
mark = _fn(SESS, "_sessMarkActive")
check("B3 _sessMarkActive moves .active and expands the containing group",
      mark and 'data-sid="' in mark and "classList.add(\"active\")" in mark
      and "_paintGroupOpen(sec, true)" in mark)

# --- C: one poll = at most one request in flight -------------------------------
check("C1 the pollers are wrapped by an in-flight guard",
      "const _pollOnly = (fn) =>" in BOOT and "if (document.hidden || busy) return;" in BOOT)
check("C2 every 4-5 s poll uses it",
      "setInterval(_pollStatus, 5000)" in BOOT
      and "setInterval(_pollApprovals, 4000)" in BOOT
      and "setInterval(_pollRunning, 5000)" in BOOT
      and "_pollWhenVisible(loadStatus)" not in BOOT)
check("C3 becoming visible reuses the guarded pollers",
      "{ _pollStatus(); _pollApprovals(); _pollRunning(); }" in BOOT)

# --- D: the promoted catalogue is cached by stamps -----------------------------
sys.path.insert(0, os.path.join(ROOT, "src"))
from longrun.core import matrix  # noqa: E402

matrix._PROMOTED_CACHE.clear()
first = matrix.discover_promoted_tools()
check("D1 discovery still finds the promoted tools", first and "graph.status" in first)
pdir = os.path.join(ROOT, "src", "longrun", "tools", "promoted")
check("D2 the map is cached by the directory's stamps",
      pdir in matrix._PROMOTED_CACHE and matrix._PROMOTED_CACHE[pdir].get("tools"))
# A second call MUST NOT re-exec a module: poison the loader; the cache answers.
_real = importlib.util.spec_from_file_location


def _boom(*a, **k):
    raise AssertionError("discover_promoted_tools re-executed a promoted module")


importlib.util.spec_from_file_location = _boom
try:
    second = matrix.discover_promoted_tools()
finally:
    importlib.util.spec_from_file_location = _real
check("D3 an unchanged directory is served from the cache (no re-import)",
      second and set(second) == set(first))
# And a TOUCHED file must invalidate the cache (exact stamps, no TTL).
anyf = sorted(f for f in os.listdir(pdir) if f.endswith(".py") and not f.startswith("_"))[0]
p = os.path.join(pdir, anyf)
st = os.stat(p)
try:
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    third = matrix.discover_promoted_tools()
    check("D4 a touched file invalidates the cache", third and "graph.status" in third)
finally:
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))

# A sweep that saw an import FAILURE must not be cached: a transient failure (a tool
# executed while `longrun.agent.agents` was still importing raised once and imported
# fine on the next call — measured 2026-12-12) would otherwise freeze a phantom
# "broken tool" for the whole process, and /api/sessions-style callers would lose it.
matrix._PROMOTED_CACHE.clear()
_real_ex = matrix._extract_module_subtools


def _fail_once(*a, **k):
    raise RuntimeError("transient import failure")


matrix._extract_module_subtools = _fail_once
try:
    matrix.discover_promoted_tools()
finally:
    matrix._extract_module_subtools = _real_ex
check("D5 a sweep with a failed import is NOT cached (it re-probes)",
      pdir not in matrix._PROMOTED_CACHE)

# --- E: a switch feeds only the surfaces that are ON SCREEN --------------------
# 2026-12-13 (operator: "still problems"): the phone's sessions view keeps the
# inspector's `insp-open` classes while the whole panel is off-screen, so `hidden`
# alone read as "open" and a switch fetched /api/git/*, /api/rules, /api/costs,
# /api/codebase/status for nobody. Visibility is now measured (a real rect) and the
# panel fill is gated on it; opening a section still loads it (18-inspector
# `_loadInspector`).
CORE = _read("webui/assets/app/01-core.js")
GIT = _read("webui/assets/app/20-git.js")
check("E1 one shared visibility predicate exists and is exported",
      "getBoundingClientRect()" in _fn(CORE, "_inspVisible")
      and "_inspVisible" in CORE.split("export {", 1)[1])
check("E2 _gitOpen no longer treats an off-screen inspector as open",
      "_inspVisible()" in _fn(GIT, "_gitOpen") and "hidden" in _fn(GIT, "_gitOpen"))
panel_fn = _fn(SESS, "_loadSessionPanels")
check("E3 the inspector panels load only when the inspector is on screen",
      "if (_inspVisible()) { safe(loadRole); safe(loadCosts); safe(cbStatus); }" in panel_fn)
check("E4 wave 2 gates each surface by its own visibility",
      'getElementById("csBody")' in panel_fn
      and 'getElementById("wsPath")' in panel_fn
      and 'getElementById("slashMenu")' in panel_fn)
check("E5 the files section refresh requires an on-screen inspector",
      'filesSec.classList.contains("insp-open") && _inspVisible()' in select)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
