#!/usr/bin/env python3
"""542b9c945c45 — BUG-019: a shell TIMEOUT carries an explicit reset marker.

After a timeout the next observation used to answer about whatever cwd the
reset shell inherited, so a file that existed looked missing. Contract: the
timeout result carries terminal_reset:true, cwd_after_reset:<the cwd the
command ran in> and a warning naming the reset.

Deterministic: `sleep 5` with timeout=1 — no model, no server, no network.
Run: python3 tests/acceptance/542b9c945c45_shell_timeout_carries_terminal_reset_marker.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-019-")
os.environ.setdefault("LONGRUN_DATA_DIR", TMP)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import sandbox  # noqa: E402


def main():
    res = sandbox.run_probe(["sleep", "5"], timeout=1, cwd=TMP)
    assert res.get("timeout") is True, res
    assert res.get("terminal_reset") is True, res
    assert res.get("cwd_after_reset") == TMP, res
    assert "RESET" in str(res.get("warning") or ""), res
    print("OK 542b9c945c45")
    return 0


if __name__ == "__main__":
    sys.exit(main())
