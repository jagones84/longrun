#!/usr/bin/env python3
"""c4906caa7a30 — git log route deadline bounds the worktree WIP extras and diagnostics serves last good immediately

WHY (measured live, 2026-12-26): `/api/git/log` took 4–6 s under a busy
server. The route computed `repogit.log` and THEN `workchanges` +
`worktree_wip` before checking its own deadline, so the deadline guarded
only the stages after the expensive ones — and `worktree_wip` cost a
`git status` subprocess per worktree, TWICE (once directly, once inside
`workchanges`). On the same server `/api/diagnostics` answered
`computing=True` until its first cold `collect()` finished because a
cached-but-expired report still made every poll wait the full deadline.

Contract pinned here:
  A  repogit.worktree_wip(deadline=<past>) stops before the per-worktree
     scan and returns no rows, even when the repo HAS worktrees — the
     per-worktree `git status` loop is what the deadline bounds.
  B  api_v02._git_log_impl: a deadline already exceeded right after the
     `git log` read adds NO extras (worktree_wip is never called) and
     marks the payload `partial`.
  C  api_v02._git_log_impl: within budget the WIP list is computed ONCE
     and `workchanges` is DERIVED from it — `repogit.workchanges` is not
     called (no second full worktree scan).
  D  diagnostics.collect_bounded: an EXPIRED last-good report is served
     immediately (marked `stale`) — no deadline wait — while the recompute
     runs in the background.
  E  diagnostics.collect_bounded: with NO last-good report the surface is
     still bounded — a slow compute returns `computing` within the
     deadline, never an unbounded wait.
  F  the source carries the wiring (route deadline, warm-at-boot).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/c4906caa7a30_git_log_route_deadline_bounds_the_worktree_wip_extras_and_diagnostics_serves_last_good_immediately.py
"""
import os
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ------------------------------------------------- A: worktree_wip deadline
from longrun.core import repogit  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    repo = os.path.join(tmp, "r")
    os.makedirs(repo)
    env = dict(os.environ,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "init", "-q", repo], check=True, env=env)
    with open(os.path.join(repo, "f.txt"), "w", encoding="utf-8") as fh:
        fh.write("x\n")
    subprocess.run(["git", "-C", repo, "add", "f.txt"], check=True, env=env)
    subprocess.run(["git", "-C", repo, "commit", "-qm", "init"], check=True, env=env)
    subprocess.run(["git", "-C", repo, "worktree", "add", "-q",
                    os.path.join(tmp, "wt"), "-b", "b"], check=True, env=env)
    ws = repogit.worktrees(repo)
    with_open = repogit.worktree_wip(repo)
    t0 = time.monotonic()
    with_past = repogit.worktree_wip(repo, deadline=time.monotonic() - 1.0)
    elapsed = time.monotonic() - t0
    check("A1 a past deadline yields no WIP rows though the repo has worktrees",
          len(ws) >= 2 and len(with_open) >= 1 and with_past == []
          and elapsed < 5.0, (len(ws), len(with_open), with_past, elapsed))

# ------------------------------------------------- B/C: _git_log_impl extras
from longrun.core import api_v02  # noqa: E402

_orig = {n: getattr(repogit, n) for n in
         ("log", "worktree_wip", "workchanges", "wip_warnings",
          "unmerged_branches", "notes")}
_orig_target = api_v02._git_target
_orig_cfg = api_v02._git_log_cfg
try:
    api_v02._git_target = lambda s, r: {"is_repo": True, "root": "/tmp/probe",
                                        "workspace": "/tmp/probe"}

    def _boom(*a, **k):
        raise AssertionError("worktree_wip must not be called")

    # B — deadline already exceeded: no extras at all
    repogit.log = lambda *a, **k: {"ok": True, "commits": [{"sha": "a"}]}
    repogit.worktree_wip = _boom
    api_v02._git_log_cfg = lambda: {"git_log_deadline_secs": -1.0,
                                    "git_log_cache_secs": 0.0}
    api_v02._GIT_LOG_CACHE.clear()
    outB = api_v02._git_log_impl({})
    check("B1 a deadline already past adds no extras and marks partial",
          outB.get("ok") is True and outB.get("partial") is True
          and outB.get("partial") and "worktree_wip" not in outB, outB)

    # C — in budget: ONE worktree scan, workchanges derived (not called again)
    calls = {"wip": 0}
    rows = [{"branch": "b", "dirty": True, "files": 2},
            {"branch": "m", "dirty": False, "files": 0}]

    def _wip(*a, **k):
        calls["wip"] += 1
        return rows

    repogit.worktree_wip = _wip
    wc_calls = {"n": 0, "wip": None}

    def _wc(repo, wip=None):
        wc_calls["n"] += 1
        wc_calls["wip"] = wip
        return [w for w in (wip or []) if w.get("dirty")]

    repogit.workchanges = _wc
    repogit.wip_warnings = lambda *a, **k: []
    repogit.unmerged_branches = lambda *a, **k: []
    repogit.notes = lambda *a, **k: {"notes": []}
    api_v02._git_log_cfg = lambda: {"git_log_deadline_secs": 30.0,
                                    "git_log_cache_secs": 0.0}
    api_v02._GIT_LOG_CACHE.clear()
    outC = api_v02._git_log_impl({})
    check("C1 one worktree scan; workchanges derived from it (called with wip=)",
          calls["wip"] == 1 and wc_calls["n"] == 1
          and wc_calls["wip"] == rows
          and outC.get("worktree_wip") == rows
          and outC.get("workchanges") == [rows[0]]
          and not outC.get("partial"), (calls, wc_calls, outC.get("workchanges")))
finally:
    for n, fn in _orig.items():
        setattr(repogit, n, fn)
    api_v02._git_target = _orig_target
    api_v02._git_log_cfg = _orig_cfg
    api_v02._GIT_LOG_CACHE.clear()

# ------------------------------------------------- D/E: diagnostics bounded
from longrun.core import diagnostics as DIAG  # noqa: E402

_orig_cache = dict(DIAG._COLLECT_CACHE)
_orig_global = dict(DIAG._COLLECT_GLOBAL)
_orig_running = DIAG._COLLECT_RUNNING["on"]
_gate = threading.Event()


def _slow_collect(**kw):
    _gate.wait(timeout=30)
    return {"ok": True, "summary": {"errors": 0, "warnings": 0, "info": 0,
                                    "actionable": 0},
            "issues": [], "generated_at": time.time()}
try:
    key = (None, None, "127.0.0.1")
    DIAG._COLLECT_CACHE.update({"key": key, "ts": time.monotonic() - 100.0,
                                "report": {"ok": True, "issues": [],
                                           "summary": {"actionable": 0}}})
    DIAG._COLLECT_RUNNING["on"] = False
    t0 = time.perf_counter()
    rD = DIAG.collect_bounded(collect_fn=_slow_collect)
    elapsedD = time.perf_counter() - t0
    check("D1 an expired last-good report is served at once, marked stale",
          elapsedD < 0.5 and rD.get("ok") is True and rD.get("stale") is True
          and rD.get("computing") is not True, (elapsedD, rD))

    DIAG._COLLECT_CACHE.update({"key": None, "ts": 0.0, "report": None})
    DIAG._COLLECT_GLOBAL.update({"ts": 0.0, "report": None})
    DIAG._COLLECT_RUNNING["on"] = False
    t0 = time.perf_counter()
    rE = DIAG.collect_bounded(collect_fn=_slow_collect)
    elapsedE = time.perf_counter() - t0
    check("E1 no last-good: a slow compute still returns computing, bounded",
          elapsedE < 10 and rE.get("computing") is True, (elapsedE, rE))
finally:
    _gate.set()
    time.sleep(0.05)
    DIAG._COLLECT_CACHE.update(_orig_cache)
    DIAG._COLLECT_GLOBAL.update(_orig_global)
    DIAG._COLLECT_RUNNING["on"] = _orig_running

# ------------------------------------------------- F: source wiring
_API = open(os.path.join(REPO, "src/longrun/core/api_v02.py"),
            encoding="utf-8").read()
_RG = open(os.path.join(REPO, "src/longrun/core/repogit.py"),
           encoding="utf-8").read()
_HTTP = open(os.path.join(REPO, "src/longrun/core/httpapi.py"),
             encoding="utf-8").read()
check("F1 the git log route passes its deadline into the worktree scan",
      "worktree_wip(target[\"root\"], deadline=_gl_deadline)" in _API
      and "deadline=None" in _RG)
check("F3 the log derives workchanges from that ONE scan (wip=)",
      'out["workchanges"] = repogit.workchanges(target["root"], wip=ww)' in _API
      and "wip if wip is not None else worktree_wip(repo)" in _RG)
check("F2 the diagnostics cache is warmed at boot, for the route's own key",
      "_boot_diagnostics_background(server.server_address[0])" in _HTTP
      and "diagnostics-warm" in _HTTP
      # 2026-12-28: the warm now rides `run_cadence` (it lands the report AND
      # queues issue notes for the next turn) — same cache KEY, same one store.
      and 'diagnostics.run_cadence(reason="boot", host=host or' in _HTTP)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
