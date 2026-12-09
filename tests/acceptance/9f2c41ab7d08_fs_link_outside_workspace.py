"""The path in a final message must be OPENABLE: an absolute path outside the session
workspace renders as dead text in the panel, so the prompt must forbid linking one.

Regression: an agent cited /home/jagones/.longrun/config/Global_rules.md and evolve
worktree paths as links; the operator reported 'iperlink che non funzionano'.

2026-12-10: battery-runnable (the battery runs `python3 <file>`, not pytest): the
`src` bootstrap and a `__main__` block, so the pin actually executes in the gate.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.agent.prompts import CHAT_TOOL_PROMPT


def test_prompt_forbids_linking_outside_workspace_paths():
    # The rule that was missing: an absolute path is openable ONLY inside the workspace.
    assert "INSIDE THE SESSION WORKSPACE" in CHAT_TOOL_PROMPT
    assert "renders as dead text" in CHAT_TOOL_PROMPT


def test_prompt_still_allows_workspace_relative_and_absolute():
    # The original intent must survive: both forms are valid, a file:// URL is not.
    assert "relative to your workspace" in CHAT_TOOL_PROMPT
    assert "never a `file://` URL" in CHAT_TOOL_PROMPT
    assert "never a path relative to some other folder" in CHAT_TOOL_PROMPT


if __name__ == "__main__":
    test_prompt_forbids_linking_outside_workspace_paths()
    print("PASS forbids linking absolute paths outside the session workspace")
    test_prompt_still_allows_workspace_relative_and_absolute()
    print("PASS workspace-relative and absolute workspace paths still allowed")
    print("2/2 PASS")
