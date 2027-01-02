#!/usr/bin/env python3
"""REMAINS reconciliation — the turn's harness-observed failures cannot be lost.

Operator mandate, 2026-12-31. The REMAINS loop (`plan/remains_loop.py`) parses the
agent's FREE-TEXT closing block; the autodebug feedback likewise depends on the
agent writing its own notes. When the model forgets the ``**REMAINS**`` heading,
writes it in a shape the parser misses, or simply omits a failure it hit, the
harness sees "nothing" and the self-repair loop silently loses that turn's
failures.

The harness, however, ALREADY knows the turn's tool failures deterministically:
every tool result is journaled (`util/runjournal.py`, the ``tool.result`` /
``tool.blocked`` / ``tool.result.failed`` kinds carry ``ok=false``). This module
is the reconciliation between that deterministic record and the agent's own
closing words:

  * ``observed_failures(records)``  — the failed tool rows of a journal slice.
  * ``reconcile(answer_text, failures)`` — which of them the closing block already
    names (``reflected``) and which it does NOT (``missing``), plus the REMAINS
    items the loop must consume so a forgetful close loses nothing, and whether
    the closing block was MISSING while failures occurred (the loop's blind spot).

Pure: dicts/lists in, a verdict out; the journal read is the ONE thin file seam
(`turn_failures`), fail-open, exactly as `remains_loop` reads its own store.
"""
from __future__ import annotations

import logging
import re

from longrun.util import runjournal

_log = logging.getLogger(__name__)

#: Characters git allows INSIDE a branch name. The reflection boundary must
#: exclude the WHOLE class, not only [\w/-]: `evo/foo.bar` or `evo/foo+1` would
#: otherwise read as naming `evo/foo` (evolve.review 2027-01-01).
_BRANCH_CHARS = r"A-Za-z0-9._/+@-"
_TOKEN_RE_CACHE: dict = {}


def _branch_token_re(name):
    """The compiled token-boundary pattern for `name` (cached, precompiled)."""
    pat = _TOKEN_RE_CACHE.get(name)
    if pat is None:
        pat = re.compile(r"(?<![%s])%s(?![%s])"
                         % (_BRANCH_CHARS, re.escape(name), _BRANCH_CHARS))
        if len(_TOKEN_RE_CACHE) < 256:
            _TOKEN_RE_CACHE[name] = pat
    return pat

FORMAT = "longrun-remains-reconcile/1"

#: Journal kinds that ARE a tool failure on their own (see
#: `runjournal._ERROR_KINDS`; kept here as the ONE filter this module reads).
_FAIL_KINDS = frozenset(("tool.result", "tool.blocked", "tool.result.failed"))

#: An error fragment shorter than this is not distinctive enough to prove the
#: closing block cited THIS failure (a 4-char fragment matches prose by accident).
_MIN_CITE = 12


def _head(text, n=200):
    line = str(text or "").strip().splitlines()
    return (line[0] if line else "")[:n]


#: A NON-ZERO exit marker. `exit=0` is a success preamble, never a cause — it
#: matched the old substring test and made a benign line the row's evidence
#: (2027-01-02, autodebug 20270101-0727-telegram / 20270101-0731-architect).
_EXIT_RE = re.compile(r"exit=\s*(-?\d+)", re.IGNORECASE)

#: Lines that DENY a failure are not causes (evolve.review 2027-01-02): 'no
#: exception' / 'error: none' matched the plain substring test before the real
#: reason and quoted a clean line as the evidence.
_NEGATED = ("no error", "no exception", "without error", "0 error",
            "error: none")


def _nonzero_exit(low):
    """True when the line names a NON-ZERO exit code (`exit=0` is not a cause)."""
    for m in _EXIT_RE.finditer(low):
        try:
            if int(m.group(1)) != 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _cause(text, n=200):
    """The first CAUSE line of a failure text, or "" when the text holds none.

    The markers are the ones the harness ITSELF writes: `! <reason>` (the
    todo.update refusal lines, agent.py `_out + "\n! " + ...`), plus ERROR /
    traceback / refuse / stderr / exception / a non-zero exit. A negated line
    ('no exception') and `exit=0` are NOT causes.
    """
    for line in str(text or "").splitlines():
        low = line.strip().lower()
        if not low or any(neg in low for neg in _NEGATED):
            continue
        _fail_word = (low == "fail" or low.startswith("fail ")
                      or low.startswith("fail:"))
        if (low.startswith("! ") or _fail_word or "error:" in low
                or "traceback" in low or "refus" in low or "stderr:" in low
                or "exception" in low or _nonzero_exit(low)):
            return line.strip()[:n]
    return ""


def _excerpt(text, n=200):
    """A short clue for a failed tool row: the CAUSE, not the output's first line.

    A tool failure's `output` commonly OPENS with a normal-looking preamble (a
    todo list that was saved, a PASS line, a clean banner) while the reason sits
    deeper in `ERROR:` / `stderr:` / a traceback. Quoting the head alone put a
    success-looking fragment into the register entry (2026-12-31, autodebug
    20261231-0914-0996e7480d3f: a REFUSED todo.update documented with the text of
    the todo list it had just written). Prefer the first real cause line; fall
    back to the head when the text holds none (the existing pins' 'boom: nope'
    has no cause marker and keeps its head).
    """
    return _cause(text, n) or _head(text, n)


def observed_failures(records, since=None):
    """The failed tool rows of a journal slice, deduped, oldest first.

    A ``tool.result`` with ``ok`` false, a ``tool.blocked`` or a
    ``tool.result.failed`` row is a failure the harness OBSERVED. Rows older than
    `since` (the turn's start, a unix ts) are ignored, so the slice is THIS
    turn's. Two identical failures collapse to ONE row; a failure with a
    different error stays its own row.
    """
    rows, seen = [], set()
    for r in records or []:
        if not isinstance(r, dict):
            continue
        kind = str(r.get("kind") or "")
        if kind not in _FAIL_KINDS:
            continue
        if since is not None:
            try:
                if float(r.get("ts") or 0.0) < float(since):
                    continue
            except (TypeError, ValueError):
                pass
        d = r.get("data") if isinstance(r.get("data"), dict) else {}
        if kind == "tool.result" and d.get("ok") is not False:
            continue
        tool = str(d.get("tool") or "?")
        err = str(d.get("error") or d.get("blocked") or "").strip()
        if not err:
            # The CAUSE may live in the OUTPUT or in `stderr`: `todo.update`
            # journals the refusal in `stderr` while its output opens with
            # "no step changed" (2027-01-02, autodebug 20270101-0727-telegram /
            # 20270101-0731-architect: the register quoted the useless head).
            # An UNMARKED stderr reason outranks the output head: stderr is the
            # failure channel, the output is often a success-looking preamble
            # (evolve.review 2027-01-02 — 'step n1 not found' has no marker).
            try:
                _ec = int(d.get("exit_code"))
            except (TypeError, ValueError):
                _ec = None
            err = (_cause(d.get("output")) or _cause(d.get("stderr"))
                   or _head(d.get("stderr")) or _head(d.get("output"))
                   or d.get("summary") or "")
            if err and not _cause(err) and _ec not in (None, 0):
                # a head with no cause marker still keeps the only fact we have
                err = "%s (exit=%s)" % (err[:180], _ec)
        if not err:
            ec = d.get("exit_code")
            err = "exit=%s" % (ec if ec is not None else "?")
        key = (tool, err[:120])
        if key in seen:
            continue
        seen.add(key)
        rows.append({"tool": tool, "error": err[:200],
                     "exit_code": d.get("exit_code"),
                     "blocked": bool(d.get("blocked")) or kind == "tool.blocked"})
    return rows


def _reflected(fail, answer_low):
    """True when the closing answer already NAMES this failure (not merely its tool).

    A distinctive error FRAGMENT in the answer is the strongest citation. When
    the error is too short to be distinctive, the tool name alone is NOT enough —
    prose that mentions ``shell.exec`` without any failure word does not report a
    failed call — so a tool-name match only counts beside a failure token. When
    in doubt the answer is treated as NOT reflecting the failure, so the failure
    is surfaced (never silently lost).
    """
    err = str(fail.get("error") or "").strip().lower()
    if err and len(err) >= _MIN_CITE and err[:120] in answer_low:
        return True
    tool = str(fail.get("tool") or "").strip().lower()
    if tool and tool != "?" and tool in answer_low:
        return any(w in answer_low for w in
                   ("fail", "error", "exit", "refus", "block", "not ok", "non-zero"))
    return False


def _names_branch(answer_text, name):
    """True when the closing words NAME this branch as a whole token.

    A plain substring test let `evo/foo-bar` cover `evo/foo` (and any mention in
    the DONE narrative cover a branch the REMAINS never reported), so the
    reflection is matched on token boundaries over the WHOLE git branch-name
    character class — `.`, `+`, `@` included (evolve.review 2027-01-01).
    """
    n = str(name or "").lower()
    if not n:
        return False
    return _branch_token_re(n).search(str(answer_text or "").lower()) is not None


def note_scan_failure(exc):
    """A diagnostics scan that failed is a SIGNAL, never a silent 'nothing'.

    Returning [] on an exception used to make `REMAINS: nothing` legal again
    exactly when the check was broken (evolve.review). The close must not break,
    so the failure is logged (and counted) instead of swallowed.
    """
    global _SCAN_FAILURES
    _SCAN_FAILURES += 1
    _log.warning("remains_reconcile: diagnostics.worktree_issues failed (%s: %s) — "
                 "the unmerged-branch check could NOT run this close",
                 type(exc).__name__, exc)


#: How many times the close-time diagnostics scan failed in this process.
_SCAN_FAILURES = 0


def scan_failures():
    """Count of failed close-time diagnostics scans (a surfaced, not silent, gap)."""
    return _SCAN_FAILURES


def unmerged_branch_items(answer_text=None, issues=None):
    """REMAINS items for local branches with NO disposition (autodebug 20261231-2140).

    2026-12-31 (operator, screenshot of the Git Inspector): a turn closed with
    ``REMAINS: nothing`` while three branches sat outside Experimental-Refactor.
    The rule was already right (`gitevolve`: an unmerged branch without a
    disposition is a defect) — what was missing is a surface at the CLOSE.

    The predicate is NOT re-implemented here: `diagnostics.worktree_issues()`
    already decides which branches are undisposed (`evo.unmerged_branch`: not an
    ancestor of the base, still carrying unmerged lines, and no
    `refs/notes/longrun` note). This turns those findings into REMAINS items, so
    a close that names none of them cannot read 'nothing'. A branch the closing
    words DO name counts as reflected, not as a missing item.

    `issues` is the diagnostics finding list the CALLER already read: the close
    hot path must not pay a second git scan per iteration (evolve.review).
    None means read it here; a scan failure is logged, never silently ignored.
    """
    if issues is None:
        try:
            from longrun.core import diagnostics
            issues = diagnostics.worktree_issues()
        except Exception as exc:  # noqa: BLE001 — a broken scan must not break a close
            note_scan_failure(exc)
            return []
    items = []
    for iss in issues or ():
        if not isinstance(iss, dict):
            continue                     # a malformed finding never breaks a close
        if str(iss.get("code") or "") != "evo.unmerged_branch":
            continue
        source = str(iss.get("source") or "")
        name = source.split("git:branch:", 1)[1].strip() if "git:branch:" in source else ""
        if not name:
            continue
        if _names_branch(answer_text, name):
            continue                     # the close NAMED this branch
        items.append(
            "an unmerged local branch with NO disposition: %s — merge it, retire it "
            "(tag + delete) or record WHY it stays (`git.note_add`)" % name)
    return items


def reconcile(answer_text, failures, has_closing_block=None, unmerged=None):
    """Split the turn's failures against the agent's closing words.

    Returns ``{format, failures, reflected, missing, items, closing_block,
    blind_spot}``. `items` are the plain-language REMAINS lines the loop must
    consume for every `missing` failure, so a closing block that read ``nothing``
    (or was absent) can no longer lose an observed failure. `blind_spot` is True
    when failures occurred with NO closing block at all — the loop's own blind
    spot, which is filed to the register by the caller. `has_closing_block` may be
    passed (the caller already computed it) or is read from the text.
    """
    text = str(answer_text or "")
    low = text.lower()
    fails = [f for f in (failures or []) if isinstance(f, dict)]
    reflected, missing = [], []
    for f in fails:
        (reflected if _reflected(f, low) else missing).append(f)
    if has_closing_block is None:
        try:
            from longrun.plan import remains_loop
            block = remains_loop.has_block(text)
        except Exception:  # noqa: BLE001 — a missing loop module is "no block"
            block = False
    else:
        block = bool(has_closing_block)
    items = []
    for f in missing:
        tool = str(f.get("tool") or "a tool")
        detail = str(f.get("error") or ("exit=%s" % f.get("exit_code")))[:160]
        items.append("a harness-observed tool failure the close did not report: "
                     "%s — %s" % (tool, detail))
    # autodebug 20261231-2140: an undisposed unmerged branch is ALSO a REMAINS
    # item, so a close cannot say `nothing` while one sits outside the trunk.
    # `unmerged` is the diagnostics FINDING list the caller already read (no
    # second git scan); a malformed value is rejected, never str()-ed into an
    # item, and the reflection filter applies to it exactly as to our own read.
    if unmerged is None:
        branch_items = unmerged_branch_items(text)
    elif isinstance(unmerged, (list, tuple)):
        branch_items = unmerged_branch_items(text, issues=unmerged)
    elif isinstance(unmerged, (str, bytes, dict, bool, int, float)):
        note_scan_failure(TypeError(
            "reconcile(unmerged=%s) — expected the diagnostics finding list or None"
            % type(unmerged).__name__))
        branch_items = []
    else:
        # a generator/iterator is still a sequence of findings: consume it ONCE
        try:
            branch_items = unmerged_branch_items(text, issues=list(unmerged))
        except Exception as exc:  # noqa: BLE001 — a broken caller value is data
            note_scan_failure(exc)
            branch_items = []
    items.extend(branch_items)
    return {"format": FORMAT, "failures": len(fails), "reflected": reflected,
            "missing": missing, "items": items, "closing_block": block,
            "unmerged_branches": branch_items,
            "blind_spot": bool(fails and missing and not block)}


def turn_failures(session_id, since=None, journal_dir=None, limit=600):
    """THIS turn's harness-observed failures, read from the session journal.

    The ONE file seam: `runjournal.read` over the session's own journal, bounded
    to the last `limit` records and filtered to `since` (the turn's start). A
    missing/empty journal is simply no failure; never raises.
    """
    try:
        recs = runjournal.read(session_id, limit=limit, journal_dir=journal_dir)
    except Exception:  # noqa: BLE001 — an unreadable journal is no failure
        return []
    return observed_failures(recs, since=since)
