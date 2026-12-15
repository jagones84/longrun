#!/usr/bin/env python3
"""6c21a72223de — conversation health: trace ids + traceparent + loop/frustration judging.

Locked:
  * same seed -> same trace id; different seeds differ; 32-hex;
  * traceparent round-trips; malformed/zero ids rejected, never raises;
  * consecutive error bursts judge loop; denials judge frustration;
  * healthy conversation judges clean.

Deterministic: pure, no model, no network, no server.
Run: python3 tests/acceptance/6c21a72223de_conversation_health_traceparent_loop_frustration.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import conversation_health as ch


def test_seed_deterministic():
    a = ch.trace_id_from_seed("req-1")
    assert a == ch.trace_id_from_seed("req-1") and len(a) == 32, a
    assert ch.trace_id_from_seed("req-2") != a
    int(a, 16)


def test_traceparent_roundtrip():
    tid = ch.trace_id_from_seed("req-9")
    header = ch.build_traceparent(tid, "abcdef0123456789")
    assert header == "00-%s-abcdef0123456789-01" % tid, header
    back = ch.parse_traceparent(header)
    assert back["trace_id"] == tid and back["sampled"] is True, back
    assert "error" in ch.parse_traceparent("garbage")
    assert "error" in ch.parse_traceparent("00-" + "0" * 32 + "-" + "0" * 16 + "-01")


def test_loop_detected():
    evs = [{"tool": "edit", "status": "error"}] * 4
    v = ch.judge(evs)
    assert v["loop"] is True and v["abort_rate"] == 1.0, v


def test_frustration_detected():
    evs = [{"tool": "shell", "status": "denied"}, {"tool": "edit", "status": "ok"},
           {"tool": "shell", "status": "denied"}, {"tool": "web", "status": "aborted"}]
    v = ch.judge(evs, denied_threshold=3)
    assert v["frustration"] is True, v
    assert v["loop"] is False, v


def test_healthy_clean():
    evs = [{"tool": "read", "status": "ok"}, {"tool": "edit", "status": "ok"},
           {"tool": "shell", "status": "ok"}]
    v = ch.judge(evs)
    assert v["loop"] is False and v["frustration"] is False, v
    assert v["abort_rate"] == 0.0, v


if __name__ == "__main__":
    test_seed_deterministic()
    test_traceparent_roundtrip()
    test_loop_detected()
    test_frustration_detected()
    test_healthy_clean()
    print("PASS 6c21a72223de conversation_health (5 checks)")
