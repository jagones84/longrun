#!/usr/bin/env python3
"""v1516 — after a rolled-back evolution the HARNESS repairs itself (nobody else).

Operator (2026-12-03): *"non devi farlo tu, è l'harness che deve fixarsi da solo in
caso di worktree sbagliato … scrivilo nei spec e requirements"*.

The contract:
  * `core/self_repair.policy()` is the deterministic bound: at most MAX_ATTEMPTS
    consecutive automatic repairs, a cooldown that resets a one-off failure, and
    ESCALATION at the cap — the harness never loops and never merges a guess;
  * `start()` (the boot hook `core/httpapi.main` starts on a daemon thread) reads the
    watchdog's ONE record through `core/evolution.boot_failure` and launches ONE
    visible `Self-Repair <tag>` turn with the strict brief;
  * the brief names the preserved tag, the error, the base worktree, the battery,
    the merge/restart/ack steps, and the two untouchables (`master`, `watchdog.py`);
  * the watchdog stays the only writer of `failed.json`; at the cap the report gains
    an "operator needed" line;
  * the self-evolution switch OFF ⇒ nothing happens.

Deterministic: no model, no network, no server (the launch is injected).
Run: python3 tests/acceptance/v1516_self_repair_autostart.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1516-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
STATE = os.path.join(TMP, "evo")
os.environ["LONGRUN_WD_STATE"] = STATE
os.environ["LONGRUN_REPAIR_MAX"] = "2"
os.environ["LONGRUN_REPAIR_COOLDOWN"] = "3600"
os.environ["LONGRUN_REPAIR_DELAY"] = "0"
os.makedirs(STATE, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import evolution as evo      # noqa: E402
from longrun.core import self_repair as sr    # noqa: E402

API_SRC = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
               encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


REC = {"tag": "evo/watchdog-failed-20261203-999999",
       "head": "deadbeefcafe" * 3, "last_good": "cafef00dbaad" * 3,
       "unit": "longrun", "ts": "2026-12-03T22:00:00+0100",
       "error": 'File "/r/src/longrun/__init__.py", line 87\n'
                "    def broken(:\nSyntaxError: invalid syntax"}


def pub_capture():
    import longrun.core.events as ev
    seen = []
    orig = ev.publish
    ev.publish = lambda kind, **kw: seen.append((kind, kw))
    return seen, orig


def restore_pub(orig):
    import longrun.core.events as ev
    ev.publish = orig


# --- A: the bound is deterministic -------------------------------------------
p = sr.policy(None)
check("A1 no record ⇒ nothing", p.get("action") == "none", p)
p = sr.policy(REC, {}, now=1000)
check("A2 first failure ⇒ ONE repair (attempt 1)", p.get("action") == "repair"
      and p.get("attempts") == 1, p)
p = sr.policy(REC, {"attempts": 2, "last_ts": 999}, now=1000)
check("A3 at the cap ⇒ escalate, never another attempt", p.get("action") == "escalate", p)
p = sr.policy(REC, {"attempts": 2, "last_ts": 0}, now=sr.COOLDOWN_S + 10)
check("A4 a failure after the cooldown is a NEW problem (counter resets)",
      p.get("action") == "repair" and p.get("attempts") == 1, p)

# --- B: the boot hook --------------------------------------------------------
holder = {"rec": dict(REC), "launches": [], "sid": ""}


def fake_launch(rec, text, attempt=1):
    holder["launches"].append({"tag": rec.get("tag"), "text": text, "attempt": attempt})
    return "sess-%d" % attempt


def clear_launch(rec, text, attempt=1):
    holder["launches"].append({"tag": rec.get("tag"), "text": text, "attempt": attempt})
    holder["rec"] = None          # the repair closed the record
    return "sess-ok"


_orig_bf, _orig_en = evo.boot_failure, evo.enabled
try:
    holder["rec"] = None
    evo.boot_failure = lambda: holder["rec"]
    out = sr.start(delay=0, launch=fake_launch)
    check("B1 no record ⇒ no turn and no state file",
          out.get("action") == "none" and not holder["launches"]
          and not os.path.exists(os.path.join(STATE, sr.STATE_NAME)), out)

    holder["rec"] = dict(REC)
    evo.enabled = lambda: False
    out = sr.start(delay=0, launch=fake_launch)
    check("B2 the self-evolution switch OFF ⇒ nothing happens",
          out.get("action") == "none" and not holder["launches"]
          and "OFF" in (out.get("why") or ""), out)

    evo.enabled = lambda: True
    holder["launches"] = []
    holder["rec"] = dict(REC)
    seen, orig = pub_capture()
    try:
        out = sr.start(delay=0, launch=clear_launch)
    finally:
        restore_pub(orig)
    st = sr.load_state()
    check("B3 a closed record ends after ONE repair turn",
          out.get("action") == "repair" and len(holder["launches"]) == 1
          and holder["launches"][0]["attempt"] == 1, (out, holder["launches"]))
    check("B4 the attempt is announced and recorded",
          any(k == "evo.self_repair" and w.get("action") == "repair"
              for k, w in seen)
          and st.get("attempts") == 1 and st.get("tag") == REC["tag"], (seen[:3], st))
    check("B5 `start` hands the REAL record to the turn",
          holder["launches"][0]["tag"] == REC["tag"], holder["launches"][:1])
    check("B6 the watchdog's failed.json is never written by the repair",
          not os.path.exists(os.path.join(STATE, "failed.json")), os.listdir(STATE))

    # A turn that only DIAGNOSES leaves the record open: the harness must run the
    # NEXT bounded attempt, then escalate — never stop at a diagnosis (live 21:19).
    holder["launches"] = []
    holder["rec"] = dict(REC)
    sr.save_state({})
    seen, orig = pub_capture()
    try:
        out = sr.start(delay=0, launch=fake_launch)
    finally:
        restore_pub(orig)
    st = sr.load_state()
    check("B7 a turn that leaves the record open gets the SECOND attempt",
          len(holder["launches"]) == 2 and holder["launches"][1]["attempt"] == 2
          and out.get("action") == "escalate", (out, holder["launches"]))
    check("B8 the retry says a diagnosis is NOT a repair",
          "diagnosis is NOT a repair" in holder["launches"][1]["text"],
          holder["launches"][1]["text"][:200])
    check("B9 after the last attempt it ESCALATES and stops at the cap",
          out.get("action") == "escalate" and st.get("attempts") == 2
          and any(k == "evo.self_repair" and w.get("action") == "escalate"
                  for k, w in seen), (out, st))

    sr.save_state({"attempts": 2, "last_ts": time.time(), "tag": REC["tag"]})
    holder["launches"] = []
    out = sr.start(delay=0, launch=fake_launch)
    check("B10 a preseeded cap launches NOTHING (no loop across boots)",
          out.get("action") == "escalate" and not holder["launches"], out)

    def boom(_rec, _text, _attempt=1):
        raise RuntimeError("provider down")

    sr.save_state({})
    out = sr.start(delay=0, launch=boom)
    check("B11 a failing launch is DATA, never a boot crash",
          out.get("action") == "error" and "provider down" in (out.get("error") or ""), out)

    # The model ended a turn with "Done." while merge/restart/ack were undone (live
    # 2026-12-03 21:24). The harness must CONTINUE the same session until the record
    # is closed — bounded by REPAIR_TURNS.
    texts = []

    def open_chat(_sess, msg, **kw):
        texts.append(msg)

    holder["rec"] = dict(REC)
    sr._launch(dict(REC), "brief-1", 1, chat=open_chat)
    check("B12 an open record keeps the SAME session going (bounded turns)",
          len(texts) == sr.REPAIR_TURNS and texts[0] == "brief-1"
          and "STILL OPEN" in texts[1] and "ack-failure" in texts[1],
          (len(texts), texts[1][:120] if len(texts) > 1 else ""))

    texts2 = []

    def closing_chat(_sess, msg, **kw):
        texts2.append(msg)
        if len(texts2) == 2:
            holder["rec"] = None       # the second turn closes the record

    holder["rec"] = dict(REC)
    sr._launch(dict(REC), "brief-1", 1, chat=closing_chat)
    check("B13 it stops as soon as the record is closed (no wasted turns)",
          len(texts2) == 2, len(texts2))
finally:
    evo.boot_failure, evo.enabled = _orig_bf, _orig_en

# --- C: the brief ------------------------------------------------------------
b = sr.brief(REC)
b2 = sr.brief(REC, attempt=2, of=2, previous=True)
_need = ["Self-repair", "attempt 1 of 2", REC["tag"], "SyntaxError",
         '"action":"create"', '"base":"' + REC["tag"] + '"',
         '"action":"commit"', '"action":"merge"', '"action":"restart"',
         '"action":"ack-failure"', "MUST be gone", "watchdog.py", "master",
         "Never merge a guess", "Do not end the turn while the record exists"]
_missing = [n for n in _need if n not in b]
check("C1 the brief carries every clause of the repair contract", not _missing, _missing)
check("C2 the brief is bounded (a turn, not a chapter)", len(b) < 3600, len(b))
check("C3 the retry brief names the previous failure and demand",
      "attempt 2 of 2" in b2 and "diagnosis is NOT a repair" in b2)
# Found reading the live path: `harness.restart` is os._exit(0), so a step AFTER
# the restart can never run in that turn. The ack MUST precede it.
_c = sr.continue_text(REC)
_i_ack, _i_rst = b.find('"action":"ack-failure"'), b.find('"action":"restart"')
_c_ack, _c_rst = _c.find('"action":"ack-failure"'), _c.find('"action":"restart"')
check("C4 the brief acks BEFORE the restart (a restart kills the process)",
      -1 < _i_ack < _i_rst, (_i_ack, _i_rst))
check("C5 the continuation acks BEFORE the restart too",
      -1 < _c_ack < _c_rst, (_c_ack, _c_rst))

# --- D: escalation reaches the report ---------------------------------------
_orig_state = sr._state_path
try:
    sr._state_path = lambda: os.path.join(STATE, sr.STATE_NAME)
    with open(os.path.join(STATE, "failed.json"), "w", encoding="utf-8") as fh:
        json.dump(REC, fh)
    sr.save_state({"attempts": 2, "last_ts": time.time(), "tag": REC["tag"]})
    evo._state_dir = lambda: STATE
    block = evo.boot_failure_block()
    check("D1 the report says the harness will not retry (operator needed)",
          "Automatic self-repair" in block and "will NOT retry" in block, block[-260:])
    sr.save_state({})
    block2 = evo.boot_failure_block()
    check("D2 with attempts left the report carries no escalation", "will NOT retry" not in block2)
finally:
    sr._state_path = _orig_state

# --- E: the boot hook exists and runs before serving -------------------------
_i_hook = API_SRC.find("self_repair.start_async()")
_i_serve = API_SRC.find("server.serve_forever()", _i_hook if _i_hook > 0 else 0)
check("E1 httpapi.main starts the self-repair hook", _i_hook > 0)
check("E2 the hook is armed BEFORE the server blocks on serve_forever",
      0 < _i_hook < _i_serve, (_i_hook, _i_serve))
check("E3 it is a DAEMON thread (never keeps a stopped process alive)",
      "daemon=True" in open(os.path.join(REPO, "src", "longrun", "core",
                                        "self_repair.py"), encoding="utf-8").read())

# --- F: the harness finishes the MECHANICAL steps ---------------------------
# Live 2026-12-03 21:45: the model committed the fix + a regression test, then
# answered "Done." with merge/ack/restart undone. The judgment is the model's;
# the mechanics are the harness's — but only on verifiable facts.
from longrun.core import inflight as _inflight          # noqa: E402
from longrun.core import restart as _restart            # noqa: E402

_orig_f = (evo.list_experiments, evo._git, evo.merge, evo.ack_boot_failure,
           _inflight.snapshot, _restart.schedule_restart)
try:
    state = {"acks": 0, "restarts": [], "merges": [], "busy": {}}

    def _fake_ack():
        state["acks"] += 1
        return {"ok": True, "cleared": "failed.json"}

    def _fake_restart(session_id=None, reason="", **_kw):
        state["restarts"].append({"session_id": session_id, "reason": reason})
        return {"ok": True}

    def _experiment(name, base, branch=None):
        return {"name": name, "branch": branch or ("evo/" + name), "base": base}

    def _git_answering(diff_ok, ancestor_ok):
        def _g(argv, **_kw):
            if argv[:2] == ["diff", "--quiet"]:
                return {"ok": diff_ok, "out": "", "err": ""}
            if argv[:2] == ["merge-base", "--is-ancestor"]:
                return {"ok": ancestor_ok, "out": "", "err": ""}
            return {"ok": False, "out": "", "err": "unexpected git call %r" % (argv,)}
        return _g

    evo.ack_boot_failure = _fake_ack
    _inflight.snapshot = lambda: state["busy"]
    _restart.schedule_restart = _fake_restart

    # F1 a pure revert: the integration branch already holds that tree
    evo.list_experiments = lambda: [_experiment("r1", REC["head"][:10])]
    evo._git = _git_answering(diff_ok=True, ancestor_ok=False)
    out = sr._settle(dict(REC))
    check("F1 a pure revert is closed as such (nothing to merge, no restart)",
          out and out.get("reason") == "pure-revert" and not out.get("restart")
          and out.get("experiment") == "r1", out)

    # F2 the model merged but forgot the ack: close it and prove the boot
    evo._git = _git_answering(diff_ok=False, ancestor_ok=True)
    out = sr._settle(dict(REC))
    check("F2 an already-merged experiment is acked and restarted",
          out and out.get("reason") == "already-merged" and out.get("restart"),
          out)
    check("F2b the restart carries NO session (no continuation turn is spawned)",
          state["restarts"] and state["restarts"][-1]["session_id"] == "",
          state["restarts"][-1:] if state["restarts"] else [])

    # F3 an experiment from ANOTHER failure can never close this record
    evo.list_experiments = lambda: [_experiment("unrelated", "ffffffff")]
    evo._git = _git_answering(diff_ok=True, ancestor_ok=True)
    check("F3 an unrelated experiment never closes the record",
          sr._settle(dict(REC)) is None)

    # F4 under a running turn: never merge/restart
    evo.list_experiments = lambda: [_experiment("r1", REC["head"][:10])]
    state["busy"] = {"some-sid": True}
    check("F4 nothing is settled while another turn is in flight",
          sr._settle(dict(REC)) is None)
    state["busy"] = {}

    # F5 the experiment passes merge's own guards: the harness lands it
    def _fake_merge(name, push=False):
        state["merges"].append(name)
        return {"ok": True, "merge_commit": "abc123def456"}
    evo.merge = _fake_merge
    evo._git = _git_answering(diff_ok=False, ancestor_ok=False)
    out = sr._settle(dict(REC))
    check("F5 a mergeable experiment is merged, acked and restarted BY THE HARNESS",
          out and out.get("reason") == "merged-by-harness"
          and out.get("merge_commit") == "abc123def456" and out.get("restart")
          and state["merges"][-1:] == ["r1"], out)

    # F6 the boot hook settles BEFORE spending a model turn — even at the cap
    holder6 = {"launches": 0}

    def _boom_launch(*_a, **_k):
        holder6["launches"] += 1
        raise AssertionError("a mechanically closable record must not spend a turn")

    _orig_bf6, _orig_en6 = evo.boot_failure, evo.enabled
    evo.boot_failure = lambda: dict(REC)
    evo.enabled = lambda: True
    evo.list_experiments = lambda: [_experiment("r1", REC["head"][:10])]
    evo._git = _git_answering(diff_ok=True, ancestor_ok=False)
    _orig_state6 = sr._state_path
    try:
        sr._state_path = lambda: os.path.join(STATE, sr.STATE_NAME)
        sr.save_state({"attempts": sr.MAX_ATTEMPTS, "last_ts": time.time(),
                       "tag": REC["tag"]})
        out6 = sr.start(delay=0, launch=_boom_launch)
        check("F6 the boot hook closes a settled record before any model turn",
              holder6["launches"] == 0 and out6.get("settled", {}).get("reason")
              == "pure-revert", out6)
    finally:
        sr._state_path = _orig_state6
        evo.boot_failure, evo.enabled = _orig_bf6, _orig_en6
        sr.save_state({})
finally:
    (evo.list_experiments, evo._git, evo.merge, evo.ack_boot_failure,
     _inflight.snapshot, _restart.schedule_restart) = _orig_f

print("\n---")
print("v1516: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
