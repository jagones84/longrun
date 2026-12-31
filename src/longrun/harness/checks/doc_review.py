#!/usr/bin/env python3
"""Doc review — is a document's freshness date HONEST?

The defect this closes (operator, 2026-12-31, measured at HEAD 4dde1b30):
`scripts/arch_inventory.py::restamp_set` rewrote the `arch-stamp: commit=<C>
date=<D>` line of EVERY file in the set — `docs/ARCHITECTURE.md` prose, the
Archify HTML pages, the exported SVG — with today's date and HEAD's commit,
while in that run their content was neither regenerated nor re-read. The date
declared a revision that never happened. A stamp without the review behind it
is a lie the reader cannot detect.

The rule this module decides: a stamp may advance to a NEW commit only when a
REVIEW ENTRY for that file covers it — a row of the review register
(`docs/reviews.jsonl`, one JSON object per line) recording the commit range
that was REALLY examined and what came out of it. Mechanically GENERATED files
(the inventory HTML a generator rewrites from the tree) are exempt: nobody
judges them, so nobody has to.

Pure decision surface (plain data in, verdict out — the `harness/checks`
contract): the CLI adapter `scripts/doc_review.py` and `longrun.core.docreview`
read the config, the register and `git rev-list`, then hand plain data HERE.
This module never reads, writes, or spawns anything.

Input doc::

    {"threshold": int,
     "files": [{"path": str, "stamped": bool, "generated": bool,
                "stamp_commit": str, "stamp_date": str}, ...],
     "commits_since": {<path>: int|None},
     "reviews": {<path>: {"from_commit","to_commit","date","outcome","note"}},
     "register_bad": int}

Verdicts per file::

    generated         a generator owns it — exempt from the entry requirement
    current           a review entry covers the stamp and the drift is <= threshold
    stale             reviewed, but the code moved on by more than the threshold
    never-reviewed    carries a freshness claim with NO review entry behind it
    unreviewed-stamp  the stamp advanced past the newest entry covering it (DEFECT)
    missing-stamp     in the stamped set with no stamp at all
    unknown-distance  covered, but the distance from the code is unmeasurable

Reference: skill `architecture-docs` §Review, docs/ARCHITECTURE.md §Doc review.
"""
from __future__ import annotations

import json

FORMAT = "longrun-doc-review/1"
DEFAULT_THRESHOLD = 10
#: The outcomes an entry may carry. `updated` = the file was rewritten to match
#: the code; `verified` = read against the range and still true; `deferred` =
#: examined and knowingly left to a next round, with the reason in `note`.
OUTCOMES = ("updated", "verified", "deferred")


def _text(value):
    return str(value).strip() if value is not None else ""


def parse_records(text):
    """(records, bad_lines) — one JSON object per line, order preserved.

    A malformed line is reported, never silently dropped: the register is the
    evidence that makes a stamp honest, so an unreadable row is a finding.
    """
    records, bad = [], []
    for n, line in enumerate((text or "").splitlines(), 1):
        s = line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s)
        except ValueError:
            bad.append(n)
            continue
        if isinstance(rec, dict):
            records.append(rec)
        else:
            bad.append(n)
    return records, bad


def latest_review(records, path):
    """The newest entry for `path` (last one wins — the register is append-only)."""
    p = _text(path)
    hit = None
    for rec in records or ():
        if _text(rec.get("file")) == p:
            hit = rec
    return hit


def same_commit(a, b):
    """True when two commit ids name the same commit (either may be short)."""
    x, y = _text(a).lower(), _text(b).lower()
    if not x or not y:
        return False
    return x == y or x.startswith(y) or y.startswith(x)


def stamp_allowed(path, commit, records, generated=False):
    """(allowed, reason) — may `path`'s stamp advance to `commit` this run?

    Fail-closed by construction: without a covering entry the answer is no, so
    the blind restamp of the whole set is impossible — the generator must skip
    the file and SAY so. `generated` files are rewritten from the tree by the
    generator itself, so no human judgement (and no entry) is involved.
    """
    p = _text(path)
    if generated:
        return True, "generated from the tree (no review entry required)"
    rec = latest_review(records, p)
    if not rec:
        return False, "no review entry for %s" % p
    if same_commit(rec.get("to_commit"), commit):
        return True, "review entry %s covers %s" % (_text(rec.get("date")) or "-", commit)
    return False, ("newest review entry for %s covers %s, not %s"
                   % (p, _text(rec.get("to_commit")) or "-", commit))


def _verdict(stamped, generated, stamp, rec, since, threshold):
    if generated:
        return "generated"
    if stamped and not stamp:
        return "missing-stamp"
    if not rec:
        return "never-reviewed"
    if stamped and not same_commit(rec.get("to_commit"), stamp):
        return "unreviewed-stamp"
    if since is None:
        return "unknown-distance"
    if since > threshold:
        return "stale"
    return "current"


def audit(doc):
    """Per-file verdicts plus one overall verdict, over a plain-data doc.

    `unreviewed-stamp` (a freshness claim with no review behind it) outranks
    everything: it is the defect this checker exists for, so the overall
    verdict is `defect` whenever one such file exists — a caller that only
    reads the summary can never mistake it for a fresh set.
    """
    d = doc or {}
    try:
        threshold = int(d.get("threshold", DEFAULT_THRESHOLD))
    except (TypeError, ValueError):
        threshold = DEFAULT_THRESHOLD
    counts = d.get("commits_since") or {}
    reviews = d.get("reviews") or {}
    files, defects, overdue, attention = [], [], [], []
    for entry in d.get("files") or []:
        e = entry or {}
        path = _text(e.get("path"))
        stamped = bool(e.get("stamped"))
        generated = bool(e.get("generated"))
        stamp = _text(e.get("stamp_commit"))
        rec = reviews.get(path) or None
        since = counts.get(path)
        verdict = _verdict(stamped, generated, stamp, rec, since, threshold)
        if verdict == "unreviewed-stamp":
            defects.append(path)
        elif verdict == "stale":
            overdue.append(path)
        elif verdict in ("never-reviewed", "missing-stamp", "unknown-distance"):
            attention.append(path)
        files.append({
            "path": path, "verdict": verdict, "stamped": stamped,
            "generated": generated, "stamp_commit": stamp,
            "stamp_date": _text(e.get("stamp_date")), "commits_since": since,
            "last_review": ({"date": _text(rec.get("date")),
                             "to_commit": _text(rec.get("to_commit")),
                             "outcome": _text(rec.get("outcome")),
                             "note": _text(rec.get("note"))} if rec else None),
        })
    if not files:
        overall = "no-files"
    elif defects:
        overall = "defect"
    elif overdue:
        overall = "stale"
    elif attention or int(d.get("register_bad") or 0):
        overall = "attention"
    else:
        overall = "fresh"
    return {"format": FORMAT, "threshold": threshold, "verdict": overall,
            "defects": defects, "overdue": overdue, "attention": attention,
            "register_bad": int(d.get("register_bad") or 0), "files": files}
