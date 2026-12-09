#!/usr/bin/env python3
"""f45cd3852718 — foreign dotted prefix on a real tool strips to the canonical name through the wire decoder

WHY: measured 2026-12-09 (session `architect`, operator screenshot): the model emitted
`{"action":"tool","tool":"default.git_worktrees","args":{}}` — a FOREIGN leading
segment dotted onto the real `git.worktrees`, which it had JUST resolved via
`self.tools`. The verdict was right (no such tool) and the "Did you mean" guess was
right too — yet the model re-emitted the identical bad name, burning TWO round-trips
for a call the harness could have run as-is.

Run: python3 tests/acceptance/f45cd3852718_foreign_dotted_prefix_on_a_real_tool_strips_to_the_canonical_name_through_the_wire_decoder.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="wire-prefix-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- G: the screenshot case runs instead of bouncing ----
check("G1 default.git_worktrees strips to git.worktrees",
      A._decode_wire_tool("default.git_worktrees") == "git.worktrees",
      A._decode_wire_tool("default.git_worktrees"))
check("G2 the double-dotted form strips too",
      A._decode_wire_tool("default.git.worktrees") == "git.worktrees",
      A._decode_wire_tool("default.git.worktrees"))
_norm = A.normalize_action({"action": "tool", "tool": "default.git_worktrees",
                            "args": {}})
check("G3 the parse lane delivers the canonical tool call (no retry)",
      _norm == {"action": "tool", "tool": "git.worktrees", "args": {}}, _norm)
_lane = A.extract_action('{"action":"tool","tool":"default.git_worktrees","args":{}}')
check("G4 the extract lane delivers it too",
      isinstance(_lane, dict) and _lane.get("tool") == "git.worktrees", _lane)
check("G5 the ACTUAL emission (double underscore, MCP client + wire spelling)",
      A._decode_wire_tool("default.git__worktrees") == "git.worktrees",
      A._decode_wire_tool("default.git__worktrees"))
_lane2 = A.normalize_action({"action": "tool", "tool": "default.git__worktrees",
                             "args": {}})
check("G6 the parse lane delivers the double-underscore form too (no retry)",
      _lane2 == {"action": "tool", "tool": "git.worktrees", "args": {}}, _lane2)

# ---- H: the retry first line names WHICH tool failed ----------------------
# 2026-12-09 (operator: "the retry shall name WHICH tool was called wrong"):
# an invalid call earns no tool card, so the quote is its only record — the
# opener must carry the WHO in plain words, not buried JSON.
_h1 = A._invalid_action_note({"action": "tool",
                              "tool": "default.git__worktrees", "args": {}})
check("H1 the opener names the exact bad tool",
      _h1.splitlines()[0].startswith(
          'That was not a valid action: unknown tool "default.git__worktrees".'),
      _h1.splitlines()[0][:120])
_h2 = A._invalid_action_note({"action": "web"})
check("H2 an action-spelled attempt names it too",
      'unknown tool "web"' in _h2.splitlines()[0], _h2.splitlines()[0][:100])
_h3 = A._invalid_action_note({"path": "/tmp/x.py", "edits": []})
check("H3 a bare argument object says so (no tool named)",
      "no tool named (bare arguments, no envelope)" in _h3.splitlines()[0],
      _h3.splitlines()[0][:100])
check("H4 the legacy prefix survives (downstream pins match on it)",
      all(n.splitlines()[0].startswith("That was not a valid action")
          for n in (_h1, _h2, _h3, A._invalid_action_note(None, "x"))),
      "prefix changed")

# ---- R: never inventing, never touching what resolves ----
check("R1 an unknown remainder still bounces (default.flurble untouched)",
      A._decode_wire_tool("default.flurble") == "default.flurble",
      A._decode_wire_tool("default.flurble"))
check("R2 a valid dotted name is untouched (git.worktrees)",
      A._decode_wire_tool("git.worktrees") == "git.worktrees",
      A._decode_wire_tool("git.worktrees"))
check("R3 a harness action is untouched (todo.write)",
      A._decode_wire_tool("todo.write") == "todo.write",
      A._decode_wire_tool("todo.write"))
check("R4 an MCP server__tool name is untouched (no dot, never rewritten)",
      A._decode_wire_tool("default__git_worktrees") == "default__git_worktrees",
      A._decode_wire_tool("default__git_worktrees"))
check("R5 the other hallucination still bounces (shell.acceptance)",
      A._decode_wire_tool("shell.acceptance") == "shell.acceptance",
      A._decode_wire_tool("shell.acceptance"))
check("R6 the wire form still decodes (fs__read)",
      A._decode_wire_tool("fs__read") == "fs.read",
      A._decode_wire_tool("fs__read"))
_bad = A._invalid_action_note({"action": "tool", "tool": "default.flurble",
                               "args": {}})
check("R7 the unresolvable prefix still bounces as not-a-valid-action",
      "That was not a valid action" in _bad, _bad[:200])
check("R8 empty/blank names pass through",
      A._decode_wire_tool("") == "" and A._decode_wire_tool(None) == "",
      "blank handling")

# ---- I: envelope key glued onto the wire name (A98 screenshot) ----
# 2026-12-09 (session `architect`, agent A98): `tool__shell__exec` with `{}` for
# the `shell.exec` just run — name mangled AND payload dropped. Decoding the
# name lets the empty-call gate name the missing payload precisely.
check("I1 tool__shell__exec strips to shell.exec",
      A._decode_wire_tool("tool__shell__exec") == "shell.exec",
      A._decode_wire_tool("tool__shell__exec"))
_norm3 = A.normalize_action({"action": "tool", "tool": "tool__shell__exec",
                             "args": {}})
check("I2 the parse lane delivers shell.exec with its (empty) args",
      _norm3 == {"action": "tool", "tool": "shell.exec", "args": {}}, _norm3)
_en = A._empty_call_note("shell.exec", {}, _norm3)
check("I3 the empty gate then names the missing REQUIRED payload, not a guess",
      "REQUIRES `command`" in _en and "NOTHING was executed" in _en,
      _en[:200])
for _keep in ("tool__write", "tool__get", "tool__todo_update",
              "tool__flurble", "tool"):
    check("I4 %s keeps its old meaning (args-evidence branch owns it)" % _keep,
          A._decode_wire_tool(_keep) == _keep, A._decode_wire_tool(_keep))

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
