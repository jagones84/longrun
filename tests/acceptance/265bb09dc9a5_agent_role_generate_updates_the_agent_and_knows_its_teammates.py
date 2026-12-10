#!/usr/bin/env python3
"""265bb09dc9a5 — the agent ROLE.md ✨: it CREATES on empty / UPDATES on filled, it
knows the agent's OWN fields AND its teammates, and the draft survives the poll.

Operator (2026-12-11): *"some generate icons doesn't work … for some agents yes, for
others no. It should generate or update a prompt ROLE.md for that agent, depending on
what's already written and all the agent's fields including name, all the agents'
fields. Is it so? If not, fix."*

Measured defect: the Orbit Agents table is rebuilt by a 5s poll. The ✨ draft lives
longer than one poll; the handler had captured the textarea at click time, so the
reply was written into a node the rebuild had already DETACHED — the field looked
dead (fast drafts worked, slow ones vanished = "some agents yes, some no").

Deterministic: no live model, no network, no server (the model call is stubbed).
Run: python3 tests/acceptance/265bb09dc9a5_agent_role_generate_updates_the_agent_and_knows_its_teammates.py
"""
import io
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="agrole-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "ROLES_DIR", "DB", "COSTS_DIR",
           "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "WORKSPACES_ROOT", "GOALS_DIR",
           "AGENTS_FILE", "TEAMS_FILE"):
    val = os.path.join(TMP, _k.lower() + (".json" if _k.endswith("_FILE") else ""))
    if not _k.endswith("_FILE") and _k != "DB":
        os.makedirs(val, exist_ok=True)
    os.environ["LONGRUN_" + _k] = val
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.gen import generate as GEN                    # noqa: E402
from longrun.gen import surfaces as S                      # noqa: E402

results = []


def check(name, cond, detail=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string (mirrors _read_spa)."""
    with io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"),
                 encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    for _rel in __import__("re").findall(
            r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html):
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


# a team of three, so "the other agents" is a real, non-empty set
AGENTS = {
    "agents": {
        "s-lead":   {"id": "A1", "n": 1, "session": "s-lead", "name": "Studio Director",
                     "role": "creative-director", "kind": "team",
                     "model": "deepseek:deepseek-flash", "reports_to": None},
        "s-art":    {"id": "A2", "n": 2, "session": "s-art", "name": "Art Director",
                     "role": "art-director", "kind": "team",
                     "model": "deepseek:deepseek-flash", "reports_to": "A1"},
        "s-audio":  {"id": "A3", "n": 3, "session": "s-audio", "name": "Audio Director",
                     "role": "audio-director", "kind": "team",
                     "model": "deepseek:deepseek-flash", "reports_to": "A1"},
    },
    "seq": 3,
}
TEAMS = {"teams": {"T1": {"id": "T1", "name": "Game Studio", "members": ["A1", "A2", "A3"]}},
         "seq": 1}
with io.open(os.environ["LONGRUN_AGENTS_FILE"], "w", encoding="utf-8") as f:
    json.dump(AGENTS, f)
with io.open(os.environ["LONGRUN_TEAMS_FILE"], "w", encoding="utf-8") as f:
    json.dump(TEAMS, f)

# the agent already has a ROLE.md — the "what's already written" the ✨ must UPDATE
from longrun.orchestrate import roles as ROLES              # noqa: E402
ROLES.write("s-art", "reviewer")

SURF = S.SURFACES["agent.role"]

# ============================================================================
# A — the surface is a GENERATE that REPLACES the field (create/update on one surface)
# ============================================================================
check("A1 agent.role is a generate surface bound to the `_agent` gatherer",
      SURF.kind == S.GENERATE and SURF.ctx == "agent.role" and SURF.apply == "replace")
check("A2 its prompt states CREATE-on-empty and UPDATE-on-filled",
      "EMPTY field means CREATE" in SURF.system
      and "FILLED field means UPDATE" in SURF.system)
check("A3 its prompt names the agent's OWN fields and its teammate context",
      "its `name`, `role`" in SURF.system and "`teammates`" in SURF.system)

# ============================================================================
# B — the gatherer ships the agent's FULL identity AND the other agents of its team
# ============================================================================
CTX = GEN.context_for(SURF, {"agent": "s-art"})
AG = CTX.get("agent") or {}
check("B1 the agent's OWN fields reach the model (name/role/kind/model/reports_to)",
      AG.get("name") == "Art Director" and AG.get("role") == "art-director"
      and AG.get("kind") == "team" and AG.get("model") == "deepseek:deepseek-flash"
      and AG.get("reports_to") == "A1", AG)
check("B2 the team NAMES reach the model",
      CTX.get("teams") == ["Game Studio"], CTX.get("teams"))
_tm = CTX.get("teammates") or []
check("B3 EVERY OTHER agent of the team is in the context, with name AND role",
      sorted(t.get("name") for t in _tm) == ["Audio Director", "Studio Director"]
      and sorted(t.get("role") for t in _tm) == ["audio-director", "creative-director"],
      _tm)
check("B4 the agent is NOT its own teammate",
      all(t.get("name") != "Art Director" for t in _tm), _tm)
check("B5 the CURRENT prompt is sent, so the model can UPDATE it rather than invent",
      "current_prompt" in CTX)

# ============================================================================
# C — the engine's filled-field contract: FILLED -> OPTIMIZE/REPLACE, never a new role
# ============================================================================
from longrun.util import improve as IMP                    # noqa: E402
_seen = {}


def _stub(msgs, model=None, role="reviewer", timeout=180, max_tokens=4000):
    _seen["msgs"] = msgs
    return ("DRAFT", model or "stub")


_saved = IMP.single_shot
IMP.single_shot = _stub
try:
    GEN.generate("agent.role", session="s-art", current="", extra={"agent": "s-art"})
    _um_empty = _seen["msgs"][1]["content"]
    GEN.generate("agent.role", session="s-art", current="reviewer", extra={"agent": "s-art"})
    _um_filled = _seen["msgs"][1]["content"]
finally:
    IMP.single_shot = _saved
check("C1 an EMPTY field is asked to CREATE (no optimize contract appended)",
      "CURRENT CONTENT OF THE FIELD:\n(empty)" in _um_empty
      and "OPTIMIZE it in place" not in _um_empty)
check("C2 a FILLED field is asked to OPTIMIZE the operator's draft, replacing it",
      "reviewer" in _um_filled and "OPTIMIZE it in place" in _um_filled
      and "REPLACES the field's text" in _um_filled)
check("C3 both drafts still carry the agent identity in the context block",
      "Art Director" in _um_empty and "Audio Director" in _um_filled)

# ============================================================================
# D — the FIX: the ✨ draft survives the 5s table rebuild
# ============================================================================
DECK = _read_deck(REPO)
check("D1 the view tracks the in-flight draft (the rebuild is deferred, not blind)",
      "this._genBusy = null" in DECK
      and "if (editing || roleDirty || this._genBusy || body.querySelector" in DECK)
check("D2 the draft is applied to the LIVE editor row (the .brief row, not the agent row)",
      "document.querySelector('#agBody tr.brief')" in DECK
      and "this._genBusy = null;" in DECK)
check("D3 the flag is set BEFORE the await and cleared after (never stuck)",
      DECK.index("this._genBusy = sid;") < DECK.rindex("this._genBusy = null;"))

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
