#!/usr/bin/env python3
"""3a555641a52d — A2A v1.0.1 surface: signed agent card + cancel + traceparent + extensions.

Locked:
  * agent_card() carries 3 bindings, 2 extensions, HMAC signature (stable);
  * initialize advertises a2a/cancel + agent-card + extensions;
  * a2a/send echoes traceparent + extensions_ack;
  * a2a/cancel records cancelled without raising when the ledger is absent.

Deterministic: pure RPC handling with the job layer stubbed to None; no server.
Run: python3 tests/acceptance/3a555641a52d_a2a_signed_agent_card_cancel_traceparent_extensions.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import acp


def test_agent_card_signed():
    c1 = acp.agent_card("http://x:8790", token="tok-1")
    c2 = acp.agent_card("http://x:8790", token="tok-1")
    assert c1["protocolVersion"] == "1.0.1", c1
    assert sorted(b["kind"] for b in c1["bindings"]) == ["grpc", "http+json", "json-rpc"], c1
    assert {e["name"] for e in c1["extensions"]} == {"longrun.evidence", "longrun.traceparent"}, c1
    assert "a2a/cancel" in c1["capabilities"], c1
    assert c1["signature"] == c2["signature"] and len(c1["signature"]["value"]) == 64
    other = acp.agent_card("http://x:8790", token="tok-2")
    assert other["signature"]["value"] != c1["signature"]["value"]


def test_initialize_advertises():
    r = acp.handle_acp_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    caps = r["result"]["capabilities"]
    assert caps.get("a2a/cancel") is True and caps.get("agent-card") is True, caps
    assert isinstance(r["result"].get("extensions"), list)


def test_send_propagates_trace():
    r = acp.handle_acp_message({"jsonrpc": "2.0", "id": 2, "method": "a2a/send",
                                "params": {"goal": "probe", "traceparent": "00-" + "ab" * 16 + "-" + "cd" * 8 + "-01",
                                           "extensions": ["longrun.evidence"]}})
    res = r["result"]
    assert res["traceparent"].startswith("00-"), res
    assert res["extensions_ack"] == ["longrun.evidence"], res


def test_cancel_records():
    r = acp.handle_acp_message({"jsonrpc": "2.0", "id": 3, "method": "a2a/cancel",
                                "params": {"task_id": "task-deadbeef"}})
    assert r["result"]["status"] == "cancelled", r
    assert r["result"]["task_id"] == "task-deadbeef", r


def test_card_method():
    r = acp.handle_acp_message({"jsonrpc": "2.0", "id": 4, "method": "agent-card", "params": {}})
    assert r["result"]["protocol"] == "a2a", r


if __name__ == "__main__":
    test_agent_card_signed()
    test_initialize_advertises()
    test_send_propagates_trace()
    test_cancel_records()
    test_card_method()
    print("PASS 3a555641a52d a2a v1.0.1 surface (5 checks)")
