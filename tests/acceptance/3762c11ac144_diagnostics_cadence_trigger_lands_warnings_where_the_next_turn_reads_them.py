#!/usr/bin/env python3
"""3762c11ac144 — a diagnostics CADENCE trigger lands where the NEXT turn reads.

Operator 2026-12-28: diagnostics could previously run only from a WebUI poll or a
live turn, so a WARNING found by an EXTERNAL trigger — a landed change, a boot or
a periodic health check — had nowhere to go and the next turn started blind.

`diagnostics.run_cadence()` is now the ONE entry point a cadence trigger calls: it
runs `collect()` ONCE and writes the fresh report into the ONE last-good cache
(`_COLLECT_GLOBAL` / `_COLLECT_CACHE`) that the next turn's
`queue_active_issue_notes` reads through `collect_bounded`. No second store.

Pins:
  A  `run_cadence` runs collect and lands the report in the last-good cache;
  B  the WARNING reaches the next turn as ONE `[harness]` note (deduped);
  C  `scheduler.run_health_check` routes through `run_cadence` (reason=scheduler),
     so the periodic health trigger lands the same way — not a bare collect;
  D  a trigger never raises: a raising collect leaves the caller whole.

Deterministic and offline: `collect` is stubbed, no model, no network, no server.
Run: python3 tests/acceptance/3762c11ac144_..._them.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-diag-cadence-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.core import diagnostics as diag          # noqa: E402
from longrun.core import scheduler as sched            # noqa: E402

_WARN_REPORT = {
    "ok": True,
    "summary": {"errors": 0, "warnings": 1, "info": 0, "actionable": 1},
    "issues": [{"code": "provider.rate_limited", "severity": "warning",
                "message": "limit reached", "source": "Model provider"}],
}


def _stub_collect(**kw):
    return dict(_WARN_REPORT)


_orig_collect = diag.collect
_orig_enabled = diag._auto_enabled
try:
    diag.collect = _stub_collect
    diag._auto_enabled = lambda: True
    diag.reset_auto_notes()
    diag._ISSUE_SIG.clear()
    with diag._COLLECT_LOCK:
        diag._COLLECT_CACHE.update({"key": None, "ts": 0.0, "report": None})
        diag._COLLECT_GLOBAL.update({"ts": 0.0, "report": None})

    # ── A · the cadence run lands the report in the ONE last-good cache ──────
    rep = diag.run_cadence(reason="scheduler", session_id="sessX")
    check("A1 run_cadence returns the collected report",
          isinstance(rep, dict) and (rep.get("summary") or {}).get("warnings") == 1, rep)
    with diag._COLLECT_LOCK:
        g = diag._COLLECT_GLOBAL["report"]
        c = diag._COLLECT_CACHE["report"]
    check("A2 the fresh report is the last-good the next turn reads",
          isinstance(g, dict) and (g.get("summary") or {}).get("warnings") == 1, g)
    check("A3 the exact-key cache is filled too", c is not None, c)

    # ── B · the WARNING reaches the next turn as ONE [harness] note ──────────
    note = diag.queue_active_issue_notes("sessX")
    check("B1 the next turn is told about the active warning",
          bool(note) and "provider.rate_limited" in str(note), note)
    drained = diag.drain_auto_notes("sessX")
    check("B2 the note is delivered exactly once and names the code",
          len(drained) == 1 and "provider.rate_limited" in drained[0], drained)
    check("B3 a second turn with the SAME issue set is not re-nagged (dedup)",
          diag.queue_active_issue_notes("sessX") is None)
    diag.reset_auto_notes()
    diag._ISSUE_SIG.clear()

    # ── C · the periodic health check routes through run_cadence ─────────────
    calls = []
    _orig_cadence = diag.run_cadence
    diag.run_cadence = lambda reason="periodic", **kw: (
        calls.append(reason) or dict(_WARN_REPORT))
    try:
        line = sched.run_health_check({})
    finally:
        diag.run_cadence = _orig_cadence
    check("C1 run_health_check routes through run_cadence (reason=scheduler)",
          calls == ["scheduler"], calls)
    check("C2 run_health_check reports the counts", "warnings=1" in str(line), line)

    # ── D · a cadence trigger never raises ───────────────────────────────────
    def _boom(**kw):
        raise RuntimeError("collect exploded")

    diag.collect = _boom
    out = diag.run_cadence(reason="boot")
    check("D1 a raising collect does not break the trigger", out == {}, out)
finally:
    diag.collect = _orig_collect
    diag._auto_enabled = _orig_enabled
    shutil.rmtree(_TMP, ignore_errors=True)

print("\n---\n3762c11ac144: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
