#!/usr/bin/env python3
"""6c28ee1d9dc3 — the mcp server card checker builds, validates and confirms pre-connection discovery of a hosted mcp server

Source: Model Context Protocol 2026-07-28 revision (stateless core; cacheable
list results carrying `ttlMs` / `cacheScope`) plus the server-card discovery
proposal SEP-2127 (`/.well-known/mcp/server-card.json`) and the MCP Apps
extension (`io.modelcontextprotocol/ui`), searched for the 2026-12-29
auto-scheduled harness update. Longrun already speaks MCP (`interop/mcp.py`,
`mcp_client.py`, `mcp_server.py`) and phases tool exposure
(`interop/agent_plugins.py`), but no module lets a HOSTED server advertise itself
BEFORE a client connects. `interop/mcp_server_card.py` is the pure, report-only
half, reached through `python3 forge.py mcp-server-card <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `build_card` yields name / protocolVersion / transports / tools and lifts
     the App-extension UI tools out of `_meta.ui.resourceUri`;
  3. `validate_card` is `invalid` on a missing field / unknown transport and
     `ok` on a well-formed card, and NEVER trusts a card carrying a secret;
  4. `discovery_match` is `match` only when what the card advertised equals what
     `initialize` returned, and names the drift otherwise;
  5. an empty card is never a silent green;
  6. `advise` maps a server profile onto the discovery it lacks;
  7. the CLI group exists and reaches build/validate/match/advise.

Anti-vacuity: an empty card and a secret-bearing card are both exercised.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/6c28ee1d9dc3_the_mcp_server_card_checker_builds_validates_and_confirms_pre_connection_discovery_of_a_hosted_mcp_server.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-193-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import mcp_server_card as SC  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


META = {"name": "longrun", "protocolVersion": "2026-07-28",
        "transports": [{"type": "streamable-http", "url": "http://127.0.0.1:8790/mcp"}],
        "capabilities": {"tools": {}}, "ttlMs": 60000, "cacheScope": "public"}
TOOLS = [
    {"name": "read_file"},
    {"name": "ui_card", "_meta": {"ui": {"resourceUri": "ui://views/card.html"}}},
]

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: an empty card is invalid, never a silent green",
      SC.validate_card({})["verdict"] == "invalid")
check("self-test: a card carrying a secret is invalid",
      SC.validate_card({"card": {"name": "x", "protocolVersion": "2026-07-28",
                                 "transports": [{"type": "stdio"}],
                                 "api_key": "leak"}})["verdict"] == "invalid")

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(SC.FORMAT, str) and SC.FORMAT.strip() != "")
built = SC.build_card(META, TOOLS)
check("build_card carries the server metadata and the tool names",
      built["card"]["name"] == "longrun"
      and built["card"]["protocolVersion"] == "2026-07-28"
      and built["card"]["tools"] == ["read_file", "ui_card"]
      and built["format"] == SC.FORMAT, built)
check("build_card lifts the MCP App UI tool out of _meta.ui.resourceUri",
      built["uiTools"] == [{"name": "ui_card", "resourceUri": "ui://views/card.html"}],
      built["uiTools"])
check("build_card echoes the 2026-07-28 cache hints",
      built["card"]["ttlMs"] == 60000 and built["card"]["cacheScope"] == "public")
check("the discovery path is the well-known server-card location",
      built["card"]["serverCardPath"] == "/.well-known/mcp/server-card.json")

# ---- 2. validate ------------------------------------------------------------
ok = SC.validate_card(built)
check("a well-formed card validates ok",
      ok["verdict"] == "ok" and ok["findings"] == [], ok)
check("validate carries the module FORMAT", ok["format"] == SC.FORMAT)
unknown = SC.validate_card({"card": {"name": "x", "protocolVersion": "1999-01-01",
                                     "transports": [{"type": "carrier-pigeon"}]}})
check("an unknown protocol version or transport is named",
      any(f["kind"] == "unknown-protocol-version" for f in unknown["findings"])
      and any(f["kind"] == "unknown-transport" for f in unknown["findings"]), unknown)

# ---- 3. discovery match -----------------------------------------------------
m = SC.discovery_match({"card": {"capabilities": {"tools": {}, "prompts": {}},
                                 "tools": ["read_file", "write"]}},
                       {"tools": {"list": [{"name": "read_file"}]}})
check("a card advertising more than initialize returned is drift",
      m["match"] is False and m["missing_capabilities"] == ["prompts"]
      and m["missing_tools"] == ["write"] and m["verdict"] == "drift", m)
match = SC.discovery_match({"card": {"capabilities": {"tools": {}}, "tools": ["read_file"]}},
                           {"tools": {"list": [{"name": "read_file"}]}})
check("a card that matches initialize is a match",
      match["match"] is True and match["format"] == SC.FORMAT, match)

# ---- 4. advise --------------------------------------------------------------
gaps = SC.advise({})
check("an undiscoverable server is told what it lacks",
      any(f["kind"] == "no-discovery-endpoint" for f in gaps["findings"]), gaps)
ready = SC.advise({"serves_well_known": True, "states_protocol_version": True,
                   "typed_transports": True, "public_no_secret": True,
                   "cache_hints": True})
check("a discovery-ready server has no gaps",
      ready["findings"] == [] and ready["format"] == SC.FORMAT, ready)

# ---- 5. the CLI route exists and is a round group ---------------------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes an mcp-server-card group", "mcp-server-card" in sub.choices)
sc_cmd = (sub.choices["mcp-server-card"].get_default("fn")
          if "mcp-server-card" in sub.choices else None)
check("the mcp-server-card handler is a round group `harness` will list",
      sc_cmd is not None
      and (getattr(sc_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["mcp-server-card"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches build/validate/match/advise",
      {"build", "validate", "match", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
