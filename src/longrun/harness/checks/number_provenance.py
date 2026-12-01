#!/usr/bin/env python3
"""Number provenance — a number in a deliverable that no logged source carries.

Source: arXiv:2611.38363, "VeriLoop: Deterministic Evidence Gates and Path-Isolated
Cross-Model Auditing for Autonomous Research". Its Layer-1 finding: artifact-existence
checks verify FILE PRESENCE without inspecting calculation bugs or unlogged statistics,
and a stdlib-only deterministic gate blocks ~71% of defects at $0 cost. This is that
gate's cheapest half: every NUMBER the deliverable STATES must appear in the sources it
cites (the logs/artifacts it was computed from). An unsupported number is exactly the
"unlogged statistic" the paper names — and Longrun's own rule ("a claim needs a number")
makes it the operator's concern.

Pure: text + sources in, the unlogged numbers out. Nothing is fetched or invented.
"""
from __future__ import annotations

import re

FORMAT = "longrun-number-provenance/1"

#: A numeric token: an integer/decimal, optional thousands commas, optional percent.
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?%?")


def _norm(tok):
    """`12,000` / `12.50` / `50%` -> a comparable form (`12000` / `12.5` / `50`)."""
    t = str(tok).strip().rstrip("%").replace(",", "")
    try:
        f = float(t)
    except ValueError:
        return t
    return str(int(f)) if f == int(f) else ("%g" % f)


def numbers(text):
    """Every numeric token in `text`, normalized (commas and % stripped)."""
    return [_norm(tok) for tok in _NUM.findall(str(text or ""))]


def audit(doc):
    """Which numbers in `doc['text']` no string in `doc['sources']` carries.

    `doc`: {"text": <the deliverable>, "sources": [<logged source>, ...]}. A number
    is LOGGED when its normalized form appears as a token in the concatenated
    sources. Returns `{format, verdict, checked, logged, unlogged}`; verdict is
    `clean` when every stated number is logged, else `unlogged`.
    """
    d = doc if isinstance(doc, dict) else {}
    text = str(d.get("text") or "")
    srcs = d.get("sources") or []
    if isinstance(srcs, str):
        srcs = [srcs]
    logged = set()
    for src in srcs:
        logged.update(numbers(src))
    stated = numbers(text)
    unlogged = sorted({n for n in stated if n not in logged})
    return {"format": FORMAT, "verdict": "clean" if not unlogged else "unlogged",
            "checked": len(set(stated)),
            "logged": len({n for n in stated if n in logged}),
            "unlogged": unlogged}
