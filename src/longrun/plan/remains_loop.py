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

2026-12-30 (operator): the loop must CONVERGE. A closing REMAINS block lists
PROSE, and prose is not open work — measured live (session ed002625fb17) the
harness re-opened a turn on an item whose cited branch was already merged into
HEAD, and on a trailing ``STATUS: DONE`` line the parser read as an item. Before
ANY re-open each item is checked against REALITY (``resolve_items``): a cited
commit/branch already an ancestor of HEAD, a register entry already FIXED/
CLOSED, or an item that is explicitly NOT this agent's action is dropped. When
nothing genuinely open is left the loop STOPS (``remains_resolved``) and the
turn closes normally. The resolver may only ever drop what it PROVED done —
anything it cannot prove stays open.

Config lives in the SAME ``turn_verify`` section (``config/tools.yaml`` →
Settings ▸ Models), so there is ONE home for the verifier and the loop:

    turn_verify:
      remains_loop: false        # keep re-opening turns until REMAINS is empty
      remains_max_rounds: 3      # anti-loop cap: extra turns per session chain

The per-session round counter is the only state (``util/fswrite`` JSON under
``paths.REMAINS_DIR``); the CALLER clears it when a turn closes with an empty
REMAINS and when a real request begins a fresh task, so ``remains_max_rounds``
bounds CONSECUTIVE auto-continuation turns of ONE task, never a lifetime total.
"""

import os
import re
import subprocess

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

#: Opening of the harness message that re-opens a turn on the open items. ONE
#: home for the string: `message()` builds from it, and `is_continuation_message`
#: recognises it. The agent's EVIDENCE GATE (a continuation turn inherits the
#: task's evidence) and httpapi's per-task round reset BOTH read the same mark —
#: they never re-spell the sentence.
CONTINUATION_PREFIX = ("The previous turn closed with these items still OPEN "
                       "(its own REMAINS block).")

#: 2026-01-01: this re-open message is authored by the HARNESS, never by the
#: operator. It used to be injected as a bare `role:"user"` turn with no mark,
#: so the WebUI painted the operator's own bubble ("YOU") over words he never
#: typed. The sender is named in the CONTENT via the ONE harness template
#: (`util.provenance.HARNESS_ENVELOPE`), and the mark keeps the SPA rendering a
#: notice instead of a YOU bubble.
CONTINUATION_SENDER = "remains"


def is_continuation_message(text):
    """True when `text` is the harness's own REMAINS re-open message (never raises)."""
    try:
        _body = str(text or "").strip()
        try:
            from longrun.util import provenance as _prov
            _body = _prov.strip_sender(_body).lstrip()
        except Exception:  # noqa: BLE001 — an unreadable codec keeps the raw text
            pass
        return _body.startswith(CONTINUATION_PREFIX)
    except Exception:  # noqa: BLE001 — a bytes/None input is simply not the mark
        return False


def has_block(text):
    """True when `text` carries a REAL closing ``REMAINS`` heading (never raises).

    ``parse_remains`` answers ``[]`` both for a block that reads ``nothing`` and
    for an answer with NO block at all, so a caller cannot tell "declared
    nothing" from "forgot to close" with it alone. This is that ONE distinction,
    built on the same ``_HEADING_RE`` — the heading has ONE home, never a second
    spelling.
    """
    try:
        return any(_HEADING_RE.search(line) for line in str(text or "").splitlines())
    except Exception:  # noqa: BLE001 — an unreadable text is simply no block
        return False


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
            # 2026-12-30 (measured, session ed002625fb17): a block reading
            # "REMAINS / - nothing" followed by a plain "STATUS: DONE" line had
            # that trailing status line read as an item, and the turn was re-opened
            # on it. An empty word DECLARES nothing open, so it ENDS the block —
            # whatever follows is prose (a status line), never an open item.
            break
        items.append(body[:400])
    return items


def message(items):
    """The message that re-opens the session on the open points (see the mark)."""
    body = (CONTINUATION_PREFIX + " Continue working on them; when nothing remains, "
            "report it in REMAINS as nothing.\n- " + "\n- ".join(items[:8])[:1500])
    # 2026-01-01: the model must READ who wrote this turn (the harness, never the
    # operator). ONE harness template (`util.provenance.HARNESS_ENVELOPE`).
    try:
        from longrun.util import provenance as _prov
        return _prov.HARNESS_ENVELOPE % CONTINUATION_SENDER + body
    except Exception:  # noqa: BLE001 — the unprefixed mark still reads as a continuation
        return body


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


#: A register id (the autodebug entry `20261229-1855`).
_REG_ID_RE = re.compile(r"\b\d{8}-\d{4}\b")
#: A branch-ish citation (a token carrying at least one `/`): `evo/some-branch`.
_BRANCH_RE = re.compile(r"\b[\w.-]+(?:/[\w.-]+)+\b")
#: A commit-ish citation (7-40 lowercase hex), checked outside ids and branches.
_HEX_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
#: An item that is explicitly NOT this agent's action — a third party's call, a
#: wait on an external event, or a declared no-op. An auto-continue turn cannot
#: advance it, so it must never re-open one.
_DEFERRED_RE = re.compile(
    r"\bis\s+[\w.-]+'s\s+(?:call|decision|job)\b"
    r"|\boperator'?s?\s+(?:call|decision|approval)\b"
    r"|\bwaiting\s+(?:for|on)\b|\bblocked\s+(?:on|by|until)\b|\bawaits?\b"
    r"|\bnot\s+(?:mine|ours|my\s+job|our\s+job|this\s+agent'?s)\b"
    r"|\bno\s+action\s+(?:required|needed|taken)\b|\bfuture\s+turn\b", re.I)

#: Status markers that CLOSE a register entry (name suffix and frontmatter value).
_CLOSED_MARK = ("--fixed", "--obsolete", "--closed", "--done")
_CLOSED_WORDS = frozenset(("fixed", "closed", "done", "obsolete", "resolved"))


def _register_dir():
    """The autodebug register root (one file per problem), or "" when unknown."""
    try:
        return os.path.join(str(paths.HOME_DIR), "autodebug")
    except Exception:  # noqa: BLE001
        return ""


def _register_closed(reg_id, register_dir=None):
    """True when the register entry labelled `reg_id` is closed/fixed.

    Entries are one markdown file per problem whose STATUS lives in the file NAME
    (`…--FIXED-<date>.md` / `…--OBSOLETE-<date>.md`) and in the `status:` front
    matter. A missing entry proves NOTHING and returns False, so an item is only
    dropped on a positive "already closed".
    """
    try:
        root = register_dir or _register_dir()
        if not root or not os.path.isdir(root):
            return False
        for name in os.listdir(root):
            if reg_id not in name:
                continue
            low = name.lower()
            if any(m in low for m in _CLOSED_MARK):
                return True
            try:
                with open(os.path.join(root, name), encoding="utf-8",
                          errors="replace") as fh:
                    body = fh.read(4000)
            except OSError:
                continue
            m = re.search(r"^\s*status\s*:\s*(\S+)", body, re.I | re.M)
            if m and m.group(1).lower().strip("*,.") in _CLOSED_WORDS:
                return True
        return False
    except Exception:  # noqa: BLE001 — a register read must never break a turn
        return False


def _ancestor_state(tok, repo_root=None):
    """Whether `tok` is an ancestor of HEAD: ``"yes"`` / ``"no"`` / ``"invalid"``.

    ``git merge-base --is-ancestor <tok> HEAD`` exits 0 (ancestor), 1 (a real
    commit/branch that is NOT an ancestor) or 128 (not a valid object at all).
    The three-way answer is what lets the resolver treat a FILE PATH cited in an
    item as "not a citation" (skip) instead of a failure — while a real, valid
    branch/commit that is not yet merged still keeps the item OPEN. Any other
    failure (git missing, no repo) is ``"invalid"``: never "resolved".
    """
    try:
        proc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", str(tok), "HEAD"],
            cwd=(repo_root or paths.REPO_ROOT), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=10)
    except Exception:  # noqa: BLE001 — no git is "not proven", never "resolved"
        return "invalid"
    if proc.returncode == 0:
        return "yes"
    if proc.returncode == 1:
        return "no"
    return "invalid"


def _clause_resolved(clause, repo_root, register_dir, capability=None):
    """The reason a clause is provably done, or None when it is not (or unknown)."""
    try:
        if _DEFERRED_RE.search(clause):
            return "not_this_agent"
        rest = _REG_ID_RE.sub(" ", clause)
        cites = 0
        for reg in set(_REG_ID_RE.findall(clause)):
            cites += 1
            if not _register_closed(reg, register_dir):
                return None
        for tok in (set(_BRANCH_RE.findall(rest))
                    | set(_HEX_RE.findall(_BRANCH_RE.sub(" ", rest)))):
            state = _ancestor_state(tok, repo_root)
            if state == "invalid":
                continue        # a file path or a stray token is not a citation
            cites += 1
            if state != "yes":
                return None     # a real, still-unmerged branch/commit
        if cites:
            return "cited_done"
        # 2026-12-31 (merit): an item that asks for a capability the harness ALREADY
        # reports present is MOOT — re-opening would be busywork, not work.
        if capability is not None:
            return capability(clause)
        return None
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# 2026-12-31 (mandate G): the 2026-12-30 convergence rule — "verify each rest
# against REALITY before reopening" — EXTENDED to (a) the NATURE of the session
# and (b) the MERIT of the item.
#
# Live (session 65a6279356d1, OBSPROBE, 19:39): a probe session born from another
# mandate's live test closed a turn with a REMAINS block ("routing.vision…") and
# the loop RE-OPENED it, driving a turn that set out to pin a vision model — while
# the configured model (deepseek-flash) is ALREADY `vision: true` in the local
# provider catalogue. Pointless work the operator had to stop by hand. Two rules:
#   G1 a probe/test session is NEVER reopened — its rests close as OBSOLETE;
#   G2 a rest that asks for a capability the catalogue already provides is MOOT
#      and is discarded WITH A RECORDED REASON, never executed.
# ---------------------------------------------------------------------------

#: A session that is a PROBE / live TEST, not real work (G1). Matched against the
#: session NAME and its FIRST user message, case-insensitively.
_PROBE_RE = re.compile(r"\bobsprobe\b|\blivetest\b|\blive[\s_-]?test\b"
                       r"|\bprobe[\s_-]?session\b|\btest[\s_-]?session\b", re.I)

#: A clause that ASKS FOR a vision capability (G2), plus the context words that
#: mark it as a configuration request (so a plain "vision is broken" report is
#: NOT silently mooted).
_VISION_ASK_RE = re.compile(
    r"\b(vision|multimodal|screenshot|image[_ ]?caption|image[_ ]?input"
    r"|describe\s+images?|read\s+images?|see\s+images?)\b", re.I)
_CAP_CONTEXT_RE = re.compile(
    r"\b(pin|configure|set\s+up|setup|add|enable|install|make|switch|register|wire"
    r"|attach|capab\w*|role|route\w*|model)\b", re.I)


def is_probe_session(name=None, first_message=None):
    """True when the session name / first message marks a PROBE or live TEST (G1)."""
    for text in (name, first_message):
        try:
            if text and _PROBE_RE.search(str(text)):
                return True
        except Exception:  # noqa: BLE001 — an unreadable field is not a probe mark
            continue
    return False


def _catalog_vision_refs():
    """Model ids the LOCAL provider catalogue flags `vision: true` (offline)."""
    out = set()
    try:
        from longrun.model import providers as _p
        cfg = _p.load() or {}
        for prov in (cfg.get("providers") or {}).values():
            for m in (prov.get("models") or []):
                if isinstance(m, dict) and m.get("vision"):
                    mid = str(m.get("id") or "").strip()
                    if mid:
                        out.add(mid)
                        out.add(mid.rsplit("/", 1)[-1])
    except Exception:  # noqa: BLE001 — an unreadable catalogue proves nothing
        return out
    return out


def _vision_present():
    """True when the harness ALREADY has a vision-capable model (G2, offline)."""
    refs = _catalog_vision_refs()
    if not refs:
        return False
    try:
        from longrun.model import providers as _p
        cur = str(_p.default_ref() or "").strip()
    except Exception:  # noqa: BLE001
        cur = ""
    if cur and (cur in refs or cur.rsplit(":", 1)[-1] in refs):
        return True
    # No resolved default: any catalogue vision model still proves the capability
    # is present in the installation.
    return True


def capability_moot(clause):
    """A MOOT reason for a capability the catalogue already provides, else None (G2).

    Bounded on purpose: only a VISION request with configuration context, and only
    when a vision-capable model is already in the LOCAL catalogue. A report that
    vision is BROKEN has no configuration verb and is left OPEN (never mooted).
    """
    try:
        text = str(clause or "")
        if _VISION_ASK_RE.search(text) and _CAP_CONTEXT_RE.search(text) and _vision_present():
            return "moot_capability_present:vision"
    except Exception:  # noqa: BLE001
        return None
    return None



def resolve_items(items, repo_root=None, register_dir=None, capability=None):
    """Split REMAINS items into ``(really_open, resolved)``.

    An item is dropped ONLY when EVERY clause of it is proven done: it cites a
    commit/branch already an ancestor of HEAD, a register entry that is FIXED/
    CLOSED, it is explicitly NOT this agent's action, or (2026-12-31, merit) it
    asks for a capability the catalogue ALREADY provides (``capability`` probe).
    Anything the resolver cannot prove stays open — it may never silently drop
    unverified work. The resolved entries carry the WHY so the caller can report
    them to the operator.
    """
    open_items, resolved = [], []
    for item in (items or []):
        clauses = [c.strip() for c in re.split(r"[;\n]+", str(item or "")) if c.strip()]
        if not clauses:
            continue
        whys = [_clause_resolved(c, repo_root, register_dir, capability)
                for c in clauses]
        if all(whys):
            resolved.append({"item": str(item), "why": sorted(set(whys))})
        else:
            open_items.append(item)
    return open_items, resolved


def decide(session_id, answer_text, cfg=None, repo_root=None, register_dir=None,
           probe=False, capability="default"):
    """Whether the closing answer must start ONE more turn, and why.

    Pure with respect to WRITES: it reads the counter but never moves it — the
    caller charges a round with ``bump`` only once a turn really started, and
    clears the chain with ``reset`` when REMAINS is empty. ``cfg`` defaults to
    the effective config, so a caller (or a test) can pass a fixed one — the
    same seam ``turn_verify.verify_turn(cfg=...)`` uses.

    A non-empty REMAINS block is NOT enough. 2026-12-30: each item is checked
    against reality (``resolve_items``) — a cited item already done is dropped.
    2026-12-31 (mandate G), two gates BEFORE any re-open:
      * ``probe=True``: the session is a PROBE / live TEST — its rests are
        OBSOLETE, never work, so the loop stops (``probe_session``).
      * ``capability``: the merit probe (default ``capability_moot``) drops an
        item that asks for a capability the catalogue ALREADY provides — MOOT,
        discarded with a recorded reason, never executed.
    If nothing genuinely open is left, the loop STOPS (``remains_resolved``) and
    the turn closes normally instead of re-opening a turn on completed or moot work.
    """
    items = parse_remains(answer_text)
    if not items:
        return {"continue": False, "reason": "remains_empty", "items": []}
    # G1: a probe/test session is NEVER reopened — its rests close as OBSOLETE.
    # This gate is checked BEFORE the enabled check so a probe session is always
    # reported as obsolete, whether or not the loop is on.
    if probe:
        return {"continue": False, "reason": "probe_session", "closed": "obsolete",
                "items": [],
                "resolved": [{"item": str(i), "why": ["probe_session"]} for i in items]}
    cfg = cfg or config()
    if not cfg["enabled"]:
        return {"continue": False, "reason": "disabled", "items": items}
    if capability == "default":
        capability = capability_moot
    open_items, resolved = resolve_items(items, repo_root=repo_root,
                                         register_dir=register_dir,
                                         capability=capability)
    if not open_items:
        return {"continue": False, "reason": "remains_resolved", "items": [],
                "resolved": resolved}
    used = rounds(session_id)
    if used >= cfg["max_rounds"]:
        return {"continue": False, "reason": "remains_max_rounds", "items": open_items,
                "rounds": used, "max_rounds": cfg["max_rounds"], "resolved": resolved}
    return {"continue": True, "reason": "remains_open", "items": open_items,
            "resolved": resolved, "rounds": used + 1, "max_rounds": cfg["max_rounds"],
            "message": message(open_items)}
