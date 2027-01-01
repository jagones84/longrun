#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — stop/verdict LABEL text in the footer and the persisted summary; wording changes redden it with behaviour intact (run 2027-01-01_030636Z)
"""5f745bd581e1 — a goal turn that ends NOT verified starts the NEXT goal turn automatically

WHY (operator, 2026-12-13): "promise me by design that when the turn ends and the
harness says goal not achieved … the new turn continues automatically, swear me by
design 100% sure or try to test somehow".

This is the END-TO-END proof, through the REAL code path (not a hand-driven decision
call). The streaming worker `httpapi._start_chat_worker` is RUN with a stubbed model
turn, a real durable goal and a real task list, so its `finally` teardown executes
exactly as in production:

    ... chat_once (stubbed) ...
    finally:
        _goal_end(sess, goal_mode)             # the independent verdict is stored
        turn_end(...)                          # the running marker is released
        _lock.release()
        publish("chat.stream.end")
        _continue_goal_after_turn(sess, True)  # <-- the supervisor
        _redeliver_stranded_steers(sess)

With the goal NOT verified and the verifier's gap actionable, the supervisor MUST
reserve the next auto-round and START the next goal turn — asserted here by stubbing
`httpapi.start_goal_turn` and requiring it was called with (session, True). The
`goal.loop {status: continuing}` notice is asserted too, so the operator SEES the
continuation. `goal.verify` is stubbed to a stored ACCEPTANCE gap — deliberately NOT
the `no_verifier` case, which legitimately ASKS instead of rescheduling.

Offline/deterministic: no model, no network, no server; temp stores; the model turn is
a stub returning a fixed reply.

Run: python3 tests/acceptance/5f745bd581e1_a_goal_turn_that_ends_not_verified_starts_the_next_goal_turn_automatically_through_the_real_worker_teardown.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-autocontinue-")
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GOALS_DIR",
             "GRAPH_DIR", "RUNS_DIR", "EDITS_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key.lower())
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi as H  # noqa: E402
from longrun.core import events as EV  # noqa: E402
from longrun.plan import goal as G  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SID = "goal-autocontinue"

# A durable ACTIVE goal whose plan the agent's OWN list already closed (the exact
# state the operator hit: "the plan looks done but the goal is not verified").
G.start(SID, "ship the verified artifact")
_g = TG.load(SID) or TG.ensure(SID, session_id=SID, goal="ship the verified artifact")
TG.add_node(_g, "do the work", status="done", evidence="observed output")
TG.save(_g)

# The INDEPENDENT check RAN and found an ACTIONABLE gap: an acceptance layer exists
# (so this is missing WORK, never the `no_verifier` "configure a verifier" case).
_GAP = {"verified": False,
        "checks": [{"layer": "acceptance", "ok": False}],
        "missing": ["the acceptance check failed (exit 1): bash tests/check.sh"],
        "at": round(time.time(), 3)}

_real_verify = G.verify


def _fake_verify(sid, model=None, persist=True, judge=None):
    rec = G.load(sid) or {}
    rec["verification"] = dict(_GAP)
    G.save(rec)
    return dict(_GAP)


G.verify = _fake_verify

# The MODEL turn is stubbed: this test is about the TEARDOWN, not the generation.
_real_chat_once = H.chat_once
H.chat_once = lambda *a, **kw: ("stub reply", None)

# The supervisor's ONE terminal action: starting the next goal turn. Stubbed so the
# test proves it is REACHED (and with `automatic=True`) without spending a model call.
started = []
_real_start = H.start_goal_turn
H.start_goal_turn = lambda sid, model=None, automatic=False: (
    started.append((sid, automatic)) or "next-turn")

seen = []


def _listen(ev):
    try:
        if ev.get("kind") == "goal.loop" and ev.get("session") == SID:
            seen.append(ev)
    except Exception:  # noqa: BLE001 — a listener must never break the test
        pass


EV.add_listener(_listen)

try:
    _sess = {"id": SID, "messages": []}
    _t, _q, _fin = H._start_chat_worker(
        _sess, "finish the goal", "stub:model", mark=0, autonomous=True,
        goal_mode=True, goal_started=time.time(), turn_id="t-autocontinue")
    _t.join(timeout=30)
finally:
    H.chat_once = _real_chat_once
    H.start_goal_turn = _real_start
    G.verify = _real_verify
    EV.remove_listener(_listen)

check("A1 the worker teardown STARTED THE NEXT GOAL TURN automatically",
      started == [(SID, True)], started)
check("A2 the goal is still ACTIVE (the pursuit was not abandoned)",
      (G.load(SID) or {}).get("status") == "active", G.load(SID))
check("A3 a goal.loop {status: continuing} notice was published (visible to the operator)",
      any(str(e.get("status")) == "continuing" for e in seen), seen)
check("A4 the turn really ended (the running marker was released)",
      not EV.session_active(SID), "still running")

# ---- C. the operator can SEE the verdict under the answer ---------------------
# 2026-12-13 (operator: "i can't see the string goal passed beneath … and goal not
# achieved beneath when the goal is not achieved"): the turn FOOTER must state the
# goal's verdict. The keepgoing stop token carries it ONLY when the LOOP stopped, so
# a goal turn that simply answered showed NO verdict line. Regression pin: the two
# goal events must feed the footer.
_FEED = os.path.join(REPO, "webui", "assets", "app", "15-feed.js")
_js = open(_FEED, encoding="utf-8").read() if os.path.exists(_FEED) else ""


def _handler_body(name):
    i = _js.find('es.addEventListener("%s"' % name)
    if i < 0:
        return ""
    j = _js.find("\n  es.addEventListener(", i + 1)
    return _js[i:(j if j > 0 else len(_js))]


check("C1 a footer-verdict helper exists in the feed renderer",
      "function _goalVerdictFoot(" in _js)
check("C2 a VERIFIED goal appends its verdict to the footer",
      "_goalVerdictFoot(true)" in _handler_body("goal.verified"))
check("C3 a goal that did NOT verify appends THAT verdict to the footer",
      "_goalVerdictFoot(false)" in _handler_body("goal.unverified"))
# 2027-01-01: the footer renders the label through the ONE helper and now passes
# the goal-turn flag too (`stopLabel(stop, goalTurn)`) so a goal turn can name
# its verdict. Pin the EXACT call, not a prefix: `stopLabel(stop...` would also
# pass on a comment or on a dropped/renamed second argument.
with open(os.path.join(REPO, "webui", "assets", "app", "05-transcript.js"),
          encoding="utf-8") as _fh:
    _transcript = _fh.read()
import re as _re  # noqa: E402

check("C4 the footer really renders a stop/verdict label",
      bool(_re.search(r"stopLabel\(\s*stop\s*,\s*goalTurn\s*\)", _transcript)))

# ---- D. it MUST SURVIVE a session switch / reload, and be GREEN ----------------
# 2026-12-13 (operator: "the goal verified disappears changing session and returning …
# shall remain, also colored green"). A footer rebuilt from the persisted message meta
# must re-paint the verdict, so the SERVER has to persist it ON the answer.
_SESS = {"id": SID, "messages": [{"role": "assistant", "content": "x", "meta": {}}]}
H._stamp_goal_verdict(_SESS, {"verified": True})
check("D1 the server PERSISTS a verified verdict on the answer's meta",
      _SESS["messages"][-1]["meta"].get("goal_verdict") == "verified",
      _SESS["messages"][-1].get("meta"))
H._stamp_goal_verdict(_SESS, {"verified": False, "missing": ["m"]})
check("D2 ... and records a NOT-verified verdict as such (never as verified)",
      _SESS["messages"][-1]["meta"].get("goal_verdict") == "unverified",
      _SESS["messages"][-1].get("meta"))

_JS05 = os.path.join(REPO, "webui", "assets", "app", "05-transcript.js")
_js05 = open(_JS05, encoding="utf-8").read()
_CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()
check("D3 the footer REBUILDS the verdict — the FLAT read (GET /api/history flattens "
      "the message meta, so the flag arrives as `m.goal_verdict`) …",
      "m.goal_verdict" in _js05 and "_renderGoalVerdict(el, gv)" in _js05)
check("D3b … with the nested `meta.goal_verdict` kept as the fallback shape",
      "meta.goal_verdict" in _js05)
check("D4 the feed EXPORTS the one renderer both paths share",
      "function _renderGoalVerdict(" in _js and "_renderGoalVerdict}" in _js)
check("D5 a VERIFIED verdict is painted GREEN (the green token, not a literal)",
      ".goalverdict.ok { color: var(--ok)" in _CSS)
check("D6 a NOT-verified verdict is painted with the WARN token",
      ".goalverdict.warn { color: var(--warn)" in _CSS)

print()
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
