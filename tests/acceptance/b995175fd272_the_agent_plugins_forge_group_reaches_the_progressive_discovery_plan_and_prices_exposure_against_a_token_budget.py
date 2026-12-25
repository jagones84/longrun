#!/usr/bin/env python3
"""b995175fd272 — the agent plugins forge group reaches the progressive discovery plan and prices exposure against a token budget

Source: reopen condition `S-3` (2026-12-25 harness-frontier closure) plus the
`Agent Plugins 1.0 / MCP progressive discovery` row. `interop/agent_plugins.py`
already built the metadata-first plan (`discovery_plan`), but the reopen asked
for a *reachable measurement* of what deferred exposure moves — at equal visible
behaviour — before any runtime change. `exposure_plan` adds only that number:
the JSON bytes of the metadata-only prompt, the JSON bytes if every schema went
in full, the saving between them, a conservative 4-bytes/token estimate and an
optional budget verdict. No egress, no runtime change; the runtime still ships a
bounded core (`agent/agent.py`), and `core/market_plugins.py` owns the live path.

This pin fixes the contract:

  1. the group reaches `validate`, `mcp`, `plan` and `exposure` through forge;
  2. `discovery_plan` carries metadata for every tool and full schema only for
     the `defer`-listed ones;
  3. `exposure_plan` is that plan plus its byte price (metadata vs full);
  4. `saving_bytes` is exactly `full_bytes - metadata_bytes`;
  5. `prompt_tokens_est` is the documented 4-bytes/token floor;
  6. a budget yields `within-budget`/`over-budget` and names the breach;
  7. no tools is flagged, never a silent green;
  8. the handler is a round group `cmd_harness` will list.

Anti-vacuity: an empty tool list and a lone deferred tool are both exercised.

Deterministic: no server, no model, no network, no egress.
Run: python3 tests/acceptance/b995175fd272_the_agent_plugins_forge_group_reaches_the_progressive_discovery_plan_and_prices_exposure_against_a_token_budget.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1294-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import agent_plugins as AP  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


TOOLS = [
    {"name": "read", "description": "Read a file",
     "schema": {"type": "object", "properties": {"path": {"type": "string"}}}},
    {"name": "write", "description": "Write a file",
     "schema": {"type": "object", "properties": {"path": {"type": "string"}}}},
]

# ---- 0. anti-vacuity --------------------------------------------------------
empty = AP.exposure_plan([])
check("self-test: an empty tool list is flagged, not scored",
      empty["prompt_tools"] == 0
      and any(f["kind"] == "no-tools" for f in empty["findings"]), empty)
lone = AP.discovery_plan([{"name": "read", "schema": {}}], defer=["read"])
check("self-test: a lone deferred tool yields one metadata entry and one schema",
      lone["prompt_tools"] == 1 and lone["full_schemas"] == 1, lone)

# ---- 1. FORMAT --------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(AP.FORMAT, str) and AP.FORMAT.strip() != "")

# ---- 2. discovery_plan: metadata first, schema only on demand ---------------
plan = AP.discovery_plan(TOOLS, defer=["write"], cache_ttl_ms=60000)
check("discovery_plan carries metadata for every tool",
      plan["prompt_tools"] == 2 and len(plan["metadata"]) == 2
      and plan["format"] == AP.FORMAT, plan)
check("the deferred tool is marked deferred, the other is not",
      [m["deferred"] for m in plan["metadata"]] == [False, True], plan["metadata"])
check("a full schema ships only for the deferred tool",
      plan["full_schemas"] == 1 and plan["deferred"][0]["name"] == "write", plan)
check("the cache scope is tools/list with the ttl echoed",
      plan["cache"]["cacheScope"] == "tools/list"
      and plan["cache"]["ttlMs"] == 60000, plan["cache"])

# ---- 3. exposure_plan: the same plan, priced --------------------------------
exp = AP.exposure_plan(TOOLS, defer=["write"], cache_ttl_ms=60000,
                       budget_tokens=100000)
check("exposure_plan reuses the plan's tool and schema counts",
      exp["prompt_tools"] == plan["prompt_tools"]
      and exp["full_schemas"] == plan["full_schemas"], exp)
check("exposure_plan reports positive byte sizes for both arms",
      exp["metadata_bytes"] > 0 and exp["full_bytes"] > 0, exp)
check("saving_bytes is exactly full_bytes minus metadata_bytes",
      exp["saving_bytes"] == exp["full_bytes"] - exp["metadata_bytes"], exp)
check("prompt_tokens_est is the documented 4-bytes/token floor",
      exp["prompt_tokens_est"] == exp["metadata_bytes"] // 4, exp)
check("exposure_plan carries the module FORMAT", exp["format"] == AP.FORMAT)

# ---- 4. the budget verdict --------------------------------------------------
check("a generous budget is within-budget with no findings",
      exp["verdict"] == "within-budget" and exp["findings"] == [], exp)
tight = AP.exposure_plan(TOOLS, defer=["write"], budget_tokens=0)
check("a zero budget is over-budget",
      tight["verdict"] == "over-budget", tight)
check("an over-budget verdict names the breach",
      any(f["kind"] == "prompt-over-budget" for f in tight["findings"]),
      tight["findings"])
unbudgeted = AP.exposure_plan(TOOLS)
check("no budget leaves the verdict unbudgeted, never a false green",
      unbudgeted["verdict"] == "unbudgeted", unbudgeted)
_src = open(AP.__file__, encoding="utf-8").read()
check("the module imports no network/egress machinery (no egress)",
      not any(tok in _src for tok in ("import socket", "import subprocess",
                                      "import urllib", "urllib.request",
                                      "urlopen", "import http.client")))

# ---- 5. the CLI route exists and is a round group ---------------------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes an agent-plugins group", "agent-plugins" in sub.choices)
ap_cmd = (sub.choices["agent-plugins"].get_default("fn")
          if "agent-plugins" in sub.choices else None)
check("the agent-plugins handler is a round group `cmd_harness` will list",
      ap_cmd is not None
      and (getattr(ap_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["agent-plugins"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches validate/mcp/plan/exposure",
      {"validate", "mcp", "plan", "exposure"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
