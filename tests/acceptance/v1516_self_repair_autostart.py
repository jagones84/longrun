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
calls = {"n": 0, "rec": None}


def fake_launch(rec):
    calls["n"] += 1
    calls["rec"] = rec
    return "sess-test"


_orig_bf, _orig_en = evo.boot_failure, evo.enabled
_orig_state = sr._state_path
try:
    evo.boot_failure = lambda: None
    out = sr.start(delay=0, launch=fake_launch)
    check("B1 no record ⇒ no turn and no state file",
          out.get("action") == "none" and calls["n"] == 0
          and not os.path.exists(os.path.join(STATE, sr.STATE_NAME)), out)

    evo.boot_failure = lambda: dict(REC)
    evo.enabled = lambda: False
    out = sr.start(delay=0, launch=fake_launch)
    check("B2 the self-evolution switch OFF ⇒ nothing happens",
          out.get("action") == "none" and calls["n"] == 0
          and "OFF" in (out.get("why") or ""), out)

    evo.enabled = lambda: True
    seen, orig = pub_capture()
    try:
        out = sr.start(delay=0, launch=fake_launch)
    finally:
        restore_pub(orig)
    st = sr.load_state()
    check("B3 a failure launches ONE repair turn and records the attempt",
          out.get("action") == "repair" and calls["n"] == 1
          and st.get("attempts") == 1 and st.get("tag") == REC["tag"], (out, st))
    check("B4 the attempt is announced in the event log",
          any(k == "evo.self_repair" and w.get("action") == "repair"
              for k, w in seen), seen[:3])
    check("B5 `start` hands the REAL record to the turn",
          (calls["rec"] or {}).get("tag") == REC["tag"], calls["rec"])
    check("B6 the watchdog's failed.json is never written by the repair",
          not os.path.exists(os.path.join(STATE, "failed.json")), os.listdir(STATE))

    sr.save_state({"attempts": 2, "last_ts": time.time(), "tag": REC["tag"]})
    calls["n"] = 0
    seen, orig = pub_capture()
    try:
        out = sr.start(delay=0, launch=fake_launch)
    finally:
        restore_pub(orig)
    check("B7 at the cap it ESCALATES and launches nothing", out.get("action") == "escalate"
          and calls["n"] == 0, out)
    check("B8 the escalation is announced (the operator can see it)",
          any(k == "evo.self_repair" and w.get("action") == "escalate"
              for k, w in seen), seen[:3])

    def boom(_rec):
        raise RuntimeError("provider down")

    sr.save_state({})
    out = sr.start(delay=0, launch=boom)
    check("B9 a failing launch is DATA, never a boot crash",
          out.get("action") == "error" and "provider down" in (out.get("error") or ""), out)
finally:
    evo.boot_failure, evo.enabled = _orig_bf, _orig_en

# --- C: the brief ------------------------------------------------------------
b = sr.brief(REC)
_need = ["Self-repair", "WITHOUT waiting for the operator", REC["tag"], "SyntaxError",
         "`base`", "battery", "`merge`", "`restart`", "200", "`ack-failure`",
         "watchdog.py", "master", "Never merge a guess"]
_missing = [n for n in _need if n not in b]
check("C1 the brief carries every clause of the repair contract", not _missing, _missing)
check("C2 the brief is bounded (a turn, not a chapter)", len(b) < 3200, len(b))

# --- D: escalation reaches the report ---------------------------------------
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

print("\n---")
print("v1516: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
