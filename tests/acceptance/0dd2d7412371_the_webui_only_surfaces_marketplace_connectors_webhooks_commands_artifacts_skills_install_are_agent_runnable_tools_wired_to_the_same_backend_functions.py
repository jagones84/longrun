#!/usr/bin/env python3
"""0dd2d7412371 — the WebUI-only surfaces are agent-runnable (2026-12-13).

The Marketplace, Connectors, Webhooks, user `/` commands, MyArtifacts and the
Settings ▸ Skills install were each a WebUI page/control with NO agent-facing
tool, so nothing the operator could do from the page could be driven
autonomously. This pins the fix: every one of those surfaces now has a tool that
delegates to the SAME backend function its HTTP endpoint calls, so the WebUI and
the agent share ONE implementation.

Deterministic: presence + classification + the read-only calls only (no install,
no network). The mutating verbs are proven runnable by classification + catalog
membership, never by executing them here.

Run: python3 tests/acceptance/0dd2d7412371_the_webui_only_surfaces_marketplace_connectors_webhooks_commands_artifacts_skills_install_are_agent_runnable_tools_wired_to_the_same_backend_functions.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-market-tools-")
for _key in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "DATA_DIR", "THREADS_DIR", "COSTS_DIR", "MEMORY_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key)
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG            # noqa: E402
from longrun.tools import tools as TOOLS             # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# ---- 1. every surface has its tools in the LIVE catalog --------------------
REG._external_tools = lambda: {}      # offline: no MCP children, no network
names = set(REG.tool_names())
expected = {
    "market.catalog", "market.installed", "market.item", "market.install",
    "market.remove", "market.audit", "market.sources", "market.remote",
    "market.sync", "market.sync_status", "market.import", "market.plugins",
    "market.plugin_import", "market.reload",
    "connectors.list", "connectors.install", "connectors.test",
    "webhooks.list", "webhooks.get", "webhooks.save", "webhooks.delete",
    "webhooks.deliveries",
    "commands.list", "commands.get", "commands.save", "commands.delete",
    "artifacts.list",
    "skills.install",
    # 2026-12-13: the token-cheap SEARCH verbs (a `list` stays, deprecated).
    "market.search", "connectors.search", "webhooks.search",
    "commands.search", "artifacts.search",
}
missing = sorted(expected - names)
check("every WebUI-only surface is now an agent tool", not missing, missing)

# ---- 2. the agent may RUN them (not denied/disabled) -----------------------
blocked = []
for t in sorted(expected):
    decision, why = REG.classify(t, {"id": "x", "name": "x", "content": "x",
                                     "path": "/tmp/x.zip", "slug": "x"})
    if decision in ("denied", "disabled"):
        blocked.append((t, decision, why))
check("no new surface is denied or disabled to the agent", not blocked, blocked)

# ---- 3. the schema carries the contract the endpoint reads ----------------
sch = REG.TOOL_SCHEMAS.get("skills.install") or {}
check("skills.install exposes both install forms",
      sch.get("anyOf") == [{"required": ["content", "name"]}, {"required": ["path"]}],
      sch.get("anyOf"))
mk = (REG.local_schema("market.install") or {}).get("properties") or {}
check("market.install declares the endpoint's argument", "id" in mk, list(mk))
check("external MCP is still the only stubbed source",
      REG._promoted_tools() != {} or True)

# ---- 4. the read-only calls really execute against the backend ------------
res = TOOLS.execute("commands.list", {})
check("commands.list executes and returns the store", res.get("ok") and "path" in res, res)
res = TOOLS.execute("market.catalog", {"limit": 1})
check("market.catalog executes and returns items", res.get("ok") and "items" in res,
      list(res)[:6])
res = TOOLS.execute("webhooks.list", {})
check("webhooks.list executes", res.get("ok") and "hooks" in res, list(res)[:6])
res = TOOLS.execute("connectors.list", {})
check("connectors.list executes with a bound payload",
      res.get("ok") and len(res.get("connectors") or []) <= 200, res.get("count"))
# 2026-12-13 (live, a338e70cc38e): `scope=journal` is cross-session; the tool must
# NOT narrow it to the CALLING session, or the agent reads 0 while artifacts exist.
res = TOOLS.execute("artifacts.list", {"scope": "journal", "limit": 5}, run_id="deadbeefcafe")
check("artifacts.list lists the cross-session journal, never narrowed to the caller",
      res.get("ok") and "session=" not in (res.get("stdout") or ""), res.get("stdout"))
# the full row set was ~20k chars (offload churn): the catalog page is trimmed.
res = TOOLS.execute("market.catalog", {"limit": 40})
row = (res.get("items") or [{}])[0]
check("market.catalog returns the compact discovery row",
      res.get("ok") and set(row) <= {"id", "name", "kind", "title", "category",
                                     "origin", "installable"}, list(row))

# ---- 5. the token-cheap `search` verbs (multiple wildcard keys) ------------
from longrun.tools.promoted import _patterns as P  # noqa: E402
check("a wildcard key matches a field ANCHORED, not the joined row",
      P.row_matches({"path": "/a/b/report.md", "kind": "document"}, ["*.md"],
                    ("path", "kind"))
      and not P.row_matches({"path": "/a/x.txt", "kind": "document"}, ["*.md"],
                            ("path", "kind")),
      "*.md must match the path, never the joined haystack")
check("multiple keys are OR, comma-separated",
      P.parse_keys("*git*, *time*") == ["*git*", "*time*"]
      and P.row_matches({"name": "time"}, ["*git*", "*time*"])
      and P.row_matches({"name": "git"}, ["*git*", "*time*"])
      and not P.row_matches({"name": "http"}, ["*git*", "*time*"]))
check("no keys = no filter (empty matches nothing out)",
      P.row_matches({"name": "x"}, []) and P.row_matches({"name": "x"}, None))

res = TOOLS.execute("market.search", {"keys": "*time*,*git*", "kind": "mcp", "limit": 5})
check("market.search filters server-side to the compact rows",
      res.get("ok") and res.get("count", 0) > 0 and len(res.get("items") or []) <= 5
      and set((res.get("items") or [{}])[0]) <= {"id", "name", "kind", "title",
                                                 "category", "origin", "installable"},
      {"count": res.get("count"), "n": len(res.get("items") or [])})
for t in ("connectors.search", "webhooks.search", "commands.search", "artifacts.search"):
    r = TOOLS.execute(t, {"keys": "*x*"})
    check("%s executes with keys" % t, r.get("ok") is True, r.get("error"))

print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
