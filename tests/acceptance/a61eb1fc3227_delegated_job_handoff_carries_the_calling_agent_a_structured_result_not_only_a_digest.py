#!/usr/bin/env python3
"""a61eb1fc3227 — delegated job handoff carries the calling agent a structured result.

WHY (addendum db, 2026-12-28): a job completion reaches the delegating agent as
a typed `handoff`. `jobs._notify` built a payload but read a top-level
`job["result"]` a team job NEVER sets (its deliverable lives under `runs`), so
the payload's `result` was always empty; and `agent._drain_inbound` rendered ONLY
the bounded prose digest (`_notice_text`). Net effect: the delegated agent's tool
OUTPUT never reached the caller as a structured result — it had to open the job
thread to read what its worker produced (the J161.1 symptom, unsolved on the
ASYNC path).

Contract pinned (A4):
  A  `JobRegistry._results_payload` returns `{agent: {state, result}}` for every
     done/failed run — the structured twin of the prose digest
  B  `jobs.render_delegated_result` renders it as a bounded block and CLIPS with
     a marker above the context cap (a huge worker result cannot devastate the
     caller's context)
  C  `_notify` rides the typed handoff payload with that structured result
  D  `agent._drain_inbound` SURFACES it to the caller, not only the digest
  E  `api_v02._drain_run_inbox` carries the payload through (ONE renderer, both
     loops)

Deterministic: temp stores, no model, no network, no server.
Run: python3 tests/acceptance/a61eb1fc3227_*.py
"""
import os
import sys
import tempfile
import types

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="lr-a4-handoff-")
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(_TMP, "session_inbox")
os.environ.setdefault("LONGRUN_DATA_DIR", os.path.join(_TMP, "data"))
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(_TMP, "jobs.json")
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate import jobs as J              # noqa: E402
from longrun.util import session_inbox as _sib         # noqa: E402
from longrun.util import inbox as _inbox               # noqa: E402
from longrun.agent import agent as A                   # noqa: E402
from longrun.core import api_v02 as V                  # noqa: E402

_MARK = "STRUCTURED-MARKER-XYZ"

# ---- A: the structured twin of the digest -----------------------------------
_job = {"id": "J700", "status": "done", "aim": "probe",
        "runs": {"A1": {"state": "done", "result": _MARK},
                 "A2": {"state": "failed", "error": "boom"},
                 "A3": {"state": "running", "result": "still going"}}}
_payload = J.JobRegistry._results_payload(_job)
check("A1 _results_payload carries every done/failed run",
      _payload.get("A1", {}).get("result") == _MARK
      and _payload.get("A2", {}).get("state") == "failed"
      and _payload.get("A2", {}).get("result") == "boom", _payload)
check("A2 _results_payload drops a still-running run",
      "A3" not in _payload, _payload)
check("A3 _results_payload of a jobless record is empty",
      J.JobRegistry._results_payload({}) == {})

# ---- B: bounded render ------------------------------------------------------
_rendered = J.render_delegated_result(_payload)
check("B1 the rendered block names the delegated result and carries the marker",
      "[delegated result]" in _rendered and _MARK in _rendered,
      _rendered[:200])
_big = J.render_delegated_result({"A1": {"state": "done", "result": "x" * 40000}})
from longrun.model import context_limits as _ctx       # noqa: E402
_limit = int(_ctx.get("tool_obs_limit") or 16000)
check("B2 an overflowing result is clipped and marked",
      len(_big) <= _limit + 120 and "delegated result truncated" in _big,
      "len=%d limit=%d" % (len(_big), _limit))

# ---- C: _notify rides the payload with the structured result -----------------
SID = "S-a4-notify"
_r = J.JOBS.create("probe the notify payload", coordinator="A1", agents=["A1"],
                   mode="run", assigned_by="A1")
_jid = (_r.get("job") or {}).get("id")
check("C0 the probe job was created", bool(_jid), _r.get("error", ""))
_captured = {}
_orig_deliver = _inbox.deliver
_orig_session_of = J.JobRegistry._session_of


def _fake_deliver(sid, text, **kw):
    _captured["sid"] = sid
    _captured["text"] = text
    _captured["payload"] = kw.get("payload")
    return {"ok": True, "mode": "chat"}


try:
    if _jid:
        J.JOBS._update(_jid, lambda j: j.update(
            {"status": "done", "runs": {"A1": {"state": "done", "result": _MARK}}}))
        _inbox.deliver = _fake_deliver
        J.JobRegistry._session_of = staticmethod(lambda ref: SID)
        J.JOBS._notify(_jid)
        _pl = _captured.get("payload") or {}
        check("C1 the handoff payload carries the structured result",
              _pl.get("result", {}).get("A1", {}).get("result") == _MARK, _pl)
        check("C2 the digest text is still delivered beside it",
              isinstance(_captured.get("text"), str) and _captured["text"])
finally:
    _inbox.deliver = _orig_deliver
    J.JobRegistry._session_of = _orig_session_of

# ---- D: the chat loop surfaces it to the caller -----------------------------
_drain_sid = "S-a4-drain"
_sib.append(_drain_sid, "handoff", text="job J1 FINISHED — status: done",
            sender={"type": "job", "id": "J1"},
            payload={"job": "J1", "text": "job J1 FINISHED — status: done",
                     "result": {"A1": {"state": "done", "result": _MARK}}})
_rows = []
A._drain_inbound({"id": _drain_sid}, [], lambda c, k="", *a, **kw: _rows.append((k, c)),
                 lambda *a, **kw: None)
_text = "\n".join(c for _k, c in _rows)
check("D1 _drain_inbound surfaces the structured result, not only the digest",
      "[delegated result]" in _text and _MARK in _text, _text[:300])
check("D2 the prose digest is still injected too",
      "job J1 FINISHED" in _text, _text[:300])

# negative: a handoff WITHOUT a payload result injects only the digest.
_drain_sid2 = "S-a4-drain-plain"
_sib.append(_drain_sid2, "handoff", text="job J2 ENDED — status: error",
            sender={"type": "job", "id": "J2"}, payload={"job": "J2"})
_rows2 = []
A._drain_inbound({"id": _drain_sid2}, [], lambda c, k="", *a, **kw: _rows2.append((k, c)),
                 lambda *a, **kw: None)
_text2 = "\n".join(c for _k, c in _rows2)
check("D3 a result-less handoff adds no delegated-result block",
      "job J2 ENDED" in _text2 and "[delegated result]" not in _text2, _text2[:300])

# ---- E: the run loop carries the payload through ----------------------------
_sib.append("run:R7", "handoff", text="child done",
            sender={"type": "job", "id": "J2"},
            payload={"job": "J2", "result": {"A2": {"state": "done", "result": "RUN-MARKER"}}})
_run_rows = V._drain_run_inbox(types.SimpleNamespace(id="R7"))
check("E1 _drain_run_inbox returns the payload as its fourth element",
      len(_run_rows) == 1 and isinstance(_run_rows[0][3], dict)
      and _run_rows[0][3].get("result", {}).get("A2", {}).get("result") == "RUN-MARKER",
      _run_rows)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
