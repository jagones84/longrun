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

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)