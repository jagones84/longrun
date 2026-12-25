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

Status (2026-12-25): reachable — `python3 forge.py agent-plugins
validate|mcp|plan|exposure FILE.json` reads it (report-only, CLI-only), and
`exposure_plan` prices what progressive exposure saves at equal visible
behaviour. The runtime still does NOT consume progressive disclosure (it ships
a bounded core + one offered schema, `agent/agent.py`); `core/market_plugins.py`
(the installer) owns the live path. Wiring the runtime is a separate evolve,
gated on that measurement.
"""

from __future__ import annotations

import json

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
    for entry in _mcp_entries(m):
        verdict = validate_mcp_entry(entry)
        for err in verdict["errors"]:
            errors.append("plugin.json: %s" % err)
    # Presence, not truthiness: an explicit `skills: []` still declares
    # the skills surface and is not an empty wrapper.
    if not any(k in m for k in ("skills", "mcp", "mcp_servers", "mcp.json")):
        warnings.append("plugin carries neither skills/ nor mcp.json (empty wrapper)")
    return {"format": FORMAT, "ok": not errors, "errors": errors,
            "warnings": warnings, "name": name}


def _mcp_entries(m):
    """Collect MCP server entries from a manifest's mcp surfaces.

    Shapes: `mcp`/`mcp_servers` as a list of entries or a name->entry
    object; `mcp.json` as an object holding `mcpServers` (name->entry),
    a name->entry map, or a single entry. A dict entry without `name`
    inherits its key. Pure.
    """
    out = []

    def _take(entry, key=None):
        if isinstance(entry, dict):
            e = dict(entry)
            if key and not str(e.get("name") or "").strip():
                e["name"] = key
            out.append(e)

    for key in ("mcp", "mcp_servers"):
        v = m.get(key)
        if isinstance(v, list):
            for e in v:
                _take(e)
        elif isinstance(v, dict):
            for name, e in v.items():
                _take(e, name)
    v = m.get("mcp.json")
    if isinstance(v, dict):
        servers = v.get("mcpServers")
        if isinstance(servers, dict):
            for name, e in servers.items():
                _take(e, name)
        elif "type" in v or "name" in v:
            _take(v)
        else:
            for name, e in v.items():
                _take(e, name)
    return out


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


def _encode(value):
    """The UTF-8 byte length of `value` as compact JSON. Pure."""
    try:
        text = json.dumps(value, separators=(",", ":"), ensure_ascii=False,
                          sort_keys=True)
    except (TypeError, ValueError):
        text = json.dumps(str(value), ensure_ascii=False)
    return len(text.encode("utf-8"))


def exposure_plan(tools=None, defer=None, cache_ttl_ms=None, budget_tokens=None):
    """`discovery_plan` priced: the metadata-only prompt vs every schema in full.

    Reopen condition `S-3` (2026-12-25) asked for a *reachable measurement* of
    what progressive/deferred exposure moves, at equal visible behaviour, before
    any runtime change. This wraps `discovery_plan` — the same metadata-first
    payload the runtime would send — and adds only the measurement: the JSON
    bytes of the metadata-only prompt, the JSON bytes if every schema were sent
    in full, the `saving_bytes` between them, a conservative 4-bytes/token
    estimate, and — when `budget_tokens` is given — a verdict. It performs no
    egress and changes no exposure: a caller reads the number, the runtime is
    untouched. Pure.
    """
    plan = discovery_plan(tools, defer, cache_ttl_ms)
    items = [t for t in (tools or [])
             if isinstance(t, dict) and str(t.get("name") or "").strip()]
    metadata_bytes = _encode(plan["metadata"])
    full_bytes = _encode([
        {"name": str(t.get("name") or "").strip(),
         "description": str(t.get("description") or "")[:512],
         "schema": t.get("schema") or {}} for t in items])
    saving = full_bytes - metadata_bytes
    # A 4-bytes/token floor only: enough to compare two arms, never a token claim.
    tokens = metadata_bytes // 4
    findings = []
    verdict = "unbudgeted"
    if budget_tokens is not None:
        try:
            budget = int(budget_tokens)
        except (TypeError, ValueError):
            budget = 0
        verdict = "within-budget" if tokens <= budget else "over-budget"
        if verdict == "over-budget":
            findings.append({"kind": "prompt-over-budget", "why":
                             "metadata-only prompt ~%d tokens exceeds the %d budget"
                             % (tokens, budget)})
    if not items:
        findings.append({"kind": "no-tools",
                         "why": "an exposure plan needs at least one tool"})
    return {"format": FORMAT, "prompt_tools": plan["prompt_tools"],
            "full_schemas": plan["full_schemas"],
            "metadata_bytes": metadata_bytes, "full_bytes": full_bytes,
            "saving_bytes": saving, "prompt_tokens_est": tokens,
            "budget_tokens": budget_tokens, "verdict": verdict,
            "findings": findings}
