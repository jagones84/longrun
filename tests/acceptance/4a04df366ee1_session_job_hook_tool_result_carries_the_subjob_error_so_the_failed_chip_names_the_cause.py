#!/usr/bin/env python3
"""4a04df366ee1 — the SJ hook's tool.result carries the subjob error (chip names the cause)

WHY (operator 2026-12-14): a batched child cut by the harness anti-spin guard
showed the card chip `FAILED: SUBAGENT SJ6.1 (S1): ERROR` while the answer fold
right below named the real cause (`no progress: 'tool' repeated; concluding run`).
The Session-Job scheduler had ALREADY computed the honest reason and written it to
`spec["error"]` (`session_jobs.py`, the `no_progress`/truncation branch), but the
batch `_sj_hook` in `agent.py` forwarded only a summary — it dropped `spec["error"]`
from the frame AND from the persisted card, so the reason never reached the chip.

This pin locks the forward: the hook reads `spec.get("error")` and carries it as the
`error=` of the `tool.result` args and of the persisted card, and uses it as the
output fallback so a failed job with no `result` still names WHY. The behaviour
half runs the REAL scheduler and asserts the subjob dict the hook reads really
carries that reason.

Deterministic — no model, no server, no network.
Run: python3 tests/acceptance/4a04df366ee1_session_job_hook_tool_result_carries_the_subjob_error_so_the_failed_chip_names_the_cause.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-sjhook-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


# core/server.py imports prompt constants out of agent.py, so import it first.
from longrun.core import server as _server  # noqa: E402,F401
from longrun.agent import session_jobs as SJ  # noqa: E402

AGENT = _read("src", "longrun", "agent", "agent.py")
SESSION_JOBS = _read("src", "longrun", "agent", "session_jobs.py")

# ---- A: the hook FORWARDS the reason (static, scoped to _sj_hook) ----------
m = re.search(r"def _sj_hook\(kind, spec\):(.*?)# JAG-662", AGENT, re.S)
check("A0 the batch subagent hook exists", m is not None, "no _sj_hook region")
hook = m.group(1) if m else ""

check("A1 the hook reads the subjob's own error",
      '_err = spec.get("error")' in hook, hook[-400:])
check("A2 the reason rides the tool.result args",
      re.search(r'on_event\("tool\.result".*?args=dict\(_brief,.*?error=_err\)',
                hook, re.S) is not None,
      hook[-400:])
check("A3 the persisted card carries the same error in its args",
      re.search(r'persist_tool_card\([^;]*error=_err', hook, re.S) is not None,
      hook[-400:])
check("A4 the persisted card carries the same error at top level",
      re.search(r'exit_code=0 if _ok else 1,\s*\n\s*error=_err,', hook) is not None,
      hook[-400:])
check("A5 a failed job with no `result` still names the error",
      '_out = str(spec.get("result") or _err or "")' in hook, hook[-400:])

# ---- B: the scheduler really puts that reason on the subjob dict -----------
# The value the hook forwards is `spec["error"]`; prove the scheduler writes it,
# so the forward is not a no-op over an always-empty field.
SID = "s_sjhook"
plan = SJ.create(SID, "probe", [{"label": "spin", "goal": "TASK spin"}])
check("B0 the SJ plan was created", plan.get("ok") is True, str(plan))
_spawned = {"n": 0}


def _spawn(aim, **kw):
    _spawned["n"] += 1
    return {"subagent_id": "sub_%d" % _spawned["n"]}


def _collect(sub_id, timeout=None):
    # A child cut by the anti-spin guard: status "done" + termination "no_progress".
    return {"ok": True, "status": "done",
            "summary": "no progress: 'note' repeated; concluding run",
            "result": {"status": "done", "termination": "no_progress",
                       "summary": "no progress: 'note' repeated; concluding run"}}


_seen = []


def _hook(kind, spec):
    _seen.append((kind, dict(spec)))


res = SJ.run(SID, plan["job"], spawn_fn=_spawn, collect_fn=_collect, hook=_hook, cap=1)
_sub = (res.get("subjobs") or [{}])[0]
check("B1 a no_progress child is recorded as an ERROR subjob",
      _sub.get("status") == "error", str(_sub))
check("B2 the subjob carries a NON-EMPTY error naming the cause",
      bool(str(_sub.get("error") or "")) and "no progress" in str(_sub.get("error")),
      str(_sub.get("error")))
check("B3 the hook saw the SAME error on its `done` snapshot",
      any(k == "done" and "no progress" in str(s.get("error") or "")
          for k, s in _seen),
      str(_seen))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
