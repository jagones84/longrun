#!/usr/bin/env python3
"""MCP Server Card — pre-connection discovery for an MCP server (SEP-2127).

Sources: Model Context Protocol 2026-07-28 spec (stateless core, header routing,
cacheable list results with `ttlMs`/`cacheScope`) plus the server-card discovery
proposals SEP-1649 → SEP-2127 (`/.well-known/mcp/server-card.json`), and the MCP
Apps extension (`io.modelcontextprotocol/ui`; a UI tool declares
`_meta.ui.resourceUri` or the OpenAI `_meta."openai/outputTemplate"`). Checked
2026-12-29.

Longrun already speaks MCP (`interop/mcp.py`, `mcp_client.py`, `mcp_server.py`)
and phases tool exposure (`interop/agent_plugins.py`), and signs a peer Agent
Card (`interop/acp.py`). What no module does is let a HOSTED server advertise
itself BEFORE a client connects: a client reads the card, decides whether the
server is relevant, and only then runs `initialize`. Without it every consumer
configures the URL, transport and auth by hand.

Pure: plain dicts in, a verdict out. No network, no server, no clock.

  * `build_card(meta, tools=None)` — a static card from live server metadata.
  * `validate_card(doc)` — the pre-connection invariants, fail-closed on a
    secret leaking into a PUBLIC discovery document.
  * `ui_tools(tools)` — the App-extension tools a client can render.
  * `discovery_match(card, initialize_capabilities)` — the 2026-07-28 confirm
    step: what was advertised must equal what `initialize` returned.
  * `advise(profile)` — map a server profile onto the discovery it lacks.
"""
from __future__ import annotations

FORMAT = "longrun-mcp-server-card/1"
DISCOVERY_PATH = "/.well-known/mcp/server-card.json"
PROTOCOL_VERSIONS = ("2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TRANSPORT_TYPES = ("streamable-http", "stdio", "sse")
CACHE_SCOPES = ("public", "private")
#: a card is served BEFORE auth: any of these keys in it is a leaked secret.
_SECRET_KEYS = ("token", "secret", "password", "api_key", "apikey", "authorization",
                "bearer", "credential", "private_key")


def _name(tool):
    if isinstance(tool, dict):
        return str(tool.get("name") or "").strip()
    return str(tool or "").strip()


def ui_tools(tools):
    """Tools carrying an interactive UI (MCP Apps extension).

    A UI tool declares `_meta.ui.resourceUri` (`ui://…`) or the OpenAI
    `_meta."openai/outputTemplate"`; a client with the extension renders it in a
    sandboxed iframe, one without falls back to the text result.
    """
    out = []
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        meta = t.get("_meta")
        if not isinstance(meta, dict):
            continue
        ui = meta.get("ui") if isinstance(meta.get("ui"), dict) else {}
        uri = ui.get("resourceUri") or meta.get("openai/outputTemplate")
        if isinstance(uri, str) and uri.strip():
            out.append({"name": _name(t), "resourceUri": uri.strip()})
    return out


def build_card(meta, tools=None):
    """A static server card from live server metadata — no connection needed.

    `meta` carries `name`, `protocolVersion` and `transports`; `tools` (optional)
    contributes the advertised tool names, a cache hint (`ttlMs`/`cacheScope`
    from the 2026-07-28 revision) and the App-extension UI tools.
    """
    meta = meta if isinstance(meta, dict) else {}
    card = {
        "name": str(meta.get("name") or "").strip(),
        "protocolVersion": str(meta.get("protocolVersion") or "").strip(),
        "transports": meta.get("transports") if isinstance(meta.get("transports"), list) else [],
        "capabilities": meta.get("capabilities") if isinstance(meta.get("capabilities"), dict) else {},
        "serverCardPath": DISCOVERY_PATH,
    }
    if isinstance(meta.get("description"), str) and meta["description"].strip():
        card["description"] = meta["description"].strip()
    if tools is not None:
        names = [_name(t) for t in tools if _name(t)]
        card["tools"] = names
        if names:
            card["toolCount"] = len(names)
        ui = ui_tools(tools)
        if ui:
            card["uiTools"] = ui
        if isinstance(meta.get("ttlMs"), int) and meta["ttlMs"] >= 0:
            card["ttlMs"] = meta["ttlMs"]
        if meta.get("cacheScope") in CACHE_SCOPES:
            card["cacheScope"] = meta["cacheScope"]
    return {"format": FORMAT, "card": card, "uiTools": ui_tools(tools or [])}


def _leaked_secret(doc):
    """The first secret-looking key reachable in the card, or None."""
    stack = [doc]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for k, v in node.items():
                if str(k).strip().lower() in _SECRET_KEYS:
                    return str(k)
                stack.append(v)
        elif isinstance(node, list):
            stack.extend(node)
    return None


def validate_card(doc):
    """The pre-connection invariants of a server card. Never raises.

    Invalid (a client must not trust it): a missing name / protocolVersion /
    transport, an untyped or unknown transport, or a SECRET inside a document
    meant to be public. Warn (usable but flagged): an unknown protocol version,
    or a malformed cache hint.
    """
    doc = doc if isinstance(doc, dict) else {}
    card = doc.get("card") if isinstance(doc.get("card"), dict) else doc
    findings = []

    def _add(kind, why):
        findings.append({"kind": kind, "why": why})

    name = str(card.get("name") or "").strip()
    if not name:
        _add("missing-name", "a card a client cannot name is not discoverable")
    ver = str(card.get("protocolVersion") or "").strip()
    if not ver:
        _add("missing-protocol-version", "the client cannot negotiate a version the card does not state")
    elif ver not in PROTOCOL_VERSIONS:
        _add("unknown-protocol-version",
             "%r is not a known MCP revision: a client may reject or mis-negotiate" % ver)
    transports = card.get("transports")
    if not isinstance(transports, list) or not transports:
        _add("missing-transports", "a card without a transport cannot be connected to")
    else:
        for i, t in enumerate(transports):
            if not isinstance(t, dict) or not str(t.get("type") or "").strip():
                _add("untyped-transport", "transport #%d carries no type" % i)
            elif str(t["type"]).strip() not in TRANSPORT_TYPES:
                _add("unknown-transport",
                     "transport %r is not one of %s" % (t["type"], ", ".join(TRANSPORT_TYPES)))
    if card.get("ttlMs") is not None and not (isinstance(card.get("ttlMs"), int) and card["ttlMs"] >= 0):
        _add("bad-cache-ttl", "ttlMs must be a non-negative integer (2026-07-28 list caching)")
    if card.get("cacheScope") is not None and card["cacheScope"] not in CACHE_SCOPES:
        _add("bad-cache-scope", "cacheScope must be one of %s" % ", ".join(CACHE_SCOPES))
    leak = _leaked_secret(card)
    if leak:
        _add("secret-in-card",
             "the card is served before auth; %r must never appear in it" % leak)

    invalid = {"missing-name", "missing-protocol-version", "missing-transports",
               "untyped-transport", "unknown-transport", "secret-in-card"}
    if any(f["kind"] in invalid for f in findings):
        verdict = "invalid"
    elif findings:
        verdict = "warn"
    else:
        verdict = "ok"
    return {"format": FORMAT, "verdict": verdict, "name": name,
            "protocolVersion": ver, "findings": findings}


def discovery_match(card, initialize_capabilities):
    """Confirm the 2026-07-28 step: what the card advertised == what initialize returned.

    A card that advertises a tool set the live server does not honour is worse
    than no card (the client cached a lie). Returns the drift, and `match=False`
    the moment any advertised capability is absent at runtime.
    """
    card = card if isinstance(card, dict) else {}
    card = card.get("card") if isinstance(card.get("card"), dict) else card
    got = initialize_capabilities if isinstance(initialize_capabilities, dict) else {}
    adv_caps = card.get("capabilities") if isinstance(card.get("capabilities"), dict) else {}
    adv_tools = set(card.get("tools") or [])
    got_tools = set()
    tools_cap = got.get("tools")
    if isinstance(tools_cap, dict):
        got_tools = {_name(t) for t in (tools_cap.get("list") or []) if _name(t)}
    missing_caps = sorted(k for k in adv_caps if k not in got)
    missing_tools = sorted(adv_tools - got_tools) if got_tools else []
    findings = []
    if missing_caps:
        findings.append({"kind": "capability-drift",
                         "why": "advertised %s but initialize returned neither" % ", ".join(missing_caps)})
    if missing_tools:
        findings.append({"kind": "tool-drift",
                         "why": "card advertises %d tool(s) the live server did not list"
                                % len(missing_tools), "tools": missing_tools})
    return {"format": FORMAT, "match": not findings,
            "missing_capabilities": missing_caps, "missing_tools": missing_tools,
            "verdict": "match" if not findings else "drift", "findings": findings}


def advise(profile):
    """Map a hosted-server profile onto the discovery it lacks. Never raises."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    checks = (
        ("serves_well_known", "no-discovery-endpoint",
         "serve %s so a client can decide relevance before connecting" % DISCOVERY_PATH),
        ("states_protocol_version", "no-version",
         "state a protocolVersion or the client cannot negotiate"),
        ("typed_transports", "untyped-transport",
         "declare typed transports (streamable-http / stdio / sse)"),
        ("public_no_secret", "secret-risk",
         "the card is pre-auth: keep tokens out of it"),
        ("cache_hints", "no-cache-hint",
         "carry ttlMs + cacheScope so list results cache per the 2026-07-28 revision"),
    )
    findings = [{"kind": kind, "why": why}
                for key, kind, why in checks if key not in have]
    return {"format": FORMAT, "findings": findings}
