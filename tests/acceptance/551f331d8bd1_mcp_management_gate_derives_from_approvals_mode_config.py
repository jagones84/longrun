#!/usr/bin/env python3
"""551f331d8bd1: the MCP-management gate derives from approvals.mode, not a hardcoded grant.

Before (live 2026-12-19): `check_dual_permission` demanded a per-session
`allow_architect` grant for `mcp.upsert`/`mcp.remove`/`mcp.reload` REGARDLESS
of the operator's approvals policy — its denial even stated that
"approvals.mode=full does NOT bypass this gate". So with mode=full set in
Settings > Tools & approvals, `market.install` auto-approved while
`mcp.upsert` stayed blocked by an invisible second gate.

Now: for the mcp.* management tools, `approvals.mode=full` (the existing
config parameter, read through `registry.approvals_full`) satisfies the
privilege half of the gate; any other mode keeps the grant gate. Other
exclusive namespaces (provider.* etc.) keep the dual gate in every mode.
"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-gate-")
for key in ("CONFIG_DIR", "DATA_HOME", "DATA_DIR", "SESSIONS_DIR"):
    os.environ["LONGRUN_" + key] = os.path.join(TMP, key)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import architect
from longrun.tools import registry

_SPEC = {"enabled": True, "schema": {"_origin": "exclusive"}}


class McpGateFollowsApprovalsMode(unittest.TestCase):
    def _gate(self, tool, full, granted):
        with patch.object(registry, "tool_spec", return_value=dict(_SPEC)), \
             patch.object(registry, "approvals_full", return_value=full), \
             patch.object(architect, "session_has_access", return_value=granted):
            return architect.check_dual_permission(tool, run_id="plain-session")

    def test_full_mode_upsert_needs_no_grant(self):
        ok, reason = self._gate("mcp.upsert", full=True, granted=False)
        self.assertTrue(ok, reason)
        self.assertIn("approvals.mode=full", reason)

    def test_full_mode_remove_and_reload_need_no_grant(self):
        for tool in ("mcp.remove", "mcp.reload"):
            ok, reason = self._gate(tool, full=True, granted=False)
            self.assertTrue(ok, "%s: %s" % (tool, reason))

    def test_normal_mode_gate_still_fires(self):
        for tool in ("mcp.upsert", "mcp.remove", "mcp.reload"):
            ok, reason = self._gate(tool, full=False, granted=False)
            self.assertFalse(ok, "%s must stay gated when mode is not full" % tool)
            self.assertIn("allow_architect", reason)

    def test_full_mode_does_not_widen_other_namespaces(self):
        ok, _ = self._gate("provider.upsert", full=True, granted=False)
        self.assertFalse(ok, "provider.* must keep the dual gate even in full mode")

    def test_grant_still_authorizes_in_normal_mode(self):
        ok, _ = self._gate("mcp.upsert", full=False, granted=True)
        self.assertTrue(ok)

    def test_disabled_tool_still_denied_in_full_mode(self):
        with patch.object(registry, "tool_spec", return_value={"enabled": False, "schema": {}}), \
             patch.object(registry, "approvals_full", return_value=True), \
             patch.object(architect, "session_has_access", return_value=False):
            ok, _ = architect.check_dual_permission("mcp.upsert", run_id="plain-session")
        self.assertFalse(ok, "the global tool-enabled half of the gate must remain")


if __name__ == "__main__":
    unittest.main(verbosity=2)
