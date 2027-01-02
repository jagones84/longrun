#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (turn end and peer wait are OBSERVABLE.) — pins wording/structure/call-shape in agent, src/longrun/agent, src/longrun/tools; drift reddens it with the behaviour intact
"""96ed67ac4653 — turn end and peer wait are OBSERVABLE.

2027-01-01 (operator mandate, Case 3 — "Architect ferma senza messaggio di fine"):
on the operator's surface a session WAITING for a live worker and a DEAD session
were indistinguishable. Measured: the worker (A44) had an in-flight turn since
18:44 running the battery, and Architect was simply blocked on it — but nothing
said so.

The contract:
  * the agent publishes a DURABLE `turn.ended` at the true end of a turn, carrying
    `reason` (the same stop reason the persisted turn summary records), `final`,
    `has_answer` and `duration_s` — so a reloaded reader still knows WHY;
  * a blocking `agentcall` wait publishes a visible `peer-wait` notice naming WHO
    it waits for, WHICH job and SINCE WHEN, and a matching `peer-wait-end` with the
    outcome and the elapsed time;
  * the WebUI renders both peer-wait kinds as a readable notice line.

Deterministic: no model, server, network or browser. `publish` is patched
in-memory and restored; the session store read is stubbed away.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (("  :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


AGENT = _read("src", "longrun", "agent", "agent.py")
CALL = _read("src", "longrun", "tools", "promoted", "agentcall.py")
UI = _read("webui", "assets", "app", "05-transcript.js")

# ------------------------------------------------------------- A: the end marker ----
check("A1 the agent publishes a durable turn.ended event",
      'publish("turn.ended", session=sess["id"], reason=' in AGENT)
check("A2 the end marker carries the SAME stop reason the summary records",
      "_end_reason = _turn_stop or" in AGENT and '"stop_reason": _turn_stop or None' in AGENT)
check("A3 a turn with no typed stop still names a reason (final_message / unknown)",
      '"final_message" if _finished_cleanly else "unknown"' in AGENT)
check("A4 the marker also carries final / has_answer / duration_s",
      "final=bool(_finished_cleanly)" in AGENT
      and "has_answer=bool((content or \"\").strip())" in AGENT
      and "duration_s=(_turn_stats or {}).get(\"duration_s\")" in AGENT)

# ------------------------------------------------------------- B: the peer wait ----
from longrun.tools.promoted import agentcall as AC  # noqa: E402

seen = []


class _Pub:
    def __init__(self):
        self._orig = None
        self._patch = None

    def __enter__(self):
        import longrun.core.events as EV
        self._orig = EV.publish
        EV.publish = lambda kind, **d: seen.append((kind, d))
        return self

    def __exit__(self, *a):
        import longrun.core.events as EV
        EV.publish = self._orig
        return False


with _Pub():
    AC._peer_wait_event("start", "sess-caller", "J9.1", ["A44"], timeout=180.0)
    AC._peer_wait_event("end", "sess-caller", "J9.1", ["A44"], state="done", t0=0.0)

kinds = [k for k, _ in seen]
check("B1 a blocking wait publishes a start and an end notice",
      kinds == ["harness.inject", "harness.inject"])
start = seen[0][1]
end = seen[1][1]
check("B2 the start names the worker, the job and since-and-up-to",
      start.get("inject_kind") == "peer-wait"
      and "A44" in start.get("text", "") and "J9.1" in start.get("text", "")
      and "since" in start.get("text", "") and "180" in start.get("text", ""))
check("B3 the end names the outcome and the elapsed time",
      end.get("inject_kind") == "peer-wait-end"
      and "done" in end.get("text", "") and "settled after" in end.get("text", ""))
check("B4 the notice is addressed to the CALLER's session",
      start.get("session") == "sess-caller" and end.get("session") == "sess-caller")
check("B5 the chat renders it under the harness notice contract",
      str(start.get("text", "")).startswith("[harness] "))
check("B6 the blocking call is wrapped (a raised wait still reports an end)",
      '_peer_wait_event("end", run_id, jid, workers, state="error", t0=_pw_t0)' in CALL
      and "_peer_wait_event(\"start\", run_id, jid, workers, timeout=timeout)" in CALL)

# B7/B8 — the EXPLICIT `agentcall.wait` blocks the caller exactly like `launch
# wait:true`, on BOTH of its branches (a terminal job, and a peer reply). Only the
# job branch used to report anything, so a session waiting for a REPLY looked dead.
import longrun.agent.architect as _archmod  # noqa: E402
import longrun.util.delivery as _delivmod  # noqa: E402

_o_exec, _o_wait = _archmod.execute, _delivmod.wait_on
try:
    seen.clear()
    _archmod.execute = lambda name, a, run_id=None: {"status": "done", "ok": True}
    with _Pub():
        AC._wait({"job": "J42", "timeout_secs": 30}, run_id="sess-wait")
    check("B7 an explicit wait on a JOB publishes the same start/end pair",
          [k for k, _ in seen] == ["harness.inject", "harness.inject"]
          and seen[0][1].get("inject_kind") == "peer-wait"
          and "J42" in seen[0][1].get("text", "")
          and seen[1][1].get("inject_kind") == "peer-wait-end"
          and "done" in seen[1][1].get("text", ""))
    # Measured live: the first shipped wording printed the label twice
    # ("J42 job (job J42)"). The operator reads this line in his chat, so the
    # subject must be named ONCE.
    check("B9 the peer-wait notice names its subject exactly once",
          seen[0][1].get("text", "").count("J42") == 1
          and seen[1][1].get("text", "").count("J42") == 1)
    seen.clear()
    _delivmod.wait_on = lambda mid, t, caller_session=None: {"state": "done", "ok": True}
    with _Pub():
        AC._wait({"message_id": "m-7", "timeout_secs": 30}, run_id="sess-wait")
    check("B8 an explicit wait on a REPLY is reported too, named as a message",
          [k for k, _ in seen] == ["harness.inject", "harness.inject"]
          and seen[0][1].get("inject_kind") == "peer-wait"
          and "m-7" in seen[0][1].get("text", "")
          and "message" in seen[0][1].get("text", ""))
finally:
    _archmod.execute, _delivmod.wait_on = _o_exec, _o_wait

# ------------------------------------------------------------------ C: WebUI ----
check("C1 the SPA renders the peer-wait kinds as a readable notice line",
      'kind === "peer-wait" || kind === "peer-wait-end"' in UI)
check("C2 the line carries a distinct waiting / done mark",
      '"\\u23f3 "' in UI and '"\\u2713 "' in UI)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
