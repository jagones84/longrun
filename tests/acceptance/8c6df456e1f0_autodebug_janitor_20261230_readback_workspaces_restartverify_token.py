#!/usr/bin/env python3
"""Autodebug janitor 2026-12-30 pins (3 entries).

1. 20261230-0112 readback blind to workspace under ~/.longrun/ (REGRESSION):
   _harness_state_roots must not exclude container roots HOME_DIR /
   WORKSPACES_DIR, and artifacts.inventory must never exclude the very
   workspace it inventories. RED without fix: parent-workspace inventory
   returns [] and nothing_written fires while a deliverable exists.
2. 20261230-0045 restart_verify V5 fails in any worktree committing src/**:
   check_code_loaded must skip (pass loudly) when REPO != service
   WorkingDirectory.
3. 20261229-2352 skill-stale token cap 120: a >120-char backticked dead
   absolute path must still be flagged.

Deterministic, no server/network (restart_verify _sys is stubbed).
Run: python3 tests/acceptance/8c6df456e1f0_autodebug_janitor_20261230_readback_workspaces_restartverify_token.py
"""
import importlib.util
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []

def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))

# --- 1. readback / workspaces container -------------------------------------
from longrun.agent.agent import _harness_state_roots  # noqa: E402
from longrun.plan import artifacts  # noqa: E402
from longrun.util import paths as _paths  # noqa: E402

roots = _harness_state_roots()
check("1a HOME_DIR container not excluded", os.path.abspath(_paths.HOME_DIR) not in [os.path.abspath(r) for r in roots], roots)
check("1b WORKSPACES_DIR container not excluded", os.path.abspath(_paths.WORKSPACES_DIR) not in [os.path.abspath(r) for r in roots], roots)
check("1c DATA_DIR state still excluded", os.path.abspath(_paths.DATA_DIR) in [os.path.abspath(r) for r in roots], roots)

with tempfile.TemporaryDirectory() as td:
    ws = os.path.join(td, "workspaces", "client_intake_specialist")
    os.makedirs(ws)
    with open(os.path.join(ws, "deliverable.md"), "w") as fh:
        fh.write("# scheda\nhello deliverable\n")
    # parent workspace + container exclude (the reported shape)
    inv_parent = artifacts.inventory(os.path.dirname(ws), since=0, exclude=roots)
    check("1d parent-workspace inventory sees nested deliverable",
          any("deliverable.md" in e["path"] for e in inv_parent), inv_parent)
    # workspace itself in exclude list must not blind itself
    inv_self = artifacts.inventory(ws, since=0, exclude=roots + [ws])
    check("1e inventory never excludes its own root", len(inv_self) == 1, inv_self)
    nw = artifacts.nothing_written("write a report file deliverable.md", workspace=ws, since=0, exclude=roots)
    check("1f nothing_written silent when deliverable exists", nw is None, nw)

# --- 2. restart_verify code_loaded gate --------------------------------------
_rv_path = os.path.join(REPO, "src", "longrun", "harness", "checks", "restart_verify.py")
_spec = importlib.util.spec_from_file_location("restart_verify_janitor", _rv_path)
_rv = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_rv)

_svc_dir = tempfile.mkdtemp(prefix="rv_svc_")
_wt_dir = tempfile.mkdtemp(prefix="rv_wt_")
def _fake_sys_mismatch(*argv):
    joined = " ".join(argv)
    if "WorkingDirectory" in joined:
        return _svc_dir, 0
    if "ActiveEnterTimestamp" in joined:
        return "Mon 2026-12-29 10:00:00 UTC", 0
    return "", 0

_orig_sys, _orig_repo = _rv._sys, _rv.REPO
_rv._sys = _fake_sys_mismatch
_rv.REPO = _wt_dir
ok, detail = _rv.check_code_loaded()
check("2a code_loaded skips when REPO != service WorkingDirectory", ok and "skipped" in detail, detail)

def _fake_sys_match(*argv):
    joined = " ".join(argv)
    if "WorkingDirectory" in joined:
        return _svc_dir, 0
    return _orig_sys(*argv)

_rv._sys = _fake_sys_match
_rv.REPO = os.path.join(_svc_dir, "src")
ok3, detail3 = _rv.check_code_loaded()
check("2c code_loaded does not skip when REPO is src/ under the service checkout", "skipped" not in detail3, detail3)
_rv._sys = _fake_sys_match
_rv.REPO = _svc_dir
ok2, detail2 = _rv.check_code_loaded()
# matching checkout: no skip wording (real systemctl may pass/fail on timestamps)
check("2b code_loaded does not skip on the service checkout", "skipped" not in detail2, detail2)
_rv._sys, _rv.REPO = _orig_sys, _orig_repo

# --- 3. skill-stale token cap -------------------------------------------------
from longrun.harness import skills_maintenance as SM  # noqa: E402
long_path = os.path.join(REPO, "definitely/not/here/" + "x"*80 + "/real_file.py")
check("3a fixture path exceeds the old 120-char cap", len(long_path) > 120, len(long_path))
findings = [f["value"] for f in SM.audit("Read `%s` first." % long_path, repo_root=REPO, names=set())["findings"] if f.get("kind") == "path"]
check("3b >120-char dead absolute path is flagged", long_path in findings, findings)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
