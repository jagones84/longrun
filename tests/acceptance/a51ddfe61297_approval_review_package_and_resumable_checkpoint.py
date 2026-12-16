"""Approval review package and resumable checkpoint (2026-12-16 WT)."""
import os as _os
import sys as _sys

# Battery runs this file as a plain script (no pytest/conftest): put src
# on sys.path ourselves, like the script-style pins do.
_sys.path.insert(0, _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.dirname(
        _os.path.abspath(__file__)))), "src"))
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


def test_restore_missing_package_version_fails_closed():
    env = {"run_id": "run_x", "package": {"action": "deploy"}, "state": {}}
    out = a.restore(env, expected_state_version="s1")
    assert out["ok"] is False  # missing version must not pass as "no drift"


def test_needs_gate_exception_fails_closed():
    class Boom:
        def __str__(self):
            raise RuntimeError("nope")
    assert a.needs_gate(Boom()) is True


def test_package_caps_unbounded_evidence():
    import json
    pkg = a.build_package(action="deploy", evidence={"blob": "x" * 100000},
                          effect=["y" * 50000])
    assert pkg["ok"] is True
    assert len(json.dumps(pkg["package"])) < 20000


def test_validate_decision_role_and_policy_version():
    pkg = a.build_package(action="deploy", policy_version="v9",
                          required_role="operator")["package"]
    ok = a.validate_decision("approve", pkg, by="alice", role="operator")
    assert ok["ok"] is True and ok["policy_version"] == "v9"
    wrong = a.validate_decision("approve", pkg, by="bob", role="intern")
    assert wrong["ok"] is False


if __name__ == "__main__":
    _failed = 0
    for _name, _fn in sorted(list(globals().items())):
        if _name.startswith("test_") and callable(_fn):
            try:
                _fn()
                print("PASS", _name)
            except Exception as _e:  # noqa: BLE001 — report and continue
                _failed += 1
                print("FAIL", _name, "::", _e)
    _sys.exit(1 if _failed else 0)
