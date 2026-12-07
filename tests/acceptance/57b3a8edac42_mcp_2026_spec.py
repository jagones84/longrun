#!/usr/bin/env python3
"""57b3a8edac42 — the MCP 2026-07-28 stateless revision, added beside the 2025 path.

The 2026-07-28 revision of MCP is stateless: no `initialize` handshake, no
`Mcp-Session-Id`, the version and client identity ride on every request in
`params._meta`, and list responses carry a cache hint. Longrun ADDS it: the
server offers it only when a client asks, the client still initializes with
2025-06-18 (so a 2025 server is untouched), and a request that names no version
is answered as the default — never rejected.

Deterministic: no model, no server, no network (a stub transport captures the
wire message). Run: python3 tests/acceptance/57b3a8edac42_mcp_2026_spec.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1529-")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import mcp, mcp_client, mcp_codemode  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _init(params):
    resp = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": params}, None)
    return (resp or {}).get("result", {}) or {}


def _tools(msg):
    resp = mcp.handle(msg, None)
    res = (resp or {}).get("result", {}) or {}
    return [t["name"] for t in res.get("tools", [])], res


# ---- A. version negotiation (server) --------------------------------------
check("A1 LATEST_PROTOCOL is 2026-07-28", mcp.LATEST_PROTOCOL == "2026-07-28",
      mcp.LATEST_PROTOCOL)
check("A2 2026-07-28 is offered", "2026-07-28" in mcp.SUPPORTED_PROTOCOLS,
      mcp.SUPPORTED_PROTOCOLS)
check("A3 the 2025 versions are still offered (no substitution)",
      {"2025-06-18", "2025-03-26", "2024-11-05"} <= set(mcp.SUPPORTED_PROTOCOLS),
      mcp.SUPPORTED_PROTOCOLS)
check("A4 a 2026-07-28 client is echoed",
      _init({"protocolVersion": "2026-07-28"}).get("protocolVersion") == "2026-07-28")
check("A5 a 2025-06-18 client is still echoed (no regression)",
      _init({"protocolVersion": "2025-06-18"}).get("protocolVersion") == "2025-06-18")
check("A6 no version -> the default",
      _init({}).get("protocolVersion") == mcp.PROTOCOL_VERSION)
check("A7 an unknown version -> the default, never refused",
      _init({"protocolVersion": "1999-01-01"}).get("protocolVersion") == mcp.PROTOCOL_VERSION)
check("A8 the version may ride in params._meta (2026 stateless)",
      _init({"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}
            ).get("protocolVersion") == "2026-07-28")
check("A9 _request_protocol reads _meta and falls back to the default",
      mcp._request_protocol({"params": {"_meta": {
          "io.modelcontextprotocol/protocolVersion": "2026-07-28"}}}) == "2026-07-28"
      and mcp._request_protocol({}) == mcp.PROTOCOL_VERSION)

# ---- B. stateless request, cache hint, deterministic order ----------------
meta26 = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}
names, res = _tools({"jsonrpc": "2.0", "id": 2, "method": "tools/list",
                     "params": meta26})
check("B1 a stateless tools/list with no prior initialize answers",
      isinstance(names, list) and bool(names), len(names))
check("B2 the list carries the cache hint ttlMs",
      res.get("ttlMs") == mcp.LIST_TTL_MS and mcp.LIST_TTL_MS >= 0,
      res.get("ttlMs"))
check("B3 the hint is an int and non-negative", isinstance(mcp.LIST_TTL_MS, int)
      and mcp.LIST_TTL_MS >= 0, mcp.LIST_TTL_MS)
names2, _ = _tools({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
check("B4 the catalog order is deterministic (two calls agree)", names == names2)
_expected = [t["name"] for t in mcp.MCP_TOOLS
             if mcp_codemode.keep_tool(t.get("name", ""), mcp_codemode.current_mode())]
check("B5 the order is the fixed source order (matrix extras may append)",
      names[:len(_expected)] == _expected, names[:4])
check("B6 a 2025 client still gets the same tools + hint",
      _tools({"jsonrpc": "2.0", "id": 4, "method": "tools/list",
              "params": {"_meta": {"io.modelcontextprotocol/protocolVersion":
                                   "2025-06-18"}}})[0] == names)

# ---- C. client speaks 2026 only after the server negotiates it ------------
check("C1 the client offers 2026-07-28", "2026-07-28" in mcp_client.SUPPORTED_PROTOCOLS
      and mcp_client.LATEST_PROTOCOL == "2026-07-28", mcp_client.SUPPORTED_PROTOCOLS)
check("C2 the client still initializes with 2025-06-18 by default",
      mcp_client.PROTOCOL_VERSION == "2025-06-18", mcp_client.PROTOCOL_VERSION)


def _sent(session):
    seen = {}
    session._http_base = "http://stub.invalid"
    session._http_call = lambda req, timeout=20: (seen.update(req=req)
                                                  or {"result": {"tools": []}})
    session._send_raw({"method": "tools/list"})
    return seen.get("req") or {}


s2026 = mcp_client.MCPSession("t26", {})
s2026._server_protocol = mcp_client.LATEST_PROTOCOL
req = _sent(s2026)
m = ((req.get("params") or {}).get("_meta") or {})
check("C3 after a 2026 handshake the request carries params._meta",
      m.get("io.modelcontextprotocol/protocolVersion") == "2026-07-28", m)
check("C4 _meta also carries clientInfo",
      (m.get("io.modelcontextprotocol/clientInfo") or {}).get("name") == "longrun", m)

s2025 = mcp_client.MCPSession("t25", {})
s2025._server_protocol = "2025-06-18"
req25 = _sent(s2025)
check("C5 a 2025 server sees NO _meta (unchanged bytes)",
      "_meta" not in (req25.get("params") or {}), req25.get("params"))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
