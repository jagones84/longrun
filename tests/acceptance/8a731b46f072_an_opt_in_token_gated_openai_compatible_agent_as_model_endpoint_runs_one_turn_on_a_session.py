#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (an opt-in token-gated OpenAI-compatible agent-as-model endpoint runs one turn on a session) — pins wording/structure/call-shape in core, interop, src/longrun/core; drift reddens it with the behaviour intact
"""8a731b46f072 — an opt-in token-gated OpenAI-compatible agent-as-model endpoint runs one turn on a session

WHY: Longrun CONSUMES harnesses as providers (`config/providers.yaml` `kind:
harness`) and exposes itself as MCP TOOLS (`interop/mcp_server.py`), but it was
NOT addressable as a MODEL: `/v1/chat/completions` existed only as an OUTBOUND
client path (`harness/execution/gateway.py`). The metaharness pattern ("an agent
addressable as a model") was the one seam still missing (plan G6). This pin locks
the ADDITIVE contract:

  * OFF by default — while `config/tools.yaml` `agent_model.enabled` is false the
    route is not handled at all, so `handle` returns False for EVERY path and the
    HTTP dispatcher's own 404 stands (a default checkout is unchanged);
  * when opted in, `POST /v1/chat/completions` runs exactly ONE turn on a CHOSEN,
    EXISTING session (never silently created) and returns an OpenAI-shaped body
    (`choices[0].message.content` + `usage`);
  * a malformed request (streaming, no session, no user message, unknown session)
    is refused with the OpenAI error shape BEFORE any turn is started;
  * the route rides the SAME bearer gate as every other path (the dispatcher runs
    `check_auth` before `api_v02.handle`) and the SAME detached worker as a WebUI
    turn (`httpapi.start_session_turn`) — never a parallel implementation.

Deterministic, no model, no network: the pure helpers and the request validation
run offline; the turn runner is stubbed to prove the route wiring without a model.
The LIVE end-to-end (a real HTTP call on the running service) is done by hand.

Run: python3 tests/acceptance/8a731b46f072_an_opt_in_token_gated_openai_compatible_agent_as_model_endpoint_runs_one_turn_on_a_session.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-8a73-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


class FakeHandler:
    """Minimal HTTP handler stand-in: records the (code, obj) it was sent."""

    def __init__(self):
        self.sent = []

    def _send(self, code, obj):
        self.sent.append((code, obj))


def _read(*parts):
    try:
        with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ---- A: the module exists and defaults OFF -----------------------------------
try:
    from longrun.interop import agent_model   # noqa: E402
except Exception as exc:  # noqa: BLE001
    agent_model = None
    check("A0 longrun.interop.agent_model imports", False, repr(exc))

if agent_model is not None:
    check("A1 the OpenAI route constant is declared",
          getattr(agent_model, "ROUTE", None) == "/v1/chat/completions",
          getattr(agent_model, "ROUTE", None))
    try:
        _default_on = bool(agent_model.enabled())
    except Exception as exc:  # noqa: BLE001
        _default_on = "raised: %r" % (exc,)
    check("A2 the feature is OFF by default", _default_on is False, _default_on)

    # ---- B: disabled → the route does NOT exist (handle returns False) ------
    _h = FakeHandler()
    _handled = agent_model.handle(_h, "POST", "/v1/chat/completions", {}, {})
    check("B1 disabled: handle does not produce a response", _handled is False, _handled)
    check("B2 disabled: nothing is sent to the client", _h.sent == [], _h.sent)
    _h2 = FakeHandler()
    agent_model.handle(_h2, "GET", "/v1/chat/completions", {}, None)
    check("B3 disabled: even a GET is not handled", _h2.sent == [], _h2.sent)

    # ---- C: the user message is extracted from the OpenAI `messages` shape ---
    _pick = getattr(agent_model, "pick_user_message", None)
    check("C0 pick_user_message exists", callable(_pick))
    if callable(_pick):
        check("C1 a plain string content is taken",
              _pick([{"role": "user", "content": "hello"}]) == "hello")
        check("C2 content parts are concatenated",
              _pick([{"role": "user", "content": [
                  {"type": "text", "text": "hello"},
                  {"type": "text", "text": " world"}]}]) == "hello world")
        check("C3 the LAST user message wins",
              _pick([{"role": "user", "content": "first"},
                     {"role": "assistant", "content": "x"},
                     {"role": "user", "content": "second"}]) == "second")
        check("C4 a system-only stack has no user message",
              _pick([{"role": "system", "content": "rules"}]) == "")
        check("C5 a non-list is tolerated", _pick(None) == "")

    # ---- D: the OpenAI response shape ---------------------------------------
    _resp = getattr(agent_model, "completion_response", None)
    check("D0 completion_response exists", callable(_resp))
    if callable(_resp):
        _r = _resp("m-1", "the answer", tokens=42, created=1000)
        _ch = (_r.get("choices") or [{}])[0]
        check("D1 object is a chat.completion", _r.get("object") == "chat.completion", _r.get("object"))
        check("D2 the assistant message carries the text",
              _ch.get("message", {}).get("role") == "assistant"
              and _ch.get("message", {}).get("content") == "the answer", _ch)
        check("D3 the model is echoed", _r.get("model") == "m-1", _r.get("model"))
        check("D4 usage.total_tokens carries the turn's token count",
              (_r.get("usage") or {}).get("total_tokens") == 42, _r.get("usage"))
        check("D5 the id is an OpenAI-shaped completion id",
              str(_r.get("id", "")).startswith("chatcmpl-"), _r.get("id"))
        _r0 = _resp(None, "x")
        check("D6 a missing model defaults to longrun", _r0.get("model") == "longrun", _r0.get("model"))

    # ---- E: enabled, but a NON-route path is still not handled --------------
    agent_model.enabled = lambda: True
    _h3 = FakeHandler()
    _handled = agent_model.handle(_h3, "POST", "/api/chat", {}, {})
    check("E1 enabled: a foreign path is not handled", _handled is False, _handled)
    check("E2 enabled: a foreign path sends nothing", _h3.sent == [], _h3.sent)

    def _serve(body):
        h = FakeHandler()
        handled = agent_model.handle(h, "POST", "/v1/chat/completions", {}, body)
        assert handled is True, "the route must handle POST /v1/chat/completions"
        assert h.sent, "the route must send a response"
        return h.sent[-1]

    # ---- F: malformed requests are refused BEFORE any turn ------------------
    _code, _obj = _serve({"stream": True, "session": "deadbeefdead",
                          "messages": [{"role": "user", "content": "hi"}]})
    check("F1 streaming is refused loudly", _code == 400 and "error" in _obj, (_code, _obj))
    _code, _obj = _serve({"messages": [{"role": "user", "content": "hi"}]})
    check("F2 a missing session is refused", _code == 400 and "error" in _obj, (_code, _obj))
    _code, _obj = _serve({"session": "deadbeefdead", "messages": [{"role": "system", "content": "x"}]})
    check("F3 a missing user message is refused", _code == 400 and "error" in _obj, (_code, _obj))
    _code, _obj = _serve({"session": "deadbeefdead", "messages": [{"role": "user", "content": "hi"}]})
    check("F4 an unknown session is refused (never silently created)",
          _code == 404 and "error" in _obj, (_code, _obj))
    check("F5 the error payload is OpenAI-shaped",
          isinstance(_obj.get("error"), dict) and "message" in _obj["error"], _obj)

    # ---- G: the happy path wires the ONE detached turn + returns the body ---
    _seen = {}


    def _stub_run(sid, message, model, timeout):
        _seen.update({"sid": sid, "message": message, "model": model, "timeout": timeout})
        return 200, agent_model.completion_response(model, "stub reply", tokens=7)

    agent_model._run_turn = _stub_run

    # create a real (empty) session file so the existence gate passes
    from longrun.memory.stores import get_or_create_session   # noqa: E402
    _sess = get_or_create_session(None, title="g6-probe")
    _sid = _sess["id"]
    _code, _obj = _serve({"session": _sid, "model": "m-x",
                          "messages": [{"role": "user", "content": "ping"}]})
    check("G1 the route answers 200 for a valid request", _code == 200, (_code, _obj))
    check("G2 the ONE turn ran on the named session with the user text",
          _seen.get("sid") == _sid and _seen.get("message") == "ping", _seen)
    check("G3 the caller's model is forwarded to the turn", _seen.get("model") == "m-x", _seen)
    check("G4 the body is the OpenAI completion shape",
          (_obj.get("choices") or [{}])[0].get("message", {}).get("content") == "stub reply", _obj)
else:
    for n in ("A1 the OpenAI route constant is declared", "A2 the feature is OFF by default",
              "B1 disabled: handle does not produce a response", "C1 a plain string content is taken",
              "D1 object is a chat.completion", "F1 streaming is refused loudly",
              "G1 the route answers 200 for a valid request"):
        check(n, False, "agent_model missing")

# ---- H: source locks — the route is declared once and rides the api_v02 seam --
_SRC = _read("src", "longrun", "interop", "agent_model.py")
_API = _read("src", "longrun", "core", "api_v02.py")
_CFG = _read("config", "tools.yaml")
check("H1 agent_model declares the OpenAI route path",
      '"/v1/chat/completions"' in _SRC or "'/v1/chat/completions'" in _SRC)
check("H2 agent_model runs the ONE shared detached turn starter",
      "start_session_turn" in _SRC)
check("H3 agent_model registers AND removes a one-turn event listener",
      "add_listener" in _SRC and "remove_listener" in _SRC)
check("H4 agent_model reads the canonical reply frame (chat.final)",
      "chat.final" in _SRC)
check("H5 api_v02.handle dispatches to agent_model BEFORE the orchestration router",
      0 <= _API.find("agent_model.handle(") < _API.find("orchestration.handle("))
check("H6 tools.yaml ships the feature OFF by default",
      "agent_model:" in _CFG and "enabled: false" in _CFG)

# ---- I: the REAL _run_turn (stubbed starter) + the HTTP auth gate ------------
import importlib as _il  # noqa: E402

_il.reload(agent_model)  # undo the section-G _run_turn stub
from longrun.core import events as _events      # noqa: E402
from longrun.core import httpapi as _httpapi    # noqa: E402


def _mk_start(mode):
    def _start(sid, message, model=None, turn_id=None, on_finish=None):
        if mode == "noreply":
            on_finish("finished")
        elif mode == "parked":
            _events.publish("chat.parked", session=sid, turn_id=turn_id)
            on_finish("finished")
        elif mode == "error":
            _events.publish("chat.error", session=sid, turn_id=turn_id,
                            error="DISTINCTIVE-FAIL-7e")
            on_finish("failed")
        return {"ok": True}
    return _start


_orig_start = _httpapi.start_session_turn
try:
    _httpapi.start_session_turn = _mk_start("noreply")
    _code, _obj = agent_model._run_turn("sess-i1", "hi", "m", 5)
    check("I1 a turn with no reply frame is a 502", _code == 502, (_code, _obj))
    _httpapi.start_session_turn = _mk_start("parked")
    _code, _obj = agent_model._run_turn("sess-i2", "hi", "m", 5)
    check("I2 a parked turn is a 503", _code == 503, (_code, _obj))
    _httpapi.start_session_turn = _mk_start("error")
    _code, _obj = agent_model._run_turn("sess-i3", "hi", "m", 5)
    check("I3 a failed turn is a 502 carrying the turn's error",
          _code == 502 and "DISTINCTIVE-FAIL-7e" in str(_obj), (_code, _obj))
    _httpapi.start_session_turn = _mk_start("hang")
    _code, _obj = agent_model._run_turn("sess-i4", "hi", "m", 0.3)
    check("I4 a turn that never finishes times out as a 504",
          _code == 504, (_code, _obj))
finally:
    _httpapi.start_session_turn = _orig_start

_HTTP = _read("src", "longrun", "core", "httpapi.py")
_do_post = _HTTP[_HTTP.find("def do_POST"):]
check("I5 the HTTP layer gates POST with check_auth BEFORE api_v02 dispatch",
      0 <= _do_post.find("check_auth(self.headers, qs)")
      < _do_post.find('api_v02.handle(self, "POST"'))
check("I6 a non-text content is refused, not stringified",
      agent_model.pick_user_message(
          [{"role": "user", "content": {"type": "image"}}]) == "")

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
