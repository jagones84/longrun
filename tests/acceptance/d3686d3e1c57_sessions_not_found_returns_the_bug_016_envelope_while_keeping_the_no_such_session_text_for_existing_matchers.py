#!/usr/bin/env python3
"""d3686d3e1c57 — BUG-016 sessions family: one not-found envelope, same human text.

BUG-016 (register .agent/BUGS/BUGS-LIVE.md): job.get/agent.get/team.get/
routine.get answer an unknown id with ONE envelope
{ok:false, exit_code:1, code:"not_found", subject:<id>, error:"<noun> not found: <id>"}
(architect.py _not_found), while the sessions family answered plain text
("no such session: <id>") with no code/subject — a caller cannot write one
branch for "absent".

This pin locks the sessions READ-family migration:
  A  sessions.read on an unknown session returns the BUG-016 envelope
     (code == "not_found", subject == the id, exit_code == 1)
  B  the human error text still contains "no such session" — the substring
     existing matchers rely on (tools.py send lane, util/delivery.py,
     core/httpapi.py 404 mapping, and the older acceptance pins)
  C  sessions.reset on an unknown session returns the same envelope
  D  inbox.deliver on an unknown session returns code/subject too
  E  sessions.read on a REAL session still returns ok:true (regression witness)

Deterministic: isolated empty data/sessions dirs, no network, no model.
Run: python3 tests/acceptance/d3686d3e1c57_sessions_not_found_returns_the_bug_016_envelope_while_keeping_the_no_such_session_text_for_existing_matchers.py
"""
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-bug016-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_SJ_DIR"] = os.path.join(_tmp, "sj")
for _d in (os.environ["LONGRUN_DATA_HOME"], os.environ["LONGRUN_SESSIONS_DIR"],
           os.environ["LONGRUN_SJ_DIR"]):
    os.makedirs(_d, exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.tools import tools as T  # noqa: E402
from longrun.util import inbox as INBOX  # noqa: E402
from longrun.memory import stores as ST  # noqa: E402

UNKNOWN = "nope-bug016-unknown"
CALLER = "caller-bug016"
# The sessions gates (_may_message/_may_manage) refuse an unknown id BEFORE the
# load, with the truthful text but no envelope — measured RED 2026-12-14. The
# envelope lives on the post-gate returns, reachable by the operator's own hand
# (architect/telegram system sessions pass both gates). Pin both lanes:
#   F  plain caller: gate-first refusal keeps the truthful text (no envelope
#      promised there — the gate IS the answer for a non-operator caller)
#   A-E below use the system caller to reach the migrated returns.
SYS = "telegram"
ST.get_or_create_session(CALLER)
ST.get_or_create_session(SYS)

# F — plain caller, unknown id: gate-first, truthful text preserved
r = T._sessions({"action": "read", "session": UNKNOWN, "limit": 1}, CALLER)
check("F1 plain-caller read unknown keeps 'no such session' text (gate-first)",
      "no such session" in str(r.get("error") or ""), r.get("error"))

# A+B — sessions.read unknown (system caller): envelope + preserved human text
r = T._sessions({"action": "read", "session": UNKNOWN, "limit": 1}, SYS)
check("A1 read unknown returns code=not_found", r.get("code") == "not_found", r)
check("A2 read unknown returns subject=<id>", r.get("subject") == UNKNOWN, r)
check("A3 read unknown exit_code=1", r.get("exit_code") == 1, r)
check("B1 read unknown keeps 'no such session' text",
      "no such session" in str(r.get("error") or ""), r.get("error"))

# C — sessions.reset unknown (system caller passes _may_manage): same envelope
r = T._sessions({"action": "reset", "session": UNKNOWN}, SYS)
check("C1 reset unknown returns code=not_found", r.get("code") == "not_found", r)
check("C2 reset unknown returns subject=<id>", r.get("subject") == UNKNOWN, r)
check("C3 reset unknown keeps 'no such session' text",
      "no such session" in str(r.get("error") or ""), r.get("error"))

# D — inbox.deliver unknown: code/subject alongside the preserved text
r = INBOX.deliver(UNKNOWN, "hello", from_session=CALLER)
check("D1 deliver unknown returns code=not_found", r.get("code") == "not_found", r)
check("D2 deliver unknown returns subject=<id>", r.get("subject") == UNKNOWN, r)
check("D3 deliver unknown keeps 'no such session' text",
      "no such session" in str(r.get("error") or ""), r.get("error"))

# E — regression witness: a real session still reads ok:true
ST.append_message(ST.get_or_create_session(CALLER), "user", "hello-bug016")
r = T._sessions({"action": "read", "session": CALLER, "limit": 5}, CALLER)
check("E1 read of a real session still ok:true", r.get("ok") is True, r)

print("\n---\nd3686d3e1c57: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
