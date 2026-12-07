#!/usr/bin/env python3
"""0073f169d37d — the tool-capable RUN loop names the host shell dialect too.

Source: the harness's OWN failure register (measured 2026-12-01): the `shell`
tool-error row is `fail-shell-tool-error` (n=14, recovery **0.00**), and **13 of
those came from runs**, not sessions — the Windows dialect mismatch. The chat
path's environment card (round 168; `9cbb1377f3b9`) names the shell, but the run loop
`api_v02.agent_run_v2` (subagents, architect, `/api/agent/run`, ACP/MCP, evals)
builds its OWN context and never carried it. A run has no workspace (the HTTP
route passes none), so the card's workspace map cannot apply — but
`env_card.shell_line()` names the dialect with no workspace needed.

What this pins:
  A  `env_card.shell_line` is the ONE public owner (the private `_shell_line` is gone)
  B  `agent_run_v2` puts `shell_line()` into its system prompt, guarded, once
  C  the chat card still carries it (9cbb1377f3b9 regression)

Deterministic: source + unit; no model, no network, no server.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness import env_card as ec       # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


# ── A · one public owner ────────────────────────────────────────────────────
check("A1 `shell_line` is public and returns the line",
      callable(getattr(ec, "shell_line", None))
      and str(ec.shell_line()).startswith("shell: "), ec.shell_line())
check("A2 the private `_shell_line` name is gone (one name)",
      not hasattr(ec, "_shell_line"))

# ── B · the run loop carries it ─────────────────────────────────────────────
_api_src = open(os.path.join(SRC, "longrun", "core", "api_v02.py"),
                "r", encoding="utf-8").read()
_i = _api_src.find("def agent_run_v2(")
_run_src = _api_src[_i:_i + 40000] if _i >= 0 else ""
check("B1 agent_run_v2 builds its system prompt with `_shell_hint`",
      "+ _shell_hint" in _run_src or "_shell_hint if _shell_hint" in _run_src,
      "sysp must append _shell_hint")
check("B2 `_shell_hint` comes from the ONE owner `env_card.shell_line()`",
      "_env.shell_line()" in _run_src and "env_card as _env" in _run_src)
check("B3 the import is fail-open (a prompt nicety never breaks a run)",
      'except Exception:  # noqa: BLE001' in _run_src
      and "_shell_hint = \"\"" in _run_src)

# ── C · the chat card still carries it (9cbb1377f3b9) ──────────────────────────────
WS = tempfile.mkdtemp(prefix="sf-v1399-")
with open(os.path.join(WS, "README.md"), "w") as fh:
    fh.write("x")
card = ec.build(WS)
check("C1 the chat environment card still names the shell", "shell: " in card, card)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
