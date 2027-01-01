"""Round 197: the stable prompt prefix is a contract — prove it did not move.

Sources: Developers Digest, "Agent Memory Architectures (2027)" — in 2027 working
memory is primarily a *prefix-stability* problem: keep stable instructions and
retrieved context at the top so a provider or local prefix cache stays warm
across multi-turn tool loops; Awesome Harness Engineering — Perplexity Frontier
Research (2026-12-17) treats prefix-cache stability as a *tool-interface
contract* (poll cadence chosen so a multi-minute command keeps the provider's
5-minute cache warm). A harness that mutates its own prefix pays a full re-read
every turn.

Longrun already *orders* for it (`model/prompt.py` "CACHE-SAFE ORDERING";
`context_engine.py` keeps volatile text last) and `context_cost.py` *prices*
cached vs uncached input — but nothing asserts that the stable half is
byte-stable between turns, and nothing detects a cache bust (a mutation that
lands INSIDE the stable half instead of being pushed to the volatile tail).

This checker is that assertion. It compares consecutive turns, each a list of
segments tagged `stable` or `volatile`, and returns a verdict:

  * `stable`   — the stable prefix is byte-identical;
  * `appended` — the prefix only GREW at its tail: the cache stays warm;
  * `moved`    — a byte inside the stable half changed: the warm suffix is a
                 cache bust, named down to the segment.

A segment tagged neither `stable` nor `volatile` is invisible to the stable
prefix, so a change to it would read as a false `stable`: such kinds are surfaced
in `unknown_kinds` instead of being dropped silently, and `verified` is False —
`cache_safe` then reports only the OBSERVED move, not a certified one.

Pure: dicts in, verdict out — no clock, no store, no network, no app imports.

FORMAT: longrun-prefix-stability/1
"""

FORMAT = "longrun-prefix-stability/1"

STABLE = "stable"
VOLATILE = "volatile"
CACHE_SAFE = ("stable", "appended")


def _txt(value):
    return str(value or "").strip()


def _text(segment):
    return str((segment or {}).get("text") or "")


def _kind(segment):
    """A segment's kind, normalised: `Stable`/`STABLE` are the same tag."""
    return _txt((segment or {}).get("kind")).lower()


def segments(turn, kind=None):
    """The segments of one turn, in order; `kind` filters `stable`/`volatile`.

    The filter argument is normalised the SAME way as a segment's tag, so
    ``segments(turn, "STABLE")`` and ``segments(turn, "stable")`` agree.
    """
    want = _txt(kind).lower()
    rows = []
    for segment in (turn or {}).get("segments") or []:
        if not isinstance(segment, dict):
            continue
        if want and _kind(segment) != want:
            continue
        rows.append(segment)
    return rows


def unknown_kinds(turn):
    """The segment kinds a turn carries that are neither `stable` nor `volatile`.

    A segment tagged anything else is invisible to the stable prefix, so a change
    to it reads as a false `stable`. Surface the unknown kinds instead of dropping
    them silently (2027-01-01 review).
    """
    seen = set()
    for segment in (turn or {}).get("segments") or []:
        if not isinstance(segment, dict):
            continue
        kind = _kind(segment)
        if kind and kind not in (STABLE, VOLATILE):
            seen.add(kind)
    return sorted(seen)


def stable_prefix(turn):
    """The concatenated text of the stable segments, in order.

    Assumes the cache-safe ordering the field prescribes and Longrun already
    uses: the stable half first, the volatile tail last.
    """
    return "".join(_text(segment) for segment in segments(turn, STABLE))


def misordered(turn):
    """The first volatile segment that still has a stable segment AFTER it, or None.

    The cache-safe contract puts the stable half first and the volatile tail
    last. A volatile segment followed by a stable one reorders the real prompt
    even when the concatenated stable text is unchanged — the cache sees a bust
    the flat concatenation cannot. A volatile segment at the very tail is fine.
    """
    pending = None
    for segment in (turn or {}).get("segments") or []:
        if not isinstance(segment, dict):
            continue
        kind = _kind(segment)
        if kind == VOLATILE and pending is None:
            pending = _txt(segment.get("name")) or "volatile"
        elif kind == STABLE and pending is not None:
            return pending
    return None


def _common(a, b):
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def _first_change(previous, current):
    """Name the first stable segment that differs between two turns."""
    prev = [(_txt(s.get("name")), _text(s)) for s in segments(previous, STABLE)]
    cur = [(_txt(s.get("name")), _text(s)) for s in segments(current, STABLE)]
    for i in range(min(len(prev), len(cur))):
        if prev[i] != cur[i]:
            return prev[i][0] or cur[i][0] or "#%d" % i
    if len(cur) > len(prev):
        return cur[len(prev)][0] or "#%d" % len(prev)
    if len(prev) > len(cur):
        return prev[len(cur)][0] or "#%d" % len(cur)
    return None


def divergence(previous, current):
    """Compare two consecutive turns' stable halves; classify and price the move."""
    a = stable_prefix(previous)
    b = stable_prefix(current)
    keep = _common(a, b)
    displaced = misordered(previous) or misordered(current)
    if displaced:
        action = "moved"          # a volatile segment sits inside the stable half
    elif a == b:
        action = "stable"
    elif len(a) <= len(b) and b.startswith(a):
        action = "appended"
    else:
        action = "moved"
    # A segment NAME change with identical text keeps the prefix byte-stable, so
    # the verdict is `stable` and there is no bust to name (2027-01-01 review).
    changed = displaced or (_first_change(previous, current)
                            if action != "stable" else None)
    unknown = sorted(set(unknown_kinds(previous)) | set(unknown_kinds(current)))
    return {"format": FORMAT, "action": action, "preserved": a == b and not displaced,
            "cache_safe": action in CACHE_SAFE,
            "common_prefix_chars": keep, "warm_chars": keep,
            "previous_chars": len(a), "current_chars": len(b),
            "reread_chars": max(0, len(b) - keep),
            "first_divergence": None if a == b else keep,
            "first_changed_segment": changed,
            "misordered_segment": displaced,
            "unknown_kinds": unknown,
            # `verified` is False when a segment kind was unknown: some text was
            # invisible to the check, so `cache_safe` is provisional (2027-01-01 review).
            "verified": not unknown}


def track(turns):
    """Assert stability across a whole conversation, turn by turn."""
    turns = [t for t in (turns or []) if isinstance(t, dict)]
    pairs, breaks, reread, unknown = [], [], 0, set()
    for turn in turns:
        unknown.update(unknown_kinds(turn))
    for i in range(1, len(turns)):
        d = divergence(turns[i - 1], turns[i])
        pairs.append({"turn": i, "action": d["action"],
                      "reread_chars": d["reread_chars"],
                      "first_changed_segment": d["first_changed_segment"]})
        if d["action"] == "moved":
            breaks.append({"turn": i, "segment": d["first_changed_segment"],
                           "at": d["first_divergence"],
                           "reread_chars": d["reread_chars"]})
        reread += d["reread_chars"]
    return {"format": FORMAT, "turns": len(turns), "pairs": pairs, "breaks": breaks,
            "first_break": breaks[0]["turn"] if breaks else None,
            "reread_chars": reread, "cache_safe": not breaks,
            "unknown_kinds": sorted(unknown),
            # False when any turn carried an unknown kind: the run-level
            # `cache_safe` then covers only the OBSERVED segments (2027-01-01 review).
            "verified": not unknown}


def advise(profile):
    """A run of turns: how often the prefix moved and where to push the change."""
    profile = profile or {}
    report = track(profile.get("turns") or [])
    codes = {}
    for pair in report["pairs"]:
        codes[pair["action"]] = codes.get(pair["action"], 0) + 1
    report["codes"] = codes
    report["verdict"] = ("the stable prefix never moved: the cache stays warm"
                         if report["cache_safe"] else
                         "%d cache-busting move(s) inside the stable half; keep it "
                         "byte-stable or push the change into the volatile tail"
                         % len(report["breaks"]))
    if not report["verified"]:
        report["verdict"] += (" — provisional: %s segment kind(s) are unknown to the "
                              "check, so some text was not observed"
                              % ", ".join(report["unknown_kinds"]))
    report["write_policy"] = ("stable instructions and retrieved context stay at the "
                              "top, byte for byte; volatile text (turn, tool result, "
                              "timestamp) goes last")
    return report
