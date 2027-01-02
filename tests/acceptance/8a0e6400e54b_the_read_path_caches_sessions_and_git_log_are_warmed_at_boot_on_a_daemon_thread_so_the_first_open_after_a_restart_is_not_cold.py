#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the read-path caches (sessions list + git log) are warmed at) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""8a0e6400e54b — the read-path caches (sessions list + git log) are warmed at
boot on a daemon thread, so the first open after a restart is not cold.

WHY: measured 2026-12-27 — after a restart `/api/sessions` took 1.1 s on its
first call (it walks every session and rebuilds the in-memory summary cache) and
`/api/git/log` took 2.7 s (its first window runs the git subprocesses). Both are
pure reads; doing them once after the port serves moves that cost off the
operator's first click.

Deterministic: temp data dir, the two warmers are stubbed — no network, no git.
Run: python3 tests/acceptance/8a0e6400e54b_the_read_path_caches_sessions_and_git_log_are_warmed_at_boot_on_a_daemon_thread_so_the_first_open_after_a_restart_is_not_cold.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-readcache-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_DATA_HOME"] = TMP
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import httpapi  # noqa: E402

# --- 1. the warm lives in httpapi and is called from main() -------------------
_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
check("httpapi defines the boot read-cache warm",
      "def _boot_readcache_background()" in _src)
check("the boot background hook arms it (one call site in main)",
      "_boot_diagnostics_background(server.server_address[0])" in _src
      and "\n    _boot_readcache_background()" in _src)

# --- 2. it warms BOTH read paths, on a daemon thread --------------------------
calls = []


def _spy_sessions():
    calls.append("sessions")
    return []


def _spy_git_log(_qs=None):
    calls.append("git_log")
    return {"ok": True, "commits": []}


httpapi.list_sessions = _spy_sessions
httpapi.api_v02.git_log = _spy_git_log

httpapi._boot_readcache_background()
deadline = time.monotonic() + 5.0
while time.monotonic() < deadline and len(calls) < 2:
    time.sleep(0.05)

check("the warm calls list_sessions AND git_log", "sessions" in calls and "git_log" in calls,
      calls)

# --- 3. a warmer that RAISES never breaks the boot ----------------------------
calls.clear()


def _boom():
    calls.append("sessions")
    raise RuntimeError("no data home")


httpapi.list_sessions = _boom
httpapi._boot_readcache_background()
deadline = time.monotonic() + 5.0
while time.monotonic() < deadline and "git_log" not in calls:
    time.sleep(0.05)
check("a raising warmer still lets the other one run (best-effort)",
      calls == ["sessions", "git_log"], calls)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
