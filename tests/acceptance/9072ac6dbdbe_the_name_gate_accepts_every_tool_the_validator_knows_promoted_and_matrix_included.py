"""Acceptance: the NAME GATE must accept every tool the VALIDATOR knows.

Defect this pins (measured 2026-12-08 on Experimental-Refactor b2ddc7b7):
`agent.agent._known_tool_name` decided whether a name parsed out of the model's
textual markup is a real tool by testing `name in registry.TOOL_SCHEMAS` — a dict
built ONLY from `_CANONICAL_SCHEMAS` + `LEGACY_SCHEMAS`. Every PROMOTED tool lives
in `_promoted_tools()` instead, so 28 tools known to `tool_spec()` (the validator
that actually dispatches) were BOUNCED with "That was not a valid action".

The model was told by its own tool CARD to call `grep.search`, spelled it in JSON,
and the harness refused the name: the same divergence as the empty prompt card
(ce7b71ad436b), one layer further in.

Invariant: for every name in the cheap catalogue (canonical, legacy, promoted,
Matrix) that `tool_spec()` accepts, the gate accepts it too. The NEGATIVE half
matters as much: a word nobody knows must still be refused, or a stray token in the
prose would be executed as a tool.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as agent_mod          # noqa: E402
from longrun.tools import registry as reg             # noqa: E402

checks = []


def check(label, ok, detail=""):
    checks.append((label, bool(ok), detail))


# --- the catalogue the gate must cover: the CHEAP providers only -------------
# `_external_tools()` is deliberately excluded: it probes MCP clients and SPAWNS
# servers, which is exactly why the gate must not resolve through `tool_spec`.
cheap = set(reg.TOOL_SCHEMAS) | set(getattr(reg, "LEGACY_SCHEMAS", {}) or {})
cheap |= set(reg._promoted_tools() or {})
cheap |= set(reg._matrix_tools() or {})
cheap = {n for n in cheap if "__" not in n}   # wire names are decoded, not gated

known = {n for n in cheap if reg.tool_spec(n) is not None}
check("the cheap catalogue is not empty", len(known) > 100, "known=%d" % len(known))

# --- the invariant ----------------------------------------------------------
bounced = sorted(n for n in known if not agent_mod._known_tool_name(n))
check("every tool the validator knows passes the name gate",
      not bounced, "bounced=%d %s" % (len(bounced), bounced[:12]))

# --- the reported defect, pinned by name ------------------------------------
check("grep.search passes the name gate", agent_mod._known_tool_name("grep.search"),
      "the tool card advertises it, so its name may not bounce")
check("grep.search is a PROMOTED tool, absent from TOOL_SCHEMAS",
      "grep.search" not in reg.TOOL_SCHEMAS and bool(reg.tool_spec("grep.search")),
      "this is the divergence the fix closes")

# --- the wire fallback uses the same resolver -------------------------------
check("a wire name decodes back for a promoted tool",
      agent_mod._decode_wire_tool("grep__search") == "grep.search",
      agent_mod._decode_wire_tool("grep__search"))

# --- NEGATIVE half: an unknown word is still refused ------------------------
for bogus in ("totally.bogus", "grep.searc", "graph.nope", ""):
    check("unknown name %r is still refused" % bogus,
          not agent_mod._known_tool_name(bogus), "must be False")

# --- the boundary, BEHAVIOURALLY: the gate must not touch the MCP catalogue ---
# Resolving a name through `tool_spec` builds the external catalogue and SPAWNS
# servers from the parse path (the trap `_known_tool_name` documents). Prove the
# gate never reaches it: make the external probe explode, then gate a promoted name.
_real_external = reg._external_tools


def _boom(*a, **k):
    raise AssertionError("_known_tool_name reached _external_tools (would spawn MCP servers)")


reg._external_tools = _boom
try:
    reached = agent_mod._known_tool_name("grep.search")
    err = None
except AssertionError as exc:
    reached, err = False, str(exc)
finally:
    reg._external_tools = _real_external
check("the gate never probes the external MCP catalogue", err is None and reached,
      err or "grep.search accepted without touching _external_tools")

for label, ok, detail in checks:
    print(("PASS " if ok else "FAIL ") + label + (" :: " + detail if detail else ""))
failed = [c for c in checks if not c[1]]
print("\n%d/%d PASS" % (len(checks) - len(failed), len(checks)))
if failed:
    sys.exit(1)
