#!/usr/bin/env python3
# REPIN-LOG 2027-01-02 sha256=abdf228f75e891cc80ad34e17a7be5b943a6b693743068e7a7121399d8af7e1c checks=20 justification: autodebug 20270101-1508: the pin stubs the transport and calls the REAL router_stream, so it now declares rllm.stubbed_network() around its double; the offline guard refuses a completion, and no expectation changed
"""06799a9a0ea2 — NATIVE tool calling: a provider `tool_calls` reply becomes the SAME
harness action, so a tool call can no longer leak into the chat as prose.

Root cause (2026-12-02): Longrun asked the model to WRITE the call as JSON text and
parsed it with heuristics; every drift (`<json>`, doubled `</json>`, `<action>`, a
stray `<`, an extra `}`) broke the parse and the raw call landed in the chat (90c3dc0da701
and its family). The provider already returns a STRUCTURED `tool_calls` when the
request carries `tools=`; this test pins the whole additive path:

  A  request    — `completion_body(..., tools=…)` adds `tools` + `tool_choice`;
                  WITHOUT `tools` the body carries neither (unchanged).
  B  streamed   — a streamed, FRAGMENTED `delta.tool_calls` is reassembled and
                  synthesised into one `{"action":"tool",…}` — never streamed.
  C  multi      — two calls become `{"action":"batch","calls":[…]}`
  D  fallback   — the NON-streaming reply's `message.tool_calls` is captured too
  E  round-trip — the synthesised text parses through `agent.extract_action` into
                  the exact tool lane call (single + batch)
  F  schemas    — `registry.openai_tools()` emits OpenAI function schemas
  G  guard      — a plain-text reply is UNCHANGED (the fallback path is intact)
  H  config     — `stream_with_fallback` plumbs `tools=`; the turn's schema list is
                  config-gated and capped

Deterministic, NO network: the transport is stubbed, so the REAL `router_stream`
runs end to end.
Run: python3 tests/acceptance/06799a9a0ea2_native_tool_calls.py
"""
import inspect
import json
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1501-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("cfg", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import rllm              # noqa: E402
# 2027-01-02 (autodebug 20270101-1508): this pin REPLACES the transport
# (`_open_with_retry`) and calls the REAL `router_stream`, so it declares the
# double explicitly — LONGRUN_OFFLINE forbids a SOCKET, not a stub.
_stub_net = rllm.stubbed_network()
_stub_net.__enter__()
from longrun.core import server             # noqa: E402
from longrun.tools import registry as REG   # noqa: E402
from longrun.agent import agent as AG       # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- transport stubs (mirror 28c30f3a8428) ------------------------------------------
class _Resp:
    def __init__(self, lines=b"", body=b""):
        self._lines = list(lines)
        self._body = body
        self.fp = None  # `resp.fp.raw._sock` raises -> the stream poll is skipped

    def readline(self):
        return self._lines.pop(0) if self._lines else b""

    def read(self):
        return self._body


class _CM:
    def __init__(self, resp):
        self._resp = resp

    def __enter__(self):
        return self._resp

    def __exit__(self, *a):
        return False


_orig = {k: getattr(rllm, k) for k in ("_reachable", "_open_with_retry", "_set_read_idle")}
rllm._reachable = lambda url, timeout=None: True
rllm._set_read_idle = lambda *a, **k: None


def _serve(lines):
    rllm._open_with_retry = lambda req, timeout, **_kw: _CM(_Resp(lines=lines))


def _sse(*chunks):
    out = []
    for c in chunks:
        out.append(("data: " + json.dumps(c) + "\n").encode("utf-8"))
    out.append(b"data: [DONE]\n")
    return out


def _delta(d):
    return {"choices": [{"delta": d}]}


_SCHEMA = [{"type": "function",
            "function": {"name": "fs.read", "description": "read",
                         "parameters": {"type": "object", "properties": {}}}}]

try:
    # ---- A · the request body ----------------------------------------------
    body = rllm.completion_body("m", [], True, tools=_SCHEMA)
    check("A1 `tools`+`tool_choice` ride the request only when supplied",
          body.get("tools") == _SCHEMA and body.get("tool_choice") == "auto",
          body.get("tools"))
    _bare = rllm.completion_body("m", [], True)
    check("A2 without `tools` the body carries neither key (unchanged path)",
          "tools" not in _bare and "tool_choice" not in _bare, sorted(_bare))

    # ---- B · a STREAMED, fragmented single call ----------------------------
    _serve(_sse(_delta({"tool_calls": [{"index": 0, "id": "c1",
                                        "function": {"name": "fs.read", "arguments": ""}}]}),
                _delta({"tool_calls": [{"index": 0,
                                        "function": {"arguments": '{"path":'}}]}),
                _delta({"tool_calls": [{"index": 0,
                                        "function": {"arguments": '"a.txt"}'}}]})))
    seen = []
    answer, _think = rllm.router_stream([{"role": "user", "content": "hi"}], "m",
                                         lambda ch, t: seen.append((ch, t)),
                                         guard=False, tools=_SCHEMA)
    check("B1 a streamed tool call is reassembled (name + whole arguments)",
          "fs.read" in answer and '"path"' in answer and "a.txt" in answer, repr(answer))
    check("B2 the synthesised call is NOT streamed to the UI (no answer delta)",
          not any(ch == "answer" for ch, _ in seen), seen)

    act = AG.extract_action(answer)
    check("B3 it round-trips through `extract_action` to the exact tool action",
          isinstance(act, dict) and act.get("action") == "tool"
          and act.get("tool") == "fs.read"
          and (act.get("args") or {}).get("path") == "a.txt", act)

    # ---- C · two streamed calls -> a batch ---------------------------------
    _serve(_sse(_delta({"tool_calls": [{"index": 0,
                                        "function": {"name": "fs.read", "arguments": "{}"}}]}),
                _delta({"tool_calls": [{"index": 1,
                                        "function": {"name": "glob.list", "arguments": "{}"}}]})))
    answer, _t = rllm.router_stream([{"role": "user", "content": "hi"}], "m",
                                     lambda ch, t: None, guard=False, tools=_SCHEMA)
    act2 = AG.extract_action(answer)
    check("C1 two calls become a batch of two, in index order",
          isinstance(act2, dict) and act2.get("action") == "batch"
          and [c.get("tool") for c in (act2.get("calls") or [])] == ["fs.read", "glob.list"],
          act2)

    # ---- D · the NON-streaming fallback ------------------------------------
    calls = {"n": 0}

    def _open(req, timeout, **_kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("stream dropped before any token")
        return _CM(_Resp(body=json.dumps({"choices": [{"message": {
            "tool_calls": [{"id": "c9", "type": "function", "function": {
                "name": "shell.exec", "arguments": '{"command": "ls"}'}}]}}]}).encode()))

    rllm._open_with_retry = _open
    answer, _t = rllm.router_stream([{"role": "user", "content": "hi"}], "m",
                                     lambda ch, t: None, guard=False, tools=_SCHEMA)
    act3 = AG.extract_action(answer)
    check("D1 the non-streaming fallback captures `message.tool_calls`",
          isinstance(act3, dict) and act3.get("action") == "tool"
          and act3.get("tool") == "shell.exec"
          and (act3.get("args") or {}).get("command") == "ls", act3)

    # ---- E · a text-only reply is UNCHANGED (guard) ------------------------
    _serve(_sse(_delta({"content": "Hello world"})))
    answer, _t = rllm.router_stream([{"role": "user", "content": "hi"}], "m",
                                     lambda ch, t: None, guard=False, tools=_SCHEMA)
    check("E1 a plain-text reply is untouched (no synthesised action)",
          answer == "Hello world", repr(answer))

    # ---- F · the OpenAI schema builder -------------------------------------
    ts = REG.openai_tools(limit=8)
    check("F1 `openai_tools(limit)` emits exactly N function schemas",
          len(ts) == 8 and all(
              t.get("type") == "function" and t["function"].get("name")
              and isinstance(t["function"].get("parameters"), dict) for t in ts), len(ts))
    check("F2 no harness-private `_`-prefixed key reaches the wire",
          all(not any(str(k).startswith("_")
                      for k in (t["function"]["parameters"].get("properties") or {}))
              for t in ts))
    check("F3 the highest-frequency tools come first (priority order)",
          ts[0]["function"]["name"] in ("fs__read", "fs__write", "fs__edit",
                                        "shell__exec", "python__run", "self__tools"),
          ts[0]["function"]["name"])
    check("F4 `limit=9999` equals the unlimited list",
          len(REG.openai_tools(limit=9999)) == len(REG.openai_tools()))

    # ---- G · the wire name is provider-safe AND decodes back ---------------
    # A live DeepSeek call answered `400 Invalid 'tools[0].function.name'` because a
    # DOTTED name (`fs.read`) does not match `^[a-zA-Z0-9_-]+$` — the wire name must
    # replace `.` with `__` and be decoded back to the canonical name before dispatch.
    check("G1 every wire tool name matches the provider pattern",
          all(re.match(r"^[a-zA-Z0-9_-]+$", t["function"]["name"]) for t in ts),
          [t["function"]["name"] for t in ts[:3]])
    check("G2 a dotted name is encoded and decodes back; an unknown name is untouched",
          REG.canonical_tool_name("fs__read") == "fs.read"
          and REG.canonical_tool_name("not__offered") == "not__offered")
    _serve(_sse(_delta({"tool_calls": [{"index": 0,
                                        "function": {"name": "fs__read", "arguments": "{}"}}]})))
    _ans, _t = rllm.router_stream([{"role": "user", "content": "hi"}], "m",
                                   lambda ch, t: None, guard=False, tools=_SCHEMA)
    _act = AG.extract_action(_ans)
    check("G3 a wire name is decoded to the canonical dotted tool",
          isinstance(_act, dict) and _act.get("tool") == "fs.read", _act)

    # ---- H · config plumbing + the turn's gated/capped schema list ---------
    check("H1 `stream_with_fallback` plumbs `tools=`",
          "tools" in inspect.signature(server.stream_with_fallback).parameters)
    with REG.scoped_config(dict(REG.load_config(),
                                llm={"native_tools": True, "native_tools_max": 5})):
        got = AG._native_tool_schemas()
    check("H2 the turn offers a CAPPED list when enabled", len(got) == 5, len(got))
    with REG.scoped_config(dict(REG.load_config(), llm={"native_tools": False})):
        got0 = AG._native_tool_schemas()
    check("H3 `native_tools: false` sends nothing", got0 == [], got0)
    check("H4 the shipped default is a recognized bool",
          isinstance((REG.load_config().get("llm") or {}).get("native_tools"), bool),
          (REG.load_config().get("llm") or {}).get("native_tools"))
finally:
    for k, v in _orig.items():
        setattr(rllm, k, v)

print("\n---")
ok = sum(results)
print("06799a9a0ea2: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
