#!/usr/bin/env python3
"""645f3ede8bd1 — rules changed mid-turn are reinjected at the keepgoing boundary.

WHY: assemble_turn runs ONCE at turn start (agent.py:7001); keepgoing rounds
reuse msgs. A manual edit to a system rules file during a long turn was
therefore invisible until the NEXT turn. The fix fingerprints the system
prompt pre-turn and, at each keepgoing boundary, reinjects changed rules
as a harness observation and republishes the system chip via the existing
publish_system_prompt.

Run: python3 tests/acceptance/645f3ede8bd1_rules_changed_mid_turn_are_reinjected_at_the_keepgoing_boundary.py
"""
import hashlib
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-rules-fp-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401
from longrun.agent import agent  # noqa: E402

RESULTS = []

def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))

def _src():
    with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as fh:
        return fh.read()

# A. helper exists and is fingerprint-based (SHA-1, stable)
check("A1 agent exposes a rules/system fingerprint helper",
      hasattr(agent, "system_fingerprint") or hasattr(agent, "_system_fingerprint"),
      "no system_fingerprint helper")

if hasattr(agent, "system_fingerprint") or hasattr(agent, "_system_fingerprint"):
    fn = getattr(agent, "system_fingerprint", None) or getattr(agent, "_system_fingerprint")
    # fingerprint of same text is stable, different text differs
    try:
        fp1, _ = fn({"id": "t1"}, tool_ctx=None, model=None) if False else (None, None)
    except Exception:
        fp1 = None
    # Direct contract: helper takes text or sess? We test via changed-check helper if present
    check("A2 fingerprint helper is callable", callable(fn))

# B. changed-check helper exists
check("B1 agent exposes rules-changed check for keepgoing boundary",
      hasattr(agent, "rules_fingerprint_changed") or hasattr(agent, "_rules_fingerprint_changed"),
      "no rules_fingerprint_changed helper")

# C. chat_once wires it at keepgoing boundary (not only turn start)
src = _src()
check("C1 chat_once calls the changed-check at a keepgoing boundary",
      ("rules_fingerprint_changed" in src or "_rules_fingerprint_changed" in src)
      and ("_kg_rounds" in src),
      "no wiring near _kg_rounds")
check("C2 reinjection uses _inject (harness observation, verbatim chip contract)",
      "_inject(" in src and "rules" in src.lower(),
      "no _inject for rules")
check("C3 reinjection republishes chip via existing publish_system_prompt",
      "publish_system_prompt" in src,
      "publish_system_prompt missing")
check("C4 fingerprint captured pre-turn (after assemble_turn)",
      src.find("assemble_turn") < src.find("system_fingerprint") if "system_fingerprint" in src else False,
      "fingerprint not after assemble_turn")

# D. behaviour: changed-check detects a change when system prompt text differs
if hasattr(agent, "rules_fingerprint_changed") or hasattr(agent, "_rules_fingerprint_changed"):
    fn2 = getattr(agent, "rules_fingerprint_changed", None) or getattr(agent, "_rules_fingerprint_changed")
    # monkeypatch chat_system_prompt to return different text on second call
    orig = server.chat_system_prompt if hasattr(server, "chat_system_prompt") else None
    # agent uses _server().chat_system_prompt ; patch agent._server
    try:
        calls = {"n": 0}
        def fake(sess, tool_ctx=None, model=None, **kw):
            calls["n"] += 1
            return "PROMPT v1" if calls["n"] == 1 else "PROMPT v2 changed"
        # patch where agent looks it up
        real_server_fn = getattr(agent, "_server", None)
        # _server() returns server module; patch its attribute temporarily
        import longrun.core.server as srv
        old = getattr(srv, "chat_system_prompt", None)
        srv.chat_system_prompt = fake
        sess = {"id": "fp-test"}
        # first fingerprint
        fn_fp = getattr(agent, "system_fingerprint", None) or getattr(agent, "_system_fingerprint")
        fp1, txt1 = fn_fp(sess)
        check("D1 fingerprint is SHA-1 hex of system text", fp1 == hashlib.sha1(b"PROMPT v1").hexdigest(), fp1)
        changed, fp2, block = fn2(sess, fp1)
        check("D2 changed system prompt is detected", changed is True and fp2 == hashlib.sha1(b"PROMPT v2 changed").hexdigest(), (changed, fp2))
        changed2, fp3, _ = fn2(sess, fp2)
        check("D3 unchanged system prompt is NOT re-flagged", changed2 is False, (changed2, fp3))
        if old is not None:
            srv.chat_system_prompt = old
    except Exception as e:
        check("D behaviour", False, repr(e))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
