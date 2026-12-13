#!/usr/bin/env python3
"""a6b764e0a2d5 — BUG-001: a failing Matrix tool runs EXACTLY once.

`_invoke_matrix_tool_fn` used to wrap the REAL call in the same try that probed
the signature, so a tool exception was swallowed and the tool ran a SECOND
time without `subtool` ("unknown subtool ''"), and the real error was lost.

Contract: (1) the planted tool appends one line per execution — exactly ONE
line after the call; (2) the raised RuntimeError("boom") reaches the caller
unchanged (the _ISOLATED boundary downstream reports the real error).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/a6b764e0a2d5_a_failing_matrix_tool_runs_exactly_once_and_reports_its_own_error.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-001-")
os.environ.setdefault("LONGRUN_DATA_DIR", TMP)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core.matrix import _invoke_matrix_tool_fn  # noqa: E402

_count_file = os.path.join(TMP, "calls.txt")


def _boom(args, run_id, subtool=None):
    with open(_count_file, "a", encoding="utf-8") as f:
        f.write("x\n")
    raise RuntimeError("boom")


def main():
    try:
        _invoke_matrix_tool_fn(_boom, {}, "run-1", subtool="frob")
        print("FAIL: exception swallowed")
        return 1
    except RuntimeError as e:
        assert str(e) == "boom", "wrong error: %r" % e
    with open(_count_file, encoding="utf-8") as f:
        lines = f.read().strip().splitlines()
    assert len(lines) == 1, "tool ran %d times, expected 1" % len(lines)

    # A 2-param tool (no subtool): also exactly once, no crash on probe.
    def _two(args, run_id):
        with open(_count_file, "a", encoding="utf-8") as f:
            f.write("y\n")
        return {"ok": True}

    res = _invoke_matrix_tool_fn(_two, {}, "run-1", subtool="frob")
    assert res == {"ok": True}, res
    with open(_count_file, encoding="utf-8") as f:
        lines = f.read().strip().splitlines()
    assert len(lines) == 2, "total executions %d, expected 2" % len(lines)
    print("OK a6b764e0a2d5")
    return 0


if __name__ == "__main__":
    sys.exit(main())
