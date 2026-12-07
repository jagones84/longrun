#!/usr/bin/env python3
"""8c0ffca1484d — the self-evolution WATCHDOG rolls back a broken tree, keeps the failure.

Requirement 3 of the RSI spec (the most critical): a self-evolution that lands in the
checkout and then fails on restart must not kill the agent. The watchdog lives INSIDE
the repository (`src/longrun/watchdog.py`, shipped to every clone) and is run by a
systemd user timer; it must, deterministically:
  * tag the FAILED commit (`evo/watchdog-failed-*`, kept for inspection) and reset the
    checkout to the last-known-good — NEVER deleting the failure;
  * record a new last-known-good ONLY when the RUNNING process is really this tree
    (its start >= the HEAD commit), so a merge that has not been restarted yet is not
    mistaken for good.

The REAL script is driven here on a throwaway repo with all side effects overridable
(no real restart, a stubbed health, a pinned process start). No network, no server.
Run: python3 tests/acceptance/8c0ffca1484d_watchdog_rollback.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(REPO, "src", "longrun", "watchdog.py")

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

    base_env = {"LONGRUN_WD_REPO": repo, "LONGRUN_WD_STATE": state,
                "LONGRUN_WD_GRACE": "0", "LONGRUN_WD_NO_RESTART": "1"}

    check("A the watchdog is the in-repo python supervisor (shipped path src/longrun/watchdog.py)",
          os.path.isfile(SCRIPT) and "def main(" in open(SCRIPT).read())

    # The `systemctl` timestamp parse must handle the REAL format
    # "Wed 2026-12-02 23:43:27 CET": a widened slice once cut the seconds off and
    # pinned the process epoch to 0, so `last_good` was silently kept STALE (which
    # would roll a break back to the wrong commit). Found live 2026-12-03.
    sys.path.insert(0, os.path.join(REPO, "src"))
    from longrun import watchdog as _wd  # noqa: E402
    _e = _wd._parse_systemd_ts("Wed 2026-12-02 23:43:27 CET")
    check("A2 the systemctl timestamp parse keeps the SECONDS (epoch > 0)",
          _e > 0 and _e == _wd._parse_systemd_ts("Wed 2026-12-02 23:43:27")
          and _e == _wd._parse_systemd_ts("2026-12-02 23:43:27"),
          _e)
    check("A3 a missing/unparseable timestamp degrades to 0 (no crash)",
          _wd._parse_systemd_ts("") == 0 and _wd._parse_systemd_ts("garbage") == 0)

    # ── broken tree: rollback + keep the failure ──────────────────────────────
    run_wd(dict(base_env, LONGRUN_WD_HEALTH_CMD="false", LONGRUN_WD_STARTED_AT="0"))
    head_now = _git(repo, "rev-parse", "HEAD").stdout.strip()
    tag = _git(repo, "tag", "-l", "evo/watchdog-failed-*").stdout.strip().splitlines()
    tag_sha = _git(repo, "rev-parse", tag[0]).stdout.strip() if tag else ""
    check("B1 a broken tree is reset to the last-known-good", head_now == good, head_now[:8])
    check("B2 the failed commit is TAGGED and kept (not deleted)",
          bool(tag) and tag_sha == broken, "%s -> %s" % (tag, tag_sha[:8]))
    with open(os.path.join(state, "last_good")) as fh:
        lg = fh.read().strip()
    check("B3 last_good is untouched by a rollback", lg == good)

    # ── healthy but the process PREDATES HEAD (a merge not restarted) ─────────
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("c\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "evo(next): landed, restart pending")
    next_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    run_wd(dict(base_env, LONGRUN_WD_HEALTH_CMD="true", LONGRUN_WD_STARTED_AT="0"))
    with open(os.path.join(state, "last_good")) as fh:
        lg = fh.read().strip()
    check("C a healthy tree with an OLD process does NOT record the merge as good",
          lg == good, lg[:8])

    # ── healthy AND the process IS this tree: record it ───────────────────────
    run_wd(dict(base_env, LONGRUN_WD_HEALTH_CMD="true", LONGRUN_WD_STARTED_AT="9999999999"))
    with open(os.path.join(state, "last_good")) as fh:
        lg = fh.read().strip()
    check("D a healthy tree with the CURRENT process records last_good = HEAD",
          lg == next_sha, lg[:8])

    # ── unhealthy with NO distinct good: never roll back blindly ──────────────
    _git(repo, "reset", "--hard", "-q", next_sha)
    before = _git(repo, "rev-parse", "HEAD").stdout.strip()
    run_wd(dict(base_env, LONGRUN_WD_HEALTH_CMD="false", LONGRUN_WD_STARTED_AT="0"))
    after = _git(repo, "rev-parse", "HEAD").stdout.strip()
    check("E unhealthy with last_good == HEAD does not reset anything", before == after)

print("\n---\nv1508: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
