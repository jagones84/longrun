#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the WIP card names the agent id beside the session id) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""6bf7f4587b6f — the WIP card names the agent id beside the session id

WHY: the Git graph's Working Changes cards named only the OWNER SESSION id (8 hex
chars) — the operator (2026-12-08) asked where the agent's stable `A<n>` id is:
"you put in source graph the ID of agent sessions but shouldn be there also the ID
agent A1, A2, ACXX? in the commit chart GRAPH". EV-30 makes every session an agent
with an id in the registry (`agent/agents.py`), so `worktree_wip` resolves it ONCE
per call (`agent_id` on every row; a registry miss degrades to the session id
alone) and the card renders `A<n> · <session8> · <state>` — the tooltip keeps the
full session id.

Run: python3 tests/acceptance/6bf7f4587b6f_the_wip_card_names_the_agent_id_beside_the_session_id.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8") as f:
    RG = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8") as f:
    UI = f.read()

# --- 1. the server resolves session -> agent id ONCE per call -----------------
# 2026-12-08: the resolution moved into the ONE helper `_session_agent_ids`, shared by
# `worktree_wip` and `worktrees_report` (the panel and the agent tool must agree) — the
# invariant is unchanged: one registry read per call, never per row.
_wip = RG[RG.find("def worktree_wip"):
          RG.find("def workchanges")]
check("server: `worktree_wip` resolves the registry once per call (not per row)",
      "def _session_agent_ids():" in RG
      and "from longrun.agent import agents as _agents_reg" in RG
      and "_sid2aid = _session_agent_ids()" in _wip)
check("server: every WIP row carries `agent_id` (empty when the registry misses)",
      '"agent_id": (_sid2aid.get(str(own["session"] or "")) or "")' in _wip)

# --- 2. the card renders the server-built owner label ---------------------------
# 2026-12-08 (operator: *"agent unknown … totally broken … do professionally"*): the
# <A<n> · session8 · state> text moved into ONE server builder (`repogit._owner_label`)
# so the graph and `git.worktrees` can never disagree; the UI renders `wc.owner_label`
# verbatim. This pin follows the resolution to its new home instead of the old inline
# composition (the intent — "the badge names the agent id first" — is unchanged).
_wc = UI[UI.find("function _gitGraphWcRow"):
         UI.find("function _gitGraphHtml")]
check("ui: the WIP badge renders the SERVER label (`wc.owner_label`)",
      "const ownerLab = String(wc.owner_label || \"\");" in _wc
      and "esc(ownerLab)" in _wc)
check("server: the label is `A<n> · session8 · working|idle`; the tooltip keeps the "
      "FULL session id",
      'who = (str(agent_id or "") + " · " if agent_id else "") + str(session or "")[:8]'
      in RG and "· session " in _wc)

# --- 3. the existing owner contract stays intact -------------------------------
check("ui: the live/idle dot and the main badge keep their classes",
      "gitwc-dot" in _wc and "gitwc-owner-main" in _wc)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
