#!/usr/bin/env python3
"""09c06c601710 — the prompt card and the validator schema must be ONE truth (JAG-663).

Live defect (2026-12-08): `registry.TOOL_SCHEMAS.get('grep.search')` is None even
though `grep.search` IS in `_NATIVE_PRIORITY`. `TOOL_SCHEMAS` is built at IMPORT
time from `_CANONICAL_SCHEMAS` + `LEGACY_SCHEMAS` alone, while the catalogue
resolves each name through `tool_spec`, which also falls back to the Matrix
PROMOTED tools (`src/longrun/tools/promoted/*.py` — where grep.search's real schema
lives). `openai_tools()` read the dict directly, so it sent the model
`description="grep.search"` (11 chars), `properties={}` and NO `required`, while
validation enforced `pattern`. The model could not know the one field it had to
send, so every first call failed exit=64.

The fix reads the schema from the catalogue row — the SAME resolver the validator
uses — and carries the row's description. This test pins the INVARIANT rather than
the single tool: for EVERY schema the harness sends natively, properties and
required must equal the catalogue's inputSchema for that name, and no card may ship
a placeholder description. A new provider, or a reader that bypasses the shared
resolver, turns this red instead of silently shipping an empty envelope.

Deterministic: imports the registry only. No server, model or network.
Run: python3 tests/acceptance/09c06c601710_...py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


cards = {t["function"]["name"]: t["function"] for t in R.openai_tools()}
cat = {t["name"]: t for t in R.catalog()}

# ---- A. the reported tool -------------------------------------------------
gs = cards.get(R._wire_tool_name("grep.search"))
check("A1 grep.search is sent to the model", gs is not None, str(len(cards)) + " cards")
if gs:
    p = gs["parameters"]
    check("A2 the model is told `pattern` is REQUIRED",
          list(p.get("required") or []) == ["pattern"], str(p.get("required")))
    check("A3 the full property set is sent, not an empty card",
          set(p.get("properties") or {}) ==
          {"pattern", "path", "glob", "ignore_case", "context", "limit"},
          str(sorted(p.get("properties") or {})))
    check("A4 the description is real text, not the bare tool name",
          len(gs.get("description") or "") > 60 and gs["description"] != "grep.search",
          "%d chars" % len(gs.get("description") or ""))

# ---- B. the invariant across every schema actually sent -------------------
bad = []
for w, f in cards.items():
    n = R.canonical_tool_name(w)
    ps = f["parameters"]
    vs = (cat.get(n) or {}).get("inputSchema") or {}
    if set(ps.get("properties") or {}) != set(vs.get("properties") or {}):
        bad.append(n + ":props")
    if sorted(ps.get("required") or []) != sorted(vs.get("required") or []):
        bad.append(n + ":required")
check("B1 every sent schema matches the catalogue (properties + required)",
      not bad, str(bad[:8]))
check("B2 something was actually sent (the check is not vacuous)",
      len(cards) >= 20, "%d schemas" % len(cards))

# ---- C. the defect CLASS: TOOL_SCHEMAS absent but the validator knows it ---
klass = [n for n, t in cat.items()
         if "__" not in n and t.get("enabled", True)
         and R.TOOL_SCHEMAS.get(n) is None]
check("C1 the defect class is non-empty (28 tools; grep.search among them)",
      "grep.search" in klass, "%d tools" % len(klass))
if klass:
    sent = {t["function"]["name"]: t["function"] for t in R.openai_tools(names=klass)}
    wrong = []
    for n in klass:
        f = sent.get(R._wire_tool_name(n))
        if not f:
            continue                       # not in _NATIVE_PRIORITY: text path only
        vs = cat[n].get("inputSchema") or {}
        if set(f["parameters"].get("properties") or {}) != set(vs.get("properties") or {}):
            wrong.append(n)
    check("C2 every class member that IS sent carries the validator's properties",
          not wrong, str(wrong[:8]))

# ---- D. no placeholder descriptions ---------------------------------------
blank = [R.canonical_tool_name(w) for w, f in cards.items()
         if len(f.get("description") or "") < 12]
check("D1 no sent tool ships an empty/placeholder description", not blank, str(blank[:8]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
