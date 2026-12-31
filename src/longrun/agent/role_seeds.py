"""Seed ROLE.md bodies for the RESIDENT system sessions (architect.RESIDENTS).

An install from scratch (fresh clone, empty data home) creates the resident
sessions at boot (`ensure_system_session` / `ensure_telegram_session`) but wrote NO
ROLE.md: the orchestrator discipline (decompose, delegate, verify at the source)
lived only in this machine's runtime data, so a fresh install got a VEO with no
standing instructions. This module carries the DEFAULT role body IN THE REPO so
both residents start with the same substrate-automation role text everywhere.

NON-DESTRUCTIVE by contract: the seed fills ONLY an EMPTY role (or one whose text
equals the seed itself, idempotent) — a role the operator or the agent has already
written is never clobbered. The operator edits via `agent.prompt_set` / the UI and
their text wins forever.

The body lives in `src/longrun/agent/role_seeds_data/architect.md` as a plain .md
file (the repo is the single source; the data home is runtime state).
"""
import logging
import os

log = logging.getLogger("longrun.role_seeds")

_DATA_DIR = os.path.join(os.path.dirname(__file__), "role_seeds_data")

# telegram shares the architect seed body (one truth, two residents); the
# telegram-specific facts (not stateless, deletable, reached over Telegram) are
# already in the BUILT-IN prompt section (`model/prompt.py` telegram intro), so
# the seed stays ONE body for both.
#
# EVERY entry of `architect.RESIDENTS` MUST appear here (pinned by
# tests/acceptance/2fdbab37c1cb_…): a resident added only to that table used to
# boot with an EMPTY role and the failure was swallowed
# (autodebug 20261231-2311-architect-resident-session-doc-keeper-ships-with-no-role-seed).
RESIDENTS = (
    ("architect", "architect.md"),
    ("telegram", "architect.md"),
    ("bfd5e48fdc50", "janitor.md"),
    ("doc-keeper", "doc-keeper.md"),
)


def seed_path(fname):
    """Absolute path of a seed body inside this package."""
    return os.path.join(_DATA_DIR, fname)


def seed_body(fname):
    """The seed text, or "" when the file is missing (never a crash at boot)."""
    try:
        with open(seed_path(fname), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def seed_for_session(sid):
    """The seed body for a RESIDENT session id, or "" when it has none.

    ONE lookup shared by the boot seed and the operator's explicit restore, so the
    two paths cannot disagree on which body a session starts from.
    """
    for _sid, fname in RESIDENTS:
        if _sid == sid:
            return seed_body(fname)
    return ""


def seed_session_role(sid):
    """Fill ONE resident's ROLE.md when it is EMPTY (or already equal to the seed).

    Idempotent and non-destructive; returns a dict the caller may log or ignore.
    """
    from longrun.orchestrate import roles
    body = seed_for_session(sid)
    if not body:
        return {"ok": False, "error": "no seed for session %s" % sid}
    current = roles.read(sid)
    if current and current != body:
        return {"ok": True, "sid": sid, "action": "kept"}
    if current == body:
        return {"ok": True, "sid": sid, "action": "seeded"}
    r = roles.write(sid, body)
    return {"ok": bool(r.get("ok")), "sid": sid,
            "action": "seeded" if r.get("ok") else "failed",
            "bytes": r.get("bytes", 0)}


def missing_seed_sessions():
    """Resident session ids (from `architect.RESIDENTS`) with NO seed body.

    The ONE gap check shared by the boot log and the diagnostics surface, so
    the two cannot disagree on which resident is unseeded. Returns [] when
    every resident is seeded.
    """
    # No fallback to this module's own table on an import failure: that would
    # mask exactly the divergence this check exists to catch. Callers that
    # must not raise (diagnostics) convert the failure to an error issue;
    # the boot path logs it.
    from longrun.agent import architect
    wanted = [r[0] for r in architect.RESIDENTS]
    return [sid for sid in wanted if not (seed_for_session(sid) or "").strip()]


def orphan_seed_sessions():
    """Seeded ids in THIS table with no `architect.RESIDENTS` resident.

    The reverse gap of `missing_seed_sessions`: an orphan seed is dead
    weight that can silently diverge from the resident it was meant for.
    """
    from longrun.agent import architect
    wanted = {r[0] for r in architect.RESIDENTS}
    return [sid for sid, _f in RESIDENTS if sid not in wanted]


def missing_seed_issues():
    """Plain issue dicts for every resident with no seed (diagnostics shape).

    `core.diagnostics.resident_seed_issues` wraps these with its `_issue`
    helper; kept here so the boot path can log the same names without
    importing diagnostics at boot.
    """
    return [
        {"code": "residents.role_seed_missing", "severity": "error",
         "session": sid,
         "message": ("Resident session %s has no role seed in "
                     "role_seeds.RESIDENTS; it boots with an empty ROLE.md. "
                     "Add a seed body under role_seeds_data/ and register it." % sid)}
        for sid in missing_seed_sessions()
    ]


def seed_resident_roles():
    """Seed EVERY resident (called from the boot path); never raises.

    A resident with no seed is recorded as a failure AND logged loudly —
    never a silent pass (autodebug 20261231-2311-…).
    """
    out = {}
    for sid, _fname in RESIDENTS:
        try:
            out[sid] = seed_session_role(sid)
        except Exception as exc:  # noqa: BLE001 — a seed must never stop the boot
            log.error("role seed failed for %s: %s", sid, exc)
            out[sid] = {"ok": False, "error": str(exc)}
        else:
            if not out[sid].get("ok"):
                log.error("role seed missing for resident %s: %s",
                          sid, out[sid].get("error"))
    return out
