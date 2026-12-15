#!/usr/bin/env python3
"""a9ce7261b045 — handoff policy: directed edges + budgets + typed I/O + scoped forwarding.

Locked:
  * undeclared topology denies (fail-closed);
  * declared edge allows; wildcard lane allows listed recipients only;
  * hop budget denies at max_hops (0 = no cap);
  * typed payload requires required fields + primitive types (bool != integer);
  * scoped forwarding projects only named fields.

Deterministic: pure, no model, no network, no server.
Run: python3 tests/acceptance/a9ce7261b045_handoff_policy_directed_edges_budgets_typed_io_scoped_forwarding.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import handoff_policy as hp


def test_undeclared_topology_denies():
    r = hp.allowed("triage", "billing", None)
    assert r["ok"] is False, r


def test_declared_edge_allows():
    topo = {"triage": ["billing", "tech"]}
    assert hp.allowed("triage", "billing", topo)["ok"] is True
    assert hp.allowed("triage", "unknown", topo)["ok"] is False
    assert hp.allowed("stranger", "billing", topo)["ok"] is False


def test_wildcard_lane():
    topo = {"*": ["billing"]}
    assert hp.allowed("anyone", "billing", topo)["ok"] is True
    assert hp.allowed("anyone", "tech", topo)["ok"] is False


def test_hop_budget():
    assert hp.budget_ok([], 8)["ok"] is True
    assert hp.budget_ok([1] * 7, 8)["ok"] is True
    r = hp.budget_ok([1] * 8, 8)
    assert r["ok"] is False and r["depth"] == 8, r
    assert hp.budget_ok([1] * 999, 0)["ok"] is True


def test_typed_payload():
    schema = {"required": ["goal", "steps"],
              "properties": {"goal": {"type": "string"}, "steps": {"type": "integer"}}}
    assert hp.validate_payload({"goal": "x", "steps": 2}, schema)["ok"] is True
    bad = hp.validate_payload({"goal": "x"}, schema)
    assert bad["ok"] is False and bad["missing"] == ["steps"], bad
    mist = hp.validate_payload({"goal": "x", "steps": True}, schema)
    assert mist["ok"] is False and mist["mistyped"] == ["steps"], mist


def test_scoped_forward():
    r = hp.scoped_forward({"goal": "g", "secret": "s", "n": 1}, ["goal", "n"])
    assert r["fields"] == {"goal": "g", "n": 1}, r
    assert r["dropped"] == 1, r


if __name__ == "__main__":
    test_undeclared_topology_denies()
    test_declared_edge_allows()
    test_wildcard_lane()
    test_hop_budget()
    test_typed_payload()
    test_scoped_forward()
    print("PASS a9ce7261b045 handoff_policy (6 checks)")
