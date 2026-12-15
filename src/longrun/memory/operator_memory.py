"""Operator memory — cross-project facts about the OPERATOR, kept separate.

Project memory (``fact_ledger``, ``stores``, ``knowledge``) answers "what is
true of THIS project". This module answers a different question: "what has
the operator told the harness about themselves, once, that must hold in
every project" — a standing preference, a rule, a constraint. It is a
separate store on purpose: an operator fact must not be evicted, scoped or
superseded by project work, and a project fact must never masquerade as an
operator instruction.

Store: one JSONL file, ``operator_memory.jsonl`` in ``DATA_DIR`` (resolved
via :mod:`longrun.util.paths`; ``LONGRUN_OPERATOR_MEMORY_FILE`` overrides
the whole path and ``LONGRUN_DATA_DIR`` the directory — both read at call
time so tests can point the store at a temp directory). Append-only: a
correction is a NEW record whose ``supersedes`` names the old record's id,
and ``active`` is DERIVED (a record is inactive iff some record supersedes
it), never stored — so history and current truth can never disagree.

Record: ``{id, fact, created_at (ISO, UTC), source, supersedes (id|null)}``
plus the derived ``active`` flag on every record this module returns.

ANTI-INJECTION GUARD
--------------------
There is deliberately NO automatic write path. Nothing in this module reads
content (a file, a page, a tool result, another agent's output) and turns
it into a fact: a fact exists only because code — an operator-facing tool
handler or the operator's own action — called :func:`add_fact` /
:func:`correct` explicitly, with a non-empty ``source`` naming where the
fact came from. ``add_fact`` refuses an empty ``source`` (and an empty
``fact``). Content the agent merely READS must never be able to write
itself into the block that future sessions boot with; if a caller wants a
fact stored, the call site is the audit point, not this module's input.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

from longrun.util import paths

ENV_FILE = "LONGRUN_OPERATOR_MEMORY_FILE"
DEFAULT_LIMIT = 20


def store_path():
    """The JSONL store path, resolved at CALL time (tests override env)."""
    env = os.environ.get(ENV_FILE)
    if env and env.strip():
        return os.path.abspath(os.path.expanduser(env.strip()))
    data_dir = os.environ.get("LONGRUN_DATA_DIR")
    base = os.path.abspath(os.path.expanduser(data_dir)) if data_dir else paths.DATA_DIR
    return os.path.join(base, "operator_memory.jsonl")


def _read_all():
    """Every stored record, oldest first; [] when the store does not exist.

    A corrupt line is skipped, never fatal: one bad append must not take
    every operator fact out of the boot prompt.
    """
    try:
        with open(store_path(), "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    out = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("id") and rec.get("fact"):
            out.append(rec)
    return out


def _with_active(records):
    superseded = {r.get("supersedes") for r in records if r.get("supersedes")}
    return [dict(r, active=r.get("id") not in superseded) for r in records]


def add_fact(fact, source, supersedes=None):
    """Append one operator fact and return its record (with ``active``).

    ``source`` is REQUIRED and must be a non-empty string naming the
    provenance (who/what supplied the fact); an empty source raises
    ``ValueError`` — see the module docstring: no anonymous, no automatic
    writes. ``supersedes``, when given, must name an existing record.
    """
    fact = str(fact or "").strip()
    source = str(source or "").strip()
    if not fact:
        raise ValueError("operator fact must be a non-empty string")
    if not source:
        raise ValueError("operator fact requires a non-empty source")
    if supersedes is not None and get(supersedes) is None:
        raise ValueError("supersedes names no existing record: %r" % (supersedes,))
    rec = {
        "id": uuid.uuid4().hex,
        "fact": fact,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "supersedes": supersedes,
    }
    path = store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return dict(rec, active=True)


def list_facts(active_only=True):
    """All records, oldest first; only the active ones by default."""
    records = _with_active(_read_all())
    return [r for r in records if r["active"]] if active_only else records


def get(record_id):
    """One record by id (with derived ``active``), or None."""
    for rec in _with_active(_read_all()):
        if rec.get("id") == record_id:
            return rec
    return None


def correct(record_id, new_fact, source):
    """Replace a fact: append ``new_fact`` superseding ``record_id``.

    The old record stays in history (audit) but is no longer active, so it
    disappears from :func:`list_facts` and :func:`context_block`.
    """
    if get(record_id) is None:
        raise ValueError("no operator fact with id: %r" % (record_id,))
    return add_fact(new_fact, source, supersedes=record_id)


def context_block(limit=DEFAULT_LIMIT):
    """Compact boot-context text for the active facts; "" when there are none.

    Shape (stable, pinned by the acceptance test)::

        Operator memory:
        - <fact>
        - <fact>
    """
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    facts = list_facts(active_only=True)
    if limit > 0:
        facts = facts[-limit:]
    if not facts:
        return ""
    lines = ["Operator memory:"]
    for rec in facts:
        text = " ".join(str(rec.get("fact") or "").split())
        if text:
            lines.append("- " + text)
    return "\n".join(lines) if len(lines) > 1 else ""
