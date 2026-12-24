#!/usr/bin/env python3
"""65265d6d30e1 — per-role sampling temperature is configurable in routing, default preserved.

WHY: `completion_body` pinned every call to `temperature=0.7` — a role could
choose its MODEL but not its SAMPLING. The operator's routing config
(`roles.<role>`: model/pattern/fallbacks) therefore had no way to answer the
cheapest anti-hallucination lever ("lower the temperature for the answering
role"), and a deterministic role ran as creative as a chat one. This adds ONE
optional field, `roles.<role>.temperature`, resolved at the ONE dispatch point
(`server.stream_with_fallback`, which already receives the role) and passed to
the transport only when the CALLER did not set one.

Contract (default behaviour is byte-identical — a fresh clone has NO field):
  C) `completion_body`: unset -> the fixed 0.7; `0.0` is honoured (not read as
     unset); an explicit value passes through.
  T) `routing.role_temperature`: reads `roles.<role>.temperature`; a role
     without it -> None; an explicit cfg is honoured; an out-of-range or
     non-numeric value -> None (a bad config never 400s a live turn).
  S) `stream_with_fallback` resolves the role temperature ONLY when the caller
     passed none; an explicit caller temperature (best-of-N) always wins.
  U) `routing.update` / `routing.status` round-trip it through the ONE live
     file (the same writer/reader the WebUI uses), and an empty value clears it.
  D) the code default carries no role temperature (fresh-clone shape).

Deterministic: no model, no network, no server turn. Writes go to a tempdir
file via LONGRUN_ROUTING_LOCAL — never the operator's real file. Run:
    python3 tests/acceptance/65265d6d30e1_per_role_sampling_temperature_is_configurable_in_routing_with_the_default_preserved.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

_TMP = tempfile.mkdtemp(prefix="role-temperature-pin-")
_LIVE = os.path.join(_TMP, "routing.local.yaml")
os.environ["LONGRUN_ROUTING_LOCAL"] = _LIVE
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "RUNS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(_TMP, _k)
    os.makedirs(os.path.join(_TMP, _k), exist_ok=True)
os.environ["LONGRUN_DATA_HOME"] = _TMP

import yaml  # noqa: E402

from longrun.model import routing, rllm  # noqa: E402
from longrun.core import server as S  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail and not ok else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _write_live(doc):
    with open(_LIVE, "w", encoding="utf-8") as fh:
        yaml.safe_dump(doc, fh)


def _read_live():
    with open(_LIVE, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


_MSGS = [{"role": "user", "content": "x"}]

# ── C · completion_body: the hard default is untouched ──────────────────────
check("C1 unset temperature -> the fixed 0.7 is unchanged",
      S.completion_body("m", _MSGS, False)["temperature"] == 0.7)
check("C2 temperature=0.0 is honoured, never read as unset (falsy trap)",
      S.completion_body("m", _MSGS, False, temperature=0.0)["temperature"] == 0.0)
check("C3 an explicit temperature passes through",
      S.completion_body("m", _MSGS, False, temperature=0.25)["temperature"] == 0.25)

# ── T · role_temperature reader ─────────────────────────────────────────────
_write_live({"roles": {"chat": {"model": "deepseek:deepseek-flash", "temperature": 0.2}},
             "default_fallbacks": [], "allowed_models": []})
check("T1 a configured role temperature is read", routing.role_temperature("chat") == 0.2,
      routing.role_temperature("chat"))
check("T2 a role without it -> None (default preserved)",
      routing.role_temperature("agent") is None)
check("T3 an unknown role -> None", routing.role_temperature("nope") is None)
check("T4 an explicit cfg is honoured",
      routing.role_temperature("chat", config={"roles": {"chat": {"temperature": 0.9}}}) == 0.9)
_write_live({"roles": {"chat": {"temperature": 5.0}}, "default_fallbacks": [], "allowed_models": []})
check("T5 an out-of-range value -> None (a bad config never 400s a turn)",
      routing.role_temperature("chat") is None)
_write_live({"roles": {"chat": {"temperature": "nope"}}, "default_fallbacks": [], "allowed_models": []})
check("T6 a non-numeric value -> None", routing.role_temperature("chat") is None)

# ── D · the code default stays clean ────────────────────────────────────────
check("D1 the code default carries NO role temperature (fresh-clone behaviour unchanged)",
      all("temperature" not in (r or {}) for r in routing.DEFAULT_CONFIG["roles"].values()),
      routing.DEFAULT_CONFIG["roles"])

# ── S · dispatch resolves it only when the caller passed none ───────────────
_calls = []


def _stub(messages, alias, on_delta, timeout, usage, guard, cancel,
          no_reasoning=False, max_tokens=None, temperature=None, seed=None, tools=None):
    _calls.append(temperature)
    return "ok:" + alias, ""


_real_load = routing.load_config
_real_chain = routing.model_chain
_real_sdefault = S.default_model
_real_stream = S.router_stream
try:
    routing.model_chain = lambda role: []
    S.default_model = lambda: "deepseek:deepseek-flash"
    S.router_stream = _stub

    # S1: configured 0.0 reaches the transport (0.0 is a real, honoured value)
    routing.load_config = lambda reload=False: {
        "roles": {"chat": {"temperature": 0.0}}, "default_fallbacks": [], "allowed_models": []}
    _calls.clear()
    S.stream_with_fallback(_MSGS, "deepseek:deepseek-flash", "chat", lambda *a: None)
    check("S1 the role temperature reaches the transport", _calls == [0.0], _calls)

    # S2: no configured value -> the caller's None stands (0.7 downstream)
    routing.load_config = lambda reload=False: {
        "roles": {"chat": {}}, "default_fallbacks": [], "allowed_models": []}
    _calls.clear()
    S.stream_with_fallback(_MSGS, "deepseek:deepseek-flash", "chat", lambda *a: None)
    check("S2 with no configured value the caller stays None (0.7 downstream)",
          _calls == [None], _calls)

    # S3: an explicit caller temperature (best-of-N) always wins
    routing.load_config = lambda reload=False: {
        "roles": {"chat": {"temperature": 0.0}}, "default_fallbacks": [], "allowed_models": []}
    _calls.clear()
    S.stream_with_fallback(_MSGS, "deepseek:deepseek-flash", "chat", lambda *a: None,
                           temperature=0.8, seed=7)
    check("S3 an explicit caller temperature wins over the config", _calls == [0.8], _calls)
finally:
    routing.load_config = _real_load
    routing.model_chain = _real_chain
    S.default_model = _real_sdefault
    S.router_stream = _real_stream

# ── U · config <-> status round-trip through the ONE live file ──────────────
_write_live({"roles": {"chat": {"model": "deepseek:deepseek-flash"}},
             "default_fallbacks": [], "allowed_models": []})
routing.update({"roles": {"chat": {"temperature": 0.2}}})
check("U1 the write lands in the live file",
      (_read_live().get("roles") or {}).get("chat", {}).get("temperature") == 0.2,
      _read_live().get("roles"))
check("U2 status (the WebUI read) reports the resolved temperature",
      routing.status()["roles"]["chat"]["temperature"] == 0.2,
      routing.status()["roles"].get("chat"))
routing.update({"roles": {"chat": {"temperature": ""}}})
check("U3 an empty value clears the role temperature",
      routing.role_temperature("chat") is None
      and routing.status()["roles"]["chat"]["temperature"] is None,
      _read_live().get("roles"))

print()
if FAILED:
    print("FAILED %d/%d: %s" % (len(FAILED), len(CHECKS), ", ".join(FAILED)))
    sys.exit(1)
print("OK %d/%d" % (len(CHECKS), len(CHECKS)))
