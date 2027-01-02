#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (janitor title is `Janitor (autofix)`; a legacy title repaired once.) — pins wording/structure/call-shape in model; drift reddens it with the behaviour intact
"""db149a6faacd — janitor title is `Janitor (autofix)`; a legacy title repaired once.

Operator (2026-12-17): "you shall rename yourself in all codebase Janitor (autofix)".
`architect.JANITOR_TITLE` is the ONE home of the name, so the session title, the
agent record and the prompt heading follow it. A store written under the retired
title must be repaired ONCE at boot (the same one-time rule the Architect's
`_LEGACY_TITLE` follows), and an operator-chosen title must never be clobbered.

Locked here (isolated stores — deterministic, no model, no server):
  A) the constant, the RESIDENTS row and the prompt heading carry the new name;
  B) a session stored as `Autodebug Janitor` is repaired by the boot ensure;
  C) an operator-typed title is left untouched;
  D) the agent record's display name moves with it, and the routine binding
     (`A8`, `autodebug-janitor`) is unchanged.
Run: python3 tests/acceptance/db149a6faacd_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-db149-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
    "LONGRUN_MESSAGES_DIR": os.path.join(TMP, "messages"),
    "LONGRUN_ROUTINES_FILE": os.path.join(TMP, "routines.json"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG            # noqa: E402
from longrun.agent import architect as A           # noqa: E402
from longrun.memory import stores                  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


JID = A.JANITOR_SESSION_ID
NEW = "Janitor (autofix)"

# ---- A) the ONE home of the name, and who reads it ---------------------------
check("A1 JANITOR_TITLE is the new name", A.JANITOR_TITLE == NEW, A.JANITOR_TITLE)
check("A2 the RESIDENTS row carries it",
      (JID, NEW, False, True) in A.RESIDENTS, A.RESIDENTS)
prompt_src = open(os.path.join(REPO, "src", "longrun", "model", "prompt.py"),
                  encoding="utf-8").read()
check("A3 the prompt heading reads JANITOR_TITLE, never a second literal",
      "this session is %s" in prompt_src and "JANITOR_TITLE" in prompt_src)
check("A4 the prompt carries no retired title",
      prompt_src.count("Autodebug Janitor") == 0,
      prompt_src.count("Autodebug Janitor"))
# the ACTUAL built prompt (behaviour, not only the source): the intro renders
# JANITOR_TITLE, so a future rename cannot leave the standing instruction stale.
from longrun.model import prompt as P                 # noqa: E402
A.ensure_resident_sessions()
rendered = P._provider_architect(
    {"id": JID, "allow_architect": True}, "", None) or ""
check("A5 the RENDERED prompt heading carries the live title",
      ("this session is %s" % A.JANITOR_TITLE) in rendered)
check("A6 the rendered prompt never shows the retired title",
      "Autodebug Janitor" not in rendered)

# ---- B) a legacy store is repaired at boot ------------------------------------
sess = stores.load_session(JID) or {"id": JID}
sess["title"] = "Autodebug Janitor"
sess.setdefault("messages", [])
stores.save_session(sess)
A.ensure_resident_sessions()
fixed = stores.load_session(JID) or {}
check("B1 the legacy title is repaired to the new one",
      fixed.get("title") == NEW, fixed.get("title"))

# ---- C) an operator-chosen title is NOT clobbered ------------------------------
fixed["title"] = "Operator's own label"
stores.save_session(fixed)
A.ensure_resident_sessions()
kept = stores.load_session(JID) or {}
check("C1 an operator title stays untouched",
      kept.get("title") == "Operator's own label", kept.get("title"))

# ---- D) the AGENT record's name follows, the routine binding does not ---------
AG.REGISTRY.set_name(JID, "Autodebug Janitor")
A.ensure_resident_sessions()
rec = AG.REGISTRY.get(JID) or {}
check("D1 the agent display name is moved off the retired title",
      rec.get("name") == NEW, rec.get("name"))
check("D2 the pinned code A8 is unchanged", rec.get("id") == "A8", rec.get("id"))
check("D3 PINNED_AGENT_IDS still reserves A8 for the janitor",
      AG.PINNED_AGENT_IDS.get(JID) == 8, AG.PINNED_AGENT_IDS.get(JID))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
