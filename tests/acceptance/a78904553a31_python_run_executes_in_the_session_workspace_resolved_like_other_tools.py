#!/usr/bin/env python3
"""a78904553a31 — `python.run` executes in the SESSION workspace (resolved like other tools).

WHY (measured, session `architect`): a snippet doing `sys.path.insert(0, 'src')` failed
with `ModuleNotFoundError: No module named 'longrun'` because the file was executed from
the per-run SANDBOX scratch dir (`~/.longrun/data/sandbox/<sid>/`), not the project.
Fix: `_python` resolves the session workspace (`rules.resolve_workspace`) and runs there.

This is a BEHAVIOURAL pin: it captures the `workspace`/cwd the spawned command is given
by intercepting `sandbox.run` (a live spawn is impractical/irrelevant to the assertion).

Run: python3 tests/acceptance/a78904553a31_python_run_executes_in_the_session_workspace_resolved_like_other_tools.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-d-python-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import rules            # noqa: E402
from longrun.tools import tools as T        # noqa: E402
from longrun.tools import sandbox as SB     # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


WS = os.path.join(TMP, "myproject")
os.makedirs(WS)
rules.set_workspace(WS)

captured = {}


def fake_run(command, run_id=None, timeout=None, workspace=None, backend=None,
             job_id=None, trust=None):
    captured["workspace"] = workspace
    captured["command"] = command
    parts = str(command).split()
    name = parts[-1] if parts else ""
    captured["script_present"] = bool(workspace and name
                                      and os.path.exists(os.path.join(workspace, name)))
    return {"exit_code": 0, "stdout": "ok", "stderr": "",
            "backend": "none(host)", "sandboxed": False}


SB.run = fake_run
res = T.execute("python", {"code": "print(1)"}, run_id="d1")

check("D1 python.run ran", isinstance(res, dict) and res.get("ok") is True, res)
check("D2 the snippet is staged in the SESSION workspace",
      captured.get("script_present") is True, captured)
check("D3 the subprocess runs with cwd == the session workspace",
      captured.get("workspace") is not None
      and os.path.realpath(captured["workspace"]) == os.path.realpath(WS), captured)
check("D4 the interpreter is invoked on the staged file",
      str(captured.get("command", "")).startswith("python3 "), captured)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
