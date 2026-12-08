"""Seed ROLE.md bodies for the two RESIDENT system sessions (architect, telegram).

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
import os

_DATA_DIR = os.path.join(os.path.dirname(__file__), "role_seeds_data")

# telegram shares the architect seed body (one truth, two residents); the
# telegram-specific facts (not stateless, deletable, reached over Telegram) are
# already in the BUILT-IN prompt section (`model/prompt.py` telegram intro), so
# the seed stays ONE body for both.
RESIDENTS = (
    ("architect", "architect.md"),
    ("telegram", "architect.md"),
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


def seed_resident_roles():
    """Seed BOTH residents (called from the boot path); never raises."""
    out = {}
    for sid, _fname in RESIDENTS:
        try:
            out[sid] = seed_session_role(sid)
        except Exception as exc:  # noqa: BLE001 — a seed must never stop the boot
            out[sid] = {"ok": False, "error": str(exc)}
    return out
