#!/usr/bin/env python3
"""b0ae98c5fa24 — every IN-PROCESS tool provider is visible to the parse path.

Operator-facing symptom (2026-12-08, subjob J100.8): `grep.search` shipped an EMPTY
prompt card (properties={}, no `required`) while the validator enforced `pattern`,
so every first call failed `exit=64`. The card half of that defect was fixed by
`evo/tool-schema-visibility-a91` (the card now resolves through the catalogue).

This test pins the OTHER half, which was still live on the trunk: the same root
cause — a reader testing membership against `TOOL_SCHEMAS` alone — survived in TWO
places on the PARSE path of every model reply, where no card is involved:

  * `agent._known_tool_name` gates the bare-name template dialect
    (`<tool_call>grep.search<arg_key>args</arg_key>*`). Measured before the fix:
    all 28 PROMOTED tools answered False, so a REAL call was bounced as "That was
    not a valid action" and cost a whole model round-trip.
  * `agent._decode_wire_tool` maps the provider wire spelling back to the canonical
    name. `openai_tools` emits `grep__search` (the native API rejects a dot), but the
    dotless form was accepted only when `cand in TOOL_SCHEMAS`, so the exact spelling
    the harness itself sent could not be decoded.

The invariant pinned here: for EVERY tool the harness is willing to send to a model
(any in-process provider — canonical, legacy alias, promoted, Matrix), the name
check says True and its wire form decodes back to itself. A new provider that only
registers its own map turns this red, instead of silently reversing the fix by
shipping a card the parse path then refuses to execute.

Deterministic: imports the registry and the agent helpers only. No server, no model,
no network, no MCP server spawned (the predicate never calls `tool_spec`).

Run: python3 tests/acceptance/b0ae98c5fa24_every_in_process_tool_provider_is_visible_to_the_parse_path_name_check.py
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


from longrun.tools import registry as R            # noqa: E402
from longrun.agent import agent as AG              # noqa: E402

prom = R.promoted_tools()
mtx = R._matrix_tools()

# ---------------------------------------------------------------- the providers
check("A1 the promoted provider is non-empty (the check is not vacuous)",
      len(prom) > 0, "%d promoted tools" % len(prom))
check("A2 grep.search is a PROMOTED tool, absent from TOOL_SCHEMAS",
      "grep.search" in prom and R.TOOL_SCHEMAS.get("grep.search") is None,
      "in_promoted=%s tool_schemas=%r"
      % ("grep.search" in prom, R.TOOL_SCHEMAS.get("grep.search")))

# ------------------------------------------- B: the regression that was measured
check("B1 _known_tool_name accepts grep.search",
      AG._known_tool_name("grep.search") is True)
check("B2 _decode_wire_tool maps the wire form grep__search back",
      AG._decode_wire_tool("grep__search") == "grep.search",
      repr(AG._decode_wire_tool("grep__search")))

# --------------------------------- C: the invariant, over EVERY in-process tool
unknown_prom = sorted(n for n in prom if not AG._known_tool_name(n))
unknown_mtx = sorted(n for n in mtx if not AG._known_tool_name(n))
unknown_can = sorted(n for n in R.TOOL_SCHEMAS if not AG._known_tool_name(n))
check("C1 every PROMOTED tool is known to the parse path",
      not unknown_prom, "%d unknown: %s" % (len(unknown_prom), unknown_prom[:10]))
check("C2 every MATRIX tool is known to the parse path",
      not unknown_mtx, "%d unknown: %s" % (len(unknown_mtx), unknown_mtx[:10]))
check("C3 every CANONICAL tool is known to the parse path",
      not unknown_can, "%d unknown: %s" % (len(unknown_can), unknown_can[:10]))

# Round trip: whatever `openai_tools` can emit must survive decode unchanged.
undecodable = []
for name in list(prom) + list(mtx) + [n for n in R.TOOL_SCHEMAS if "." in n]:
    wire = R._wire_tool_name(name) if hasattr(R, "_wire_tool_name") else name
    if AG._decode_wire_tool(wire) != name:
        undecodable.append((name, wire, AG._decode_wire_tool(wire)))
check("C4 every sent tool survives the wire round trip",
      not undecodable, "%d broken: %s" % (len(undecodable), undecodable[:8]))

# ------------------------------------------ D: the guard did NOT become a hole
check("D1 a hallucinated name is still refused",
      AG._known_tool_name("totally.bogus") is False)
check("D2 a hallucinated wire name is NOT decoded into a real tool",
      AG._decode_wire_tool("totally__bogus") == "totally__bogus",
      repr(AG._decode_wire_tool("totally__bogus")))
check("D3 an empty/None name is refused",
      AG._known_tool_name("") is False and AG._known_tool_name(None) is False)
# An MCP `server__tool` name must never be rewritten to `server.tool`.
check("D4 an MCP-style name is not rewritten into a dotted name",
      AG._decode_wire_tool("pmcp__gateway__invoke") == "pmcp__gateway__invoke"
      and AG._decode_wire_tool("github__get_me") == "github__get_me",
      repr(AG._decode_wire_tool("github__get_me")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
