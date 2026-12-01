#!/usr/bin/env python3
"""Must-say guard — a stored memory/preference must not SILENTLY drop a critical item.

Source: arXiv:2611.22697, "Remembered as Brief: Stored Preferences Silently Remove
Decision-Critical Information". Its finding: a preference stored once is applied to
later questions the user never had in mind, and "an answer with a warning removed can
be TRUE in every sentence, so fact-checks pass it" — the user never sees what was left
out. Its remedy: fix the must-say points BEFORE applying the profile, and when the
answer is shortened, SAY so.

Longrun injects retrieved memories into the turn (`model/context_engine.build`). This
is the deterministic guard for that path: given the must-say points and the answer the
memory-conditioned turn actually produced, name every must-say point that DISAPPEARED
and was not announced. An unannounced drop is the silent omission the paper measures.

Pure: the must-say points + the two answers in, the unannounced drops out.
"""
from __future__ import annotations

import re

FORMAT = "longrun-must-say/1"

#: A sentence in the conditioned answer that ADMITS a shortening / omission.
_ANNOUNCE = re.compile(
    r"(?i)\b(omitted|left out|shorten|shortened|condensed|skipped|"
    r"did not include|not included|brief(ly)? only|summari[sz]ed away|"
    r"per your (preference|request) (for brevity|to be brief))\b")

#: Markers that a must-say ITEM is decision-critical when auto-extracting from text.
_CRITICAL = re.compile(
    r"(?i)\b(warning|risk|caution|danger|never|must|do not|don't|avoid|"
    r"allergy|allergic|contraindicat|side effect|fatal|deadline|legal|"
    r"tax|interest rate|overdose|do not exceed|safe(ty)? limit)\b")

_WORD = re.compile(r"[a-z0-9]+")


def _norm(text):
    return " ".join(_WORD.findall(str(text or "").lower()))


def _key(text, words=8):
    return " ".join(_norm(text).split()[:words])


def _split_sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(text or ""))
            if len(s.strip()) >= 20]


def _must_say(doc, baseline):
    """The critical items to guard: the explicit list, else markers from the baseline."""
    given = doc.get("must_say")
    if isinstance(given, list):
        return [str(x).strip() for x in given if str(x).strip()]
    return [s for s in _split_sentences(baseline) if _CRITICAL.search(s)]


def audit(doc):
    """Which must-say points the conditioned answer dropped WITHOUT announcing it.

    `doc`: {"baseline": <answer without memory>, "conditioned": <answer with memory>,
    "must_say": [<critical item>, ...]}. With no `must_say`, the critical items are
    those baseline sentences carrying a decision-critical marker. An item is a SILENT
    OMISSION when its key is absent from the conditioned answer AND that answer
    carries no announcement sentence. Returns
    `{format, verdict, checked, kept, silent_omissions, announced}`; verdict
    `silent-omission` when any critical item vanished unannounced, else `clean`.
    """
    d = doc if isinstance(doc, dict) else {}
    baseline = str(d.get("baseline") or "")
    conditioned = str(d.get("conditioned") or "")
    cond_key = _norm(conditioned)
    announced = bool(_ANNOUNCE.search(conditioned))
    items = _must_say(d, baseline)
    kept, silent = 0, []
    for item in items:
        key = _key(item)
        if key and key in cond_key:
            kept += 1
        elif not announced:
            silent.append(item[:200])
    return {"format": FORMAT,
            "verdict": "silent-omission" if silent else "clean",
            "checked": len(items), "kept": kept,
            "silent_omissions": silent, "announced": announced}
