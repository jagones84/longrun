#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (explicit-model-no-silent-fallback — operator selection, error attribution, unique tool names.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""explicit-model-no-silent-fallback — operator selection, error attribution, unique tool names.

Measured live, session `architect`, 2027-01-01 16:46: the operator's session
was pinned to `deepseek:deepseek-flash` (composer pick). DeepSeek refused ONE
request with HTTP 400 "Tool names must be unique"; `stream_with_fallback`
then walked the ROLE chain (`openrouter:meta/muse-ember-1.1`, then
`openrouter:meta/muse-ember`), both died on that key's total limit
($127.06 of $127.00, does not reset), and the turn's `model.error` named
DEEPSEEK with `provider.quota_exhausted` — the operator was told the model
he selected had run out of credit he had just topped up. Same shape at 15:14.

Three invariants, one per defect:
  A. An EXPLICIT model (composer pick / session pin) is a selection, not a
     suggestion: `stream_with_fallback(..., explicit=True)` tries ONLY that
     model. Role-default turns keep the configured chain.
  B. The error a turn dies with is attributed to the model that actually
     refused: the raised error carries `failed_model`, and the agent loop's
     handlers classify/publish against it (with `requested_model` kept).
  C. A provider request NEVER carries two functions with the same name:
     the per-turn schema offer does not append a wire name already present,
     and the request-body builder dedupes keep-first as the last door.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-explicit-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S  # noqa: E402
from longrun.model import rllm  # noqa: E402
from longrun.agent import agent as A  # noqa: E402
from longrun.tools import registry as REG  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---------------------------------------------------------------- A/B: chain
REPLIES = {}
CALLS = []


def stub(messages, alias, on_delta, timeout, usage, guard, cancel,
         no_reasoning=False, max_tokens=None, temperature=None, seed=None, tools=None):
    CALLS.append(alias)
    r = REPLIES.get(alias)
    if isinstance(r, Exception):
        raise r
    return r if r is not None else ("ok:" + alias, "")


S.router_stream = stub
S.routing.model_chain = lambda role: ["openrouter:meta/muse-ember-1.1",
                                      "openrouter:meta/muse-ember"]
S.routing.order_candidates = lambda c: c


def run(model, **kw):
    CALLS.clear()
    return S.stream_with_fallback([{"role": "user", "content": "x"}], model,
                                  "chat", lambda *a: None, **kw)


_err = RuntimeError("HTTP Error 400: Bad Request")
REPLIES = {"deepseek:deepseek-flash": _err,
           "openrouter:meta/muse-ember-1.1": ("WRONG-PROVIDER", "")}
try:
    run("deepseek:deepseek-flash", explicit=True)
    check("A1 explicit model that fails is NOT retried on another provider", False,
          "no exception raised")
except RuntimeError:
    # NOTE: the same model may be retried once with the reasoning field
    # omitted (JAG-403) — what must never happen is a DIFFERENT model.
    check("A1 explicit model that fails is NOT retried on another provider",
          bool(CALLS) and all(c == "deepseek:deepseek-flash" for c in CALLS), CALLS)

ans, think, used = run("deepseek:deepseek-flash")
check("A2 role-default turn keeps the configured fallback chain",
      used == "openrouter:meta/muse-ember-1.1" and ans == "WRONG-PROVIDER",
      "%s/%s" % (used, ans))

REPLIES = {"deepseek:deepseek-flash": ("mine", "")}
ans, think, used = run("deepseek:deepseek-flash", explicit=True)
check("A3 explicit model answering normally is untouched",
      used == "deepseek:deepseek-flash" and ans == "mine", "%s/%s" % (used, ans))

# B: chain exhaustion annotates the LAST real failure's model
_e1 = RuntimeError("HTTP Error 400: Bad Request")
_e2 = RuntimeError("HTTP Error 403: Forbidden")
REPLIES = {"m1": _e1, "m2": _e2, "m3": _e2}
S.routing.model_chain = lambda role: ["m2", "m3"]
try:
    run("m1")
    check("B1 exhausted chain raises", False, "no exception")
except RuntimeError as e:
    check("B1 raised error carries failed_model of the last real failure",
          getattr(e, "failed_model", None) == "m3", getattr(e, "failed_model", None))

_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
            encoding="utf-8").read()
check("B2 agent loop classifies/publishes against failed_model, keeps requested_model",
      _src.count('getattr(_e, "failed_model", None) or model') >= 2
      and "requested_model=model" in _src)
check("B3 chat loop passes explicit= for the operator's intended model",
      _src.count("explicit=(_intended_model is not None and model == _intended_model)") >= 3,
      _src.count("explicit=(_intended_model is not None and model == _intended_model)"))

# ---------------------------------------------------------------- C: tools
def _schema(wire):
    return {"type": "function", "function": {"name": wire, "description": "x",
                                             "parameters": {"type": "object",
                                                            "properties": {}}}}


native = [_schema("fs__read"), _schema("sessions__list")]
added = set()
REG.openai_tools = lambda names=None, limit=None: [_schema("sessions__list")]
ok = A._offer_native_schema("sessions.list", native, added)
names = [t["function"]["name"] for t in native]
check("C1 schema offer does not duplicate a wire name already in the list",
      ok and names == ["fs__read", "sessions__list"], names)

REG.openai_tools = lambda names=None, limit=None: [_schema("team__list")]
ok = A._offer_native_schema("team.list", native, added)
names = [t["function"]["name"] for t in native]
check("C2 a genuinely new schema is offered exactly once",
      ok and names == ["fs__read", "sessions__list", "team__list"], names)
ok = A._offer_native_schema("team.list", native, added)
names = [t["function"]["name"] for t in native]
check("C3 re-offering the same tool adds nothing", names.count("team__list") == 1, names)

body = rllm.completion_body("deepseek-v4-flash",
                            [{"role": "user", "content": "x"}], False,
                            tools=[_schema("a__b"), _schema("a__b"), _schema("c__d")])
names = [t["function"]["name"] for t in body["tools"]]
check("C4 request body never carries duplicate function names (keep-first)",
      names == ["a__b", "c__d"], names)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
