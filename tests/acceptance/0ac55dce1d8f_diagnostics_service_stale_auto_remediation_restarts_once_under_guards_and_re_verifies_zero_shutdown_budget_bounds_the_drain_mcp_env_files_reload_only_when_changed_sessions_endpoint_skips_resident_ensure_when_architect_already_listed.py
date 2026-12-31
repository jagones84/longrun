#!/usr/bin/env python3
"""0ac55dce1d8f — diagnostics service.stale auto-remediation restarts once under guards and re-verifies zero; shutdown budget bounds the drain; mcp env files reload only when changed; sessions endpoint skips resident ensure when architect already listed

WHY (measured live, 2026-12-26): a forgotten restart left Diagnostics at
"1 issue" (`service.stale`) indefinitely; a `systemctl restart` spent ~39 s
in the STOP phase (drain deadline = the 1800 s idle wait) and ~43 s wall;
`/api/git/log` gave no answer in 30 s while `/api/git/status` answered in
0.26 s; `/api/sessions` took 26 s under load and ran the full resident
ensure on every poll; the journal filled with "[mcp-client] loaded env
file .env" every few seconds because `status()` re-applied env files on
every poll.

Contract pinned here:
  A  diagnostics_remediation.check_once: a stale report schedules ONE restart via
     the injected owner; a second pass inside the cooldown does not restart
     again; attempts are capped per window; when the next pass reads clean
     with a pending attempt, the verdict is `verified_clean` and the guards
     reset; a non-stale issue is never acted on; disabled = no action.
  B  restart.shutdown_budget_secs: default 10 s, config-overridable, hard
     capped at 60 — never the 1800 s idle wait.
  C  mcp_client._load_env_files: an unchanged env file is applied once; an
     edited file (stamp change) is applied again.
  D  the sessions index in stores: a second process-cold list serves rows
     from the persisted index without re-reading transcripts (proven by
     making the transcript unreadable after the first list — the row still
     serves), and a changed transcript is re-parsed and re-indexed.
  E  api_v02.git_log: a failed computation serves the last-good payload
     marked `stale`; a fresh cached payload is served within the TTL.
  F  the spec bullet + config keys + TimeoutStopSec exist.

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/0ac55dce1d8f_diagnostics_service_stale_auto_remediation_restarts_once_under_guards_and_re_verifies_zero_shutdown_budget_bounds_the_drain_mcp_env_files_reload_only_when_changed_sessions_endpoint_skips_resident_ensure_when_architect_already_listed.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---------------------------------------------------------------- A: remediation
from longrun.core import diagnostics_remediation as SR  # noqa: E402

_CFG = {"enabled": 1, "interval_secs": 30, "cooldown_secs": 600,
        "max_attempts": 3, "window_secs": 3600}
_STALE = {"issues": [{"code": "service.stale", "severity": "warning",
                      "file": "src/longrun/core/x.py"}]}
_CLEAN = {"issues": []}
_OTHER = {"issues": [{"code": "config.invalid", "severity": "error"}]}

with tempfile.TemporaryDirectory() as tmp:
    calls = []

    def fake_restart(**kw):
        calls.append(kw)
        return {"ok": True}

    r1 = SR.check_once(now=1000.0, data_dir=tmp, collect_fn=lambda: _STALE,
                       restart_fn=fake_restart, cfg=dict(_CFG))
    check("A1 a stale report schedules one restart via the owner",
          r1.get("action") == "restart_scheduled" and len(calls) == 1
          and calls[0].get("force") is True, r1)
    r2 = SR.check_once(now=1100.0, data_dir=tmp, collect_fn=lambda: _STALE,
                       restart_fn=fake_restart, cfg=dict(_CFG))
    check("A2 inside the cooldown no second restart is scheduled",
          r2.get("action") == "cooldown" and len(calls) == 1, r2)
    r3 = SR.check_once(now=1700.0, data_dir=tmp, collect_fn=lambda: _CLEAN,
                       restart_fn=fake_restart, cfg=dict(_CFG))
    check("A3 a clean pass with a pending attempt verifies and resets",
          r3.get("action") == "verified_clean" and len(calls) == 1, r3)
    r4 = SR.check_once(now=1800.0, data_dir=tmp, collect_fn=lambda: _OTHER,
                       restart_fn=fake_restart, cfg=dict(_CFG))
    check("A4 a non-stale issue is never acted on",
          r4.get("action") == "clean" and len(calls) == 1, r4)
    for i, t in enumerate((2000.0, 2700.0, 3400.0)):
        SR.check_once(now=t, data_dir=tmp, collect_fn=lambda: _STALE,
                      restart_fn=fake_restart, cfg=dict(_CFG))
    r5 = SR.check_once(now=4100.0, data_dir=tmp, collect_fn=lambda: _STALE,
                       restart_fn=fake_restart, cfg=dict(_CFG))
    check("A5 the attempt cap refuses a restart loop",
          r5.get("action") == "attempts_exhausted" and len(calls) == 4, r5)
    r6 = SR.check_once(now=4200.0, data_dir=tmp, collect_fn=lambda: _STALE,
                       restart_fn=fake_restart,
                       cfg=dict(_CFG, enabled=0))
    check("A6 disabled means no action", r6.get("action") == "disabled", r6)

# ---------------------------------------------------------------- B: shutdown budget
from longrun.core import restart as RST  # noqa: E402

_b = RST.shutdown_budget_secs()
check("B1 the shutdown budget defaults to 10 s (never the 1800 s idle wait)",
      _b == 10.0, _b)
os.environ["LONGRUN_SHUTDOWN_BUDGET"] = "9999"
check("B2 the budget is hard-capped at 60 s",
      RST.shutdown_budget_secs() == 60.0, RST.shutdown_budget_secs())
os.environ["LONGRUN_SHUTDOWN_BUDGET"] = "3"
check("B3 the env override applies", RST.shutdown_budget_secs() == 3.0)
del os.environ["LONGRUN_SHUTDOWN_BUDGET"]

# ---------------------------------------------------------------- C: env files once
from longrun.interop import mcp_client as MCP  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    envp = os.path.join(tmp, "x.env")
    with open(envp, "w", encoding="utf-8") as fh:
        fh.write("LONGRUN_PIN_PROBE=one\n")
    MCP._ENV_FILE_STAMPS.pop(envp, None)
    os.environ.pop("LONGRUN_PIN_PROBE", None)
    MCP._load_env_files([envp])
    first = os.environ.get("LONGRUN_PIN_PROBE")
    stamp1 = MCP._ENV_FILE_STAMPS.get(envp)
    with open(envp, "w", encoding="utf-8") as fh:
        fh.write("LONGRUN_PIN_PROBE2=two\n")
    os.utime(envp, (time.time() + 5, time.time() + 5))
    MCP._load_env_files([envp])
    check("C1 an env file applies once, then again only when its stamp changes",
          first == "one" and stamp1 is not None
          and MCP._ENV_FILE_STAMPS.get(envp) != stamp1
          and os.environ.get("LONGRUN_PIN_PROBE2") == "two",
          (first, stamp1, MCP._ENV_FILE_STAMPS.get(envp)))
    os.environ.pop("LONGRUN_PIN_PROBE", None)
    os.environ.pop("LONGRUN_PIN_PROBE2", None)

# ---------------------------------------------------------------- D: sessions index
from longrun.memory import stores  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    sdir = os.path.join(tmp, "sessions")
    os.makedirs(sdir)
    doc = {"id": "probe1", "title": "Probe", "created": 1.0,
           "messages": [{"role": "user", "content": "hi", "ts": 2.0}],
           "ctx": {}}
    spath = os.path.join(sdir, "probe1.json")
    with open(spath, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    _old_dir, _old_idx = stores.SESSIONS_DIR, stores._SESSION_INDEX_PATH
    _old_cache = dict(stores._SESSION_SUMMARY_CACHE)
    try:
        stores.SESSIONS_DIR = sdir
        stores._SESSION_INDEX_PATH = os.path.join(tmp, "sessions_index.json")
        stores._SESSION_INDEX = None
        stores._SESSION_SUMMARY_CACHE.clear()
        rows1 = [r for r in stores.list_sessions() if r["id"] == "probe1"]
        stores._SESSION_SUMMARY_CACHE.clear()
        stores._SESSION_INDEX = None
        os.chmod(spath, 0)
        try:
            rows2 = [r for r in stores.list_sessions() if r["id"] == "probe1"]
        finally:
            os.chmod(spath, 0o644)
        check("D1 a cold list serves the row from the persisted index "
              "without reading the transcript",
              len(rows1) == 1 and len(rows2) == 1
              and rows2[0]["title"] == "Probe", (rows1, rows2))
        doc["title"] = "Probe v2"
        with open(spath, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        rows3 = [r for r in stores.list_sessions() if r["id"] == "probe1"]
        check("D2 a changed transcript is re-parsed and re-indexed",
              len(rows3) == 1 and rows3[0]["title"] == "Probe v2", rows3)
    finally:
        stores.SESSIONS_DIR = _old_dir
        stores._SESSION_INDEX_PATH = _old_idx
        stores._SESSION_INDEX = None
        stores._SESSION_SUMMARY_CACHE.clear()
        stores._SESSION_SUMMARY_CACHE.update(_old_cache)

# ---------------------------------------------------------------- E: git log cache
from longrun.core import api_v02  # noqa: E402

_key = ("/nonexistent-repo", 60, 0, True)
api_v02._GIT_LOG_CACHE[_key] = (time.monotonic(), {"ok": True, "commits": [{"sha": "x"}]})
_fresh = api_v02._git_log_cached(_key, 10.0)
_stale = api_v02._git_log_cached(_key, None)
check("E1 the last-good git log payload is served fresh and as stale fallback",
      _fresh is not None and _fresh["commits"][0]["sha"] == "x"
      and _stale is not None, (_fresh, _stale))
api_v02._GIT_LOG_CACHE[_key] = (time.monotonic() - 100, {"ok": True, "commits": []})
check("E2 an expired entry is not served as fresh",
      api_v02._git_log_cached(_key, 10.0) is None)
api_v02._GIT_LOG_CACHE.pop(_key, None)

# ---------------------------------------------------------------- F: spec + config
_SRC = open(os.path.join(REPO, "src/longrun/agent/prompts.py"),
            encoding="utf-8").read()
check("F1 the spec carries the self-remediation invariant",
      "remediated and re-verified automatically" in _SRC)
_CFG_TXT = open(os.path.join(REPO, "config/tools.yaml"), encoding="utf-8").read()
check("F2 the config carries the remediation + budget + git log keys",
      all(k in _CFG_TXT for k in ("stale_remediation_enabled",
                                  "shutdown_budget_secs",
                                  "git_log_deadline_secs")))
_UNIT = open(os.path.join(REPO, "deploy/longrun.service"), encoding="utf-8").read()
check("F3 the unit template bounds the stop phase", "TimeoutStopSec=" in _UNIT)
_HTTP = open(os.path.join(REPO, "src/longrun/core/httpapi.py"),
             encoding="utf-8").read()
check("F4 the sessions route ensures the resident only when missing",
      'any(r.get("id") == "architect" for r in _rows)' in _HTTP
      and "diagnostics_remediation" in _HTTP)

# ---------------------------------------------------------------- G: diagnostics bounded
import threading as _th  # noqa: E402

from longrun.core import diagnostics as DIAG  # noqa: E402

_gate = _th.Event()


def _slow_collect(**kw):
    _gate.wait(timeout=30)
    return {"ok": True, "summary": {"errors": 0, "warnings": 0,
                                    "info": 0, "actionable": 0},
            "issues": [], "generated_at": time.time()}


DIAG._COLLECT_CACHE.update({"key": None, "ts": 0.0, "report": None})
DIAG._COLLECT_RUNNING["on"] = False
_t0 = time.perf_counter()
_r1 = DIAG.collect_bounded(collect_fn=_slow_collect)
_elapsed = time.perf_counter() - _t0
check("G1 a slow collect never blocks the diagnostics surface past its deadline",
      _elapsed < 10 and _r1.get("computing") is True, (_elapsed, _r1.get("ok")))
_gate.set()
_deadline = time.time() + 15
_r2 = None
while time.time() < _deadline:
    _r2 = DIAG.collect_bounded(collect_fn=_slow_collect)
    if _r2.get("ok") is True and not _r2.get("computing"):
        break
    time.sleep(0.2)
check("G2 once computed, the fresh report is served from the cache",
      _r2 is not None and _r2.get("ok") is True and not _r2.get("stale"), _r2)
_PATHS = open(os.path.join(REPO, "src/longrun/util/paths.py"),
              encoding="utf-8").read()
check("G3 the backup tar listing is memoised on the file stamp",
      "_BACKUP_ENTRIES_MEMO" in _PATHS)
_API = open(os.path.join(REPO, "src/longrun/core/api_v02.py"),
            encoding="utf-8").read()
check("G4 the diagnostics route serves through collect_bounded",
      "diagnostics.collect_bounded(" in _API)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
