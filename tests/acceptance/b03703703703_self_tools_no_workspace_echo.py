#!/usr/bin/env python3
"""b03703703703 — BUG-037: self.tools must not echo harness-injected `workspace`.

The harness injects `workspace` into dispatch args (_inject_workspace), so a
caller who passed only `{query: ...}` still got
`ignored_args:["workspace"]` + warning on every self.tools answer.
Contract: `workspace` (HARNESS_ARG_KEYS) never appears in ignored_args/warning,
while a genuinely unknown arg IS still echoed (BUG-003 must not regress).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/b03703703703_self_tools_no_workspace_echo.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-037-")
os.environ.setdefault("LONGRUN_DATA_DIR", TMP)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T  # noqa: E402
from longrun.tools import diag  # noqa: E402


def _tools_of(result):
    return (result or {}).get("tools") or {}


def main():
    # 1. Harness-injected workspace with only a query: no echo at all.
    got = _tools_of(T.self_tool(
        {"action": "tools", "query": "fs", "workspace": "/some/workspace"}, None))
    assert "workspace" not in (got.get("ignored_args") or []), got
    assert "ignored_args" not in got, got
    assert "workspace" not in str(got.get("warning") or ""), got

    # 2. Genuinely unknown arg still echoed (BUG-003), workspace still hidden.
    got = _tools_of(T.self_tool(
        {"action": "tools", "query": "fs", "workspace": "/some/workspace",
         "bogus": 1}, None))
    assert got.get("ignored_args") == ["bogus"], got
    assert "bogus" in str(got.get("warning") or ""), got
    assert "workspace" not in str(got.get("warning") or ""), got

    # 3. Direct diag.tools_report with workspace: also no echo.
    got = diag.tools_report(query="fs", workspace="/some/workspace")
    assert "ignored_args" not in got, got
    assert "workspace" not in str(got.get("warning") or ""), got

    # 4. Direct diag with genuine unknown + workspace: only unknown echoed.
    got = diag.tools_report(query="fs", workspace="/some/workspace", bogus=1)
    assert got.get("ignored_args") == ["bogus"], got

    print("OK b03703703703")
    return 0


if __name__ == "__main__":
    sys.exit(main())
