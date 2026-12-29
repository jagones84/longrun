"""REMAINS loop — optional, cross-turn continuation from the agent's own closing block.

Operator, 2026-12-29: an OPTIONAL modality. A closing answer ends with a
``**REMAINS**`` block (open items or ``nothing``) — see the reply format the
``Operating discipline`` prompt pins. When this loop is ON and that block is NOT
empty, the harness starts ONE new turn on the SAME session carrying those open
points, and repeats until REMAINS reads ``nothing`` or the cap is reached. Off by
default: a normal turn never spawns an extra turn from its own closing text.

This is the CROSS-turn sibling of ``plan/turn_verify.py`` (an independent model
bounces an incomplete turn WITHIN the same turn). Here the agent's own REMAINS
list drives one detached turn at a time, bounded by ``remains_max_rounds``.

Config lives in the SAME ``turn_verify`` section (``config/tools.yaml`` →
Settings ▸ Models), so there is ONE home for the verifier and the loop:

    turn_verify:
      remains_loop: false        # keep re-opening turns until REMAINS is empty
      remains_max_rounds: 3      # anti-loop cap: extra turns per session chain

The per-session round counter is the only state (``util/fswrite`` JSON under
``paths.REMAINS_DIR``), reset as soon as a turn closes with an empty REMAINS.
"""

import os
import re

from longrun.util import fswrite, paths

#: Recognised "no open work" tokens (case-insensitive, punctuation-insensitive).
_EMPTY_WORDS = frozenset(("nothing", "none", "n/a", "na", "niente"))

#: A REAL closing-block heading, not a prose mention of the word. The line must
#: start (after optional whitespace / markdown bullet / '#') with REMAINS --
#: optionally wrapped in ``**`` -- and the word must be followed by ``**``,
#: ``:`` or end-of-line. A sentence such as "verdict -> DONE / VERIFIED /
#: REMAINS, plus a feedback block" therefore does NOT open a block.
_HEADING_RE = re.compile(
    r"^\s*(?:[-*\u2022]\s*)?#{0,6}\s*(?:\*\*)?REMAINS(?:\*\*|:|\s*$)", re.I)


def _int(value, default):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def config():
    """Effective loop config read from the ``turn_verify`` section.

    ``remains_loop`` (bool, default False) and ``remains_max_rounds`` (int,
    default 3) are read through ``turn_verify.config()`` so the section has ONE
    reader and the YAML over the defaults is merged exactly once.
    """
    try:
        from longrun.plan import turn_verify
        cfg = turn_verify.config()
    except Exception:  # noqa: BLE001 — a config hiccup must not break a turn
        cfg = {}
    return {"enabled": bool(cfg.get("remains_loop", False)),
            "max_rounds": _int(cfg.get("remains_max_rounds"), 3)}


def _clean(token):
    return token.strip().strip("*").strip().strip(":").strip()


def _heading_value(line):
    """The text the ``REMAINS`` heading carries INLINE, minus the instruction echo.

    The reply format pin tells the model the heading is ``**REMAINS** (open items
    or `nothing`)``. Models often echo that parenthetical verbatim, so a bare
    strip of the heading leaves ``(open items or `nothing`)`` looking like one
    open item. Drop parenthetical groups from the HEADING line only (a real open
    item lives on its own bullet line), then an empty/`nothing` remainder means
    "no inline item".
    """
    raw = _clean(re.sub(r"(?is)^.*?\bREMAINS\b", "", line))
    return _clean(re.sub(r"\([^)]*\)", " ", raw))


def _is_empty_body(body):
    first = re.split(r"[.;\u2014]", body, maxsplit=1)[0]
    return first.strip().lower().strip("` .!") in _EMPTY_WORDS


def parse_remains(text):
    """The open items listed in the answer's ``**REMAINS**`` block.

    An empty list means the turn declared nothing open (no block, an empty
    block, or the single word ``nothing``). Bullet/number prefixes are stripped;
    a following ALL-CAPS bold heading ends the block.
    """
    if not text:
        return []
    lines = str(text).splitlines()
    start = None
    for i, line in enumerate(lines):
        if _HEADING_RE.search(line):
            start = i
            break
    if start is None:
        return []
    block = [_heading_value(lines[start])] + lines[start + 1:]
    items = []
    for raw in block:
        stripped = raw.strip()
        if re.match(r"^\*{2}[A-Z][A-Z /]{2,}\*{2}", stripped) or re.match(r"^#{1,6}\s", stripped):
            break  # a following heading (bold ALL-CAPS or any ATX) closes the block
        body = _clean(re.sub(r"^[-*\u2022\d]+[.)]?\s*", "", stripped))
        if not body:
            continue
        if _is_empty_body(body):
            continue
        items.append(body[:400])
    return items


def message(items):
    """The operator-style message that re-opens the session on the open points."""
    return ("The previous turn closed with these items still OPEN (its own REMAINS "
            "block). Continue working on them; when nothing remains, report it in "
            "REMAINS as nothing.\n- " + "\n- ".join(items[:8])[:1500])


def _store(session_id):
    return os.path.join(paths.REMAINS_DIR, fswrite.safe_id(session_id) + ".json")


def rounds(session_id):
    """Extra turns this session's REMAINS chain has already spent."""
    rec = fswrite.read_json(_store(session_id), {}) or {}
    return _int(rec.get("rounds"), 0)


def bump(session_id):
    """Charge ONE extra turn to the session's chain; returns the new count."""
    used = rounds(session_id) + 1
    fswrite.write_json(_store(session_id), {"rounds": used})
    return used


def reset(session_id):
    """Clear the chain: the last turn declared REMAINS ``nothing``."""
    try:
        os.remove(_store(session_id))
    except OSError:
        pass


def decide(session_id, answer_text, cfg=None):
    """Whether the closing answer must start ONE more turn, and why.

    Pure with respect to WRITES: it reads the counter but never moves it — the
    caller charges a round with ``bump`` only once a turn really started, and
    clears the chain with ``reset`` when REMAINS is empty. ``cfg`` defaults to
    the effective config, so a caller (or a test) can pass a fixed one — the
    same seam ``turn_verify.verify_turn(cfg=...)`` uses.
    """
    items = parse_remains(answer_text)
    if not items:
        return {"continue": False, "reason": "remains_empty", "items": []}
    cfg = cfg or config()
    if not cfg["enabled"]:
        return {"continue": False, "reason": "disabled", "items": items}
    used = rounds(session_id)
    if used >= cfg["max_rounds"]:
        return {"continue": False, "reason": "remains_max_rounds", "items": items,
                "rounds": used, "max_rounds": cfg["max_rounds"]}
    return {"continue": True, "reason": "remains_open", "items": items,
            "rounds": used + 1, "max_rounds": cfg["max_rounds"],
            "message": message(items)}
