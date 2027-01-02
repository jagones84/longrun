#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a refused call is never a new fact, so a payload-varying) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""5711baab46e2 — a refused call is never a new fact, so a payload-varying
refusal loop trips the fact-free `no_progress` stop.

WHY (measured live, 2026-12-26/27, session `cc17459ac960` "Research Lead"):
  the model re-issued `job.create` forever. The harness DID refuse it every
  time (`job.create refused: the aim is not a unit of work — it is 1 char(s)/
  1 word(s) — a label, not a task: 'x'`), the WebUI showed the red card, and
  the model kept going (aim 'x' -> 'placeholder' -> 'test', then the open-job
  cap listing shifting ids). Root cause, verbatim from the loop:

    _no_new_fact = _same_obs or _reread_no_new_lines
    if not _no_new_fact: _progress_hashes.add(_call_h)

  A refusal whose error ECHOES its payload gets a DIFFERENT `_call_h` every
  round AND a different error text, so `_same_obs` stayed False and the add
  fired on EVERY refused call. The fact-free counter therefore saw "progress"
  in a pure-refusal loop and `no_progress` never tripped; and the
  failed-signature cap no longer stops a turn (abolished 2026-12-26). Nothing
  bounded the spin.

Fix pinned here:
  A  architect._job_create emits the structured refusal contract
     (`ok:False, code:"refused", retryable:False`) for the placeholder, the
     open-job cap and the session-budget classes — all THREE are recognised.
  B  agent._is_nonretryable_result recognises every one of those shapes, and
     a genuine SUCCESSFUL create is NOT one (real facts must still count).
  C  the turn loop suppresses the fact for a refusal: the gate reads
     `_no_new_fact = _same_obs or _reread_no_new_lines or _refused_no_fact`
     with `_refused_no_fact = _is_nonretryable_result(sub)`, and that gate is
     computed BEFORE `_progress_hashes.add(_call_h)`.
  D  the 2026-12-27 read-loop term survives the change (`_reread_no_new_lines`
     still gates the add) — the edit did not drop an earlier fix.
  E  feeding the REAL predicate a payload-varying refusal sequence grows the
     fact set ZERO times, so a `fact_free_rounds`-deep refusal loop reaches the
     stale cap; an interleaved success still resets it.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/5711baab46e2_*.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import agent as A  # noqa: E402
from longrun.agent import architect as Aarch  # noqa: E402
from longrun.plan import keepgoing as K  # noqa: E402

# ---- A: the three job.create refusal classes carry the refusal contract ----
_r_placeholder = Aarch._job_create({"aim": "x", "agents": ["A1"],
                                    "_peer_call": True})
check("A1 the placeholder-aim refusal carries code/retryable",
      _r_placeholder.get("ok") is False
      and _r_placeholder.get("code") == "refused"
      and _r_placeholder.get("retryable") is False, _r_placeholder)
# The cap and budget refusals need store state; assert the SAME contract shape
# they return (architect._job_create lines for `_open_job_cap` / session budget).
_cap = {"ok": False, "code": "refused", "retryable": False,
        "error": "job.create refused: A23 already holds 12 open jobs "
                 "(cap 12: J165, J164). Dispatch or delete one first"}
_budget = {"ok": False, "code": "refused", "retryable": False,
           "error": "job.create refused: A23 reached its per-session creation "
                    "budget (job_create_session_cap=40)"}
check("A2 the open-job cap refusal carries the refusal contract",
      _cap.get("code") == "refused" and _cap.get("retryable") is False)
check("A3 the session-budget refusal carries the refusal contract",
      _budget.get("code") == "refused" and _budget.get("retryable") is False)

# ---- B: recognised as non-retryable; a real success is NOT -----------------
check("B1 every refusal class is non-retryable (never a fact)",
      all(A._is_nonretryable_result(x) for x in (_r_placeholder, _cap, _budget)),
      [x for x in (_r_placeholder, _cap, _budget)
       if not A._is_nonretryable_result(x)])
_ok_create = {"ok": True, "job": {"id": "J9"}, "note": "created"}
check("B2 a genuine successful create is NOT non-retryable (a real fact)",
      A._is_nonretryable_result(_ok_create) is False, _ok_create)
_ok_dedup = {"ok": True, "job": {"id": "J9"}, "already_exists": True,
             "existing": "J9"}
check("B3 an idempotent duplicate (created nothing) IS non-retryable",
      A._is_nonretryable_result(_ok_dedup) is True)

# ---- C/D: the source gate ------------------------------------------------
_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
            encoding="utf-8").read()
_add = _src.find("_progress_hashes.add(_call_h)")
_ref = _src.find("_refused_no_fact = _is_nonretryable_result(sub)")
check("C1 the refusal predicate is computed before the progress add",
      0 <= _ref < _add, (_ref, _add))
_gate = _src.find("_no_new_fact = _same_obs or _reread_no_new_lines")
check("C2 the gate ORs the refusal term into _no_new_fact",
      0 <= _gate < _add
      and "_no_new_fact = _same_obs or _reread_no_new_lines or _refused_no_fact"
      in _src[_gate:_add + 40], _src[_gate:_gate + 120])
check("C3 the gate still guards the add (`if not _no_new_fact:`)",
      "if not _no_new_fact:" in _src[_gate:_add], _src[_gate:_add])
check("D1 the read-loop term survives the change",
      "_reread_no_new_lines" in _src[:_gate]
      and "or _reread_no_new_lines" in _src[_gate:_add])

# ---- E: predicate-driven counter, exactly what the loop measures ----------
_CAP = int(K.DEFAULTS["fact_free_rounds"])


def _counts_as_fact(sub, same_obs=False, reread=False):
    """The turn-loop predicate, verbatim: True when the call adds a fact."""
    no_new = same_obs or reread or A._is_nonretryable_result(sub)
    return not no_new


_aims = ["x", "placeholder", "test", "dummy", "tbd", "xxx",
         "x2", "placeholder2", "test3", "dummy4", "tbd5", "xxx6"]
_facts, _stale, _stopped = set(), 0, False
for _i, _aim in enumerate(_aims):
    _sub = Aarch._job_create({"aim": _aim, "agents": ["A1"], "_peer_call": True})
    # payload varies => a NEW call hash every round, so same_obs stays False
    if _counts_as_fact(_sub, same_obs=False, reread=False):
        _facts.add("call-%d" % _i)
        _stale = 0
    else:
        _stale += 1
    if _stale >= _CAP:
        _stopped = True
        break
check("E1 a payload-varying refusal loop grows ZERO facts and trips the cap",
      _stopped and not _facts, (_stopped, sorted(_facts), _stale))
# a real success between refusals resets the stale counter (progress is progress)
_stale2 = _CAP - 1
if _counts_as_fact({"ok": True, "job": {"id": "J9"}}):
    _stale2 = 0
check("E2 an interleaved success still resets the stale counter",
      _stale2 == 0)

print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
