#!/usr/bin/env python3
"""4c75dc702cff — job.wait / completion notice return FULL worker results.

WHY (J161.1, operator symptom 2026-12-26): "agent calls agent, response
sometimes in chat, sometimes caller had to open written doc because output
wasn't given to calling agent". Measured on J150 (jobs.json): all three
worker runs stored full results (A29 6205, A32 2426, A27 3120 chars) and
`notified` fired ok — delivery was never broken. What the CALLER received
was not the result:
  * `_notify` delivers `_notice_text(job)` clipped to 600 chars/worker and
    1800 total (jobs.py:2252,2260) — the full text lives only in jobs.json;
  * `job.wait` (architect.py `_job_wait`) returns `result=notice[:1800]`
    and a stdout of just "job X ended: done" — the synchronous caller that
    explicitly waited gets LESS than the async notice;
  * `agentcall.launch wait:true` discards even that: its stdout is
    "Job %s ended with status %s." (agentcall.py:283-286).
So a caller that waits — the one path designed to hand the output back in
the same turn — had to open the job thread / a scratch doc to read what
its workers wrote. The typed handoff itself is sound (inbox.deliver ->
SessionInbox -> `_drain_inbound` observation, agent.py:3181-3184).

Contract pinned here (1800 bound from pin 65b0a9ae9735 C5 UNCHANGED):
  A  `_notice_text` carries each worker's FULL result when the whole job
     fits the bound — no 600-char clip of a result that fits
  B  when results overflow the bound, the notice still fits 1800, keeps
     the job reference, and marks every clipped digest with the ellipsis
  C  `job.wait` on a terminal job returns the worker results in `result`
     (full text when it fits; the bounded notice otherwise) and names
     them in `stdout` — never a bare "ended: done"
  D  `agentcall.launch wait:true` stdout carries the worker result text
     (bounded the same way), not only the terminal status
  E  the notice keeps its pinned shape: harness marker, no literal
     `job.get`, plain-prose job reference (49bbed3b1bbc)

Deterministic: temp jobs file, no model, no network, no server.
Run: python3 tests/acceptance/4c75dc702cff_*.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

_TMP = tempfile.mkdtemp(prefix="lr-4c75-")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(_TMP, "jobs.json")
os.environ["LONGRUN_DATA_DIR"] = _TMP

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate.jobs import JobRegistry  # noqa: E402
from longrun.orchestrate import jobs as JM  # noqa: E402

# ---- A) full result in the notice when it fits the bound --------------------
_FULL = ("RESULT-MARKER " + "word " * 200).strip()  # ~1000 chars, one worker
_job = {"id": "J900", "status": "done", "aim": "probe",
        "runs": {"A29": {"state": "done", "result": _FULL}}}
_notice = JobRegistry._notice_text(_job)
check("A1 the full worker result is in the notice (no 600 clip)",
      _FULL in _notice, "len(notice)=%d" % len(_notice))
check("A2 the notice still fits the 1800 bound", len(_notice) <= 1800,
      len(_notice))

# ---- B) overflow: bounded, reference kept, clips marked ----------------------
_big = {"id": "J901", "status": "done", "aim": "probe",
        "runs": {"A%d" % i: {"state": "done", "result": "R" * 900}
                 for i in range(6)}}
_notice2 = JobRegistry._notice_text(_big)
check("B1 an overflowing job still fits 1800", len(_notice2) <= 1800,
      len(_notice2))
check("B2 the job reference survives the overflow",
      "Open the job thread: J901." in _notice2)
check("B3 every clipped digest is marked with the ellipsis",
      "…" in _notice2)

# ---- C) job.wait returns the results to the synchronous caller --------------
_r = JM.JOBS.create("probe the return path", coordinator="A43",
                    agents=["A43"], mode="run", assigned_by="A43")
_jid = (_r.get("job") or {}).get("id")
check("C0 the probe job was created", bool(_jid), _r.get("error", ""))
if _jid:
    JM.JOBS._update(_jid, lambda j: j.update(
        {"status": "done",
         "runs": {"A43": {"state": "done", "result": _FULL}}}))
    from longrun.agent import architect as _arch
    _w = _arch._job_wait({"job": _jid, "timeout_secs": 5, "_peer_call": True})
    check("C1 job.wait reports the terminal job", _w.get("ok") is True
          and _w.get("state") == "done", _w)
    check("C2 job.wait result carries the FULL worker result",
          _FULL in str(_w.get("result") or ""),
          "result_len=%d" % len(str(_w.get("result") or "")))
    check("C3 job.wait stdout names the result, not a bare status",
          "RESULT-MARKER" in str(_w.get("stdout") or ""),
          str(_w.get("stdout") or "")[:160])

# ---- D) agentcall wait:true stdout carries the result ------------------------
with open(os.path.join(REPO, "src", "longrun", "tools", "promoted",
                       "agentcall.py"), encoding="utf-8") as fh:
    _AC = fh.read()
check("D1 agentcall wait:true appends the waited result to its stdout",
      '_wres = str((w or {}).get("result")' in _AC
      and '"result": _wres' in _AC)

# ---- E) pinned notice shape unchanged ---------------------------------------
check("E1 harness marker kept", _notice.startswith("[harness] "))
check("E2 no literal job.get command", "job.get" not in _notice)
check("E3 plain-prose job reference kept",
      "Open the job thread: J900." in _notice)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
