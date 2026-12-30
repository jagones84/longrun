#!/usr/bin/env python3
"""Post-restart signs-of-life verification — deterministic, app-independent.

WHY: 2026-12-15 (operator): after a restart the agent must PROVE the new code is
serving — and a dead service must SAY so loudly instead of looking green. This
check runs WITHOUT the harness (stdlib only, localhost only), so it works when
the app is DOWN and names the exact failing piece.

Checks (each prints `PASS <name>` / `FAIL <name> :: <detail>`):
  1. `unit_active` — `longrun` systemd user unit is active+running.
  2. `http_root` — `GET /` answers 200 (the WebUI shell is servable).
  3. `code_loaded` — the RUNNING process was started from a commit whose RUNTIME
     code matches HEAD: its `ActiveEnterTimestamp` is at/after the HEAD commit,
     OR HEAD advanced only in files the process does not serve (tests, docs).
     The served code is `src/**` (imported at boot) plus `webui/**` and
     `config/**` (read at runtime); a change there since the start still requires
     a restart. The watchdog keeps the STRICTER at/after-commit rule for
     `last_good` — this check answers "is the new code serving", it does not mark
     a commit good.
  4. `watchdog_armed` — the self-evolution watchdog timer is active, so a broken
     boot rolls back to `last_good` instead of staying dead.

Exit 0 when all pass, 1 otherwise. Env seams (tests never touch the live unit):
`LONGRUN_RV_UNIT`, `LONGRUN_RV_URL`, `LONGRUN_RV_REPO`, `LONGRUN_RV_TIMER`,
`LONGRUN_RV_SYSTEMCTL` (a fake `systemctl` executable for tests).

Run: python3 src/longrun/harness/checks/restart_verify.py
"""

import os
import subprocess
import sys
import time
import urllib.request

FORMAT = "longrun-restart-verify/1"

UNIT = os.environ.get("LONGRUN_RV_UNIT", "longrun")
TIMER = os.environ.get("LONGRUN_RV_TIMER", "longrun-watchdog.timer")
URL = os.environ.get("LONGRUN_RV_URL", "http://127.0.0.1:8790/")
REPO = os.environ.get("LONGRUN_RV_REPO") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
SYSTEMCTL = os.environ.get("LONGRUN_RV_SYSTEMCTL", "systemctl")


def _sys(*argv):
    try:
        p = subprocess.run([SYSTEMCTL] + list(argv), capture_output=True,
                           text=True, timeout=10)
        return p.stdout.strip(), p.returncode
    except OSError as e:
        return "systemctl unavailable: %s" % e, 1


def _git(*args):
    try:
        p = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True,
                           text=True, timeout=10)
        return p.stdout.strip()
    except OSError:
        return ""


def _parse_ts(out):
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


def check_unit_active():
    out, _ = _sys("--user", "show", UNIT, "-p", "ActiveState,SubState")
    kv = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
    ok = kv.get("ActiveState") == "active" and kv.get("SubState") == "running"
    return ok, "ActiveState=%s SubState=%s" % (
        kv.get("ActiveState", "?"), kv.get("SubState", "?"))


def check_http_root():
    try:
        with urllib.request.urlopen(URL, timeout=5) as resp:
            code = int(getattr(resp, "status", 200))
    except Exception as e:  # noqa: BLE001 — any failure IS the finding
        return False, "GET / failed: %s" % e
    return (200 <= code < 400), "GET / -> %d" % code


#: What the RUNNING process actually serves: `src/**` is imported at boot,
#: `webui/**` and `config/**` are read at runtime. The documented restart rule is
#: `src/`/`webui/`/`config/`; a change confined to tests, docs or other inert
#: files leaves the served code identical to HEAD's, so no restart is owed.
RUNTIME_PREFIXES = ("src/", "webui/", "config/")


def _runtime_diff(served_commit):
    """RUNTIME paths that changed between `served_commit` and HEAD.

    None when the base commit is unknown (the caller then fails safe).
    """
    if not served_commit:
        return None
    out = _git("diff", "--name-only", "%s..HEAD" % served_commit)
    return [p for p in out.splitlines()
            if p.strip() and p.startswith(RUNTIME_PREFIXES)]


def _service_workdir():
    out, _ = _sys("--user", "show", UNIT, "-p", "WorkingDirectory", "--value")
    out = out.strip()
    # Fail-safe: only an absolute path to an EXISTING directory counts. A
    # stub/garbage value (e.g. a timestamp) must never trigger the skip —
    # code_loaded then falls through to its timestamp/runtime-diff verdict.
    if not out or out == "-" or not os.path.isabs(out):
        return ""
    real = os.path.realpath(out)
    return real if os.path.isdir(real) else ""


def _effective_repo():
    # REPO defaults to src/ (four dirnames up from this file), so compare the
    # GIT TOPLEVEL of REPO against the service WorkingDirectory — never the
    # raw REPO path, or the service checkout itself would look foreign.
    out = _git("rev-parse", "--show-toplevel")
    if out and os.path.isdir(out):
        return os.path.realpath(out)
    return os.path.realpath(REPO)


def check_code_loaded():
    # code_loaded answers "is the new code serving" for the checkout the
    # SERVICE runs from. Pointed at any other tree (an evolve worktree on a
    # branch) HEAD predates the process by construction and every src/**
    # commit reddens the branch battery (20261230-0045). Skip loudly there.
    svc_dir = _service_workdir()
    eff_repo = _effective_repo()
    # Same checkout when one path contains the other (REPO may be the
    # checkout's src/ subdir, or the toplevel when git answers).
    _same = (eff_repo == svc_dir
             or eff_repo.startswith(svc_dir + os.sep)
             or svc_dir.startswith(eff_repo + os.sep))
    if svc_dir and not _same:
        return True, ("skipped: REPO %s != service WorkingDirectory %s — "
                      "code_loaded only judges the service checkout"
                      % (eff_repo, svc_dir))
    out, _ = _sys("--user", "show", UNIT, "-p", "ActiveEnterTimestamp",
                  "--value")
    started = _parse_ts(out)
    try:
        ctime = int(_git("log", "-1", "--format=%ct", "HEAD") or "0")
    except ValueError:
        ctime = 0
    head = _git("rev-parse", "--short", "HEAD") or "?"
    if not started or not ctime:
        return False, "unparsable timestamps (start=%r head=%s)" % (out, head)
    if started >= ctime:
        return True, "process started %d vs HEAD %s committed %d" % (
            started, head, ctime)
    # The process predates HEAD. That is a FAILURE only when the advance changed
    # RUNTIME code: a tests-only or docs-only landing leaves the served code
    # identical to HEAD's, so no restart is owed — the check tracks the code the
    # service runs, not the wall clock.
    served = _git("rev-list", "-1", "--before=@%d" % (started + 1), "HEAD")
    changed = _runtime_diff(served)
    if changed is None:
        return False, "process started %d vs HEAD %s committed %d" % (
            started, head, ctime)
    if not changed:
        return True, ("HEAD %s advanced past start (%d) but no RUNTIME file "
                      "changed — served code still current" % (head, started))
    return False, ("process started %d vs HEAD %s committed %d; RUNTIME "
                   "changed since start: %s" % (started, head, ctime,
                                                ", ".join(changed[:5])))


def check_watchdog_armed():
    out, _ = _sys("--user", "show", TIMER, "-p", "ActiveState", "--value")
    ok = out.strip() == "active"
    return ok, "%s ActiveState=%s" % (TIMER, out.strip() or "?")


CHECKS = (("unit_active", check_unit_active),
          ("http_root", check_http_root),
          ("code_loaded", check_code_loaded),
          ("watchdog_armed", check_watchdog_armed))


def main():
    results = []
    for name, fn in CHECKS:
        try:
            ok, detail = fn()
        except Exception as e:  # noqa: BLE001 — a check must report, not raise
            ok, detail = False, "checker raised: %s" % e
        results.append(bool(ok))
        # A skip is a PASS that must stay loud: show its reason, never hide it.
        loud = (not ok) or ("skipped" in str(detail))
        print(("PASS " if ok else "FAIL ") + name
              + ((" :: " + str(detail)) if loud else ""))
    print("\n%d/%d signs of life" % (sum(results), len(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
