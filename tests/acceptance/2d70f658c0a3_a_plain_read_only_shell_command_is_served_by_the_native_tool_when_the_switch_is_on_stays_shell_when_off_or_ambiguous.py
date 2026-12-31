#!/usr/bin/env python3
"""2d70f658c0a3 — a plain read-only shell command is served by the native tool when the switch is on stays shell when off or ambiguous

WHY (measured 2026-12-31): a session kept prefixing every follow-up read with a
whole `cd <worktree> && cat file` / `ls dir` / `grep -r pat dir` shell hop. The
command was UNAMBIGUOUSLY a single read-only verb, yet it paid for a bash process
and lost the structured result. With `limits.shell_rewrite_reads` on, such a
command is served by the native tool (`fs.read` / `glob.list` / `grep.search`) and
the reply names it (`rewritten_to`). ANY doubt — a shell metacharacter, a glob, an
unmodelled flag, the switch off — runs the REAL shell byte-for-byte.

  A  switch ON: `cat F` -> fs.read, `grep -rn P T` -> grep.search, `ls [D]` and
     `find [D]` -> glob.list; the shell is never spawned; `rewritten_to` names it
  B  switch ON: the working directory is carried onto the native tool (workspace)
  C  switch ON but the command is NOT a plain read (metacharacter, glob, extra
     arg, unmodelled flag, a bare command) -> the real shell runs, no rewrite
  D  switch OFF: an otherwise-rewritable command runs the real shell, unchanged
  E  a result the native tool cannot produce (dispatch returns a non-dict or
     raises) falls back to the shell instead of inventing an answer

Deterministic: `_shell` and `_dispatch_execute_raw` are stubbed; no process, no
network, no model.
Run: python3 tests/acceptance/2d70f658c0a3_a_plain_read_only_shell_command_is_served_by_the_native_tool_when_the_switch_is_on_stays_shell_when_off_or_ambiguous.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-2d70f6-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _d in ("cfg", "sessions", "data"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# --- stubs: record which door each command took -----------------------------
_shell_calls = []
_disp_calls = []
_disp_result = {"ok": True, "stdout": "NATIVE"}


def _shell_stub(args, run_id=None):
    _shell_calls.append(dict(args or {}))
    return {"ok": True, "exit_code": 0, "stdout": "SHELL", "stderr": ""}


def _disp_stub(tool, args, run_id=None):
    _disp_calls.append((tool, dict(args or {})))
    return dict(_disp_result) if isinstance(_disp_result, dict) else _disp_result


_real_shell = T._shell
_real_disp = T._dispatch_execute_raw
T._shell = _shell_stub
T._dispatch_execute_raw = _disp_stub
_switch_env = "LONGRUN_SHELL_REWRITE_READS"
_old_switch = os.environ.get(_switch_env)


def _on():
    os.environ[_switch_env] = "1"
    _shell_calls.clear()
    _disp_calls.clear()


def _off():
    os.environ[_switch_env] = "0"
    _shell_calls.clear()
    _disp_calls.clear()


try:
    # A — switch ON, the four plain read forms reach the native tool.
    _on()
    r = T._shell_hinted({"command": "cat foo.txt", "workspace": "/w"}, "2d70f658c0a3")
    check("A1 `cat F` is served by fs.read", r.get("rewritten_to") == "fs.read", r)
    check("A2 `cat F` never spawns the shell", _shell_calls == [], _shell_calls)
    check("A3 `cat F` dispatched fs.read with the bare path",
          len(_disp_calls) == 1 and _disp_calls[0][0] == "fs.read"
          and _disp_calls[0][1].get("path") == "foo.txt", _disp_calls)

    _on()
    r = T._shell_hinted({"command": "grep -rn PAT src", "workspace": "/w"}, "2d70f658c0a3")
    check("A4 `grep -rn P T` is served by grep.search",
          r.get("rewritten_to") == "grep.search" and _shell_calls == [], (r, _shell_calls))
    check("A5 grep.search got the pattern and the path",
          _disp_calls and _disp_calls[0][0] == "grep.search"
          and _disp_calls[0][1].get("pattern") == "PAT"
          and _disp_calls[0][1].get("path") == "src", _disp_calls)

    _on()
    r = T._shell_hinted({"command": "grep -i pat f"}, "2d70f658c0a3")
    check("A6 `grep -i` becomes ignore_case",
          _disp_calls and _disp_calls[0][1].get("ignore_case") is True, _disp_calls)

    _on()
    r = T._shell_hinted({"command": "ls"}, "2d70f658c0a3")
    check("A7 a bare `ls` is served by glob.list with the `*` pattern",
          r.get("rewritten_to") == "glob.list"
          and _disp_calls[0][1].get("pattern") == "*"
          and _disp_calls[0][1].get("root") == ".", (r, _disp_calls))

    _on()
    r = T._shell_hinted({"command": "ls sub"}, "2d70f658c0a3")
    check("A8 `ls D` roots the glob at D",
          _disp_calls and _disp_calls[0][1].get("pattern") == "*"
          and _disp_calls[0][1].get("root") == "sub", _disp_calls)

    _on()
    r = T._shell_hinted({"command": "find src"}, "2d70f658c0a3")
    check("A9 `find D` is served by glob.list with the `**/*` pattern",
          r.get("rewritten_to") == "glob.list"
          and _disp_calls[0][1].get("pattern") == "**/*"
          and _disp_calls[0][1].get("root") == "src", (r, _disp_calls))

    # B — the working directory is carried onto the native tool.
    _on()
    r = T._shell_hinted({"command": "cat foo.txt", "workspace": "/w"}, "2d70f658c0a3")
    check("B1 the workspace is carried onto the native tool",
          _disp_calls[0][1].get("workspace") == "/w", _disp_calls)
    check("B2 the reply names the tool and keeps the original command",
          r.get("rewritten_to") == "fs.read" and r.get("shell_command") == "cat foo.txt",
          r)

    # C — switch ON but NOT a plain read: the real shell runs.
    for cmd in ("cat a.txt && echo hi", "cat *.py", "cat a b", "grep -c p f",
                "grep p", "git status", "cat -n f", "ls -la", "cat f > out"):
        _on()
        r = T._shell_hinted({"command": cmd}, "2d70f658c0a3")
        check("C %r runs the real shell, never rewritten" % cmd,
              len(_shell_calls) == 1 and "rewritten_to" not in r,
              (cmd, r, _shell_calls))

    # D — switch OFF: the rewrite never happens.
    _off()
    r = T._shell_hinted({"command": "cat foo.txt", "workspace": "/w"}, "2d70f658c0a3")
    check("D1 switch off: `cat F` runs the real shell",
          len(_shell_calls) == 1 and "rewritten_to" not in r, (r, _shell_calls))
    check("D2 switch off: the native door is never even consulted", _disp_calls == [],
          _disp_calls)

    # E — a native tool that cannot answer falls back to the shell.
    _on()
    _disp_result = "not-a-dict"
    r = T._shell_hinted({"command": "cat foo.txt"}, "2d70f658c0a3")
    check("E1 a non-dict native result falls back to the shell",
          len(_shell_calls) == 1 and "rewritten_to" not in r, (r, _shell_calls))
    _on()
    _disp_result = {"ok": True}


    def _disp_raises(tool, args, run_id=None):
        _disp_calls.append((tool, dict(args or {})))
        raise RuntimeError("native tool blew up")

    T._dispatch_execute_raw = _disp_raises
    r = T._shell_hinted({"command": "cat foo.txt"}, "2d70f658c0a3")
    check("E2 a native tool that raises falls back to the shell",
          len(_shell_calls) == 1 and "rewritten_to" not in r, (r, _shell_calls))
finally:
    T._shell = _real_shell
    T._dispatch_execute_raw = _real_disp
    if _old_switch is None:
        os.environ.pop(_switch_env, None)
    else:
        os.environ[_switch_env] = _old_switch

print("\n---\n2d70f658c0a3: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
