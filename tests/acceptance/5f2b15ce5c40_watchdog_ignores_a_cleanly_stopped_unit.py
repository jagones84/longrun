#!/usr/bin/env python3
"""5f2b15ce5c40 — the watchdog must NOT roll back a merge that landed while the
unit was cleanly STOPPED.

WHY (measured 2026-12-13 23:07–23:17, rollback of the healthy commit e65c1c76):
a bulk stop took `longrun` down CLEANLY at 23:07:48 (the failure record's own
error tail ends with `Stopped longrun.service`, no traceback). The unit stayed
down for ten minutes; the 23:16:09 merge of e65c1c76 landed while it was down,
so the next tick saw `head != last_good` with the probe failing (connection
refused — nothing listens on :8790). The watchdog concluded "boot failure",
tagged e65c1c76 and reset the checkout to 280bc238 — even though the tree was
byte-identical to the running HEAD minutes later (`e65c1c76^{tree} ==
00a1261b == HEAD^{tree}`) and the unit has served `GET /` 200 ever since it was
restarted. A cleanly STOPPED unit is not a failed boot: the unit's
`ActiveState` is the signal the port probe lacks.

Pinned here (the fix is the deploy/ seam — `src/longrun/watchdog.py` is
hard-locked, so the INSTALLED unit must set the seam):
  * A1 the installed unit sets `LONGRUN_WD_HEALTH_CMD` to the shipped wrapper;
  * A2 the wrapper exists and is executable, and the repo does NOT pin it
    (the repo ships the code, the clone's unit points at the clone's copy);
  * B  a unit that reports `inactive` (cleanly stopped) is NOT rolled back —
    the watchdog keeps last-good unchanged;
  * C  CONTROL: a unit that reports `failed` (a real boot failure) IS rolled
    back — without this the test could not tell "the wrapper held the net"
    from "the net was removed";
  * D  a unit that reports `active` while the port probe fails (hung process)
    is ALSO rolled back — the wrapper must never mask a hung unit.
"""
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(REPO, "src", "longrun", "watchdog.py")
INSTALLER = os.path.join(REPO, "deploy", "install-watchdog.sh")
WRAPPER = os.path.join(REPO, "deploy", "watchdog-health.sh")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *a):
    return subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True)


def run_wd(env):
    e = dict(os.environ)
    e.update(env)
    return subprocess.run([sys.executable, SCRIPT], env=e, capture_output=True, text=True)


# ── A: the INSTALLED unit must point the health probe at the wrapper ─────────
with open(INSTALLER, encoding="utf-8") as fh:
    inst = fh.read()
m = re.search(r"^Environment=LONGRUN_WD_HEALTH_CMD=(.*)$", inst, re.M)
check("A1 the installed unit sets LONGRUN_WD_HEALTH_CMD to the shipped wrapper",
      bool(m) and "$REPO" in m.group(1) and "watchdog-health.sh" in m.group(1),
      "no LONGRUN_WD_HEALTH_CMD line naming watchdog-health.sh in the unit heredoc")

check("A2 the wrapper is shipped executable and NOT pinned by the repo",
      os.path.isfile(WRAPPER) and os.access(WRAPPER, os.X_OK),
      "deploy/watchdog-health.sh missing or not executable")

# ── B/C/D: drive the REAL watchdog on a throwaway repo ───────────────────────
def scenario(d, state):
    """A repo whose HEAD is one commit ahead of last_good (the merge landed)."""
    repo = os.path.join(d, "repo")
    os.makedirs(repo)
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("good\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "good")
    good = _git(repo, "rev-parse", "HEAD").stdout.strip()
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("merged while stopped\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "merge landed while the unit was down")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    with open(os.path.join(state, "last_good"), "w") as fh:
        fh.write(good + "\n")
    return repo, good, head


def drive(d, state, unit_state):
    repo, good, head = scenario(d, state)
    # A stub `systemctl` the wrapper execs: reports the given ActiveState.
    bin_d = os.path.join(d, "bin")
    os.makedirs(bin_d)
    stub = os.path.join(bin_d, "systemctl")
    # The wrapper calls: systemctl --user show <unit> -p ActiveState --value
    # ($1=--user $2=show $3=<unit> $4=-p $5=ActiveState $6=--value).
    with open(stub, "w") as fh:
        fh.write("#!/bin/sh\n"
                 "if [ \"$2\" = show ] && [ \"$5\" = ActiveState ]; then echo '%s'\n" % unit_state)
        fh.write("else echo 'unknown'\nfi\n")
    os.chmod(stub, 0o755)
    run_wd({"LONGRUN_WD_REPO": repo, "LONGRUN_WD_STATE": state,
            "LONGRUN_WD_GRACE": "0", "LONGRUN_WD_NO_RESTART": "1",
            "LONGRUN_WD_STARTED_AT": "0",
            # The probe fails (curl to a dead port), then the wrapper asks the
            # STUB systemctl for ActiveState — the wrapper's own env seam makes
            # the unit state injectable without touching the real systemd.
            "LONGRUN_WD_HEALTH_CMD":
                "LONGRUN_WD_HEALTH_URL=http://127.0.0.1:1/ "
                "LONGRUN_WD_SYSTEMCTL=%s %s" % (stub, os.path.join(REPO, "deploy", "watchdog-health.sh")),
            "PATH": bin_d + os.pathsep + os.environ["PATH"]})
    now = _git(repo, "rev-parse", "HEAD").stdout.strip()
    tags = _git(repo, "tag", "-l", "evo/watchdog-failed-*").stdout.strip()
    return head, now, tags


with tempfile.TemporaryDirectory() as d:
    state = os.path.join(d, "state")
    os.makedirs(state)
    head, now, tags = drive(d, state, "inactive")
    check("B a cleanly stopped (inactive) unit is NOT rolled back",
          now == head and not tags, "now=%s head=%s tags=%r"
          % (now[:8], head[:8], tags))

with tempfile.TemporaryDirectory() as d:
    state = os.path.join(d, "state")
    os.makedirs(state)
    head, now, tags = drive(d, state, "failed")
    check("C CONTROL: a failed unit IS still rolled back",
          now != head and bool(tags), "now=%s head=%s tags=%r"
          % (now[:8], head[:8], tags))

with tempfile.TemporaryDirectory() as d:
    state = os.path.join(d, "state")
    os.makedirs(state)
    head, now, tags = drive(d, state, "active")
    check("D a hung unit (active but not serving) IS still rolled back",
          now != head and bool(tags), "now=%s head=%s tags=%r"
          % (now[:8], head[:8], tags))

print("\n---\n5f2b15ce5c40: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
