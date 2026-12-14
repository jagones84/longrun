#!/usr/bin/env python3
"""Longrun self-evolution WATCHDOG — the deterministic, IMMUTABLE supervisor.

WHY IT LIVES IN `src/` (and why it is write-locked). A self-evolution is only safe
if a broken result cannot kill the agent permanently: if the harness rewrites
itself, merges the change and the restart fails on a syntax/runtime error, the one
process that would fix the tree is the very process that no longer boots, and
evolution stops forever. The answer is a supervisor that is (a) SHIPPED with every
clone — so it must live in the repository, next to the code it guards — and
(b) impossible for the evolution to rewrite. The operator decision of 2026-12-03:
keep it inside `src/` for clonability, and HARD-CODE the write-lock in the
harness's own file-write/patch tools (`tools/matrix_guard.py`, every door: fs.write,
fs.edit, python.run and shell.exec) so that NO checkbox, switch or flag can ever
unlock it — not even the self-evolution switch, and not inside an evolution
worktree. This file is the ONE locked path (`WATCHDOG_LOCKED_REL`); see
`matrix_guard.is_watchdog_locked`.

HOW IT RUNS. Standalone, stdlib-only, no import of the harness (so a broken
`agent.py` / `__init__.py` cannot stop it): a systemd USER timer runs
`python3 <repo>/src/longrun/watchdog.py` every 60 s (`deploy/install-watchdog.sh`
installs the units for any clone). Each tick:

  * HEALTHY (`GET /` 200)  -> record `last_good = HEAD` ONLY when the RUNNING
    process started at/after the HEAD commit (`ActiveEnterTimestamp` >= the commit
    time), so a merge that landed but has NOT been restarted yet is never mistaken
    for good.
  * UNHEALTHY              -> if a distinct `last_good` exists, TAG the failed
    commit `evo/watchdog-failed-<ts>` (kept forever), `git reset --hard` the
    checkout to `last_good`, restart the unit — the healthy harness returns and can
    inspect the failed tag and fix it. Nothing is deleted; with no distinct good it
    does nothing (never a blind reset).

Deterministic: no model, no network beyond localhost. Every side effect is
overridable by env so `tests/acceptance/8c0ffca1484d_watchdog_rollback.py` drives the REAL
script on a throwaway repo.
"""
import os
import subprocess
import sys
import time
import urllib.request

REPO = os.environ.get("LONGRUN_WD_REPO") or str(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
STATE_DIR = os.environ.get("LONGRUN_WD_STATE") or os.path.join(
    os.path.expanduser("~"), ".longrun", "data", "evo")
UNIT = os.environ.get("LONGRUN_WD_UNIT", "longrun")
try:
    GRACE_SEC = int(os.environ.get("LONGRUN_WD_GRACE", "15") or "15")
except ValueError:
    GRACE_SEC = 15
HEALTH_URL = os.environ.get("LONGRUN_WD_HEALTH_URL", "http://127.0.0.1:8790/")
LOG = os.path.join(STATE_DIR, "watchdog.log")
GOOD_FILE = os.path.join(STATE_DIR, "last_good")
#: The record the RESTORED harness reads (RSI.md §5): WHICH error killed the failed
#: commit, so the agent is told the cause instead of being left to guess. One file,
#: written by this supervisor and read by `core/evolution.boot_failure`.
FAILED_FILE = os.path.join(STATE_DIR, "failed.json")


def log(msg):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), msg))
    except OSError:
        pass


def _run(argv, **kw):
    try:
        return subprocess.run(argv, capture_output=True, text=True, **kw)
    except OSError:
        return subprocess.CompletedProcess(argv, 1, "", "")


def _git(*args):
    return _run(["git", "-C", REPO] + list(args))


def head_sha():
    return _git("rev-parse", "HEAD").stdout.strip()


def commit_time():
    out = _git("log", "-1", "--format=%ct", "HEAD").stdout.strip()
    try:
        return int(out)
    except ValueError:
        return 0


def _parse_systemd_ts(out):
    """Epoch seconds from a `systemctl show -p ActiveEnterTimestamp --value` line.

    The line is e.g. `Wed 2026-12-02 23:43:27 CET` (some builds omit the weekday or
    the zone). Returns 0 when nothing parses. Factored out so a regression in the
    parse is pinnable — a widened slice used to cut the seconds off and pin the
    epoch to 0, silently keeping `last_good` stale (found live 2026-12-03).
    """
    out = str(out or "").strip()
    if not out:
        return 0
    for fmt in ("%a %Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        for cand in (out, out.rsplit(" ", 1)[0], out[:19]):
            try:
                return int(time.mktime(time.strptime(cand, fmt)))
            except ValueError:
                pass
    return 0


def start_epoch():
    """When the RUNNING unit started; 0 = unknown (treat as 'not this tree')."""
    forced = os.environ.get("LONGRUN_WD_STARTED_AT")
    if forced is not None and forced != "":
        try:
            return int(forced)
        except ValueError:
            return 0
    out = _run(["systemctl", "--user", "show", UNIT, "-p",
                "ActiveEnterTimestamp", "--value"]).stdout
    return _parse_systemd_ts(out)


def healthy():
    forced = os.environ.get("LONGRUN_WD_HEALTH_CMD")
    if forced:
        return _run(["/bin/sh", "-c", forced]).returncode == 0
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=5) as resp:
            return 200 <= int(getattr(resp, "status", 200)) < 400
    except Exception:  # noqa: BLE001 — any failure is "not healthy"
        return False


def _one_failure_cycle(text):
    """Collapse a boot-failure RESTART LOOP to the cycle that carries the cause.

    A unit that cannot boot restarts every few seconds, so `journalctl -n 120` is
    the SAME traceback repeated; taking the tail of that cut the message mid-line
    and buried the `file:line` under two copies of the loop (measured 2026-12-03 on
    a live rollback). Split on the unit's own start marker and keep the LAST cycle
    — the most recent failure, complete, with one traceback. A single cycle (or a
    forced `LONGRUN_WD_ERROR_CMD` output) is returned unchanged.
    """
    lines = (text or "").splitlines()
    starts = [i for i, ln in enumerate(lines) if ln.startswith("Starting ")]
    if len(starts) >= 2:
        lines = lines[starts[-1]:]
    return "\n".join(lines).strip()


def failed_unit_output(limit=120):
    """The failed unit's OWN last lines — the specific error the agent must fix.

    RSI.md §5 (operator, 2026-12-03): rolling back is not enough; the restored
    harness must be told *which* error killed the evolution. The unit's journal is
    the only truthful source (a SyntaxError line names the file and the line).
    Falls back to `systemctl status`, which keeps the traceback in its tail.
    `LONGRUN_WD_ERROR_CMD` is the deterministic seam for `76913556396e`.
    """
    forced = os.environ.get("LONGRUN_WD_ERROR_CMD")
    if forced:
        return _one_failure_cycle(
            _run(["/bin/sh", "-c", forced]).stdout)[-4000:]
    out = _run(["journalctl", "--user", "-u", UNIT, "-n", str(limit),
                "--no-pager", "-o", "cat"]).stdout
    if not (out or "").strip():
        out = _run(["systemctl", "--user", "status", UNIT, "--no-pager",
                    "-n", str(limit)]).stdout
    return _one_failure_cycle(out)[-4000:]


def _broken_worktree(head):
    """The worktree the FAILED merge came from: (`<path>`, `<branch>`) or ("","").

    2026-12-15 (operator: the message must name the broken worktree, so the
    fix lands in THAT worktree): the failed HEAD is the merge commit; its
    second parent is the evolution branch tip, and that branch is (still)
    checked out in one worktree whose HEAD equals it. Exact-match only —
    a moved branch names nothing rather than a wrong worktree.
    """
    parts = _git("rev-list", "--parents", "-n", "1", head).stdout.split()
    if len(parts) < 3:
        return "", ""
    side = parts[2]
    path, branch = "", ""
    cur = {}
    for ln in _git("worktree", "list", "--porcelain").stdout.splitlines() + [""]:
        if not ln.strip():
            if cur.get("HEAD") == side:
                path = cur.get("worktree", "")
                branch = (cur.get("branch", "") or "").replace(
                    "refs/heads/", "", 1)
                break
            cur = {}
            continue
        if ln.startswith("worktree "):
            cur = {"worktree": ln[len("worktree "):]}
            continue
        for key in ("branch", "HEAD"):
            if ln.startswith(key + " "):
                cur[key] = ln[len(key) + 1:]
    return path, branch


def write_failed_record(head, good, tag):
    """Persist the failure the restored harness will read (`FAILED_FILE`)."""
    import json
    wt, br = _broken_worktree(head)
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "unit": UNIT,
        "head": head,
        "last_good": good,
        "tag": tag,
        "error": failed_unit_output(),
        "worktree": wt,
        "branch": br,
    }
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = FAILED_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=1, sort_keys=True)
        os.replace(tmp, FAILED_FILE)
    except OSError:
        pass
    return rec


def main():
    cur = head_sha()
    if not cur:
        log("no HEAD in %s; skip" % REPO)
        return 0
    ok = healthy()
    if not ok:
        time.sleep(GRACE_SEC)
        ok = healthy()
    if ok:
        started = start_epoch()
        ctime = commit_time()
        if started >= ctime:
            try:
                os.makedirs(STATE_DIR, exist_ok=True)
                with open(GOOD_FILE, "w", encoding="utf-8") as fh:
                    fh.write(cur + "\n")
            except OSError:
                pass
        else:
            log("healthy but process (%s) predates HEAD (%s); keep last-good unchanged"
                % (started, ctime))
        return 0
    try:
        good = open(GOOD_FILE, encoding="utf-8").read().strip()
    except OSError:
        good = ""
    if not good or good == cur:
        log("UNHEALTHY but no distinct last-good (good=%r head=%r); nothing to roll back"
            % (good, cur))
        return 0
    tag = "evo/watchdog-failed-%s" % time.strftime("%Y%m%d-%H%M%S")
    # Capture the failure BEFORE the restart: the journal keeps the unit's own last
    # error (the SyntaxError line), and the restored harness must be told it.
    rec = write_failed_record(cur, good, tag)
    _git("tag", "-f", tag, cur)
    log("UNHEALTHY: head=%s last_good=%s -> tag %s, reset --hard %s, restart %s; "
        "failure recorded (%s)"
        % (cur, good, tag, good, UNIT, (rec.get("error") or "").strip().splitlines()[-1:]))
    _git("reset", "--hard", good)
    if not os.environ.get("LONGRUN_WD_NO_RESTART"):
        _run(["systemctl", "--user", "restart", UNIT])
    return 0


if __name__ == "__main__":
    sys.exit(main())
