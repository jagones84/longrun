#!/usr/bin/env python3
"""Agent Plugins 1.0 packaging + progressive tool discovery. Pure.

Source: Dec-2026 standards map (2026-12-16 round):
- Agent Plugins 1.0.0 (TSC: Amazon, Cursor, Microsoft, OpenAI, Vercel; Google
  joined as maintainer Aug 6, 2026): portable wrapper `plugin.json` (just
  `name`), `skills/`, `mcp.json` (explicit `type`: stdio / Streamable HTTP /
  legacy HTTP+SSE). V1 is package-only — no install/distribution/permission/
  sandbox/provenance/UX. Shipped in Google Agents CLI + Data Agent Kit.
- Agent Skills: directory with `SKILL.md` (YAML `name`+`description`) +
  `scripts/` `references/` `assets/`; progressive disclosure (metadata in
  system prompt -> SKILL.md on trigger -> linked files on demand). Donated to
  AAIF Oct 22, 2026. Distribution via skills.sh, docs at agentskills.io.
- MCP Dec 2026: progressive discovery, `tools/call` result-shape redesign,
  `defer_loading` on-demand tool retrieval (Gemini Nov 19), caching
  `ttlMs`/`cacheScope` SEP-2549, File Uploads WG, Tasks SEP-2663 toward core.
- Interoperable Context letter Dec 7, 2026 (OpenAI/Microsoft/NVIDIA/Notion):
  adopt MCP, AGENTS.md, Agent Skills, Agent Plugins.

Longrun mapping: `core/market_plugins.py` installs trae/claude/openclaw
bundles and `memory/skills.py` keeps the skill index — but neither speaks the
Agent Plugins 1.0 layout (`plugin.json` + `skills/` + `mcp.json` with typed
transports) nor progressive disclosure (metadata first, full schema on
demand) nor `defer_loading`. This module is the pure validation/planning
half; the market installer owns the filesystem. Pure: dicts in, verdicts out;
never raises.
"""

from __future__ import annotations

FORMAT = "longrun-agent-plugins/1"

TRANSPORTS = ("stdio", "streamable-http", "sse-legacy")
REQUIRED_MCP_FIELDS = ("name", "type")


def validate_plugin(manifest=None):
    """Validate an Agent Plugins 1.0 `plugin.json` manifest. Pure.

    V1 requires exactly `name`; `skills/` and `mcp.json` are optional but
    type-checked when present. Returns {"ok", "errors", "warnings"}.
    """
    m = manifest if isinstance(manifest, dict) else {}
    errors, warnings = [], []
    try:
        name = str(m.get("name") or "").strip()
    except Exception:
        name = ""
    if not name:
        errors.append("plugin.json: `name` required")
    for key in ("skills", "mcp_servers", "mcp"):
        if key in m and not isinstance(m.get(key), (list, dict)):
            errors.append("plugin.json: `%s` must be a list/object" % key)
    if "mcp.json" in m and not isinstance(m.get("mcp.json"), dict):
        errors.append("plugin.json: `mcp.json` must be an object")
    if not m.get("skills") and not (m.get("mcp") or m.get("mcp_servers") or m.get("mcp.json")):
        warnings.append("plugin carries neither skills/ nor mcp.json (empty wrapper)")
    return {"format": FORMAT, "ok": not errors, "errors": errors,
            "warnings": warnings, "name": name}


def validate_mcp_entry(entry=None):
    """Validate one `mcp.json` server entry (typed transport). Pure."""
    e = entry if isinstance(entry, dict) else {}
    errors = []
    for f in REQUIRED_MCP_FIELDS:
        if not str(e.get(f) or "").strip():
            errors.append("mcp entry: `%s` required" % f)
    try:
        t = str(e.get("type") or "").strip().lower()
    except Exception:
        t = ""
    if t and t not in TRANSPORTS:
        errors.append("mcp entry: unknown type %r (want %s)" % (t, "/".join(TRANSPORTS)))
    if t == "stdio" and not e.get("command"):
        errors.append("mcp entry: stdio needs `command`")
    if t in ("streamable-http", "sse-legacy") and not e.get("url"):
        errors.append("mcp entry: %s needs `url`" % t)
    return {"format": FORMAT, "ok": not errors, "errors": errors,
            "type": t}


def discovery_plan(tools=None, defer=None, cache_ttl_ms=None):
    """Progressive discovery plan: metadata for every tool now, full schema
    only for the `defer`-listed (on-demand) tools. Pure.

    `tools`: [{name, description, schema}...]. Returns {"metadata": [...],
    "deferred": [...], "cache": {...}} — the prompt carries metadata only.
    """
    try:
        items = list(tools or [])
    except Exception:
        items = []
    try:
        deferred = {str(x).strip() for x in (defer or []) if str(x).strip()}
    except Exception:
        deferred = set()
    metadata, full = [], []
    for t in items:
        if not isinstance(t, dict):
            continue
        name = str(t.get("name") or "").strip()
        if not name:
            continue
        metadata.append({"name": name,
                         "description": str(t.get("description") or "")[:512],
                         "deferred": name in deferred})
        if name in deferred:
            full.append({"name": name, "schema": t.get("schema") or {}})
    try:
        ttl = int(cache_ttl_ms) if cache_ttl_ms is not None else 0
    except Exception:
        ttl = 0
    return {"format": FORMAT, "metadata": metadata, "deferred": full,
            "cache": {"ttlMs": max(0, ttl), "cacheScope": "tools/list"},
            "prompt_tools": len(metadata), "full_schemas": len(full)}
