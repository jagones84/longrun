#!/usr/bin/env python3
"""doc_keeper — the recurring owner of the documentation revision round.

R1 (`autodebug-janitor`, 04:00) fixes what goes wrong in a run, R4
(`harness-autoupdate`, 02:00) edits code in a worktree — NEITHER owned the
documents. Nothing consumed `arch_staleness`, so a document nobody had revised
was invisible until somebody ran the script by hand, while a generated doc set
claimed today's date all the same (operator, 2026-12-31).

This module owns the Doc Keeper: ONE routine (`doc-keeper`) driving ONE resident
session, with its OWN turn and its OWN budget. A separate routine rather than a
phase of the Janitor, by the operator's criterion that neither round may starve
the other: two routines are two turns, so a long doc revision cannot eat the
night's autofix budget and a bad autodebug night cannot cancel the doc round.
The cadence is a config leaf (`config/docs.yaml` `doc_review.cron`), never a
literal here; the routine is ensured at boot and READ BACK from the registry,
so a re-registration can never duplicate it.
"""
from __future__ import annotations

from longrun.agent import architect
from longrun.core import docreview
from longrun.orchestrate import routines
from longrun.util import paths

#: The routine's display name — the identity the registry is read back by.
NAME = "doc-keeper"
#: The brief the round wakes up with. It names the ONE procedure (the skill
#: section) instead of restating it, so the two can never drift apart.
AIM = ("Revise the documentation perimeter against the code. `python3 "
       "scripts/doc_review.py plan` names the files that are due and the commit "
       "range each one must be read against; read those diffs and update every "
       "section the code has outgrown (regenerate the Archify diagrams and "
       "re-export the SVG in the SAME commit), then `record` each outcome "
       "(updated/verified/deferred, a deferral with its reason) and `stamp` the "
       "set — a stamp without its entry is refused by name. Procedure: skill "
       "`architecture-docs` §Review; land via the `gitevolve` skill.")


def root(repo=None):
    return repo or paths.REPO_ROOT


def cron(repo=None):
    """The round's cadence — `config/docs.yaml` `doc_review.cron` (never a literal)."""
    return docreview.load_config(root(repo))["cron"]


def registered():
    """The routine row as the registry reports it, or None (read-back, not a guess)."""
    rows = (routines.REGISTRY.list() or {}).get("routines") or []
    return next((r for r in rows if r.get("name") == NAME), None)


def ensure(repo=None):
    """Ensure the Doc Keeper routine exists (idempotent, one per name).

    Returns `{"ok", "created", "routine"}`. `created: False` means the routine
    was already registered — its id, `runs` and `last_run` are left alone, so an
    operator's re-targeting or disabling of the round survives a restart.
    """
    row = registered()
    if row:
        return {"ok": True, "created": False, "routine": row}
    made = routines.REGISTRY.create(architect.DOC_KEEPER_SESSION_ID, AIM,
                                    cron=cron(repo), name=NAME, enabled=True)
    if not made.get("ok"):
        return {"ok": False, "created": False, "error": made.get("error")}
    made["created"] = True
    return made
