#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a chat subagent is recallable with its own context until the session ends) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""48f3bc961d0b — a chat subagent is recallable with its own context until the session ends

WHY (operator report 2026-12-17): a `subagent` child in a chat session was
one-shot. `_apply_chat_subagent` always minted a NEW id and called `spawn`,
which builds an ISOLATED transcript, so a second call never saw the first
child's context: the child "died" the instant it answered and could not be
re-called with the thread it had. Longrun's own prompt said so
(`model/prompt.py` LIFECYCLE: "no memory of your chat or of earlier children").

Contract pinned here (recall = re-call the SAME child, keeping its thread):
  A. `agent_run_v2` seeds its history from `seed_history` and hands the model a
     continuation goal that keeps the earlier turns; the run returns the full
     `history` so the caller can persist it.
  B. `subagent.spawn` persists the child's conversation in its durable record.
  C. `subagent.resume(id, aim)` re-calls the SAME id and seeds the NEW run with
     the record's prior history — a recall keeps the context.
  D. `resume` of an unknown id is REFUSED with a reason (never a silent new child).
  E. `children_of(parent)` lists the durable children so a caller can recall them.
  F. the chat path (`_apply_chat_subagent`) recalls via `subagent_id`/`recall`.
  The lifecycle ends with the session: `purge_parent` deletes the records (already
  covered by `clear_session` / delete).

Deterministic: router stubbed, no model, no network.
Run: python3 tests/acceptance/48f3bc961d0b_a_chat_subagent_is_recallable_with_its_own_context_until_the_session_ends.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-48f3bc961d0b-")
for k, sub in (("LONGRUN_CONFIG_DIR", "cfg"), ("LONGRUN_SESSIONS_DIR", "sessions"),
               ("LONGRUN_EDITS_DIR", "edits"), ("LONGRUN_RUNS_DIR", "runs"),
               ("LONGRUN_DATA_DIR", "data"), ("LONGRUN_GRAPH_DIR", "graphs"),
               ("LONGRUN_PROJECTS_DIR", "projects"), ("LONGRUN_COSTS_DIR", "costs"),
               ("LONGRUN_SUBAGENT_DIR", "subagents")):
    os.environ[k] = os.path.join(TMP, sub)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A               # noqa: E402
from longrun.core import server as srv_mod          # noqa: E402
from longrun.tools import registry                   # noqa: E402
from longrun.agent import subagent as SA             # noqa: E402

registry._external_tools = lambda: {}
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A. the run engine seeds and returns the history -----------------------
_SEEN = []
_orig_router = getattr(srv_mod, "router_stream", None)
_orig_srv = A._srv


def _fake_router(msgs, model, on_delta, usage=None, **kw):
    _SEEN.append([dict(m) for m in msgs])
    return '{"thought":"x","action":"finish","summary":"done"}', ""


srv_mod.router_stream = _fake_router
A._srv = lambda: srv_mod
try:
    _seed = [{"role": "user", "content": "PRIOR-SECRET is 42"},
             {"role": "assistant", "content": "understood"}]
    out = A.agent_run_v2("recall probe", max_steps=2, model="m",
                         on_event=lambda kind, **d: None, session=None,
                         seed_history=_seed)
finally:
    A._srv = _orig_srv
    if _orig_router is not None:
        srv_mod.router_stream = _orig_router

_msgs = _SEEN[-1] if _SEEN else []
_blob = "\n".join(str(m.get("content") or "") for m in _msgs)
check("A1 the seed history reaches the model",
      "PRIOR-SECRET is 42" in _blob, _blob[:200])
check("A2 the run hands the model a continuation goal that keeps the thread",
      "continuing this SAME thread" in _blob, _blob[-300:])
check("A3 the run returns its full history for the next recall",
      any("PRIOR-SECRET is 42" in str(m.get("content") or "")
          for m in (out.get("history") or [])),
      out.get("history"))


# ---- B/C/D. subagent spawn persists the thread; resume re-calls it ----------
_orig_run = SA.api_v02.agent_run_v2
_calls = []


def _stub_run(goal, max_steps=1, model=None, on_event=None, run_id=None,
              seed_history=None, **_k):
    _calls.append({"goal": goal, "seed": seed_history, "run_id": run_id})
    h = list(seed_history or [])
    h.append({"role": "user", "content": "Goal: " + goal})
    h.append({"role": "assistant", "content": "answer for " + goal})
    return {"status": "done", "termination": "completed", "summary": "OK " + goal,
            "trace": [{"i": 1, "action": "finish", "summary": "OK"}], "history": h}


SA.api_v02.agent_run_v2 = _stub_run
try:
    _sp = SA.spawn("first aim", model="m")
    _sid = _sp.get("subagent_id")
    _e = SA._running.get(_sid) or {}
    _e.get("done") and _e["done"].wait(5)
    _rec = SA.load_record(_sid) or {}

    check("B1 spawn persisted a durable record",
          bool(_sid) and bool(_rec.get("id")), (_sid, _rec.get("id")))
    check("B2 the record carries the child's conversation (the thread)",
          isinstance(_rec.get("history"), list) and len(_rec["history"]) >= 2,
          _rec.get("history"))
    check("B3 the persisted history holds what the child actually did",
          any("answer for first aim" in str(m.get("content") or "")
              for m in (_rec.get("history") or [])),
          _rec.get("history"))

    # recall: the SAME id, seeded with the prior thread
    _prior = [dict(m) for m in (_rec.get("history") or [])]
    _calls.clear()
    _rs = SA.resume(_sid, "second aim", model="m") or {}
    _re = SA._running.get(_rs.get("subagent_id")) or {}
    _re.get("done") and _re["done"].wait(5)
    check("C1 recall reuses the SAME subagent id",
          _rs.get("subagent_id") == _sid, (_rs.get("subagent_id"), _sid))
    check("C2 recall seeds the new run with the prior conversation",
          bool(_calls) and _calls[-1].get("seed") == _prior,
          (_calls[-1].get("seed"), _prior))
    check("C3 the recalled run got the NEW aim",
          bool(_calls) and "second aim" in str(_calls[-1].get("goal") or ""),
          _calls[-1].get("goal"))

    _bad = SA.resume("sub_does_not_exist", "x") or {}
    check("D1 recall of an unknown id is refused with a reason",
          not _bad.get("subagent_id") and "unknown subagent id" in str(_bad.get("error") or ""),
          _bad)

    # lifecycle / listing
    from longrun.util.fswrite import write_json as _wj
    os.makedirs(SA.SUBAGENT_DIR, exist_ok=True)
    _wj(os.path.join(SA.SUBAGENT_DIR, "sub_demo.json"),
        {"id": "sub_demo", "parent": "sess_demo", "goal": "demo aim",
         "status": "done", "created": time.time()})
    _kids = SA.children_of("sess_demo")
    check("E1 children_of lists the durable children by parent",
          any(k.get("id") == "sub_demo" for k in _kids), _kids)
    check("E2 an unknown parent lists nothing", SA.children_of("sess_none") == [])
finally:
    SA.api_v02.agent_run_v2 = _orig_run


# ---- F. the chat path recalls via subagent_id ------------------------------
_src = ""
with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
          encoding="utf-8") as _f:
    _src = _f.read()
_i = _src.find("def _apply_chat_subagent(")
_seg = _src[_i:] if _i >= 0 else ""
check("F1 the chat subagent path reads a recall id",
      "subagent_id" in _seg and "recall" in _seg, _seg[:0])
check("F2 and calls subagent.resume for a recall",
      "_sub.resume(" in _seg and "seed_history" in open(
          os.path.join(REPO, "src", "longrun", "agent", "subagent.py"),
          encoding="utf-8").read(), "")

_bad_n = RESULTS.count(False)
print("\n%d/%d PASS" % (len(RESULTS) - _bad_n, len(RESULTS)))
sys.exit(1 if _bad_n else 0)
