#!/usr/bin/env python3
"""b2c07941fc30 — explicit/pinned model whose provider is unreachable falls back to routing

WHY: team sessions (GRAPHICS, GENERAL, telegram, the Janitor, …) were nailed
to `deepseek:deepseek-flash` — a provider whose endpoint is network-
blackholed from the DGX — by stale explicit refs: session-record pins set
when DeepSeek was the default, agent-record mirrors, and the WebUI's global
`localStorage sf_model`, which the composer sends as an explicit `model` on
EVERY send. Routing had moved to a live cheap default (Ember 1.1), yet the
first call of every turn still went to the dead endpoint (some turns died
on it in the 2026-12-20 00:32 mass failure).

The rule locked here: precedence is unchanged (explicit > pin > routing)
EXCEPT that a ref whose provider is KNOWN unreachable — the cached TCP
probe `providers.reachable` returned False — falls through to the next
level (`routing.enforce_live`, used by `turn_model` and
`api_v02.agent_model_for`). Unknown (probe pending / no base_url / offline)
still respects the operator's choice: only a convicted endpoint is dropped.

Deterministic, no live server, no network (reachability is stubbed).
Run: python3 tests/acceptance/b2c07941fc30_explicit_or_pinned_model_whose_provider_is_unreachable_falls_back_to_routing.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-deadref-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_OFFLINE"] = "1"   # no sockets in tests; reachability is stubbed below
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import providers, routing  # noqa: E402
from longrun.core import api_v02  # noqa: E402

RESULTS = []
DEAD = "deepseek:deepseek-flash"
LIVE = "openrouter:meta/muse-ember-1.1"


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _pid(provider):
    if isinstance(provider, dict):
        return str(provider.get("id") or "")
    return str(provider or "")


_state = {"deepseek": False}


def _fake_reachable(provider):
    return _state["deepseek"] if _pid(provider) == "deepseek" else None


providers.reachable = _fake_reachable
providers.reachable_sync = _fake_reachable   # the guard probes synchronously; same verdict


class _Srv:
    def default_model(self):
        return LIVE

    def load_session(self, sid):
        return {"id": sid, "model": DEAD}


routing._srv = lambda: _Srv()   # turn_model's server seam: live default, pinned session

sess = {"id": "graphics", "model": DEAD}

# 1. the guard itself
check("provider_dead convicts the dead ref", routing.provider_dead(DEAD) is True)
check("provider_dead leaves the live ref alone", routing.provider_dead(LIVE) is False)
check("provider_dead leaves a bare alias alone", routing.provider_dead("some-alias") is False)

# 2. chat path: explicit dead ref falls through (to the routed default)
got = routing.turn_model(sess, DEAD)
check("turn_model: explicit dead ref falls through", got == LIVE, got)

# 3. chat path: session pin dead falls through
got = routing.turn_model(sess, None)
check("turn_model: pinned dead ref falls through", got == LIVE, got)

# 4. chat path: explicit LIVE ref still wins (operator choice respected)
got = routing.turn_model(sess, LIVE)
check("turn_model: explicit live ref wins", got == LIVE, got)

# 5. unknown reachability (probe pending) respects the choice
_state["deepseek"] = None
got = routing.turn_model(sess, DEAD)
check("turn_model: unknown reachability respects the pin", got == DEAD, got)
_state["deepseek"] = False

# 5b. the CHAT path itself resolves through turn_model (chat_once used to
# take the request model raw — the GRAPHICS bypass this pin exists for).
_src = open(os.path.join(REPO, "src/longrun/agent/agent.py"), encoding="utf-8").read()
_co = _src[_src.index("def chat_once("):]
_co = _co[:_co.index("def ", 10)]
check("chat_once resolves via routing.turn_model before assembling",
      "routing.turn_model(sess, model)" in _co
      and _co.index("routing.turn_model(sess, model)") < _co.index("assemble_turn("))

# 6. agent path: explicit/pinned dead refs fall through to the routed model
api_v02._routed_agent_model = lambda goal: LIVE
check("agent_model_for: explicit dead falls through",
      api_v02.agent_model_for("g", explicit=DEAD, session_obj=sess) == LIVE)
check("agent_model_for: pinned dead falls through",
      api_v02.agent_model_for("g", session_obj=sess) == LIVE)
check("agent_model_for: explicit live wins",
      api_v02.agent_model_for("g", explicit=LIVE, session_obj=sess) == LIVE)

print("== %d/%d passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
