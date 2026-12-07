#!/usr/bin/env python3
"""4931646410a9 — the Cloudflare "Code Mode" facade on Longrun's MCP server.

The harness's OWN MCP server (`interop/mcp.py`) used to advertise ~20 named
`longrun_*` tools. It now also offers a code-mode front door — `longrun_search`
(compact ranked stubs, no schema dump) and `longrun_code` (run a short Python
script against a typed SDK bound to the live harness API in the sandbox and
return ONLY its stdout). `LONGRUN_MCP_CODEMODE` = `on` (default; facade + named) |
`only` (just the two) | `off` (named only). Source: Cloudflare "Code Mode" blogs
(2025-09-26, 2026-02-20); arXiv:2611.19123 (gateway shape).

Deterministic: no model, no server, no network (the scripts here print literals).
Run: python3 tests/acceptance/4931646410a9_mcp_codemode_facade.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1472-")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import mcp, mcp_codemode  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _tool_names():
    resp = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, None)
    return [t["name"] for t in (resp or {}).get("result", {}).get("tools", [])]


def _call(name, arguments):
    resp = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}, None)
    return (resp or {}).get("result", {}) or {}


# ---- A. the switch selects the surface ------------------------------------
def _set_mode(value):
    if value is None:
        os.environ.pop("LONGRUN_MCP_CODEMODE", None)
    else:
        os.environ["LONGRUN_MCP_CODEMODE"] = value


_set_mode(None)
names = _tool_names()
check("A1 default mode is 'on'", mcp_codemode.current_mode() == "on", mcp_codemode.current_mode())
check("A2 default: longrun_search is offered", "longrun_search" in names)
check("A3 default: longrun_code is offered", "longrun_code" in names)
check("A4 default: the named tools are still offered",
      "longrun_status" in names and "longrun_chat" in names, len(names))

_set_mode("only")
names = _tool_names()
check("A5 'only' offers exactly the two facade tools",
      sorted(names) == ["longrun_code", "longrun_search"], names)

_set_mode("off")
names = _tool_names()
check("A6 'off' hides both facade tools",
      "longrun_search" not in names and "longrun_code" not in names)
check("A7 'off' keeps the named tools", "longrun_status" in names and "longrun_chat" in names)
_set_mode(None)

check("A8 keep_tool is the one owner of the filter",
      mcp_codemode.keep_tool("longrun_status", "only") is False
      and mcp_codemode.keep_tool("longrun_code", "off") is False
      and mcp_codemode.keep_tool("longrun_code", "on") is True)

# ---- B. longrun_search returns compact stubs, no schema dump ---------------
res = _call("longrun_search", {"query": "status"})
import json as _json  # noqa: E402

try:
    payload = _json.loads(res["content"][0]["text"])
except Exception:  # noqa: BLE001
    payload = {}
rows = payload.get("results") or []
check("B1 search answers a results list", isinstance(rows, list) and bool(rows), payload)
if rows:
    row = rows[0]
    check("B2 a stub carries name/description/required/returns",
          all(k in row for k in ("name", "description", "required", "returns")), row)
    check("B3 the stub is COMPACT (no input schema dumped)",
          "inputSchema" not in row and "properties" not in row, sorted(row))
sdk_names = {r["name"] for r in (mcp_codemode.search("")["results"]) if r.get("kind") == "sdk"}
check("B4 the SDK ops are indexed as stubs",
      {"status", "chat", "plan", "tasks", "turn", "feed", "tools", "approvals", "call"} <= sdk_names,
      sorted(sdk_names))
check("B5 an empty query returns the whole index (SDK ops first)",
      mcp_codemode.search("")["results"][0]["kind"] == "sdk")

# ---- C. longrun_code returns ONLY stdout ----------------------------------
res = _call("longrun_code", {"code": "x = 41\nprint(x + 1)"})
check("C1 a code-mode script runs and returns its stdout",
      res.get("isError") is False and (res["content"][0]["text"] or "").strip() == "42",
      res)
check("C2 only the printed value returns (no catalog in the payload)",
      "longrun_search" not in res["content"][0]["text"]
      and len(res["content"][0]["text"]) < 64, len(res["content"][0]["text"]))

res = _call("longrun_code", {"code": "print(unknown_name_xyz)"})
check("C3 a failing script is reported as an error",
      res.get("isError") is True and "unknown_name_xyz" in res["content"][0]["text"],
      res["content"][0]["text"][:120])

res = _call("longrun_code", {})
check("C4 longrun_code without code is refused",
      res.get("isError") is True and "code" in res["content"][0]["text"].lower())

# ---- D. the SDK prelude binds the typed surface ---------------------------
prelude = mcp_codemode.SDK_PRELUDE
check("D1 the prelude defines every SDK function",
      all(("def %s(" % fn) in prelude
          for fn in ("status", "chat", "plan", "tasks", "turn", "feed", "tools",
                     "approvals", "call")), prelude[:60])
check("D2 the prelude reads the workspace coordinates file",
      "_longrun_mcp.json" in prelude and "Authorization" in prelude)
check("D3 the prelude is silent (no stray print of its own)",
      "print(" not in prelude)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
