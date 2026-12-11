#!/usr/bin/env python3
"""29aadd093b7f — sessions goal + stop: the delegation full-control verbs.

A coordinator that dispatched an agent (subagent / graph / dispatch) must be able
to (a) hand it a durable objective and (b) hard-stop it — through the ONE
`sessions` control surface, at any depth down its reporting line. This pins the
surface: the registry advertises `goal`/`stop` with their args, `goal` delivers a
`/goal`-prefixed objective (refusing a self/missing target), and `stop` hard-aborts
the target's live runs via the reporting-line permission.

Deterministic, no network, no model, no live sessions; isolated empty dirs.
"""
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-goalstop-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
for _d in (os.environ["LONGRUN_DATA_HOME"], os.environ["LONGRUN_SESSIONS_DIR"]):
    os.makedirs(_d, exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.tools import registry as REG  # noqa: E402
from longrun.tools import tools as T  # noqa: E402

SID = "sess-goalstop-probe"

# ---- registry advertises the two verbs ------------------------------------
_sess = str(REG.TOOL_SCHEMAS.get("sessions", ""))
check("G1 registry sessions schema names goal + stop",
      "goal" in _sess and "stop" in _sess, "")
g = REG.tool_spec("sessions.goal")
s = REG.tool_spec("sessions.stop")
check("G2 sessions.goal advertises objective arg",
      g and "objective" in g["schema"]["properties"], "")
check("G3 sessions.stop requires the session arg",
      s and s["schema"].get("required") == ["session"], s and s["schema"].get("required"))

# ---- goal: delivery, refusal, self-guard ----------------------------------
r = T._sessions({"action": "goal"}, SID)
check("G4 goal without session+objective refused (usage)",
      r.get("exit_code") == 64 or r.get("ok") is False, r.get("error"))
r = T._sessions({"action": "goal", "session": "nope", "objective": "xyz"}, SID)
check("G5 goal to unknown session is a clean error",
      r.get("ok") is False and "no such session" in r.get("error", ""), r.get("error"))
from longrun.memory import stores as ST  # noqa: E402
ST.get_or_create_session(SID)
r = T._sessions({"action": "goal", "session": SID, "objective": "run the suite"}, SID)
check("G6 self-goal refused (cannot message itself)",
      r.get("ok") is False and "itself" in r.get("error", ""), r.get("error"))

# ---- stop: refusal + hard-abort path --------------------------------------
r = T._sessions({"action": "stop"}, SID)
check("S1 stop without session refused (usage)",
      r.get("ok") is False and "session" in r.get("error", ""), r.get("error"))
r = T._sessions({"action": "stop", "session": "nope"}, SID)
check("S2 stop of unknown session is refused (reporting line)",
      r.get("ok") is False and ("chart" in r.get("error", "")
                                or "not in the org" in r.get("error", "")
                                or "refused" in r.get("error", "")), r.get("error"))

# ---- the GRANTED path: both verbs actually reach a report -----------------
# Refusals alone would pass on a surface that can never succeed. These two
# checks build a REAL reporting line (designate is the org writer) and prove
# the wiring: `goal` hands the `/goal`-prefixed objective to the ONE delivery
# rule, `stop` hits BOTH doors (session abort flag + the target's live runs).
# The delivery and the run abort are stubbed at their module attribute — the
# handler imports them lazily inside the branch, so this is the exact seam and
# costs no model call, no network, no server.
from longrun.agent import agents as AG  # noqa: E402
from longrun.util import inbox as INBOX  # noqa: E402
from longrun.util import steering as STG  # noqa: E402
from longrun.core import api_v02 as API  # noqa: E402

CALLER = "sess-goalstop-caller"
REPORT = "sess-goalstop-report"
ST.get_or_create_session(CALLER)
ST.get_or_create_session(REPORT)
_caller = AG.REGISTRY.designate(CALLER, name="gs lead", kind="team")
AG.REGISTRY.designate(REPORT, name="gs worker", kind="team")
AG.REGISTRY.designate(REPORT, reports_to=_caller["agent"]["id"])

seen = {}


def _fake_deliver(sess_id, text, from_session=None):
    seen["deliver"] = (sess_id, text, from_session)
    return {"ok": True, "mode": "steer", "session": sess_id,
            "messages": 0, "queue_depth": 1}


_orig_deliver = INBOX.deliver
INBOX.deliver = _fake_deliver
try:
    r = T._sessions({"action": "goal", "session": REPORT,
                     "objective": "prove the goal loop"}, CALLER)
finally:
    INBOX.deliver = _orig_deliver
check("G7 granted goal delivers '/goal <objective>' to the report",
      r.get("ok") is True
      and seen.get("deliver") == (REPORT, "/goal prove the goal loop", CALLER)
      and r.get("mode") == "steer", (r.get("error"), seen.get("deliver")))


def _fake_push_abort(sess_id):
    seen["abort_flag"] = sess_id
    return True


def _fake_abort_runs(only_session=None):
    seen["abort_runs"] = only_session
    return ["run-simulated-1"]


_orig_push, _orig_abort = STG.push_abort, API.abort_all_runs
STG.push_abort, API.abort_all_runs = _fake_push_abort, _fake_abort_runs
try:
    r = T._sessions({"action": "stop", "session": REPORT}, CALLER)
finally:
    STG.push_abort, API.abort_all_runs = _orig_push, _orig_abort
check("S3 granted stop sets the abort flag on the report",
      r.get("ok") is True and seen.get("abort_flag") == REPORT,
      (r.get("error"), seen.get("abort_flag")))
check("S4 stop aborts the target's OWN live runs and reports the ids",
      r.get("aborted_runs") == ["run-simulated-1"]
      and seen.get("abort_runs") == REPORT, r.get("aborted_runs"))

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)