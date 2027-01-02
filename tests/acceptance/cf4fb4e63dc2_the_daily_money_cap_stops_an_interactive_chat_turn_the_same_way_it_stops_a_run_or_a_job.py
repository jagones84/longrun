#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the daily MONEY cap also stops an INTERACTIVE chat turn.) — pins wording/structure/call-shape in agent, src/longrun/agent; drift reddens it with the behaviour intact
"""cf4fb4e63dc2 — the daily MONEY cap also stops an INTERACTIVE chat turn.

`budget.max_usd_per_day` is documented (config/tools.yaml) as a hard stop that
runs "no further turn/run for it until the next day". It was enforced by
`orchestrate/jobs.py` (a job turn is refused) and by the v2 run loop
(`termination="budget"`), but the INTERACTIVE chat turn — the operator's primary
surface — did NOT consult it, so a runaway chat loop could blow past the cap.

Fix: `agent.chat_once` (the ONE owner of a chat turn) consults the SAME
`api_v02.usd_gate` before doing any work, and on `over` persists the refusal as
the assistant turn, publishes `agent.budget_capped` and ends the turn — a STRICT
no-op when no cap is set (the shipped `max_usd_per_day: 0`).

Deterministic: router stubbed, no model, no network, no server.
Run: python3 tests/acceptance/cf4fb4e63dc2_the_daily_money_cap_stops_an_interactive_chat_turn_the_same_way_it_stops_a_run_or_a_job.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-w5-cap-")
for _k, _sub in (("LONGRUN_CONFIG_DIR", "cfg"), ("LONGRUN_SESSIONS_DIR", "sessions"),
                 ("LONGRUN_EDITS_DIR", "edits"), ("LONGRUN_RUNS_DIR", "runs"),
                 ("LONGRUN_DATA_DIR", "data"), ("LONGRUN_DB", "events.db"),
                 ("LONGRUN_GRAPH_DIR", "graphs"), ("LONGRUN_PROJECTS_DIR", "projects"),
                 ("LONGRUN_COSTS_DIR", "costs")):
    os.environ[_k] = os.path.join(TMP, _sub)
# 1 USD / 1M tokens each way, so N tokens == N/1e6 USD (a priced, deterministic row).
os.environ["LONGRUN_PRICES"] = '{"m": [1, 1]}'
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as AG          # noqa: E402
from longrun.core import api_v02 as A          # noqa: E402
from longrun.model import costs as C           # noqa: E402
from longrun.tools import registry             # noqa: E402

registry._external_tools = lambda: {}
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _cfg(cap):
    block = registry.load_config().setdefault("budget", {})
    saved = block.get("max_usd_per_day")
    block["max_usd_per_day"] = cap
    return saved


def _restore(saved):
    registry.load_config().setdefault("budget", {})["max_usd_per_day"] = saved


def _seed(sid, tokens):
    return C.record(sid, "m", {"prompt_tokens": int(tokens), "completion_tokens": 0})


# ---- A. cap OFF: the gate is a no-op (the legacy turn is unchanged) ----------
_saved = _cfg(0)
try:
    _seed("cap-off", 2_000_000)   # $2.00 spent, but no cap -> never over
    check("A1 cap OFF: the gate never trips, however high the spend",
          A.usd_gate("cap-off")["over"] is False, A.usd_gate("cap-off"))
finally:
    _restore(_saved)

# ---- B. cap ON + spend over: the CHAT turn is refused ------------------------
_saved = _cfg(1.0)
try:
    _seed("cap-sess", 2_000_000)   # $2.00 spent, cap $1.00 -> over
    sess = {"id": "cap-sess", "messages": []}
    _events = []
    _orig_pub = AG.publish
    # `chat_once` announces the refusal through the module `publish` (the durable
    # feed) and the final reply through `on_event` (the chat stream) — capture both.
    AG.publish = lambda kind, **d: _events.append((kind, d))
    try:
        msg, used = AG.chat_once(sess, "hello there",
                                 on_event=lambda k, **d: _events.append((k, d)))
    finally:
        AG.publish = _orig_pub
    check("B1 the refusal message is the cap message, not a model answer",
          "daily budget exhausted" in str(msg), repr(msg)[:160])
    check("B2 no model is reported as used (the turn never called one)", used is None, used)
    _last = (sess.get("messages") or [{}])[-1]
    check("B3 the refusal is persisted as the assistant turn, flagged",
          _last.get("role") == "assistant" and _last.get("budget_capped") is True
          and _last.get("error") is True, _last)
    check("B4 agent.budget_capped is announced",
          any(k == "agent.budget_capped" for k, _ in _events),
          [k for k, _ in _events])
    check("B5 the turn is closed with chat.done (error)",
          any(k == "chat.done" and d.get("error") for k, d in _events),
          [k for k, _ in _events])
finally:
    _restore(_saved)

# ---- C. the seam is the ONE owner, with the SAME gate as run/job -------------
def _read(*parts):
    try:
        with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


_SRC = _read("src", "longrun", "agent", "agent.py")
check("C1 chat_once consults the SAME daily gate the run/job paths use",
      ".usd_gate(sess.get(\"id\"))" in _SRC)
check("C2 the refusal reuses the documented message and event",
      "usd_budget_message(_cap)" in _SRC and '"agent.budget_capped"' in _SRC)

print("\n%d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
