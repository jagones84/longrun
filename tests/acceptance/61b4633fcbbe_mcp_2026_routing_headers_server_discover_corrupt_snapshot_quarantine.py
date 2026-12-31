#!/usr/bin/env python3
"""61b4633fcbbe — MCP 2026-07-28 routing headers + server/discover + corrupt quarantine.

From the 2026-12-30 harness sweep (Microsoft Agent Framework Dec 2026):
- Streamable-HTTP MCP 2026-07-28 requests MUST carry Mcp-Method / Mcp-Name
  headers so gateways can route/meter without reading the body. Longrun's
  client added params._meta but never the headers; a strict 2026 server can
  reject the call. Headers are added ONLY after the server negotiated
  2026-07-28 (a 2025 server sees unchanged bytes).
- Servers MUST implement server/discover (stateless capability discovery).
  Longrun's server returned method-not-found for it.
- Corrupt session snapshots are quarantined under bounded filenames instead
  of being silently served as defaults / re-read forever: read_json moves a
  present-but-unparseable file aside ONCE (<path>.corrupt-<ts>) and then
  serves the default (or heals from .bak when one exists).

Deterministic: no model, no network (stub transport captures headers).
Run: python3 tests/acceptance/61b4633fcbbe_mcp_2026_routing_headers_server_discover_corrupt_snapshot_quarantine.py
"""

import glob
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-sweep1230-")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import mcp, mcp_client  # noqa: E402
from longrun.util import fswrite  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A. client routing headers (only after a 2026 negotiation) -----------
def _headers_for(session, obj):
    seen = {}
    session._http_base = "http://stub.invalid"

    def fake_http(req, timeout=20):
        seen["req"] = req
        return {"result": {"tools": []}}

    session._http_call = fake_http
    session._send_raw(obj)
    return seen.get("req") or {}


def _header_map(req):
    # _http_call builds the real Header dict internally; capture via a patched
    # urllib.request.Request instead — simpler: inspect what _http_call sends.
    return req


# Capture headers by monkeypatching urllib.request.Request used inside _http_call.
import urllib.request as _ureq  # noqa: E402

_captured = {}


class _FakeResp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    headers = {"Content-Type": "application/json"}

    def read(self):
        return b'{"result": {"tools": []}}'


_real_urlopen = _ureq.urlopen


def _fake_urlopen(req, timeout=None):
    _captured["headers"] = dict(req.header_items())
    _captured["body"] = json.loads(req.data.decode("utf-8"))
    return _FakeResp()


def _send_over_http(session, obj):
    _captured.clear()
    session._http_base = "http://stub.invalid"
    session._http_headers = {"Accept": "application/json"}
    session._http_session_id = None
    _ureq.urlopen = _fake_urlopen
    try:
        session._send_raw(obj)
    finally:
        _ureq.urlopen = _real_urlopen
    return _captured


s26 = mcp_client.MCPSession("t26h", {})
s26._server_protocol = mcp_client.LATEST_PROTOCOL
cap = _send_over_http(s26, {"method": "tools/call",
                            "params": {"name": "longrun_status", "arguments": {}}})
h = {k.lower(): v for k, v in (cap.get("headers") or {}).items()}
check("A1 2026 tools/call carries Mcp-Method header",
      h.get("mcp-method") == "tools/call", h)
check("A2 2026 tools/call carries Mcp-Name header (tool name)",
      h.get("mcp-name") == "longrun_status", h)

cap2 = _send_over_http(s26, {"method": "tools/list"})
h2 = {k.lower(): v for k, v in (cap2.get("headers") or {}).items()}
check("A3 2026 tools/list carries Mcp-Method, no Mcp-Name",
      h2.get("mcp-method") == "tools/list" and "mcp-name" not in h2, h2)

s25 = mcp_client.MCPSession("t25h", {})
s25._server_protocol = "2025-06-18"
cap3 = _send_over_http(s25, {"method": "tools/call",
                             "params": {"name": "longrun_status", "arguments": {}}})
h3 = {k.lower(): v for k, v in (cap3.get("headers") or {}).items()}
check("A4 a 2025 server sees NO routing headers (unchanged bytes)",
      "mcp-method" not in h3 and "mcp-name" not in h3, h3)

# ---- B. server/discover ---------------------------------------------------
resp = mcp.handle({"jsonrpc": "2.0", "id": 9, "method": "server/discover",
                   "params": {"_meta": {
                       "io.modelcontextprotocol/protocolVersion": "2026-07-28"}}}, None)
res = (resp or {}).get("result") or {}
check("B1 server/discover answers (not method-not-found)",
      (resp or {}).get("error") is None and bool(res), resp)
check("B2 discover names the server + a supported protocol",
      (res.get("serverInfo") or {}).get("name") == "longrun"
      and "2026-07-28" in str(res.get("protocolVersion") or res.get("protocolVersions") or ""),
      res)
check("B3 discover advertises tools capability",
      "tools" in (res.get("capabilities") or {}), res.get("capabilities"))

# ---- C. corrupt snapshot quarantine --------------------------------------
d = tempfile.mkdtemp(prefix="sf-corrupt-")
p = os.path.join(d, "snap.json")
with open(p, "w", encoding="utf-8") as f:
    f.write("{not json!!")
out = fswrite.read_json(p, {"fallback": 1})
check("C1 a corrupt file serves the default (no raise)", out == {"fallback": 1}, out)
quar = glob.glob(p + ".corrupt-*")
check("C2 the corrupt file is quarantined aside exactly once", len(quar) == 1, quar)
check("C3 the live path no longer holds the corrupt bytes",
      not os.path.exists(p) or open(p, encoding="utf-8").read() != "{not json!!", p)
if quar:
    check("C4 quarantine preserves the corrupt bytes for forensics",
          open(quar[0], encoding="utf-8").read() == "{not json!!", quar[0])
# second read: no new quarantine, still default
out2 = fswrite.read_json(p, {"fallback": 1})
check("C5 a second read does not re-quarantine",
      out2 == {"fallback": 1} and len(glob.glob(p + ".corrupt-*")) == 1,
      glob.glob(p + ".corrupt-*"))

good = os.path.join(d, "good.json")
with open(good, "w", encoding="utf-8") as f:
    json.dump({"ok": True}, f)
check("C6 a valid file reads normally and is not quarantined",
      fswrite.read_json(good, None) == {"ok": True}
      and not glob.glob(good + ".corrupt-*"), good)

missing = os.path.join(d, "missing.json")
check("C7 a missing file serves the default, no quarantine",
      fswrite.read_json(missing, {"x": 2}) == {"x": 2}
      and not glob.glob(missing + ".corrupt-*"), missing)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
