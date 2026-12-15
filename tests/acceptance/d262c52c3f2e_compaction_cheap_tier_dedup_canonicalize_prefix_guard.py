#!/usr/bin/env python3
"""d262c52c3f2e — compaction cheap tier: dedup + canonicalise + prefix guard.

Locked:
  * identical repeated tool outputs collapse to newest (older tombstoned);
  * JSON compacts without a model call; long logs truncate head+tail;
  * system message past the head band fails the prefix guard.

Deterministic: pure, no model, no network, no server.
Run: python3 tests/acceptance/d262c52c3f2e_compaction_cheap_tier_dedup_canonicalize_prefix_guard.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import compaction_cache as cc


def test_dedup_keeps_newest():
    msgs = [{"role": "tool", "tool_name": "read", "content": "SAME", "status": "ok"},
            {"role": "user", "content": "again"},
            {"role": "tool", "tool_name": "read", "content": "SAME", "status": "ok"}]
    r = cc.deduplicate_tool_results(msgs)
    assert r["deduped"] == 1, r
    assert r["messages"][-1]["content"] == "SAME", r
    assert r["messages"][0]["content"].startswith("[deduped:"), r
    # input not mutated
    assert msgs[0]["content"] == "SAME"


def test_canonicalize_json_and_logs():
    r = cc.canonicalize_output('{ "a" :  1 , "b" : [ 1 , 2 ] }')
    assert r["text"] == '{"a":1,"b":[1,2]}', r
    long_log = "\n".join("line %d" % i for i in range(100))
    t = cc.canonicalize_output(long_log)
    assert t["truncated"] is True and "[… " in t["text"], t
    assert "line 0" in t["text"] and "line 99" in t["text"], t


def test_prefix_guard():
    head = [{"role": "system", "content": "SYS"}, {"role": "system", "content": "AGENTS"}]
    ok = cc.static_prefix_guard(head + [{"role": "user", "content": "hi"}])
    assert ok["ok"] is True, ok
    bad = cc.static_prefix_guard(head + [{"role": "system", "content": "MUTATED MID-RUN"}])
    assert bad["ok"] is False, bad


if __name__ == "__main__":
    test_dedup_keeps_newest()
    test_canonicalize_json_and_logs()
    test_prefix_guard()
    print("PASS d262c52c3f2e compaction cheap tier (3 checks)")
