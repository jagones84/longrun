#!/usr/bin/env python3
"""5d84f797bbaf — the battery has ONE lock home and a flag agents check first.

WHY (operator order + incident, 2027-01-01): two sessions launched the full
battery "independently" on one host. The host lock existed, but its home was
DERIVED from XDG_RUNTIME_DIR: desktop/service shells locked under
/run/user/<uid>, plain ssh/agent shells under ~/.longrun — two lock files,
two batteries, no mutual exclusion, and no way to ask "is one running?"
before launching. The operator's rule: one battery at a time, a FLAG that
anyone can check first (`battery.sh --status`), targeted selections for a
change, the full battery only from the Janitor at the end of its round
(the launch discipline itself lives in the general prompt).

This pin locks the mechanism, drift-proof, against the real tests/battery.sh:
  A  the lock home is NOT derived from XDG_RUNTIME_DIR (one home for every
     caller: $HOME/.longrun, or an explicit LONGRUN_BATTERY_LOCK_DIR);
  B  `--status` with no holder reports NOT RUNNING, exit 1, no side effects;
  C  `--status` with a holder whose pid is ALIVE reports RUNNING with the
     holder line (pid/root/started/selection), exit 0;
  D  `--status` with a holder whose pid is DEAD reports NOT RUNNING (stale),
     exit 1;
  E  the holder record a real run writes carries the selection.
"""
import os
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BATT = os.path.join(ROOT, "tests", "battery.sh")

src = open(BATT).read()

# A — one lock home, never XDG-derived.
m = re.search(r'^LOCK_BASE="([^"]*)"', src, re.M)
assert m, "LOCK_BASE assignment not found in battery.sh"
assert "XDG_RUNTIME_DIR" not in m.group(1), (
    f"lock home is still XDG-derived ({m.group(1)!r}): shells with and without "
    "XDG_RUNTIME_DIR lock DIFFERENT files and two batteries run at once")
assert "LONGRUN_BATTERY_LOCK_DIR" in m.group(1) and ".longrun" in m.group(1), (
    f"lock home must be $HOME/.longrun with an explicit override, got {m.group(1)!r}")
assert '"${1:-}" = "--status"' in src, "battery.sh has no --status flag handler"

with tempfile.TemporaryDirectory() as td:
    env = dict(os.environ, LONGRUN_BATTERY_LOCK_DIR=td)
    env.pop("XDG_RUNTIME_DIR", None)

    def status():
        return subprocess.run(["bash", BATT, "--status"], env=env,
                              capture_output=True, text=True, timeout=30)

    # B — nothing running.
    r = status()
    assert r.returncode == 1 and "NOT RUNNING" in r.stdout, (r.returncode, r.stdout)
    assert not os.path.exists(os.path.join(td, "longrun-battery.lock")), \
        "--status touched the lock file (side effect)"

    # C — a live holder.
    sleeper = subprocess.Popen(["sleep", "60"])
    try:
        holder = os.path.join(td, "longrun-battery.holder")
        with open(holder, "w") as f:
            f.write(f"pid={sleeper.pid} root=/some/worktree "
                    f"started=2027-01-01T00:00:00Z selection=ALL FULL\n")
        r = status()
        assert r.returncode == 0 and "BATTERY RUNNING" in r.stdout \
            and str(sleeper.pid) in r.stdout, (r.returncode, r.stdout)
    finally:
        sleeper.kill()
        sleeper.wait()

    # D — the same holder, now stale.
    time.sleep(0.2)
    r = status()
    assert r.returncode == 1 and "NOT RUNNING" in r.stdout, (r.returncode, r.stdout)

# E — the holder a run writes carries its selection.
assert re.search(r"printf 'pid=\%s root=\%s started=\%s selection=\%s", src), \
    "the holder record does not carry the selection"

print("5d84f797bbaf OK: one lock home, --status flag reports live/stale/absent holder")
