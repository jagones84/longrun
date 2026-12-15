#!/usr/bin/env python3
"""ae7aaba22953 — MCP boot connects in parallel with identical sessions and config order

WHY: `MCPClientManager.start_all` connected clients sequentially (github TLS
~2 s + chrome-devtools spawn ~1 s ≈ 4-5 s at every boot, journal 06:15).
Parallel threads make it ~max(latency). Nothing else changes: the same
sessions, the same errors, the same tools, applied in CONFIG order.

Deterministic: fake transports with fixed sleeps, no network model server.
Run: python3 tests/acceptance/ae7aaba22953_mcp_boot_connects_in_parallel_with_identical_sessions_and_config_order.py
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import mcp_client as M  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


LATENCY = 0.3
NAMES = ["slow-a", "slow-b", "slow-c"]

# -- fakes: each client "handshakes" for LATENCY, then exposes one tool. ----
def fake_connect_http(self, url, headers=None):
    time.sleep(LATENCY)
    return True


def fake_init(self):
    self._connected = True
    self.tools = {"t": {"name": "t", "description": "d", "inputSchema": {}}}
    return True


def fake_fetch(self):
    return self.tools


orig_load = M._load_config
orig_http = M.MCPSession._connect_http
orig_init = M.MCPSession.initialize
orig_fetch = M.MCPSession.fetch_tools
try:
    # battery forces LONGRUN_OFFLINE=1, which makes url clients refuse to
    # start; the faked transports never touch the network, so clear it here.
    os.environ.pop("LONGRUN_OFFLINE", None)
    M._load_config = lambda: {n: {"enabled": True, "url": "http://x/%s" % n}
                              for n in NAMES}
    M.MCPSession._connect_http = fake_connect_http
    M.MCPSession.initialize = fake_init
    M.MCPSession.fetch_tools = fake_fetch
    mgr = M.MCPClientManager()
    mgr._register_as_tools = lambda: None     # hermetic: no registry touch
    t0 = time.monotonic()
    mgr.start_all()
    wall = time.monotonic() - t0

    check("P1 boot wall time is ~max latency, not the sum",
          wall < LATENCY * 2.2, "wall=%.2fs" % wall)
    check("P2 all clients connected", set(mgr.sessions) == set(NAMES), sorted(mgr.sessions))
    check("P3 sessions in CONFIG order (registration order unchanged)",
          list(mgr.sessions) == NAMES, list(mgr.sessions))
    check("P4 errors empty on the happy path", mgr._errors == {}, mgr._errors)
    check("P5 each session exposes its tools",
          all(len(s.tools) == 1 for s in mgr.sessions.values()))
finally:
    M._load_config = orig_load
    M.MCPSession._connect_http = orig_http
    M.MCPSession.initialize = orig_init
    M.MCPSession.fetch_tools = orig_fetch

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
