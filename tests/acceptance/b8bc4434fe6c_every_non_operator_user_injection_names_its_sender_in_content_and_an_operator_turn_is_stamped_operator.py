#!/usr/bin/env python3
"""b8bc4434fe6c — every non-operator user injection names its sender in content, and an operator turn is stamped operator.

WHY (operator, 2026-01-01): *"i cant accept messages sent by external or other
agents with no identifications (they appear sent as YOU) but its not me"*.

Measured defect: `/home/jagones/.longrun/data/sessions/453ea227daa3.json`
message[0] = {"role":"user","ts":…,"wire":"Run exactly this shell command…"}
— NO `sender`, NO `[harness] ` mark. `webui/assets/app/03-pwa.js` Painted
every `role==="user"` row with no sender as the operator's own `YOU` bubble, so
another agent's instruction read as if the operator had typed it.

The WebUI now FAILS CLOSED (`OPERATOR_SRC = "operator"`): an absent source
renders `unattributed`, never YOU. So BOTH halves must hold, and this pin locks
them:

  (a) a NON-operator injection names its real sender in the CONTENT (the MODEL
      must read who wrote it) and in the META (machine field), and
  (b) a turn the operator really typed carries `sender == "operator"`
      (the exact literal the WebUI exports as OPERATOR_SRC).

Doors covered: util.provenance (ONE derivation), util.inbox.wake_pending,
agent._drain_inbound steering, plan.remains_loop.message,
core.inflight.RESUME_TEXT, core.api_v02.LocalApi.chat + the agent-run row,
core.httpapi.start_session_turn / sync POST /api/chat.

Deterministic: no model, no network (chat_once is stubbed where a turn is
started), isolated temp stores.

Run: python3 tests/acceptance/b8bc4434fe6c_*.py
"""
import json
import os
import sys
import tempfile
import threading
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-sndid-")
for _k in ("DATA_HOME", "DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR",
           "EDITS_DIR", "RUNS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR",
           "SKILLS_DIR", "PLUGINS_DIR"):
    _p = os.path.join(_TMP, _k.lower())
    os.makedirs(_p, exist_ok=True)
    os.environ["LONGRUN_" + _k] = _p
os.environ["LONGRUN_DB"] = os.path.join(_TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_OPTIMIZER"] = "0"
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _names(text, who):
    """True when `text` NAMES `who` before the words (a sender envelope)."""
    t = str(text or "")
    return (who in t) and (t.startswith("[from ") or t.startswith("[harness] from "))


def _attributed(msg):
    """A user row is attributable: a meta sender OR a content mark, never bare."""
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return True
    snd = str(msg.get("sender") or "").strip()
    body = str(msg.get("content") or "")
    return bool(snd) or body.startswith("[harness] ") or body.startswith("[from ")


from longrun.util import provenance as PV          # noqa: E402
from longrun.core import server as SRV            # noqa: E402


def _g(name):
    """The helper `name` of `util.provenance`, or a sentinel that never matches.

    A checkout that predates the fix lacks these symbols entirely: the pin must
    then FAIL on the BEHAVIOUR it measures (the bare `role:"user"` rows), not
    die on an import, so the red is a real red and not a traceback.
    """
    fn = getattr(PV, name, None)
    if callable(fn):
        return fn
    return lambda *a, **k: "<missing:%s>" % name


_OP = getattr(PV, "OPERATOR_SRC", "<missing:OPERATOR_SRC>")


def _meta(*a, **k):
    """`sender_meta` or an empty dict: a missing helper fails the checks, not the run."""
    fn = getattr(PV, "sender_meta", None)
    return fn(*a, **k) if callable(fn) else {}

# ── A · ONE derivation: operator token, sender names, envelopes ─────────────
check("A1 the operator token is the literal the WebUI exports",
      _OP == "operator", _OP)
_src_pwa = open(os.path.join(REPO, "webui", "assets", "app", "03-pwa.js"),
                encoding="utf-8").read() if os.path.exists(
    os.path.join(REPO, "webui", "assets", "app", "03-pwa.js")) else ""
check("A2 a sender dict collapses to type:id (the recall-log codec)",
      _g("sender_name")({"type": "session", "id": "abc"}) == "session:abc",
      _g("sender_name")({"type": "session", "id": "abc"}))
check("A3 the operator's own text stays UNTAGGED",
      _g("stamp_sender")("my own words", "operator") == "my own words"
      and _g("stamp_sender")("my own words", None) == "my own words")
check("A4 a foreign sender names itself in the CONTENT",
      _g("stamp_sender")("do X", "session:abc") == "[from session:abc] do X",
      _g("stamp_sender")("do X", "session:abc"))
check("A5 a harness-authored text gets the ONE harness mark",
      _g("stamp_sender")("auto notice", "remains", harness=True)
      == "[harness] from remains: auto notice",
      _g("stamp_sender")("auto notice", "remains", harness=True))
check("A6 stamping is IDEMPOTENT (no doubled envelope)",
      _g("stamp_sender")(_g("stamp_sender")("do X", "session:abc"), "session:abc")
      == "[from session:abc] do X")
check("A7 a text that already names its author is not stamped twice",
      _g("stamp_sender")("[message from session s1] hi", "session:s1")
      == "[message from session s1] hi")
check("A8 sender_meta: the operator's own door records the PROVING token",
      _meta(None).get("sender") == "operator"
      and _meta("operator").get("sender") == "operator",
      _meta(None))
check("A9 sender_meta: a foreign delivery keeps the bare-id convention",
      _meta({"type": "session", "id": "s1"})
      == {"sender": "s1", "sender_session": "s1"},
      _meta({"type": "session", "id": "s1"}))
check("A10 sender_meta: a labelled foreign row carries its label and no session",
      _meta("A23 (Research Lead)")
      == {"sender": "A23 (Research Lead)"},
      _meta("A23 (Research Lead)"))

# ── B · door 1: util.inbox.wake_pending keeps each event's SENDER ───────────
from longrun.util import inbox as IB                # noqa: E402
from longrun.util import session_inbox as SIB      # noqa: E402

SIB.STORE_DIR = os.path.join(_TMP, "inbox")
os.makedirs(SIB.STORE_DIR, exist_ok=True)
_turns = []
IB._busy = lambda sid: False
IB._recent_turn = lambda sid: False
IB._turn = lambda sid, body, before=0, sender_session="": (
    _turns.append((sid, body, sender_session))
    or {"ok": True, "mode": "turn", "session": sid, "messages": before, "job": "j1"})

SIB.append("w1", "steer_add", text="run the suite now",
           sender={"type": "session", "id": "peer1"})
_res = IB.wake_pending("w1")
check("B1 wake_pending names the sender in the CONTENT it starts the turn with",
      bool(_turns) and _names(_turns[0][1], "session:peer1")
      and "run the suite now" in _turns[0][1], (_res, _turns))
check("B2 ... and carries it as the turn's meta identity",
      bool(_turns) and _turns[0][2] == "peer1", _turns)

_turns.clear()
SIB.append("w2", "steer_add", text="operator typed this")
IB.wake_pending("w2")
check("B3 an operator-typed wake stays UNTAGGED (no invented sender)",
      bool(_turns) and _turns[0][1] == "operator typed this"
      and not str(_turns[0][2] or "").startswith("["), _turns)

# ── C · door 2: agent._drain_inbound steering names the sender in CONTENT ───
from longrun.agent import agent as AG               # noqa: E402

SIB.append("c1", "steer_add", text="stop and re-read",
           sender={"type": "session", "id": "peer2"})
SIB.append("c2", "steer_redirect", text="change the plan",
           sender={"type": "session", "id": "peer3"})
_msgs, _evs = [], []
AG._drain_inbound({"id": "c1"}, _msgs, lambda *a, **k: None,
                  lambda *a, **k: _evs.append((a, k)))
AG._drain_inbound({"id": "c2"}, _msgs, lambda *a, **k: None,
                  lambda *a, **k: _evs.append((a, k)))
_bodies = [m.get("content") or "" for m in _msgs]
check("C1 the steer_add content names its sender",
      any("steer_add" or True for _ in [0]) and
      any("stop and re-read" in b and "session:peer2" in b for b in _bodies),
      _bodies)
check("C2 the steer_redirect content names its sender",
      any("change the plan" in b and "session:peer3" in b for b in _bodies),
      _bodies)
check("C3 the model-facing steer copy is still tagged _steer_ctx",
      all(m.get("_steer_ctx") is True for m in _msgs) and len(_msgs) == 2, _msgs)

# ── D · door 3: the REMAINS re-open is a named HARNESS sender ──────────────
from longrun.plan import remains_loop as RL          # noqa: E402

_cont = RL.message(["wire the UI"])
check("D1 the REMAINS re-open opens with the harness mark and its sender",
      _cont.startswith("[harness] from remains: "), _cont[:80])
check("D2 is_continuation_message STILL recognises it (stamped AND legacy)",
      RL.is_continuation_message(_cont) is True
      and RL.is_continuation_message(
          RL.CONTINUATION_PREFIX + " Continue working on them") is True
      and RL.is_continuation_message("please fix the parser") is False)
check("D3 the plain body still carries the open item",
      "wire the UI" in _cont and RL.CONTINUATION_PREFIX in _cont)

# ── E · door 4: the restart continuation is harness-authored ────────────────
from longrun.core import inflight as INF             # noqa: E402

_rt = INF.RESUME_TEXT % "2027-01-01 10:00:00"
check("E1 RESUME_TEXT opens with the harness mark and the restart sender",
      _rt.startswith("[harness] from harness-restart: "), _rt[:90])
check("E2 is_resume_text still recognises it (which the pivot rule depends on)",
      INF.is_resume_text(_rt) is True
      and INF.is_resume_text(INF.RESUME_MARK + " something") is True
      and INF.is_resume_text("please continue") is False)

# ── F · door 4b: api_v02.LocalApi.chat (the in-process MCP bridge) ──────────
from longrun.core import api_v02 as AV               # noqa: E402

_srv_chat = SRV.chat_once
SRV.chat_once = lambda *a, **k: ({"role": "assistant", "content": "ok"}, "stub:model")
try:
    _f = AV.LocalApi().chat("external instruction", session="f1-mcp",
                            model="stub:model")
finally:
    SRV.chat_once = _srv_chat
_m = (SRV.load_session("f1-mcp") or {}).get("messages") or []
_u = [m for m in _m if m.get("role") == "user"]
check("F1 the MCP bridge row names its sender in the CONTENT",
      bool(_u) and str(_u[0].get("content") or "").startswith("[from mcp] "),
      _u[:1])
check("F2 ... and records it in the META",
      bool(_u) and _u[0].get("sender") == "mcp", _u[:1])
check("F3 no bare role:user row is left behind by that door",
      all(_attributed(m) for m in _m), _m)

# ── G · door 5: the streaming turn starter (operator vs foreign) ────────────
from longrun.core import httpapi as HA                # noqa: E402

HA.chat_once = lambda *a, **k: ({"role": "assistant", "content": "ok"},
                                "stub:model", {})
try:
    HA.start_session_turn("g1-op", "typed by the operator", model="stub:model")
    HA.start_session_turn("g2-foreign", "do the thing", model="stub:model",
                          sender="A25 (Evolve Lead)")
except Exception as _e:  # noqa: BLE001
    print("   (turn starter unavailable: %s)" % _e)


def _wait_user(sid, n=40):
    import time as _t
    for _ in range(n):
        _s = SRV.load_session(sid) or {}
        _us = [m for m in (_s.get("messages") or []) if m.get("role") == "user"]
        if _us:
            return _us, _s.get("messages") or []
        _t.sleep(0.15)
    return [], []


_u1, _all1 = _wait_user("g1-op")
check("G1 an OPERATOR-typed turn is stamped sender=='operator'",
      bool(_u1) and _u1[0].get("sender") == _OP, _u1[:1])
check("G2 ... and its content is NOT wrapped in a sender envelope",
      bool(_u1) and str(_u1[0].get("content") or "").startswith("typed by the operator"),
      str(_u1[:1])[:200])

_u2, _all2 = _wait_user("g2-foreign")
check("G3 a FOREIGN turn names its sender in the CONTENT",
      bool(_u2) and _names(_u2[0].get("content"), "A25 (Evolve Lead)"), _u2[:1])
check("G4 ... and records that sender in the META",
      bool(_u2) and _u2[0].get("sender") == "A25 (Evolve Lead)", _u2[:1])
check("G5 no bare role:user row in either transcript",
      all(_attributed(m) for m in _all1 + _all2), (_all1, _all2)[0][:2])

# ── H · the sync POST /api/chat door (headless caller vs operator) ───────────
TOKEN = "sf-sndid-token"
HA.AUTH_TOKEN = TOKEN
HA._sf_server.AUTH_TOKEN = TOKEN
HA.ensure_dirs()
from http.server import ThreadingHTTPServer                 # noqa: E402

_srv = ThreadingHTTPServer(("127.0.0.1", 0), HA.Handler)
_host, _port = _srv.server_address
threading.Thread(target=_srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % _port
SRV.chat_once = lambda *a, **k: ({"role": "assistant", "content": "ok"}, "stub:model")
HA.chat_once = SRV.chat_once
# 2026-01-01: the sync POST /api/chat door runs TWO model calls, not one. Besides
# the answer (`chat_once`, stubbed above) it still calls `start_run_graph` — the
# v0.6 model-generated write_todos planner (`taskgraph.generate_from_model` ->
# `rllm.router_stream`). In a checkout that carries the operator's gitignored
# `config/routing*.local.yaml` that planner resolves to a REAL, REACHABLE model
# and blocks; a deterministic pin must declare both doubles. (The streaming door
# dropped this planner call outright — JAG-65 — so only this path needed it.)
_orig_srg = HA.start_run_graph
HA.start_run_graph = lambda *a, **k: ({}, [])


def _post(path, body):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, json.loads(r.read().decode("utf-8", "replace") or "{}")


try:
    _st_h, _ = _post("/api/chat", {"session": "h1-headless",
                                    "message": "benchmark instruction",
                                    "headless": True})
    _st_o, _ = _post("/api/chat", {"session": "h2-op",
                                    "message": "operator typed this"})
except Exception as _e:  # noqa: BLE001
    _st_h = _st_o = 0
    print("   (sync chat route unavailable: %s)" % _e)

_hm = (SRV.load_session("h1-headless") or {}).get("messages") or []
_hu = [m for m in _hm if m.get("role") == "user"]
check("H1 the headless POST /api/chat row names its sender in the CONTENT",
      bool(_hu) and _names(_hu[0].get("content"), "headless"), _hu[:1])
check("H2 ... and in the META (never a bare role:user row)",
      bool(_hu) and _hu[0].get("sender") == "headless"
      and all(_attributed(m) for m in _hm), _hu[:1])

_om = (SRV.load_session("h2-op") or {}).get("messages") or []
_ou = [m for m in _om if m.get("role") == "user"]
check("H3 an operator POST /api/chat is stamped sender=='operator'",
      bool(_ou) and _ou[0].get("sender") == _OP, _ou[:1])
check("H4 ... and its content stays verbatim",
      bool(_ou) and str(_ou[0].get("content") or "").startswith("operator typed this"),
      _ou[:1])

HA.start_run_graph = _orig_srg

_srv.shutdown()
_srv.server_close()

# ── I · the operator's own steer door records the proving token ─────────────
_http_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
                 encoding="utf-8").read()
check("I1 push_steer defaults the operator's own steer to the operator token",
      "sender=OPERATOR_SRC" in open(os.path.join(REPO, "src", "longrun", "util",
                                                "steering.py"), encoding="utf-8").read()
      or "OPERATOR_SRC" in open(os.path.join(REPO, "src", "longrun", "util",
                                             "steering.py"), encoding="utf-8").read(),
      "steering.py must default the operator token")

# ── J · an UNDECLARED in-process turn fails CLOSED, never the operator ───────
# 2026-01-01 (operator order follow-up, trunk HEAD 81fb0cd9): the harness's own
# continuation turn lands as a bare content:"continue" user row. The chat door's
# fallback was `... or OPERATOR_SRC`, so an unknown source inherited the ONLY
# trusted token and the WebUI painted it as the operator's own bubble. The door
# now fails CLOSED (`resolve_sender` -> `internal`), and the doors that really
# ARE the operator's own HTTP call declare him explicitly.
HA.chat_once = lambda *a, **k: ({"role": "assistant", "content": "ok"},
                                "stub:model", {})
_j1_ok = False
try:
    # the IN-PROCESS generator: NO sender argument at all, exactly what an internal
    # continuation/keepgoing turn passes (measured on trunk: a bare content
    # "continue" row stamped sender==operator).
    _js = SRV.get_or_create_session("j1-internal")
    for _ in HA.chat_stream_gen(_js, "continue", "stub:model", None):
        pass
    _j1_ok = True
except Exception as _e:  # noqa: BLE001
    print("   (internal generator unavailable: %s)" % _e)
_ju, _jall = _wait_user("j1-internal") if _j1_ok else ([], [])
check("J1 a synthetic UNDECLARED continuation turn is never stamped 'operator'",
      bool(_ju) and _ju[0].get("sender") != _OP, _ju[:1])
check("J2 ... it records its OWN fail-closed label in the META",
      bool(_ju) and bool(str(_ju[0].get("sender") or ""))
      and _ju[0].get("sender") != _OP, _ju[:1])
check("J3 ... and its CONTENT names that sender under the ONE harness mark",
      bool(_ju) and str(_ju[0].get("content") or "").startswith("[harness] from ")
      and str(_ju[0].get("sender") or "") in str(_ju[0].get("content") or ""),
      _ju[:1])
check("J4 the content carries ONE harness mark only (never doubled)",
      bool(_ju) and str(_ju[0].get("content") or "").count("[harness]") == 1,
      str(_ju[:1])[:200])
check("J5 no bare role:user row is left behind by that door",
      all(_attributed(m) for m in _jall), _jall[:2])
check("J6 resolve_sender: the operator default is opt-in, never implicit",
      _g("resolve_sender")(None, None, "hi") != _OP
      and _g("resolve_sender")(None, None, "hi", operator_default=True) == _OP,
      (_g("resolve_sender")(None, None, "hi"),
       _g("resolve_sender")(None, None, "hi", operator_default=True)))
check("J7 resolve_sender: an envelope the text already carries still wins",
      _g("resolve_sender")(None, None, "[harness] from remains: x") == "remains",
      _g("resolve_sender")(None, None, "[harness] from remains: x"))
check("J8 stamping an already-marked text does not double the harness mark",
      _g("stamp_sender")("[harness] from remains: x", "internal", harness=True)
      == "[harness] from remains: x")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
