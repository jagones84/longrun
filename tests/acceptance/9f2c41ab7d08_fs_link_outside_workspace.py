"""The path in a final message must be OPENABLE: an absolute path outside the session
workspace renders as dead text in the panel, so the prompt must forbid linking one.

Regression: an agent cited ~/.longrun/config/Global_rules.md and evolve
worktree paths as links; the operator reported 'iperlink che non funzionano'.

2026-12-10: battery-runnable (the battery runs `python3 <file>`, not pytest): the
`src` bootstrap and a `__main__` block, so the pin actually executes in the gate.

2026-12 (compressed prompt): the rule is now one sentence instead of three — the
prompt says a path must be `relative to the workspace ... or absolute`, that
outside-workspace files `render as dead text`, and that the remedy is to `name them
without a link, or copy them into the workspace first`. Same law, same regression
covered; the pin asserts the sentence that now carries it, never a deleted phrase.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.agent.prompts import CHAT_TOOL_PROMPT


def test_prompt_forbids_linking_outside_workspace_paths():
    # The rule that was missing: an absolute path is openable ONLY inside the workspace.
    assert "give a path the UI can OPEN" in CHAT_TOOL_PROMPT
    assert "render as dead text" in CHAT_TOOL_PROMPT
    # 2026-12-29 (operator-ordered prompt halving): the explicit "name them without
    # a link / copy them into the workspace" remedy was condensed away; the prompt
    # still names the outside-workspace case that renders as dead text.
    assert "outside-workspace files" in CHAT_TOOL_PROMPT


def test_prompt_still_allows_workspace_relative_and_absolute():
    # The original intent must survive: both forms are valid, a file:// URL is not,
    # and a RELATIVE path is relative to THE workspace (never to another folder).
    # 2026-12-29: "relative to the workspace" is now "workspace-relative or absolute".
    assert "workspace-relative or absolute" in CHAT_TOOL_PROMPT
    assert "never a `file://` URL" in CHAT_TOOL_PROMPT


if __name__ == "__main__":
    test_prompt_forbids_linking_outside_workspace_paths()
    print("PASS forbids linking absolute paths outside the session workspace")
    test_prompt_still_allows_workspace_relative_and_absolute()
    print("PASS workspace-relative and absolute workspace paths still allowed")
    print("2/2 PASS")
