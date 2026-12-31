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

from longrun.util import runjournal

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
    raw = str(text or "")
    for line in raw.splitlines():
        low = line.strip().lower()
        if not low:
            continue
        if ("error:" in low or "traceback" in low or "refus" in low
                or "stderr:" in low or "exit=" in low or "exception" in low
                or low.startswith("fail")):
            return line.strip()[:n]
    return _head(raw, n)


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
            err = (_excerpt(d.get("output")) or _head(d.get("stderr"))
                   or d.get("summary") or "")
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


def _names_branch(answer_low, name):
    """True when the closing words NAME this branch as a whole token.

    A plain substring test let `evo/foo-bar` cover `evo/foo` (and any mention in
    the DONE narrative cover a branch the REMAINS never reported), so the
    reflection is matched on token boundaries: the characters around the name
    must not be branch-name characters.
    """
    import re
    n = str(name or "").lower()
    if not n:
        return False
    return re.search(r"(?<![\w/-])" + re.escape(n) + r"(?![\w/-])",
                     str(answer_low or "")) is not None


def unmerged_branch_items(answer_text=None):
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
    words DO name counts as reflected, not as a missing item. Never raises.
    """
    try:
        from longrun.core import diagnostics
        issues = diagnostics.worktree_issues()
    except Exception:  # noqa: BLE001 — a diagnostics hiccup must never break a close
        return []
    low = str(answer_text or "").lower()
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
        if _names_branch(low, name):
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
    if unmerged is None:
        branch_items = unmerged_branch_items(text)
    elif isinstance(unmerged, (list, tuple)):
        branch_items = [str(i) for i in unmerged if str(i).strip()]
    else:
        # a malformed caller value must never become one item PER CHARACTER
        branch_items = [str(unmerged)] if str(unmerged).strip() else []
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
