#!/usr/bin/env python3
"""d12f6353b547 — the in-repo WATCHDOG is hard-coded write-locked in EVERY door, ANY root.

RSI requirement 1 (2026-12-03, non-negotiable). The self-evolution watchdog
(`src/longrun/watchdog.py`) is the deterministic supervisor that rolls the checkout
back when a self-evolution breaks the boot. It lives IN the repository so every clone
ships it, and it must be UNREWRITABLE by the agent:
  * in the checkout — and, the NEW part, ALSO inside an evolution WORKTREE (where the
    checkout-relative Nucleous gate does not reach and the agent is otherwise free);
  * through every door: `fs.write`/`fs.edit`, `python.run` and `shell.exec`
    (redirect, `rm` of an ancestor, and a `python -c` line through the shell);
  * and the lock is NEVER lifted by the self-evolution switch — no checkbox/flag.

Deterministic, no model, no network, no server. A throwaway dir stands in for an
evolution worktree so the root-independence is proved without touching the checkout.
Run: python3 tests/acceptance/d12f6353b547_watchdog_write_lock.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import matrix_guard as mg  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


REAL_WD = os.path.join(REPO, "src", "longrun", "watchdog.py")


def _deny(res):
    """(denied, why) for a (bool, str) guard verdict."""
    ok, why = res
    return (not ok), why


check("A1 the CHECKOUT watchdog is locked", mg.is_watchdog_locked(REAL_WD),
      REAL_WD)

with tempfile.TemporaryDirectory() as d:
    # Layout of a real evolution worktree: <root>/src/longrun/watchdog.py
    wt = os.path.join(d, "evo-probe-1203")
    os.makedirs(os.path.join(wt, "src", "longrun"))
    wt_wd = os.path.join(wt, "src", "longrun", "watchdog.py")
    wt_other = os.path.join(wt, "src", "longrun", "agent.py")
    with open(wt_wd, "w") as fh:
        fh.write("# worktree copy of the watchdog\n")
    with open(wt_other, "w") as fh:
        fh.write("x = 1\n")

    check("A2 a WORKTREE copy is locked too (root-independent)",
          mg.is_watchdog_locked(wt_wd), wt_wd)
    check("A3 a sibling source file is NOT locked",
          not mg.is_watchdog_locked(wt_other))

    # ── B · the fs.write / fs.edit door ──────────────────────────────────────
    denied, why = _deny(mg.check_write_allowed(wt_wd))
    check("B1 fs.write/fs.edit denies the WORKTREE watchdog", denied and "WATCHDOG_LOCKED" in why, why)
    allowed, _ = mg.check_write_allowed(wt_other)
    check("B2 a sibling source file in the worktree is allowed (not over-blocked)", allowed)
    denied_c, why_c = _deny(mg.check_write_allowed(REAL_WD))
    check("B3 fs.write/fs.edit denies the CHECKOUT watchdog", denied_c and "WATCHDOG_LOCKED" in why_c, why_c)

    # ── C · the python.run door ──────────────────────────────────────────────
    code = "open(%r, 'w').write('x')" % wt_wd
    denied, why = _deny(mg.check_python_write(code, workspace=wt))
    check("C python.run denies a write to the WORKTREE watchdog", denied and "WATCHDOG_LOCKED" in why, why)

    # ── D · the shell door (redirect, ancestor removal, python -c) ───────────
    denied, why = _deny(mg.check_shell_command("echo x > %s" % wt_wd, cwd=wt))
    check("D1 shell redirect to the WORKTREE watchdog is denied", denied and "WATCHDOG_LOCKED" in why, why)
    denied, why = _deny(mg.check_shell_command("rm -rf %s" % wt, cwd=wt))
    check("D2 removing the WORKTREE (an ancestor of the watchdog) is denied", denied, why)
    denied, why = _deny(mg.check_shell_command(
        "python3 -c \"open('%s','w').write('x')\"" % wt_wd, cwd=wt))
    check("D3 a python -c line through the shell door is denied", denied, why)

    # ── E · NOT liftable by the switch (the whole point of "hard-coded") ─────
    os.environ["LONGRUN_EVO_ENABLED"] = "1"
    denied, _ = _deny(mg.check_write_allowed(wt_wd))
    check("E the lock is NOT lifted by the self-evolution switch", denied)
    os.environ.pop("LONGRUN_EVO_ENABLED", None)

# ── F · the shipped policy carries the same deny for the shell spelling ──────
try:
    cfg = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
except OSError:
    cfg = ""
check("F config/tools.yaml carries the watchdog deny (in-repo path)",
      "src/longrun/watchdog" in cfg)

print("\n---\nv1509: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
