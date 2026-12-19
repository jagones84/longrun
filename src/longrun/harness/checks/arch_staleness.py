#!/usr/bin/env python3
"""Architecture-docs staleness — how far the code has moved past the docs.

The architecture set (``docs/ARCHITECTURE.md`` — which is ALSO the technical
specification, no separate TECHNICAL/SPEC document exists — plus the Archify
diagrams under ``docs/diagrams/``) is updated after SUBSTANTIAL changes, not
at every merge (skill ``architecture-docs``). Until 2026-12-19 nothing
measured the drift: a doc could silently fall hundreds of commits behind.

Every file in the set carries a generation stamp::

    arch-stamp: commit=<short-or-full sha> date=<YYYY-MM-DD>

This checker is the deterministic half, in the harness/checks contract
(pure, doc-in/verdict-out; the CLI adapter is ``scripts/arch_staleness.py``):

- ``audit(doc)`` — doc: {"files": [{"path": ..., "stamp_commit": ...,
  "stamp_date": ...}, ...], "commits_since": {<path>: int|None},
  "threshold": int}. ``commits_since`` is measured by the adapter with
  ``git rev-list --count <stamp>..HEAD`` (None = stamp not an ancestor /
  unknown). A file is STALE when its count exceeds ``threshold``
  (config/docs.yaml, default 20); a missing or unmeasurable stamp is a
  finding of its own, never a silent pass.

REPORT-ONLY: a verdict is evidence, never a block and never an edit.
Pure: inputs never mutated. Never raises.
"""
from __future__ import annotations

FORMAT = "longrun-arch-staleness/1"
DEFAULT_THRESHOLD = 20


def _text(value):
    return str(value).strip() if value is not None else ""


def audit(doc):
    """Verdict per stamped file plus one overall verdict."""
    d = doc or {}
    try:
        threshold = int(d.get("threshold", DEFAULT_THRESHOLD))
    except (TypeError, ValueError):
        threshold = DEFAULT_THRESHOLD
    counts = d.get("commits_since") or {}
    files, stale = [], []
    for entry in d.get("files") or []:
        e = entry or {}
        path = _text(e.get("path"))
        stamp = _text(e.get("stamp_commit"))
        since = counts.get(path)
        if not stamp:
            verdict = "missing-stamp"
        elif since is None:
            verdict = "unknown-distance"
        elif since > threshold:
            verdict = "stale"
            stale.append(path)
        else:
            verdict = "fresh"
        files.append({"path": path, "stamp_commit": stamp,
                      "stamp_date": _text(e.get("stamp_date")),
                      "commits_since": since, "verdict": verdict})
    if not files:
        overall = "no-files"
    elif stale:
        overall = "stale"
    elif any(f["verdict"] != "fresh" for f in files):
        overall = "attention"
    else:
        overall = "fresh"
    return {"format": FORMAT, "threshold": threshold,
            "verdict": overall, "stale": stale, "files": files}
