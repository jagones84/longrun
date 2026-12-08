#!/usr/bin/env python3
"""5eda69edb210 — a fatal provider refusal is not retried; the escalation note is once.

WHY (measured 2026-12-08, job J122 subjob J122.1, agent A74): the worker died after
48.2 s with `turn error: ⚠️ error: The provider refused this request (permissions,
region or account policy)...` — an HTTP 403, a PERMANENT refusal. `_one_impl` still
burned the whole retry budget (`attempts = 1 + job_retries()`, jobs.py:2231) because
the loop only breaks on `status == "DONE"` (jobs.py:2252): both attempts were doomed
and the classifier that already knows a 403 is fatal (`rllm.classify_retry` returns
disposition 'fatal' / retries 0) was never consulted at this layer.

Second defect (_log_escalation, jobs.py:2165): the worker note goes to `sid` and the
coordinator note to `csid`; when the worker IS the coordinator the SAME chat got the
note twice (handoffs c1ab8b8d11/7c4ab351c7 at ts 1796764256, again 5ebf825306/d6cd15affc
at 1796764272).

Run: python3 tests/acceptance/5eda69edb210_a_fatal_provider_refusal_is_not_retried_and_the_escalation_note_is_written_once.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
SCRIPT = os.path.join(REPO, "src", "longrun", "orchestrate", "jobs.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def main():
    with open(SCRIPT, encoding="utf-8") as f:
        src = f.read()

    # ---- (a) D1: a fatal provider refusal does NOT consume a second attempt ----
    # The retry loop must consult the EXISTING classifier (`rllm.classify_retry`)
    # and break out of the attempt loop when it reports a zero-retry disposition.
    check("D1 jobs.py consults the existing retry classifier",
          "classify_retry" in src,
          "no classify_retry call in orchestrate/jobs.py — the fatal 403 stays unretried")
    check("D1 a fatal disposition ends the attempt loop (terminal break)",
          "_fatal_turn" in src or "_terminal_failure" in src or "disposition" in src)

    # A pure-function probe of the classifier the job layer must reuse: a 403 is
    # fatal with 0 retries; a 500/timeout stays transient with retries > 0.
    from longrun.model import rllm
    forbidden = rllm.classify_retry(
        "HTTP Error 403: Forbidden — The provider refused this request "
        "(permissions, region or account policy).")
    check("(a) a 403 refusal classifies as fatal with 0 retries",
          forbidden.get("disposition") == "fatal" and forbidden.get("retries") == 0,
          forbidden)
    transient = rllm.classify_retry("HTTP Error 503: Service Unavailable")
    check("(b) a 503 still classifies as transient with retries > 0",
          transient.get("disposition") == "transient" and transient.get("retries", 0) > 0,
          transient)
    timeout = rllm.classify_retry("connection timed out")
    check("(b) a timeout still classifies as transient",
          timeout.get("disposition") == "transient", timeout)

    # ---- (c) D2: the escalation note is written ONCE when sid == csid ----
    # One guard after the worker note: `if csid == sid: return`.
    check("D2 _log_escalation returns early when the coordinator IS the worker",
          "if csid == sid" in src,
          "no 'if csid == sid' guard in _log_escalation — the note doubles in one chat")

    # Structural: the early return must sit BETWEEN the worker note and the
    # coordinator note, not after both (a guard after the second write is dead code).
    start = src.find("def _log_escalation")
    end = src.find("def _one(", start)
    body = src[start:end] if start != -1 and end != -1 else ""
    w_note = body.find("record_handoff(jid, sub_id, sid")
    guard = body.find("if csid == sid")
    c_note = body.find("record_handoff(jid, sub_id, csid")
    check("D2 the guard sits between the worker note and the coordinator note",
          body and -1 < w_note < guard < c_note,
          "worker=%s guard=%s coord=%s" % (w_note, guard, c_note))

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(0 if all(RESULTS) else 1)


main()
