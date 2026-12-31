#!/usr/bin/env python3
"""29aadd093b7f — sessions goal + stop: the delegation full-control verbs.

A coordinator that dispatched an agent (subagent / graph / dispatch) must be able
to (a) hand it a durable objective and (b) hard-stop it — through the ONE
`sessions` control surface, at any depth down its reporting line. This pins the
surface: the registry advertises `goal`/`stop` with their args, `goal` delivers a
`/goal`-prefixed objective (refusing a self/missing target), and `stop` hard-aborts
the target's live runs via the reporting-line permission.

Both halves are pinned: the REFUSED path (a verb that can only refuse is not
wired) and the GRANTED path (a real reporting line, with the delivery and the run
abort stubbed at their module attribute — the handler imports them lazily inside
its branch, so that IS the seam; no model call, no network, no server).

Deterministic, no network, no model, no live sessions; isolated empty dirs that
are removed on exit.
"""
import atexit
import os
import shutil
import sys
import tempfile

_tmpdir = tempfile.mkdtemp(prefix="sf-goalstop-")
atexit.register(shutil.rmtree, _tmpdir, True)   # finding 7: cleanup on ANY exit
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmpdir, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmpdir, "sessions")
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
g = REG.tool_spec("sessions.goal") or {}
s = REG.tool_spec("sessions.stop") or {}
# finding 3: never index a nested dict that may be absent — a missing schema must
# read as "no property", not raise KeyError and take the whole file down.
check("G2 sessions.goal advertises objective arg",
      "objective" in g.get("schema", {}).get("properties", {}),
      sorted(g.get("schema", {}).get("properties", {})))
check("G3 sessions.stop requires the session arg",
      s.get("schema", {}).get("required") == ["session"],
      s.get("schema", {}).get("required"))

# ---- goal: delivery, refusal, self-guard ----------------------------------
# finding 2: `or {}` on every tool result before .get — a handler that ever
# returns None must fail the CHECK, not explode the test.
r = T._sessions({"action": "goal"}, SID) or {}
# finding 4: ONE specific contract, not "refused somehow". The usage refusal is
# exit_code 64 AND names what is missing.
check("G4 goal without session+objective refused (usage, names objective)",
      r.get("ok") is False and r.get("exit_code") == 64
      and "objective" in r.get("error", ""), r.get("error"))
r = T._sessions({"action": "goal", "session": "nope", "objective": "xyz"}, SID) or {}
check("G5 goal to unknown session is a clean error",
      r.get("ok") is False and "no such session" in r.get("error", ""), r.get("error"))

from longrun.memory import stores as ST  # noqa: E402

# finding 5: prove the fixture EXISTS before a check depends on it. A silently
# uncreated session would make G6 pass for the wrong reason (or fail obscurely).
_created = ST.get_or_create_session(SID) or {}
check("G6a probe session really exists on disk",
      _created.get("id") == SID and ST.load_session(SID) is not None,
      _created.get("id"))
r = T._sessions({"action": "goal", "session": SID, "objective": "run the suite"}, SID) or {}
check("G6 self-goal refused (cannot message itself)",
      r.get("ok") is False and "itself" in r.get("error", ""), r.get("error"))

# ---- stop: refusal + hard-abort path --------------------------------------
r = T._sessions({"action": "stop"}, SID) or {}
check("S1 stop without session refused (usage)",
      r.get("ok") is False and "session" in r.get("error", ""), r.get("error"))
r = T._sessions({"action": "stop", "session": "nope"}, SID) or {}
# finding 6: pin the EXACT message. The loose "chart | not in the org | refused"
# matcher would also pass on a permission bug that refuses a LEGAL target.
check("S2 stop of a session outside the reporting line is refused (exact message)",
      r.get("ok") is False
      and r.get("error") == "stop refused: the target session is not in the org chart",
      r.get("error"))

# ---- the GRANTED path: both verbs actually reach a report -----------------
# Refusals alone would pass on a surface that can never succeed. These checks
# build a REAL reporting line (designate is the org writer) and prove the wiring:
# `goal` hands the `/goal`-prefixed objective to the ONE delivery rule, `stop`
# hits BOTH doors (session abort flag + the target's live runs).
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
                     "objective": "prove the goal loop"}, CALLER) or {}
finally:
    INBOX.deliver = _orig_deliver
check("G7 granted goal delivers '/goal <objective>' to the report",
      r.get("ok") is True
      and seen.get("deliver") == (REPORT, "/goal prove the goal loop", CALLER)
      and r.get("mode") == "steer", (r.get("error"), seen.get("deliver")))


def _fake_push_abort(sess_id, reason=""):
    # add5cf4c (abort-provenance): an abort carries WHY it happened, so a delegated
    # stop can no longer be rendered as "Interrupted by the user". The fake takes
    # the cause and this pin ASSERTS it, so a future call site that drops it fails
    # here instead of mislabelling the operator's chat.
    seen["abort_flag"] = sess_id
    seen["abort_reason"] = reason
    return True


def _fake_abort_runs(only_session=None):
    seen["abort_runs"] = only_session
    return ["run-simulated-1"]


_orig_push, _orig_abort = STG.push_abort, API.abort_all_runs
STG.push_abort, API.abort_all_runs = _fake_push_abort, _fake_abort_runs
try:
    r = T._sessions({"action": "stop", "session": REPORT}, CALLER) or {}
finally:
    STG.push_abort, API.abort_all_runs = _orig_push, _orig_abort
check("S3 granted stop sets the abort flag on the report",
      r.get("ok") is True and seen.get("abort_flag") == REPORT,
      (r.get("error"), seen.get("abort_flag")))
check("S3b the abort carries its CAUSE (never a blank that blames the operator)",
      # 2026-12-31 (INTENT CHANGE): the delegated stop now names its OWN verb, not
      # the generic `delegate_stop`, so the post-mortem reads `sessions.stop`. The
      # contract is unchanged: the cause is NAMED, never a blank that accuses the human.
      seen.get("abort_reason") == "sessions.stop", seen.get("abort_reason"))
check("S4 stop aborts the target's OWN live runs and reports the ids",
      r.get("aborted_runs") == ["run-simulated-1"]
      and seen.get("abort_runs") == REPORT, r.get("aborted_runs"))

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
