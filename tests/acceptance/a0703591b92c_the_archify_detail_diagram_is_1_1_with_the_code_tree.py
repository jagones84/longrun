"""Pin a0703591b92c — the Archify detail diagram is 1:1 with the code tree.

John's spec (Google Doc "Longrun (spec)", points 4-5): the architecture docs and
diagrams must correspond 1:1 with the code — every block, every connection.
This pin runs scripts/arch_diagram_check.py, which derives ground truth from the
code (AST import scan of src/longrun) and fails when a module, subsystem block
or cross-subsystem dependency edge is missing from the diagram candidate.
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_arch_diagram_1to1():
    r = subprocess.run(
        [sys.executable, os.path.join(REPO, "scripts", "arch_diagram_check.py"), REPO],
        capture_output=True, text=True, timeout=120,
    )
    assert r.returncode == 0, "arch_diagram_check failed:\n%s%s" % (r.stdout, r.stderr)
    assert "1:1" in r.stdout, "checker did not assert 1:1: %s" % r.stdout
