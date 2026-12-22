#!/usr/bin/env python3
"""c34d56e78f90 (AUTO-SCHEDULED 2026-12-12 WT): ACP 2026-12-01 + A2A handoff surface.

Source: docs/RESEARCH-frontier-harnesses-2026-12-11.md §3 (ACP registry Jan 2026,
MCP-forward in session/new, portable history, A2A delegated tasks).
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import acp  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("1a new protocol version advertised",
      acp.PROTOCOL_VERSION == "2026-12-01", acp.PROTOCOL_VERSION)
check("1b old version still supported",
      "2026-09-01" in acp.SUPPORTED_VERSIONS)

init = acp.handle_acp_message({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                               "params": {"protocolVersion": "2026-09-01"}})
check("2a old client negotiates old version",
      init["result"]["protocolVersion"] == "2026-09-01")
check("2b capabilities advertise session + a2a",
      all(k in init["result"]["capabilities"]
          for k in ("session/new", "session/history", "a2a/send", "a2a/status")))

sess = acp.handle_acp_message({"jsonrpc": "2.0", "id": 2, "method": "session/new",
                               "params": {"mcp_servers": [{"name": "fs"}, {"name": "git"}]}})
check("3a session/new forwards MCP server list",
      sess["result"]["mcp_servers_forwarded"] == ["fs", "git"],
      str(sess["result"].get("mcp_servers_forwarded")))

his = acp.handle_acp_message({"jsonrpc": "2.0", "id": 3, "method": "session/history",
                              "params": {"limit": 5}})
check("4a session/history exports portable format",
      his["result"]["format"] == "longrun-acp-history/1")

err = acp.handle_acp_message({"jsonrpc": "2.0", "id": 4, "method": "a2a/send",
                              "params": {}})
check("5a a2a/send requires goal",
      err.get("error", {}).get("code") == -32602)
err2 = acp.handle_acp_message({"jsonrpc": "2.0", "id": 5, "method": "a2a/status",
                               "params": {}})
check("5b a2a/status requires task_id",
      err2.get("error", {}).get("code") == -32602)
check("5c unknown method still -32601",
      acp.handle_acp_message({"jsonrpc": "2.0", "id": 6, "method": "nope",
                              "params": {}}).get("error", {}).get("code") == -32601)

# ---- 6. A2A truth: the surface claims only what the ledger holds -----------
# Frontier wide cycle 2026-12-22: on the old body, a2a/status answered
# "working" for ANY task_id (including never-sent ones) and a2a/send called
# a job_create that does not exist, failing silently on every send.
import tempfile  # noqa: E402

os.environ["LONGRUN_DATA_DIR"] = tempfile.mkdtemp(prefix="c34-a2a-")
sent = acp.handle_acp_message({"jsonrpc": "2.0", "id": 7, "method": "a2a/send",
                               "params": {"goal": "ledger probe goal",
                                          "task_id": "task-c34-probe"}})
check("6a a2a/send records the task as submitted, no job claimed",
      sent.get("result", {}).get("status") == "submitted"
      and "job_id" not in sent.get("result", {}), sent)
st = acp.handle_acp_message({"jsonrpc": "2.0", "id": 8, "method": "a2a/status",
                             "params": {"task_id": "task-c34-probe"}})
check("6b a2a/status reads the ledger back",
      st.get("result", {}).get("status") == "submitted"
      and st.get("result", {}).get("goal") == "ledger probe goal", st)
ghost = acp.handle_acp_message({"jsonrpc": "2.0", "id": 9, "method": "a2a/status",
                                "params": {"task_id": "task-never-sent"}})
check("6c a2a/status for an unknown task is an error, not 'working'",
      ghost.get("error", {}).get("code") == -32602, ghost)
cx = acp.handle_acp_message({"jsonrpc": "2.0", "id": 10, "method": "a2a/cancel",
                             "params": {"task_id": "task-c34-probe",
                                        "reason": "probe done"}})
check("6d a2a/cancel updates the ledger",
      cx.get("result", {}).get("status") == "cancelled"
      and cx.get("result", {}).get("ledger") is True, cx)
st2 = acp.handle_acp_message({"jsonrpc": "2.0", "id": 11, "method": "a2a/status",
                              "params": {"task_id": "task-c34-probe"}})
check("6e status after cancel is cancelled",
      st2.get("result", {}).get("status") == "cancelled", st2)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
