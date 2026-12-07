#!/usr/bin/env python3
"""76913556396e — a rolled-back evolution TELLS the restored agent which error killed it.

RSI.md §5 (operator, 2026-12-03): restoring the previous version is only half the
loop. A broken self-evolution is rolled back and its commit is preserved as
`evo/watchdog-failed-<ts>`; the RESTORED harness must then hand the agent the
specific cause (the unit's own journal tail, e.g. the `SyntaxError` line) and the
instruction to fix it — otherwise the agent can only guess.

Pinned here, deterministically (throwaway repo, stubbed health, fake unit output):
  * the REAL `src/longrun/watchdog.py` records ONE failure (`<state>/failed.json`)
    with head, last_good, tag and the captured error text — before the restart;
  * `core/evolution.boot_failure()` is its only reader; `ack_boot_failure()` clears it;
  * `boot_failure_block()` names the preserved tag AND the error, and tells the agent
    to fix the root cause and acknowledge;
  * the block rides the CURRENT user turn (`agent.user_turn_context`), never the
    system prompt (prefix-cache rule);
  * the `selfevolve` tool exposes `failure` / `ack-failure`.

No network, no server, no model.
Run: python3 tests/acceptance/76913556396e_evo_failure_reported.py
"""
import inspect
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(REPO, "src", "longrun", "watchdog.py")
SYNTAX_LINE = ("  File \"/repo/src/longrun/core/server.py\", line 415\n"
               "    def broken(:\n"
               "SyntaxError: invalid syntax")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


def _git(root, *a):
    return subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True)


def run_wd(env):
    e = dict(os.environ)
    e.update(env)
    return subprocess.run([sys.executable, SCRIPT], env=e, capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    state = os.path.join(d, "state")
    os.makedirs(repo)
    os.makedirs(state)
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("a\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    good = _git(repo, "rev-parse", "HEAD").stdout.strip()
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("b\n")           # the "broken" self-evolution commit
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "evo(broken): landed and does not boot")
    broken = _git(repo, "rev-parse", "HEAD").stdout.strip()
    with open(os.path.join(state, "last_good"), "w") as fh:
        fh.write(good + "\n")

    err_script = os.path.join(d, "err.sh")
    with open(err_script, "w") as fh:
        fh.write("#!/bin/sh\ncat <<'EOF'\n" + SYNTAX_LINE + "\nEOF\n")
    os.chmod(err_script, 0o755)

    run_wd({"LONGRUN_WD_REPO": repo, "LONGRUN_WD_STATE": state,
            "LONGRUN_WD_GRACE": "0", "LONGRUN_WD_NO_RESTART": "1",
            "LONGRUN_WD_HEALTH_CMD": "false", "LONGRUN_WD_STARTED_AT": "0",
            "LONGRUN_WD_ERROR_CMD": err_script})

    rec_path = os.path.join(state, "failed.json")
    rec = {}
    try:
        with open(rec_path, encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError):
        pass

    check("A1 the watchdog writes ONE failure record", bool(rec), rec_path)
    check("A2 it names the FAILED head and the preserved tag",
          rec.get("head") == broken and str(rec.get("tag") or "").startswith(
              "evo/watchdog-failed-"), rec)
    check("A3 it names the rollback target (last_good)", rec.get("last_good") == good,
          rec.get("last_good"))
    check("A4 it carries the unit's OWN error text (file+line, SyntaxError)",
          "server.py" in (rec.get("error") or "")
          and "SyntaxError" in (rec.get("error") or ""), rec.get("error"))
    check("A5 the failed commit is still TAGGED (nothing deleted)",
          broken in _git(repo, "tag", "-l", "evo/watchdog-failed-*",
                         "--format=%(objectname)").stdout)

    sys.path.insert(0, os.path.join(REPO, "src"))
    os.environ["LONGRUN_WD_STATE"] = state
    from longrun.core import evolution as evo  # noqa: E402

    got = evo.boot_failure()
    check("B1 core.evolution.boot_failure() reads the watchdog's record",
          bool(got) and got.get("tag") == rec.get("tag"), got)

    block = evo.boot_failure_block()
    check("B2 the block names the preserved tag", rec.get("tag") in block, block[:200])
    check("B3 the block carries the SPECIFIC error", "SyntaxError" in block
          and "server.py" in block, block[:300])
    check("B4 the block tells the agent to fix and to acknowledge",
          "fix the ROOT CAUSE" in block and "ack-failure" in block, block[:300])
    # 2026-12-03 (operator: *"the harness shall tell which error … is there a log that
    # can be referenced to the agent?"*): the block must name the references that
    # ACTUALLY work for the agent — the tool (the state dir is read-denied), the tag
    # for the diff, and the operator-only logs. Naming a path the agent cannot open
    # would cost a denied turn, which is the defect this pins.
    check("B5 the block names the unit and the rollback timestamp",
          rec.get("unit", "longrun") in block
          and (not rec.get("ts") or rec["ts"] in block), block[:400])
    check("B6 the block says HOW to read the record (the tool, not a path)",
          "evolve" in block and "action `failure`" in block
          and "OUTSIDE your read fence" in block, block[:600])
    check("B7 the block points at the deeper logs (watchdog.log + journalctl)",
          "watchdog.log" in block and "journalctl --user -u" in block, block[-500:])
    check("B8 the block stays bounded (the prompt never bloats)",
          len(block) < 4000, len(block))

    from longrun.agent import agent as _ag  # noqa: E402
    src = inspect.getsource(_ag.user_turn_context)
    check("C1 the report rides the CURRENT user turn (one owner)",
          "boot_failure_block" in src)
    from longrun.model import prompt as _prompt
    check("C2 it is NOT in the system prompt sections",
          "boot_failure" not in inspect.getsource(_prompt))

    cleared = evo.ack_boot_failure()
    check("D1 ack-failure clears the record", cleared.get("ok") and not os.path.exists(rec_path))
    check("D2 after the ack there is no block and no failure",
          evo.boot_failure() is None and evo.boot_failure_block() == "")

    from longrun.tools import tools as _tools
    tsrc = inspect.getsource(_tools._evolve)
    check("E1 the evolve tool exposes failure / ack-failure",
          "ack-failure" in tsrc and '"failure"' in tsrc)

    # --- F: a restart LOOP is one cycle, not N copies of the same traceback ----
    # Measured on the live rollback of 2026-12-03 20:40: the journal tail held the
    # same traceback three times, so the 1600-char report started mid-line (`…7`).
    # The cause must appear ONCE, complete, with its file:line.
    import importlib.util
    _spec = importlib.util.spec_from_file_location("lr_watchdog_v1514", SCRIPT)
    _wd = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_wd)
    _cycle = (
        "Starting longrun.service - Longrun — local agent harness (always-on).\n"
        "Started longrun.service - Longrun — local agent harness (always-on).\n"
        "Traceback (most recent call last):\n"
        '  File "/r/src/longrun/__init__.py", line 87\n'
        "    def broken(:\n"
        "SyntaxError: invalid syntax\n"
        "longrun.service: Failed with result 'exit-code'.\n"
        "longrun.service: Scheduled restart job, restart counter is at 19.\n")
    _one = _wd._one_failure_cycle(_cycle * 3)
    check("F1 a boot loop collapses to ONE complete failure cycle",
          _one.startswith("Starting ") and _one.count("SyntaxError") == 1
          and "__init__.py" in _one and "line 87" in _one and "counter is at" in _one,
          _one[:200])
    check("F2 a single cycle is returned unchanged (no false collapse)",
          _wd._one_failure_cycle(_cycle).count("SyntaxError") == 1
          and _wd._one_failure_cycle("plain error") == "plain error")
    check("F3 the captured error keeps the file:line, never a mid-line start",
          "def broken(:" in _one and _one.splitlines()[0].startswith("Starting "),
          _one[:120])

print("\n---\nv1514: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
