"""Approval review package and resumable checkpoint (2026-12-16 WT)."""
from longrun.tools import approval_review as a


def test_package_and_decisions():
    bad = a.build_package(action="")
    assert bad["ok"] is False
    pkg = a.build_package(action="shell: rm -rf /tmp/x", reason="cleanup",
                          effect="deletes scratch", reversibility="irreversible",
                          policy_version="v3", external_state_version="s42",
                          required_role="operator", consequence="delete-data")
    assert pkg["ok"] is True
    assert pkg["package"]["reversibility"] == "irreversible"
    for d in ("approve", "modify", "reject", "escalate", "request-info"):
        v = a.validate_decision(d, pkg["package"], by="human")
        assert v["ok"] is True and v["decision"] == d
    deny = a.validate_decision("deny", pkg["package"])
    assert deny["ok"] is True and deny["decision"] == "reject"
    bad2 = a.validate_decision("approve", {})
    assert bad2["ok"] is False


def test_checkpoint_restore_and_gate():
    pkg = a.build_package(action="deploy", external_state_version="s1")["package"]
    cp = a.checkpoint(run_id="run_1", package=pkg, state={"step": 2})
    assert cp["ok"] is True
    ok = a.restore(cp["envelope"], expected_state_version="s1")
    assert ok["ok"] is True and ok["run_id"] == "run_1"
    drift = a.restore(cp["envelope"], expected_state_version="s2")
    assert drift["ok"] is False
    assert a.needs_gate("delete-data") is True
    assert a.needs_gate("read-only") is False
