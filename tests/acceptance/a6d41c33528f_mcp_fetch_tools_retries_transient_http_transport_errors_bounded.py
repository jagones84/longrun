#!/usr/bin/env python3
"""a6d41c33528f — a transient HTTP failure on tools/list must not kill the client.

WHY: the service journal shows an otherwise healthy GitHub MCP client dying on
startup with `github: disconnected during startup (tools/list failed: HTTP
status 404 (HTTP transport failure (404)))` on an endpoint that had answered 46
tools 40 seconds earlier and answered 46 tools again after a manual
`mcp.reload`. `MCPSession._send_raw` turned that ONE transient transport error
into `_connected = False`, `fetch_tools` returned `[]`, and
`MCPClientManager.start_all` kept the client in the error state (user-visible as
"MCP server 'github' is enabled but not connected") until a human intervened.

The replay pinned here is BOUNDED and READ-ONLY: `tools/list` is idempotent,
while replaying `tools/call` could double-apply a non-idempotent write
(`github__merge_pull_request`), so it must never be retried.

Deterministic: no model, no network, no server (the transport is stubbed).
Run: python3 tests/acceptance/a6d41c33528f_mcp_fetch_tools_retries_transient_http_transport_errors_bounded.py
"""
import contextlib
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-mcp-retry-")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ.setdefault("LONGRUN_DATA_DIR", os.path.join(TMP, "data"))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import mcp_client as mc  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _http_error(status):
    return {"error": {"code": status, "message": "HTTP status %d" % status},
            "_http_status": status}


def _connection_error():
    return {"error": {"code": -1, "message": "HTTP transport failure (URLError)"}}


_OK_TOOLS = {"result": {"tools": [{"name": "ping", "description": "probe",
                                   "inputSchema": {"type": "object"}}]}}


class StubSession(mc.MCPSession):
    """An HTTP session whose transport answer is scripted per call."""

    def __init__(self, name, answers):
        super().__init__(name, {})
        self._http_base = "http://stub.invalid/mcp"
        self._connected = True  # as after a successful initialize()
        self.answers = list(answers)
        self.calls = []

    def _http_call(self, obj, timeout=20):
        self.calls.append(obj.get("method"))
        answer = self.answers[0] if len(self.answers) == 1 else self.answers.pop(0)
        return dict(answer)


# ---- A. the replay is bounded, short, and read-only by construction ------
retries = getattr(mc, "TOOLS_LIST_RETRIES", None)
backoff = getattr(mc, "TOOLS_LIST_BACKOFF", None)
check("A1 tools/list retries are bounded to 2 (3 attempts total)", retries == 2, retries)
check("A2 the backoff is short and fixed (0.5s then 1.0s)",
      tuple(backoff or ()) == (0.5, 1.0), backoff)
if isinstance(backoff, (list, tuple)) and len(backoff) == 2:
    mc.TOOLS_LIST_BACKOFF = (0, 0)  # keep the test fast; the VALUES are pinned above

# ---- B. a transient 404 is survived (the live defect) --------------------
stub = StubSession("github", [_http_error(404), _http_error(404), _OK_TOOLS])
log = io.StringIO()
with contextlib.redirect_stderr(log):
    tools = stub.fetch_tools()
check("B1 a transient 404 replays and tools/list still yields the tools",
      [t.get("name") for t in tools] == ["ping"], tools)
check("B2 exactly 3 attempts were made (1 + 2 bounded retries)",
      stub.calls.count("tools/list") == 3, stub.calls)
check("B3 the recovered client is still connected", stub.connected is True,
      stub.connected)
check("B4 the stale connection error is cleared by the replay",
      not stub.connection_error, stub.connection_error)
retry_lines = [ln for ln in log.getvalue().splitlines()
               if "tools/list" in ln and "retry" in ln.lower()]
check("B5 each retry is logged with client, attempt number and status",
      len(retry_lines) == 2
      and all("github" in ln and "404" in ln for ln in retry_lines)
      and "retry 1/2" in retry_lines[0] and "retry 2/2" in retry_lines[1],
      retry_lines)

# ---- C. a permanently dead endpoint stays bounded and disconnected -------
dead = StubSession("dead", [_http_error(503)])
with contextlib.redirect_stderr(io.StringIO()):
    no_tools = dead.fetch_tools()
check("C1 a dead endpoint ends with no tools", no_tools == [], no_tools)
check("C2 the attempts stay bounded at 3 (no infinite loop, no hang)",
      dead.calls.count("tools/list") == 3, dead.calls)
check("C3 the client ends disconnected", dead.connected is False, dead.connected)
check("C4 tool_error names the failure", "tools/list failed" in (dead.tool_error or ""),
      dead.tool_error)
check("C5 connection_error keeps today's wording",
      "HTTP transport failure" in (dead.connection_error or ""), dead.connection_error)

# ---- D. a write is NEVER replayed ---------------------------------------
write = StubSession("github", [_http_error(500)])
res = write.call_tool("github__merge_pull_request", {"number": 1})
check("D1 tools/call is not replayed (a write must not double-apply)",
      write.calls == ["tools/call"], write.calls)
check("D2 a failed tools/call is still reported as an error",
      res.get("isError") is True, res)

# ---- E. exactly the transient statuses are retried -----------------------
def _recovers(answer):
    probe = StubSession("probe", [answer, _OK_TOOLS])
    with contextlib.redirect_stderr(io.StringIO()):
        got = probe.fetch_tools()
    return [t.get("name") for t in got] == ["ping"]


for label, answer in (("404", _http_error(404)), ("408", _http_error(408)),
                      ("429", _http_error(429)), ("500", _http_error(500)),
                      ("502", _http_error(502)),
                      ("connection-level", _connection_error())):
    check("E-%s replay is attempted" % label, _recovers(answer))

bad = StubSession("bad", [_http_error(400)])
with contextlib.redirect_stderr(io.StringIO()):
    bad.fetch_tools()
check("E-400 a deterministic client error is NOT replayed",
      bad.calls.count("tools/list") == 1, bad.calls)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
