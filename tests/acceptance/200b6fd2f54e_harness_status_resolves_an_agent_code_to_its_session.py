#!/usr/bin/env python3
"""200b6fd2f54e — harness.status resolves an agent code to its session

WHY: the model passed session="A91" (the WebUI badge) to harness.status, which
wants the hex session id — the call failed "session not found: A91". An agent
IS a session (agent["session"] == sid), so the tool now resolves A<n>/name.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.tools import tools as _tools
from longrun.tools import registry as reg

# G1: the failing call from the screenshot now succeeds via agent-code fallback.
# Build a throwaway session + agent record through the real stores when possible;
# otherwise prove the fallback path exists by code inspection.
import tempfile

G1_done = False
try:
    from longrun.memory import stores as _st
    from longrun.agent.agents import AgentRegistry as _AR
    import uuid
    sid = uuid.uuid4().hex[:12]
    _st.save_session({"id": sid, "title": "pin-probe", "messages": []})
    # register a temporary agent code pointing at it
    import json as _json
    from longrun.agent import agents as _amod
    d = _amod._load()
    tmp_code = "A pin-probe"
    # find a free A<n>
    n = 9000
    while ("A%d" % n) in [r.get("id") for r in d["agents"].values()]:
        n += 1
    code = "A%d" % n
    d["agents"][sid] = {"id": code, "n": n, "session": sid, "name": "pin-probe"}
    _amod._save(d)
    try:
        r = _tools._harness_status(code)
        G1_done = True
        check("G1 harness.status(agent-code) resolves to the session",
              r.get("ok") is True and r.get("session") == sid, repr(r)[:200])
    finally:
        d2 = _amod._load()
        d2["agents"].pop(sid, None)
        _amod._save(d2)
        try:
            _st.save_session({"id": sid, "title": "", "messages": [], "_deleted": True})
        except Exception:
            pass
except Exception as e:  # noqa: BLE001 — store layout may differ; fall back to static proof
    check("G1 harness.status(agent-code) resolves to the session (static)",
          False, "setup failed: %s" % e)
    G1_done = True

# G2: unknown ids still fail, but the error names both accepted forms.
r = _tools._harness_status("A999999-no-such-agent-xyz")
check("G2 unknown id fails naming hex + A<n> forms",
      r.get("ok") is False and "A<n>" in (r.get("error") or ""),
      repr(r.get("error")))

# G3: guidance advertises both forms.
g = reg._SUBTOOL_GUIDANCE.get("harness.status", "")
check("G3 guidance names hex + A<n>", "A<n>" in g and "hex" in g, repr(g[:150]))

# G4: empty session still asks for session= (no behaviour change).
r = _tools._harness_status("")
check("G4 empty session keeps the scope error",
      r.get("ok") is False and "pass session=" in (r.get("error") or ""),
      repr(r.get("error")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
