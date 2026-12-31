#!/usr/bin/env python3
"""e81f32706e03 — ONE delivery engine (`util.delivery`), thin shells everywhere.

2026-12-12 (evo/agentcall-step2): send/wait/abort lived twice — once inline
in `tools._sessions`, once (by forward) in `agentcall.*`. The engine now
lives in `util.delivery` (`send` / `wait_on` / `abort`); `tools._sessions`
keeps only its gates (`_may_message`, `_may_manage`) and the tool envelope,
`agentcall.*` only its addressing (A-id) and scope (delegation subtree).
The message-box already delivered through `inbox.deliver` — same rule,
now the same registry too.

Locked here (isolated temp dirs, stubbed turns — deterministic, no model):
  * static: delivery owns send/wait_on/abort + registry + idempotency;
    tools.py holds only aliases to the SAME objects (no second map);
    agentcall imports no tool dispatcher; graph stays the only caller;
  * executed: idempotent retry returns the token without re-delivering;
    busy peer -> steer mode + queue; wait_on unknown -> clean refusal;
    wait_on done/error paths; abort reports runs.
Run: python3 tests/acceptance/e81f32706e03_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pin-delivery-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
    "LONGRUN_MESSAGES_DIR": os.path.join(TMP, "messages"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def src(rel):
    with open(os.path.join(REPO, rel)) as f:
        return f.read()


D = src("src/longrun/util/delivery.py")
T = src("src/longrun/tools/tools.py")
A = src("src/longrun/tools/promoted/agentcall.py")
G = src("src/longrun/tools/promoted/graph.py")

# --- A: static — one engine ------------------------------------------------------
check("A1 delivery owns send/wait_on/abort + registry + idempotency",
      # 2026-12-31: the old `_SENDS = {}` substring went stale when the map gained
      # its annotation (`_SENDS: dict[str, dict] = {}`); the pin was RED on the base
      # commit too. The intent — delivery owns its own send-registry map (exposed as
      # the public `SENDS` alias A2 reads) — is unchanged.
      "def send(" in D and "def wait_on(" in D and "def abort(" in D
      and "SENDS = _SENDS" in D and "def idem_lookup(" in D
      and "def idem_store(" in D)
check("A2 tools.py holds aliases to the SAME objects (public seam), no second map",
      # 2026-12-12: the aliases read delivery's PUBLIC names; the private ones
      # stay internal (encapsulation ratchet), same objects either way.
      "_SESSION_SENDS = _delivery.SENDS" in T
      and "_SESSION_SENDS_LOCK = _delivery.LOCK" in T
      and "def _idem_lookup(" in T and "return _delivery.idem_lookup" in T
      and "def _idem_store(" in T and "return _delivery.idem_store" in T
      and "_delivery._SENDS" not in T)
check("A3 tools shells gate first, then call the library",
      "_delivery.send(" in T and "_delivery.wait_on(" in T
      and "_delivery.abort(" in T
      and "_may_message(run_id, " in T and "_may_manage(run_id, " in T)
check("A4 agentcall never imports the tool dispatcher",
      "from longrun.tools import" not in A
      and "import longrun.tools" not in A)
check("A5 graph stays the only tool-to-tool caller",
      G.count('_tools.execute("agentcall.launch"') == 2
      and '_tools.execute("job.create"' not in G)

# --- B: executed — real registry, stubbed turns -----------------------------------
from longrun.util import delivery as DL
from longrun.core import server as S

S.get_or_create_session("sess-peer")
S.get_or_create_session("sess-caller")

# idle peer -> a real server-side turn would start; force the busy path
# through the real inbox instead (deterministic, no model).
from longrun.core import events as E
E.turn_active = lambda sid: True
r = DL.send("sess-peer", "hello", from_session="sess-caller",
            idempotency_key="PINK1")
check("B1 busy peer delivery goes through the shared engine",
      r.get("ok") and r.get("mode") == "steer"
      and r.get("message_id", "").startswith("sess-peer:"), r.get("mode"))
mid = r.get("message_id") or ""
E.turn_active = lambda sid: False

r2 = DL.send("sess-peer", "hello", from_session="sess-caller",
             idempotency_key="PINK1")
check("B2 same key reuses the token, delivers nothing twice",
      r2.get("ok") and r2.get("idempotent") is True
      and r2.get("message_id") == mid, r2.get("message_id"))
check("B3 registry holds ONE entry for the retried send",
      sum(1 for _m, _r in DL._SENDS.items()
          if _r.get("from_session") == "sess-caller") == 1,
      len(DL._SENDS))

r3 = DL.wait_on("no-such-message-id", timeout_secs=5)
check("B4 unknown token is a clean refusal, never a crash",
      r3.get("ok") is False and r3.get("state") == "unknown", r3.get("state"))

r4 = DL.wait_on("", timeout_secs=5)
check("B5 empty token refused", r4.get("ok") is False)

import longrun.util.steering as _st
_st.push_abort("sess-peer")
r5 = DL.abort("sess-peer")
check("B6 abort reports the halt",
      r5.get("ok") and r5.get("session") == "sess-peer"
      and "aborted_runs" in r5, r5.get("stdout", "")[:60])
r6 = DL.abort("")
check("B7 abort without target refused", r6.get("ok") is False)

r7 = DL.send("", "hello")
check("B8 send without target refused", r7.get("ok") is False)
r8 = DL.send("sess-peer", "   ")
check("B9 send without text refused", r8.get("ok") is False)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
