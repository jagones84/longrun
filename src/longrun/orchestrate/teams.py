"""Teams — a named group of agents (id ``TN``: T1, T2, …).

The object model gains one level above Agent:

    Team  TN   a named group with a symbol, a colour and an organigram
    Job   JN   a goal that orchestrates several agents
    Agent AX   a session; it may belong to SEVERAL teams (agent.teams = [TN, ...])
    Todo  AX.nY a plan step (graph node nY)

A team OWNS its membership: ``team["members"]`` is the single source of truth (a
list of agent ids like ``A3``). ``agents.py`` only READS it, so the two stores can
never drift. An agent in no team is an ad-hoc session.

Storage: one JSON file (``LONGRUN_TEAMS_FILE``, default ``data/teams.json``).
"""
import logging
import os
import threading
import time

from longrun.util import paths
from longrun.util.fswrite import free_number, read_registry, retract_seq, write_json
from longrun.util.paths import REPO_ROOT as REPO
from longrun.model import context_limits as ctx_limits

_LOCK = threading.RLock()
_LOG = logging.getLogger(__name__)
TEAMS_FILE = paths.registry_file("LONGRUN_TEAMS_FILE", "teams.json")

# A small, deterministic palette so a team always has a usable symbol + colour.
PALETTE = [
    ("\U0001f680", "#3B82F6"),   # 🚀 blue
    ("\U0001f4e3", "#F97316"),   # 📣 orange
    ("\U0001f6a8", "#EF4444"),   # 🚨 red
    ("\U0001f9ea", "#F59E0B"),   # 🧪 amber
    ("\U0001f9e0", "#8B5CF6"),   # 🧠 violet
    ("\U0001f4b0", "#22C55E"),   # 💰 green
    ("\U0001f5fa\ufe0f", "#14B8A6"),  # 🗺️ teal
    ("\U0001f3ae", "#A855F7"),   # 🎮 purple
]


def symbol_for_name(name):
    """JAG-2.9: pick an icon+colour FROM THE PALETTE based on the TEAM NAME.

    Deterministic (same name -> same icon on every machine and every run) and
    independent of creation order, so two boards that create the same team in a
    different sequence still agree. An explicit symbol always wins.
    """
    import hashlib
    key = str(name or "").strip().lower().encode("utf-8")
    h = hashlib.sha1(key).hexdigest()
    return PALETTE[int(h[:8], 16) % len(PALETTE)]


def palette():
    """The official icon+colour palette (JAG-536).

    ONE declaration: the deck renders its icon picker from this, `create()` and
    `regenerate_icon` choose from this, so the browser can never offer an icon the
    backend would not accept.
    """
    return [{"symbol": s, "color": c} for s, c in PALETTE]


def choose_icon(name, description="", symbol=None, color=None):
    """The Architect's semantic pick over `PALETTE`, with the deterministic fallback.

    An explicit symbol/colour always wins; a broken architect import falls back
    to `symbol_for_name(name)` instead of raising.
    """
    try:
        from longrun.agent import architect as _lra
        return _lra.choose_team_symbol(name, description or "",
                                       explicit_symbol=symbol, explicit_color=color)
    except Exception:  # noqa: BLE001 — an icon is never worth a failed write
        return symbol_for_name(name)


# JAG-343: model policy. A team may use at most `LOCAL_SLOTS` LOCAL model per machine
# (dgx / win / any provider with `local: true`); everyone else runs a cheap cloud model,
# and the LEADS / coordinator get the strongest cheap cloud.
# JAG-461: the model refs are NOT hardcoded in Python any more — they come from
# `config/routing.yaml` (`roles.team_lead` / `roles.team_member`, falling back to the
# subagent role chain). An env var still overrides. Nothing here can silently pick a
# LOCAL model the operator did not configure.
def _config_team_models():
    """(lead, member) model refs from config/routing.yaml — no literal fallback."""
    try:
        from longrun.model import routing
        roles = (routing.load_config().get("roles") or {})
        lead = ((roles.get("team_lead") or {}).get("model") or "")
        member = ((roles.get("team_member") or {}).get("model") or "")
        chain = routing.model_chain("subagent")
        if not lead and chain:
            lead = chain[0]
        if not member:
            member = chain[1] if len(chain) > 1 else (chain[0] if chain else "")
        return lead, member
    except Exception:  # noqa: BLE001 — a config hiccup must never break team seeding
        return "", ""


_CFG_LEAD, _CFG_MEMBER = _config_team_models()
LEAD_MODEL = os.environ.get("LONGRUN_TEAM_LEAD_MODEL") or _CFG_LEAD or ""
MEMBER_MODEL = os.environ.get("LONGRUN_TEAM_MEMBER_MODEL") or _CFG_MEMBER or ""


def local_slots():
    """How many local slots the team holds (`limits.team_local_slots`, 0 = none)."""
    return ctx_limits.limit("team_local_slots")


def _providers():
    from longrun.model import providers
    return providers


def machine_of(ref):
    """The LOCAL machine a model ref runs on (``dgx``/``win``/…), or None for cloud.

    A `<provider>:<model>` ref is local when that provider has ``local: true``; a bare
    id / None resolves local-first, so it counts as the DEFAULT local machine (the
    agents in a seeded team carry no model and would otherwise all hit one GPU).
    """
    if not ref:
        return _default_machine()
    s = str(ref)
    if ":" in s:
        pid = s.split(":", 1)[0]
        try:
            p = _providers().get(pid)
        except Exception:  # noqa: BLE001 — a catalogue failure must not break the policy
            p = None
        return pid if (p and p.get("local")) else None
    return _default_machine()


def _default_machine():
    try:
        ref = _providers().default_ref()
        if ref and ":" in ref:
            pid = ref.split(":", 1)[0]
            p = _providers().get(pid)
            if p and p.get("local"):
                return pid
    except Exception:  # noqa: BLE001
        pass
    return "dgx"


def _load():
    return read_registry(TEAMS_FILE, teams={}, seq=0)


def _save(d):
    write_json(TEAMS_FILE, d)
    _announce(d)


def _announce(d):
    """Tell the UI that the team registry changed (JAG-532).

    `_save` is the ONLY writer of the team file, so it is also the only place that
    has to announce a change: the WebUI, Orbit, the CLI and an agent all end up
    here, and no view can stay stale waiting for a click that will not come.
    """
    try:
        from longrun.core.events import publish
        publish("teams.updated", teams=len(d.get("teams") or {}))
    except Exception:  # noqa: BLE001 — an event must never block a write
        pass


class TeamRegistry:
    """Create, read, update and delete teams; own the membership."""

    def list(self):
        with _LOCK:
            d = _load()
        teams = sorted(d["teams"].values(), key=lambda t: t.get("n", 0))
        for t in teams:
            t.setdefault("members", [])
        return {"teams": teams, "seq": d["seq"], "count": len(teams)}

    def get(self, ref):
        """Find a team by id (``T1``) or by name (case-insensitive)."""
        ref = str(ref or "")
        with _LOCK:
            d = _load()
        return self._find(d, ref)

    @staticmethod
    def _find(d, ref):
        ref = str(ref or "")
        if ref in d["teams"]:
            return d["teams"][ref]
        low = ref.strip().lower()
        if low:
            for t in d["teams"].values():
                if str(t.get("name") or "").strip().lower() == low:
                    return t
        return None

    def create(self, name, symbol=None, color=None, description=None):
        """Create a team. The id is the next ``TN``; the symbol/colour default
        from a fixed palette so every team is visibly distinct."""
        nm = str(name or "").strip()[:80]
        if not nm:
            return {"ok": False, "error": "name required"}
        with _LOCK:
            d = _load()
            if any(str(t.get("name") or "").strip().lower() == nm.lower()
                   for t in d["teams"].values()):
                return {"ok": False, "error": "team name already in use: %s" % nm}
            # 2026-12-27 (operator): lowest free number, not `seq + 1` — a
            # deleted team gives its number back (fswrite.free_number).
            n = free_number(d, "teams")
            d["seq"] = n
            # JAG-535: architect picks the icon+colour semantically from the
            # palette (falling back to deterministic SHA1 symbol_for_name).
            sym, col = choose_icon(nm, description or "", symbol, color)
            t = {"id": "T%d" % n, "n": n, "name": nm,
                 "symbol": str(symbol or sym)[:8], "color": str(color or col)[:16],
                 "description": str(description or "")[:400],
                 "members": [], "created": round(time.time(), 3)}
            d["teams"][t["id"]] = t
            _save(d)
            return {"ok": True, "team": dict(t)}

    def update(self, ref, name=None, symbol=None, color=None, description=None,
               regenerate_icon=False):
        """Edit a team in place. `regenerate_icon` asks architect for a fresh
        icon+colour over the CURRENT name/description (JAG-536): the icon was the one
        property with no way back once the team existed."""
        with _LOCK:
            d = _load()
            t = self._find(d, ref)
            if not t:
                return {"ok": False, "error": "team not found"}
            if name:
                nm = str(name)[:80].strip()
                if nm.lower() != str(t.get("name") or "").strip().lower() and any(
                        str(x.get("name") or "").strip().lower() == nm.lower()
                        for x in d["teams"].values() if x["id"] != t["id"]):
                    return {"ok": False, "error": "team name already in use: %s" % nm}
                t["name"] = nm
            if description is not None:
                t["description"] = str(description)[:400]
            if regenerate_icon:
                sym, col = choose_icon(t.get("name") or "", t.get("description") or "")
                t["symbol"], t["color"] = str(sym)[:8], str(col)[:16]
            if symbol is not None:
                t["symbol"] = str(symbol)[:8]
            if color is not None:
                t["color"] = str(color)[:16]
            _save(d)
            return {"ok": True, "team": dict(t)}

    def delete(self, ref):
        """Remove a team. Members are untouched — only the link disappears."""
        with _LOCK:
            d = _load()
            t = self._find(d, ref)
            if not t:
                return {"ok": False, "error": "team not found"}
            _members = list(t.get("members") or [])
            d["teams"].pop(t["id"], None)
            retract_seq(d, "teams")
            _save(d)
            self._note_memberships([(_m, t["id"], False) for _m in _members])
            return {"ok": True, "deleted": t["id"]}

    @staticmethod
    def _note_membership(aid, tid, member):
        """J63.1: mirror a membership edit onto the agent record's
        `intended_teams`, so a later release/re-designation can restore it.
        Fail-open for the membership write itself (teams.json stays the
        truth), but never silent: a failed sync is logged so the drift is
        visible instead of quietly defeating the restorable/loud goal."""
        try:
            from longrun.agent import agents as agents_mod
            agents_mod.REGISTRY.note_team_membership(aid, tid, member)
        except Exception:  # noqa: BLE001 — the sync must never block a membership write
            _LOG.exception("J63.1 intended_teams sync failed for agent %s team %s member=%s", aid, tid, member)

    @staticmethod
    def _note_memberships(edits):
        """J63.1: batch form — one agents load/save for many edits."""
        edits = list(edits or [])
        if not edits:
            return
        try:
            from longrun.agent import agents as agents_mod
            agents_mod.REGISTRY.note_team_memberships(edits)
        except Exception:  # noqa: BLE001
            _LOG.exception("J63.1 intended_teams batch sync failed for %d edits", len(edits))

    def add_member(self, ref, aid):
        """Add an agent id (``A3``) to a team (idempotent)."""
        aid = str(aid or "").strip()
        if not aid:
            return {"ok": False, "error": "agent id required"}
        with _LOCK:
            d = _load()
            t = self._find(d, ref)
            if not t:
                return {"ok": False, "error": "team not found"}
            t.setdefault("members", [])
            if aid not in t["members"]:
                t["members"].append(aid)
            _save(d)
            self._note_membership(aid, t["id"], True)
            return {"ok": True, "team": dict(t), "unresolved": self._missing(t["members"])}

    def remove_member(self, ref, aid):
        aid = str(aid or "").strip()
        with _LOCK:
            d = _load()
            t = self._find(d, ref)
            if not t:
                return {"ok": False, "error": "team not found"}
            t["members"] = [m for m in t.get("members", []) if m != aid]
            _save(d)
            self._note_membership(aid, t["id"], False)
            return {"ok": True, "team": dict(t)}

    def set_members(self, ref, aids):
        """Replace the whole membership (list of agent ids)."""
        with _LOCK:
            d = _load()
            t = self._find(d, ref)
            if not t:
                return {"ok": False, "error": "team not found"}
            seen, out = set(), []
            for a in (aids or []):
                a = str(a or "").strip()
                if a and a not in seen:
                    seen.add(a)
                    out.append(a)
            old = list(t.get("members") or [])
            t["members"] = out
            _save(d)
            self._note_memberships(
                [(_m, t["id"], False) for _m in old if _m not in out]
                + [(_m, t["id"], True) for _m in out if _m not in old])
            return {"ok": True, "team": dict(t), "unresolved": self._missing(out)}

    @staticmethod
    def _missing(ids):
        """RI-1b: the member ids that name no live agent ([] on any failure)."""
        try:
            from longrun.agent import agents as agents_mod
            return agents_mod.missing_refs(ids)
        except Exception:  # noqa: BLE001 — the report must never block a membership write
            return []

    def members_of(self, ref):
        t = self.get(ref)
        return list(t.get("members") or []) if t else []

    def teams_of(self, aid):
        """Every team id that contains this agent id (an agent may be in several)."""
        aid = str(aid or "").strip()
        if not aid:
            return []
        with _LOCK:
            d = _load()
        return [t["id"] for t in sorted(d["teams"].values(), key=lambda x: x.get("n", 0))
                if aid in (t.get("members") or [])]

    def local_conflict(self, aid, model):
        """JAG-343: the other agent that ALREADY holds a local model on the same
        machine within a team this agent belongs to, or None when the cap allows it.

        Used as a guard whenever an agent's model is set to a local one.
        """
        m = machine_of(model)
        if not m:
            return None
        from longrun.agent import agents as agents_mod
        recs = {a["id"]: a for a in agents_mod.REGISTRY.list()["agents"]}
        for tid in self.teams_of(aid):
            t = self.get(tid)
            for other in (t.get("members") or []):
                if other == aid:
                    continue
                o = recs.get(other)
                if o and machine_of(o.get("model")) == m:
                    return {"team": tid, "machine": m, "other": other,
                            "other_name": o.get("name") or other}
        return None

    def assign_models(self, ref, lead_model=None, member_model=None, local_slots_n=None):
        """JAG-343: apply the team model policy.

        - LEADS (an agent someone in the team reports to, or a team root) get the
          strongest cheap CLOUD model — never a local one;
        - at most `local_slots` LOCAL model per machine is kept among the NON-leads
          (the rest are moved to the cheap cloud model);
        - everyone else gets the cheap cloud model.
        """
        t = self.get(ref)
        if not t:
            return {"ok": False, "error": "team not found"}
        from longrun.agent import agents as agents_mod
        reg = agents_mod.REGISTRY
        recs = {a["id"]: a for a in reg.list()["agents"]}
        members = [recs[m] for m in (t.get("members") or []) if m in recs]
        if not members:
            return {"ok": True, "team": t["id"], "assigned": 0, "leads": [], "local_kept": []}
        lead_model = lead_model or LEAD_MODEL
        member_model = member_model or MEMBER_MODEL
        slots = local_slots() if local_slots_n is None else max(0, int(local_slots_n))
        leads = sorted({a["id"] for a in members
                        if (not a.get("reports_to"))
                        or any(x.get("reports_to") == a["id"] for x in members)})
        assigned, local_kept, used = 0, [], {}
        for a in sorted(members, key=lambda x: x.get("n", 0)):
            keep_local = False
            if a["id"] not in leads:
                m = machine_of(a.get("model"))
                if m and used.get(m, 0) < slots:
                    used[m] = used.get(m, 0) + 1
                    keep_local = True
            if keep_local:
                if a["id"] not in local_kept:
                    local_kept.append(a["id"])
                continue
            target = lead_model if a["id"] in leads else member_model
            if a.get("session"):
                reg.set_model(a["session"], target)
                assigned += 1
        return {"ok": True, "team": t["id"], "assigned": assigned,
                "leads": leads, "local_kept": local_kept,
                "lead_model": lead_model, "member_model": member_model}

    def drop_agent(self, aid, session_id=None):
        """Remove an agent id from EVERY team (called when an agent is released).

        J63.1: deliberately does NOT clear `intended_teams` on the agent
        record — `release()` has already copied the intent into its
        tombstone, and only a re-live designation may recover membership.
        Explicit operator removals go through remove_member/set_members,
        which do clear the intent.

        J64.1: when `session_id` is given, refuse to strip an id that names
        a LIVE agent belonging to a DIFFERENT session — a colliding id from
        another (temp) registry must never strip the real agent's membership.
        """
        aid = str(aid or "").strip()
        if not aid:
            return {"ok": False}
        if True:
            # J64.1 review: fail CLOSED and cross-registry, including when
            # session_id is None (no caller context must not bypass the
            # guard). Check (a) this process's agents registry and (b) the
            # LIVE agents file on disk (DATA_DIR/agents.json when this
            # process is redirected elsewhere) — the original defect was a
            # temp registry invisible to the live one. Any lookup failure
            # refuses the strip (loud), never passes. A record with a
            # missing/empty session is NOT foreign (only present+different).
            _foreign = None
            _sid = str(session_id) if session_id is not None else None
            try:
                from longrun.agent import agents as _agents_mod
                for _rec in _agents_mod.REGISTRY.list()["agents"]:
                    _rs = str(_rec.get("session") or "")
                    if _rec.get("id") == aid and _rs and _rs != _sid:
                        _foreign = _rec.get("session")
                        break
            except Exception:  # noqa: BLE001
                _LOG.exception("J64.1 drop_agent guard lookup failed for %s; refusing strip", aid)
                return {"ok": False, "error": "guard lookup failed", "agent": aid}
            if _foreign is None:
                try:
                    import json as _json
                    _live_file = os.path.join(paths.DATA_DIR, "agents.json")
                    _live_teams = os.path.join(paths.DATA_DIR, "teams.json")
                    # Only when THIS process's teams file is the live one can
                    # a foreign live agent be at risk; a temp teams registry
                    # stripping its own temp agent is legitimate (fadff6 D1).
                    if os.path.abspath(TEAMS_FILE) == os.path.abspath(_live_teams) and os.path.abspath(_live_file) != os.path.abspath(_agents_mod.AGENTS_FILE) and os.path.isfile(_live_file):
                        with open(_live_file, encoding="utf-8") as _fh:
                            _live_agents = (_json.load(_fh).get("agents") or {})
                        for _rec in _live_agents.values():
                            _rs = str(_rec.get("session") or "") if isinstance(_rec, dict) else ""
                            if isinstance(_rec, dict) and _rec.get("id") == aid and _rs and _rs != _sid:
                                _foreign = _rec.get("session")
                                break
                except Exception:  # noqa: BLE001
                    _LOG.exception("J64.1 drop_agent live-file guard failed for %s; refusing strip", aid)
                    return {"ok": False, "error": "guard lookup failed", "agent": aid}
            if _foreign is not None:
                _LOG.warning("J64.1 drop_agent refused: %s is live for session %s, not %s", aid, _foreign, session_id)
                return {"ok": False, "error": "foreign live agent", "agent": aid}
        with _LOCK:
            d = _load()
            changed = False
            for t in d["teams"].values():
                if aid in (t.get("members") or []):
                    t["members"] = [m for m in t["members"] if m != aid]
                    changed = True
            if changed:
                _save(d)
        return {"ok": True}


REGISTRY = TeamRegistry()

