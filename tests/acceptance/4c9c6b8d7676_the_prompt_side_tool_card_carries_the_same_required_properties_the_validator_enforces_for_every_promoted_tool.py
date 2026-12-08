#!/usr/bin/env python3
"""4c9c6b8d7676 — the prompt-side tool card carries the same required properties the validator enforces, for every promoted tool

WHY: measured 2026-12-08 (A76). `registry.openai_tools()` — the cards sent to every
model as native `tools=` — read ONLY `TOOL_SCHEMAS`, which `_build_canonical_schemas()`
fills from `LEGACY_SCHEMAS`. A PROMOTED tool (`src/longrun/tools/promoted/*.py`) is in
neither, so 26 of the 28 promoted tools shipped an EMPTY card (properties={}, no
required) while the validator (`diag.tools_report`, which DOES resolve the promoted
map) enforced their real contract. `grep.search` advertised zero parameters yet
required `pattern`: every first call failed exit=64. `tool_spec()` already resolved
the full chain; the card path did not. This pin holds the two views together.

Run: python3 tests/acceptance/4c9c6b8d7676_the_prompt_side_tool_card_carries_the_same_required_properties_the_validator_enforces_for_every_promoted_tool.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def main():
    from longrun.tools import registry, diag

    promoted = registry._promoted_tools()
    check("A0 the promoted tool map is non-empty (the seam this pin reads)",
          bool(promoted), "promoted=%d" % len(promoted))

    cards = {registry.canonical_tool_name(c["function"]["name"]): c["function"]
             for c in registry.openai_tools()}
    check("A1 openai_tools() returns cards", bool(cards), "cards=%d" % len(cards))

    # THE REGRESSION THIS PINS: every promoted tool whose validator knows required
    # arguments must advertise them on the prompt side too.
    missing_required = []
    missing_props = []
    for name in sorted(promoted):
        card = cards.get(name)
        if card is None:
            continue                      # not offered natively: the text path serves it
        params = card.get("parameters") or {}
        card_props = set((params.get("properties") or {}))
        card_req = set(params.get("required") or [])
        rep = (diag.tools_report(tool=name) or {}).get("tool") or {}
        val_props = set(rep.get("properties") or {})
        val_req = set(rep.get("required") or [])
        if val_req and not val_req.issubset(card_req):
            missing_required.append((name, sorted(val_req), sorted(card_req)))
        if val_props and not card_props:
            missing_props.append((name, sorted(val_props)))

    check("B1 every promoted tool card lists the validator's REQUIRED arguments",
          not missing_required, missing_required)
    check("B2 no promoted tool card is EMPTY while the validator knows properties",
          not missing_props, missing_props)

    # grep.search is the tool the operator reported: pin it by name, with its own
    # contract, so a regression names the exact field instead of a count.
    grep = cards.get("grep.search")
    check("C1 grep.search is offered as a native card", bool(grep))
    if grep:
        params = grep.get("parameters") or {}
        props = params.get("properties") or {}
        req = params.get("required") or []
        check("C2 grep.search advertises `pattern` as a property", "pattern" in props)
        check("C3 grep.search advertises `pattern` as REQUIRED", "pattern" in req)
        check("C4 grep.search describes itself (a card must not be a bare name)",
              len(str(grep.get("description") or "")) > 20,
              str(grep.get("description") or "")[:60])

    # THE SECOND SURFACE: the DISCOVERY index (`self.tools` with no args) is where a
    # model is told a tool EXISTS. An alphabetical cap dropped the core `grep.search`
    # at 246 names, so the index could not name it at all. The head is now the
    # registry's own _NATIVE_PRIORITY order; pin that the core tools survive the cap.
    idx = diag.tools_report()
    idx_tools = idx.get("tools") or {}
    dropped = [n for n in registry._NATIVE_PRIORITY if n not in idx_tools]
    check("E1 every CORE tool is named by the discovery index (not lost to the cap)",
          not dropped, dropped)
    grep_idx = idx_tools.get("grep.search") or {}
    check("E2 the index entry for grep.search names `pattern` as REQUIRED",
          grep_idx.get("required") == ["pattern"], grep_idx)

    # The class-level invariant: for EVERY card sent, properties never shrink below
    # what the validator enforces. This is what makes the fix source-wide, not a
    # one-tool patch.
    shrink = []
    for name, card in cards.items():
        params = card.get("parameters") or {}
        card_props = set((params.get("properties") or {}))
        card_req = set(params.get("required") or [])
        rep = (diag.tools_report(tool=name) or {}).get("tool") or {}
        val_props = set(rep.get("properties") or {})
        val_req = set(rep.get("required") or [])
        if len(card_props) < len(val_props) or (val_req and not val_req.issubset(card_req)):
            shrink.append(name)
    check("D1 NO card shrinks below the validator's contract", not shrink, shrink)

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
