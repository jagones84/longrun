#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (routing a turn AWAY from the operator's pinned model must SAY so.) — pins wording/structure/call-shape in agent, src/longrun/agent; drift reddens it with the behaviour intact
"""4b4e17ea45ad — routing a turn AWAY from the operator's pinned model must SAY so.

Operator (2026-12-30, session telegram): pinned the DeepSeek model and the turn
died with a "key limit" error, which he rejected as untrue — "the model routing
shall have some errors". Root cause: the session pin `deepseek:deepseek-flash` is
the DIRECT endpoint, unreachable from this DGX, so `routing.turn_model` silently
dropped it (the dead-provider guard) and ran the turn on the routed default — an
OpenRouter key that WAS out of credit. The chat loop captured its "requested"
model AFTER that substitution, so `model_fallback_notice` saw intended == used and
said nothing. `routing.intent_model` now returns the pick IGNORING the dead-provider
guard, the loop captures it before `turn_model`, and the existing `.hnote` fallback
notice fires when the two differ.

  A  intent_model ignores the dead-provider guard; turn_model applies it
  B  they DIFFER exactly on the substitution, and agree when nothing is dropped
  C  the notice names both models for that difference
  D  the chat loop captures the intent BEFORE turn_model and reports it

Deterministic and offline: the routing decision is driven with a stubbed provider
seam, no server, no model, no network.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-4b4e17-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
for _d in ("cfg", "sessions", "edits", "runs", "data", "graphs", "projects"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent                # noqa: E402
from longrun.model import routing              # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


DEAD = "deepseek:deepseek-flash"                       # direct endpoint, blackholed here
DEFAULT = "openrouter:meta/muse-ember-1.1"             # the routed default
ALIVE = "openrouter:z-ai/glm-5.3-flash"


class _Srv:
    def default_model(self):
        return DEFAULT

    def load_session(self, sid):
        return {"model": DEAD}


_orig = (routing.enforce, routing.enforce_live, routing._srv,
         routing.model_allowed, routing.allowed_models)
routing.enforce = lambda ref: ref                                  # allowed_models passes
routing.enforce_live = lambda ref: None if ref == DEAD else ref    # DEAD -> dropped
routing._srv = lambda: _Srv()
routing.model_allowed = lambda m: True
routing.allowed_models = lambda: []
try:
    # ---- A · intent_model ignores the guard; turn_model applies it ----------
    sess = {"model": DEAD}
    used = routing.turn_model(sess)
    intended = routing.intent_model(sess)
    check("A1 turn_model drops the dead-provider pin and uses the default",
          used == DEFAULT, used)
    check("A2 intent_model keeps the operator's pin (ignores the guard)",
          intended == DEAD, intended)
    check("A3 intent_model is a callable on the routing module",
          callable(getattr(routing, "intent_model", None)))

    # ---- B · they differ exactly on the substitution ------------------------
    check("B1 the two DIFFER exactly on the substitution", intended != used, (intended, used))
    check("B2 with a LIVE provider they AGREE (no false notice)",
          routing.turn_model({"model": ALIVE}) == routing.intent_model({"model": ALIVE}) == ALIVE)
    check("B3 no explicit/pin model -> intent is None (the default is nobody's pick)",
          routing.intent_model({}) is None)

    # ---- C · the notice names both models for that difference ---------------
    _txt = agent.model_fallback_notice(intended, used)
    check("C1 the notice names BOTH models for that difference",
          intended in _txt and used in _txt and bool(_txt), _txt)
    check("C2 no difference -> no notice", agent.model_fallback_notice(ALIVE, ALIVE) == "")
finally:
    (routing.enforce, routing.enforce_live, routing._srv,
     routing.model_allowed, routing.allowed_models) = _orig

# ---- D · the loop captures the intent BEFORE turn_model substitutes it -----
_src = _read("src", "longrun", "agent", "agent.py")
check("D1 the loop captures the intended model before turn_model substitutes it",
      "_intended_model = routing.intent_model(sess, model)" in _src)
check("D2 the intended model is reported through the existing fallback notice",
      "_note_fallback(_intended_model, model)" in _src)

print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
