#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Job ops: reconcile after restart, re-run semantics, UI designate/retry.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""c14a9cd9c896 — Job ops: reconcile after restart, re-run semantics, UI designate/retry.

A hard restart kills the in-process job worker, so a job left "running" must be
reconciled to "error" (mirrors reconcile_orphan_turns for sessions). Re-dispatching
a finished/failed job must clear the stale error. The Orbit UI must be able to
designate an agent and to re-run a job.

Deterministic (the worker is stubbed), no live model.
Run: python3 tests/c14a9cd9c896_job_ops.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-v289-")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


from longrun.orchestrate import jobs  # noqa: E402

reg = jobs.JOBS
reg._run = lambda jid: None  # never spawn a real worker

made = reg.create("ship it", coordinator="A1", agents=["A1", "A2"])
jid = made["job"]["id"]
check("a job is created", made["ok"] and jid == "J1")

# --- reconcile a job left running by a hard restart -------------------------
# 2026-12-16 (operator: "in all cases the runs shall survive restarts"): the
# interrupted job is RE-ARMED and re-dispatched, never failed. Stub the
# thread-starting boundary so no live worker races this fixture.
reg._update(jid, lambda j: j.update({"status": "running"}))
_orig_dispatch_r = reg.dispatch
reg.dispatch = lambda _jid: {"ok": True, "job": _jid, "status": "created"}
try:
    n = reg.reconcile()
finally:
    reg.dispatch = _orig_dispatch_r
check("reconcile re-arms the running job (never error)",
      n == 1 and reg.get(jid)["status"] != "error" and not reg.get(jid).get("error"),
      reg.get(jid)["status"])
check("reconcile records the 'resumed after restart' marker",
      bool(reg.get(jid).get("resumed_after_restart")))
check("reconcile leaves finished jobs alone", reg.reconcile() == 0)

# --- re-run semantics -------------------------------------------------------
res = reg.dispatch(jid)
check("dispatch re-runs a failed job", res["ok"] and reg.get(jid)["status"] == "running")
check("dispatch clears the stale error", (reg.get(jid).get("error") or "") == "")
check("dispatch refuses a job already running", reg.dispatch(jid)["ok"] is False)

# --- UI wiring --------------------------------------------------------------
ui = _read_deck(REPO)
check("the Orbit UI can create + designate an agent",
      'id="agNew"' in ui and "async create()" in ui and '"/api/agents"' in ui
      and '"/api/orbit/sessions"' in ui)
check("the Orbit UI can re-run a finished/failed job", 'j.status !== "running"' in ui)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

