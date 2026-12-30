#!/usr/bin/env python3
"""e137d45d83c8 — reuse hygiene is ENFORCED at the delegation engine.

The rule lived only as prose (prompts.py canonical, pin b10c20261229):
agentcall._launch validated depth/aim/deps/scope but never inspected the
target session, so a stale teammate was reused silently every time.

This pin drives the gate (`longrun.agent.reuse_hygiene`) directly:
  * fresh/empty session -> allow, silent;
  * same-topic recent turns -> allow;
  * non-empty unrelated session -> REFUSE dict {ok:False,error,code} naming
    sessions.reset, never an exception;
  * override reuse='as_is' -> allow AND recorded;
  * unreadable ledger -> REFUSE (fail-closed), naming the read failure.

Run: python3 tests/acceptance/e137d45d83c8_reuse_hygiene_gate_refuses_unrelated_stale_session_and_records_override.py
"""
import os, sys, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="j67-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _d in ("LONGRUN_SESSIONS_DIR", "LONGRUN_GRAPH_DIR"):
    os.makedirs(os.environ[_d], exist_ok=True)
if os.path.join(REPO, "src") not in sys.path:
    sys.path.insert(0, os.path.join(REPO, "src"))
FAILED=[]; CHECKS=[]
def check(n,ok,d=""):
    print(("PASS " if ok else "FAIL ")+n+((" — %s"%str(d)[:300]) if d else "")); CHECKS.append(n)
    if not ok: FAILED.append(n)

from longrun.agent import reuse_hygiene as rh
from longrun.memory import threads as th

def seed(sid, texts):
    for i, t in enumerate(texts):
        sess = {"id": sid, "messages": [{"role": "user", "content": t}, {"role": "assistant", "content": "done"}]}
        th.record(sess, role="user", text=t, idx=i * 2)

# A: fresh/empty -> allow silent
r = rh.check_reuse("fresh-sess", "fix the login bug")
check("A1 fresh session allowed", r.get("ok") is True, r)
check("A2 fresh verdict is first", r.get("verdict") == "first", r)

# B: unrelated non-empty -> refuse dict naming sessions.reset
seed("stale-sess", ["write a haiku about autumn leaves"])
r = rh.check_reuse("stale-sess", "fix the login bug in auth.py")
check("B1 unrelated refused", r.get("ok") is False, r)
check("B2 refusal is dict with code", r.get("code") == "reuse_hygiene_reset_required", r)
check("B3 error names sessions.reset", "sessions.reset" in str(r.get("error") or ""), r)
check("B4 refusal never raises (dict shape)", isinstance(r, dict) and "error" in r, type(r))

# C: same topic -> allow
seed("same-sess", ["fix the login bug in auth.py retry loop"])
r = rh.check_reuse("same-sess", "fix the login bug in auth.py")
check("C1 same topic allowed", r.get("ok") is True, r)

# F: a session holding ONLY delivered peer mail is still fresh (2026-12-30): a
# steer envelope opens a ledger group, and counting it as prior work refused a
# brand-new teammate the moment it was messaged (node pin L3-L7 regressed).
# Driven through the REAL ledger (th.record), never a stubbed reader — the
# filter lives in _read_state, so a stub would bypass the code under test.
seed("mailed-sess", ["[message from session lead via agentcall.steer] pivot now"])
r = rh.check_reuse("mailed-sess", "fix the login bug")
check("F1 peer mail only is NOT prior work", r.get("ok") is True and r.get("verdict") == "first", r)
# F2: mail PLUS a real turn is still refused (the filter must not swallow work).
seed("mailed-sess2", ["[message from session lead via agentcall.steer] pivot now",
                      "write a haiku about autumn leaves"])
r = rh.check_reuse("mailed-sess2", "fix the login bug in auth.py")
check("F2 mail plus a real turn is still refused", r.get("ok") is False and r.get("code") == "reuse_hygiene_reset_required", r)

# D: override recorded
r = rh.check_reuse("stale-sess", "fix the login bug", reuse="as_is")
check("D1 override allows", r.get("ok") is True, r)
check("D2 override recorded", r.get("override") == "as_is" and bool(r.get("recorded")), r)
recs = rh.recorded_overrides()
check("D3 override visible in record", any(x.get("session") == "stale-sess" for x in recs), recs)

# E: unreadable ledger -> fail-closed refusal naming the failure
_orig = th.outline
def _boom(sid): raise RuntimeError("ledger corrupt")
th.outline = _boom
try:
    r = rh.check_reuse("stale-sess", "fix the login bug")
finally:
    th.outline = _orig
check("E1 unreadable ledger refused (fail-closed)", r.get("ok") is False and r.get("code") == "reuse_hygiene_reset_required", r)
check("E2 refusal names the read failure", "ledger corrupt" in str(r.get("error") or ""), r)

# G: the WIRING — the gate is enforced by agentcall._launch itself, not only by
# calling check_reuse directly (review ai:3:0: the stated purpose was untested).
from longrun.agent import agents as _A
from longrun.tools.promoted import agentcall as _AC

_stale = _A.REGISTRY.designate("sess_stale_w", name="StaleW", role="builder")["agent"]
seed("sess_stale_w", ["write a haiku about autumn leaves"])
res = _AC._launch({"agents": [_stale["id"]], "aim": "fix the login bug in auth.py",
                   "stage_only": True}, run_id="sess_lead")
check("G1 agentcall._launch REFUSES a stale worker and names sessions.reset",
      res.get("ok") is False and "sessions.reset" in str(res.get("error") or ""), res)
check("G2 the refusal carries the machine-readable code",
      res.get("code") == "reuse_hygiene_reset_required", res.get("code"))
res2 = _AC._launch({"agents": [_stale["id"]], "aim": "fix the login bug in auth.py",
                    "stage_only": True, "reuse": "as_is"}, run_id="sess_lead")
check("G3 reuse='as_is' is routed through the launch and NOT refused by the gate",
      "reuse hygiene" not in str(res2.get("error") or ""), res2.get("error"))
check("G4 the override was recorded by the launch path",
      any(x.get("session") == "sess_stale_w" for x in rh.recorded_overrides()),
      rh.recorded_overrides())

print("\n%d/%d checks passed"%(len(CHECKS)-len(FAILED),len(CHECKS)))
if FAILED: print("FAILED: "+", ".join(FAILED)); sys.exit(1)
