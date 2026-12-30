#!/usr/bin/env python3
"""c042f3a24c69 — the FAN-OUT hint respects the session's exclusive tools.

Measured live 2026-12-29 (autodebug 20261229-2235-architect-fanout-hint-...):
after `todo.write` with 4 independent steps whose work needed `team.create` /
`agent.create`, the harness hint told the Architect to run them as ONE batch of
SUBAGENTS. Those tools are architect-EXCLUSIVE (`architect.check_dual_permission`
-> `session_has_access`), so a literal-following session spawns N children that
cannot do the work and pays N wasted runs.

The directive now has TWO shapes and ONE gate:
  * a session that HOLDS the exclusive tools (`architect.session_has_access`) is
told to run the independent steps DIRECTLY in one batch of TOOL calls — the
example it gets is a batch of tool calls, never `subagent`;
  * a session that does NOT hold them keeps the byte-identical text it had
before (subagents), so nothing else in the prompt moves.

Run: python3 tests/acceptance/c042f3a24c69_....py
"""
import json
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="fanout-hint-")
for _k in ("CONFIG_DIR", "DATA_HOME", "DATA_DIR", "SESSIONS_DIR", "GRAPH_DIR",
           "RUNS_DIR", "EVENTS_DB", "AGENTS_FILE", "TEAMS_FILE"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in (os.environ["LONGRUN_SESSIONS_DIR"], os.environ["LONGRUN_GRAPH_DIR"]):
    os.makedirs(_d, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A          # noqa: E402
from longrun.agent import architect as ARCH   # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


FAN = [{"id": "n1", "label": "SoC audit", "status": "todo", "deps": []},
       {"id": "n2", "label": "cohesion audit", "status": "todo", "deps": []},
       {"id": "n3", "label": "abstraction audit", "status": "todo", "deps": []}]
SHOWN = "SoC audit; cohesion audit; abstraction audit"
# The pre-existing directive, byte for byte: a NON-exclusive session must keep it.
PLAIN = (
    "FAN-OUT — 3 open step(s) are INDEPENDENT (%s). Do not serialize them: run "
    "them TOGETHER in ONE batch, one subagent per step, instead of one round "
    "each. Each `aim` must be complete and self-contained (the child cannot see "
    "this conversation). Use role \"reviewer\" for code audits and \"researcher\" "
    "for source/web work.\n"
    '{"action":"batch","calls":[{"action":"subagent","aim":"<complete '
    'instruction for the first step>","role":"researcher"},{"action":"subagent",'
    '"aim":"<complete instruction for the next step>","role":"reviewer"}]}'
    % SHOWN)

# ---- A) the gate is the ONE existing privilege check -----------------------
EXCL = {"id": "architect"}          # a system session: always privileged
PLAIN_SESS = {"id": "plain-fanout-1"}   # a chat with no grant: never privileged
check("A1 the fixture sessions land on opposite sides of the gate",
      ARCH.session_has_access(EXCL["id"]) is True
      and ARCH.session_has_access(PLAIN_SESS["id"]) is False,
      (ARCH.session_has_access(EXCL["id"]),
       ARCH.session_has_access(PLAIN_SESS["id"])))

# ---- B) the exclusive-tools session runs the steps as a TOOL batch ---------
excl = A._fanout_text(FAN, sess=EXCL)
check("B1 it stays the FAN-OUT directive for the SAME steps",
      "FAN-OUT" in excl and "SoC audit" in excl and "cohesion audit" in excl,
      excl[:200])
check("B2 it says the steps run DIRECTLY in one batch of tool calls",
      "DIRECTLY" in excl and "one batch" in excl.lower()
      and "tool call" in excl.lower(), excl[:400])
check("B3 it forbids the subagent shape (no 'one subagent per step')",
      "one subagent per step" not in excl
      and '"action":"subagent"' not in excl, excl[:400])
check("B4 it names the privilege as the reason (exclusive tools)",
      "exclusive" in excl.lower(), excl[:400])
_js = re.findall(r'\{"action":"batch".*\}', excl, re.S)
check("B5 its example is ONE batch envelope", len(_js) == 1, _js)
_calls = (json.loads(_js[0]).get("calls") if _js else []) or []
check("B6 the example's items are TOOL calls, not subagents",
      len(_calls) >= 2
      and all(str(c.get("action")) == "tool" and c.get("tool") for c in _calls)
      and not any(str(c.get("action")) == "subagent" for c in _calls), _calls)

# ---- B') the gate is the ONE existing check, and it FAILS CLOSED ------------
from longrun.memory import stores as _st        # noqa: E402
_st.save_session({"id": "granted-chat-2", "messages": []})
ARCH.set_session_access("granted-chat-2", True)
GRANTED = {"id": "granted-chat-2"}
check("B7 a GRANTED non-system session gets the exclusive shape too",
      ARCH.session_has_access("granted-chat-2") is True
      and A._session_has_exclusive(GRANTED) is True
      and A._fanout_text(FAN, sess=GRANTED) != PLAIN)
check("B8 the session may be passed as a bare id string",
      A._session_has_exclusive("architect") is True
      and A._session_has_exclusive(PLAIN_SESS["id"]) is False)
check("B9 None / malformed sess fails CLOSED to the plain shape",
      A._session_has_exclusive(None) is False
      and A._session_has_exclusive({}) is False
      and A._session_has_exclusive(123) is False
      and A._fanout_text(FAN, sess=None) == PLAIN)

# ---- C) a normal session's text is BYTE-IDENTICAL to before ----------------
plain = A._fanout_text(FAN, sess=PLAIN_SESS)
check("C1 a plain session keeps the exact previous directive",
      plain == PLAIN, repr(plain))
check("C2 the old no-sess call signature still yields the plain text",
      A._fanout_text(FAN) == PLAIN)
check("C3 the two shapes really differ", excl != plain)

# ---- D) BOTH call sites pass the session, and no call site is left plain ----
SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
_tot_calls = len(re.findall(r"_fanout_text\(_indep\)", SRC))
_with_sess = SRC.count("_fanout_text(_indep, sess=sess)")
check("D1 plan-write AND round-refill pass sess to the directive",
      _with_sess == 2 and _tot_calls == 0, (_with_sess, _tot_calls))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
