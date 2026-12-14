#!/usr/bin/env python3
"""cd0b693746c1 — a shell command that is a bare action JSON is refused by name.

WHY (measured, session `telegram`, 2026-12-13/14): the model emitted its turn
ACTION as the `command` of a `shell.exec` call three times —
`{"action":"todo.write",…}`, `{"action":"todo.update",…}`, `{"action":"batch",…}`
— and bash answered the only thing it can for a JSON blob used as a command:
`action:batch: command not found` (exit 127). The observation never named the
real mistake, so the model retried the same shape. A JSON object is never a
shell command; `shell.exec` must refuse it by name instead of spawning bash.

  A  a bare `{"action":"batch",…}` command is refused and `_shell` is never run
  B  a bare `{"action":"todo.write",…}` command is refused the same way
  C  a bare JSON object that carries no action key is still refused (never a command)
  D  a REAL command passes straight through to `_shell` unchanged
  E  a command that merely CONTAINS JSON (quoted, piped) is NOT intercepted
  F  the refusal names the field mistake (an action must be the turn action)

Deterministic: `_shell` is stubbed; no process, no network, no model.
Run: python3 tests/acceptance/cd0b693746c1_a_shell_command_that_is_a_bare_action_json_object_is_refused_by_name_never_run_through_bash.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-cd0b69-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


_real = T._shell
_calls = []


def stub_ok(result):
    """Replace `_shell` with a recorder that returns a fixed success."""
    def _stub(args, run_id=None):
        _calls.append(args)
        return dict(result)
    T._shell = _stub


try:
    # A — the exact batch blob the model smuggled in.
    stub_ok({"ok": True, "exit_code": 0, "stdout": "RAN", "stderr": ""})
    _calls.clear()
    blob = '{"action":"batch","calls":[{"tool":"fs.read","args":{"path":"x"}}]}'
    r = T._shell_hinted({"command": blob}, "cd0b693746c1")
    check("A1 the action blob is refused", r.get("ok") is False, r)
    check("A2 _shell is NEVER run for it", _calls == [], _calls)
    check("A3 the refusal explains it is not a shell command",
          "not a shell command" in str(r.get("error", "")).lower(), r.get("error"))

    # B — the todo.write blob.
    _calls.clear()
    blob2 = '{"action":"todo.write","todos":[{"label":"x","deps":[]}]}'
    r = T._shell_hinted({"command": blob2}, "cd0b693746c1")
    check("B1 the todo.write blob is refused", r.get("ok") is False, r)
    check("B2 _shell is NEVER run for it", _calls == [], _calls)

    # C — a bare JSON object that carries no action key is still not a command.
    _calls.clear()
    r = T._shell_hinted({"command": '{"foo": 1}'}, "cd0b693746c1")
    check("C1 a non-action bare JSON object is refused too", r.get("ok") is False, r)
    check("C2 _shell is NEVER run for it", _calls == [], _calls)

    # D — a real command passes straight through.
    stub_ok({"ok": True, "exit_code": 0, "stdout": "RAN", "stderr": ""})
    _calls.clear()
    r = T._shell_hinted({"command": "git status --porcelain"}, "cd0b693746c1")
    check("D1 a real command is passed to _shell", len(_calls) == 1, _calls)
    check("D2 its result comes back unchanged", r.get("stdout") == "RAN", r)

    # E — a command that merely CONTAINS JSON (quoted/piped) is NOT intercepted.
    _calls.clear()
    r = T._shell_hinted(
        {"command": "curl -s -d '{\"action\":\"x\"}' http://127.0.0.1:9/"}, "cd0b693746c1")
    check("E1 a command that contains JSON is still run", len(_calls) == 1, _calls)

    # F — the refusal points at the real mistake (wrong field for an action).
    r = T._shell_hinted({"command": blob}, "cd0b693746c1")
    err = str(r.get("error", ""))
    check("F1 the refusal names the wrong-field mistake",
          "action" in err.lower() and ("field" in err.lower()
                                       or "wrong" in err.lower()), err)
finally:
    T._shell = _real

print("\n---\ncd0b693746c1: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
