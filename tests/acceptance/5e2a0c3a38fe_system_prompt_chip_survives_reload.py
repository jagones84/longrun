#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the system-prompt chip SURVIVES a reload, exactly once.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""5e2a0c3a38fe — the system-prompt chip SURVIVES a reload, exactly once.

2026-12-07 (operator: *"il system prompt non ti è mai arrivato — verifica come mai"*).
Measured on the live sessions (`sess-x`, `architect`, `5033e643711a`): every one had
`sys_prompt_hash` set AND **0** persisted `system` injects. `publish_system_prompt`
emitted the chip LIVE-ONLY (`_inject` skips persisting `system`), so a page reload
rebuilt a chat with NO system chip — and because the dedupe digest lives ON the
session, the chip never re-fired either. The operator could not see the prompt that
was sent.

The fix persists the chip, LATEST-ONLY: prior `system` injects are dropped before the
new one is written, so the rebuilt chat carries exactly ONE — the current prompt — with
no per-change flood.

  A  publishing persists a `system` inject carrying the prompt VERBATIM
  B  it survives a save → load round-trip (a reload rebuilds it)
  C  it is LATEST-ONLY: a changed prompt leaves exactly ONE system inject
  D  the dedupe still holds: an unchanged prompt adds nothing
  E  `_inject` itself still never persists a `system` kind (one persistence owner)

Deterministic, offline: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/5e2a0c3a38fe_system_prompt_chip_survives_reload.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-syschip-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "DATA_DIR",
           "GRAPH_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent                # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def wire(text):
    return [{"role": "system", "content": text},
            {"role": "user", "content": "hi"}]


def _sys_injects(sess):
    return [r for r in (sess.get("injects") or []) if r.get("kind") == "system"]


SID = "5e2a0c3a38fe"
PROMPT = "You are Longrun.\n\n## Rules\n- be useful"
events = []


def emit(name, **kw):
    events.append((name, kw))


sess = server.get_or_create_session(SID, title="syschip")

# ---- A: the chip is persisted with the prompt VERBATIM ----------------------
check("A1 the first publish returns True", agent.publish_system_prompt(sess, wire(PROMPT), emit) is True)
_si = _sys_injects(sess)
check("A2 exactly ONE system inject is stored",
      len(_si) == 1, [r.get("kind") for r in sess.get("injects") or []])
check("A3 it carries the prompt VERBATIM",
      bool(_si) and _si[0].get("text") == PROMPT, _si[:1])

# ---- B: it survives a reload (the whole point) -------------------------------
server.save_session(sess)
loaded = server.load_session(SID)
check("B1 the system chip round-trips through the store",
      len(_sys_injects(loaded)) == 1 and _sys_injects(loaded)[0].get("text") == PROMPT,
      _sys_injects(loaded)[:1])

# ---- C: LATEST-ONLY — a changed prompt leaves exactly one --------------------
events.clear()
agent.publish_system_prompt(loaded, wire(PROMPT + "\n- one more rule"), emit)
_si2 = _sys_injects(loaded)
check("C1 a changed prompt still leaves exactly ONE system inject",
      len(_si2) == 1, len(_si2))
check("C2 and it is the NEW text",
      bool(_si2) and _si2[0].get("text") == PROMPT + "\n- one more rule", _si2[:1])

# ---- D: the dedupe still holds ----------------------------------------------
_n = len(loaded.get("injects") or [])
check("D1 an unchanged prompt adds nothing",
      agent.publish_system_prompt(loaded, wire(PROMPT + "\n- one more rule"), emit) is False
      and len(loaded.get("injects") or []) == _n)

# ---- E: one persistence owner -----------------------------------------------
_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
check("E1 `_inject` still never persists a `system` kind on its own",
      'if kind != "system" and persist' in _src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
