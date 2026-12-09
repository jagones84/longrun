#!/usr/bin/env python3
"""b5a1d1a3522e — the watchdog must OUTWAIT the harness's own cold boot.

WHY (measured 2026-12-09 21:24:03, rollback of the healthy commit 63d3abf4):
the harness needs ~21-25 s to answer `GET /` because the MCP clients connect
during boot (github 16 s, chrome-devtools spawn), while the watchdog shipped
with `LONGRUN_WD_GRACE=15` — so a tick that started at 21:23:47 declared the
service DEAD at 21:24:02.97, nine hundredths of a second before the unit came
up at 21:24:03.06. The watchdog then tagged a commit that boots FINE (proven by
running it on :8899 -> HTTP 200) and reset the checkout for nothing. The grace
is the ONE knob that decides whether a slow-but-healthy boot survives, so it
must be installed with a value that outlasts the real boot.

Pinned here:
  * A1 the INSTALLED unit sets `LONGRUN_WD_GRACE` (not the 15 s fallback);
  * A2 the value is >= 30 s (the measured boot was 21 s; 30 keeps margin and
    still catches a real failure inside one 60 s timer tick);
  * A3 the watchdog reads that env seam (`deploy/` is the only file we may
    edit — `src/longrun/watchdog.py` is hard-locked, so the seam is the fix);
  * B  a boot that becomes healthy INSIDE the grace is NOT rolled back;
  * C  CONTROL: the same slow boot with `GRACE=0` IS rolled back — without
       this the test could not tell "the grace saved it" from "the check never
       ran".

Run: python3 tests/acceptance/b5a1d1a3522e_the_watchdog_waits_long_enough_for_the_harness_own_restart_so_a_healthy_build_is_never_rolled_back.py
"""
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(REPO, "src", "longrun", "watchdog.py")
INSTALLER = os.path.join(REPO, "deploy", "install-watchdog.sh")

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


# ── A: the INSTALLED unit must carry the grace, sized for a real boot ─────────
with open(INSTALLER, encoding="utf-8") as fh:
    inst = fh.read()
m = re.search(r"^Environment=LONGRUN_WD_GRACE=(\d+)\s*$", inst, re.M)
check("A1 the installed watchdog unit sets LONGRUN_WD_GRACE (not the bare 15s fallback)",
      bool(m), inst[:0] or "no 'Environment=LONGRUN_WD_GRACE=<n>' line in the unit heredoc")
grace = int(m.group(1)) if m else 0
check("A2 the installed grace outlasts the measured 21s cold boot (>= 30s)", grace >= 30, grace)

with open(SCRIPT, encoding="utf-8") as fh:
    wd_src = fh.read()
check("A3 the watchdog reads the LONGRUN_WD_GRACE seam the unit sets",
      'os.environ.get("LONGRUN_WD_GRACE"' in wd_src)


# ── B/C: drive the REAL script on a throwaway repo ───────────────────────────
def scenario(d, grace, settle_after=3):
    """A repo whose 'boot' becomes healthy `settle_after` seconds in."""
    repo = os.path.join(d, "repo")
    state = os.path.join(d, "state")
    os.makedirs(repo)
    os.makedirs(state)
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("good\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "good")
    good = _git(repo, "rev-parse", "HEAD").stdout.strip()
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("slow-boot\n")          # healthy, but only after a while
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "slow but healthy")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    with open(os.path.join(state, "last_good"), "w") as fh:
        fh.write(good + "\n")
    up = os.path.join(state, "up")
    # the service comes up `settle_after` seconds into the watchdog's wait
    boot = subprocess.Popen(["/bin/sh", "-c", "sleep %s; : > %s" % (settle_after, up)])
    run_wd({"LONGRUN_WD_REPO": repo, "LONGRUN_WD_STATE": state,
            "LONGRUN_WD_GRACE": str(grace), "LONGRUN_WD_NO_RESTART": "1",
            "LONGRUN_WD_STARTED_AT": "0",
            "LONGRUN_WD_HEALTH_CMD": "test -f %s" % up})
    # Join the simulated boot BEFORE the caller drops the temp dir, so the stub
    # cannot outlive it (a stray `: > up` on a removed path is noise, and the
    # CONTROL case must really observe the service come up, not a failed touch).
    boot.wait()
    now = _git(repo, "rev-parse", "HEAD").stdout.strip()
    tags = _git(repo, "tag", "-l", "evo/watchdog-failed-*").stdout.strip()
    return head, now, tags


with tempfile.TemporaryDirectory() as d:
    head, now, tags = scenario(os.path.join(d, "b"), grace=5)
    check("B a boot that comes up INSIDE the grace is NOT rolled back",
          now == head and not tags, "%s != %s tags=%r" % (now[:8], head[:8], tags))

with tempfile.TemporaryDirectory() as d:
    head, now, tags = scenario(os.path.join(d, "c"), grace=0)
    check("C CONTROL: the same slow boot with grace=0 IS rolled back",
          now != head and bool(tags), "now=%s head=%s tags=%r"
          % (now[:8], head[:8], tags))

print("\n---\nb5a1d1a3522e: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
