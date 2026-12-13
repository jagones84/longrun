#!/usr/bin/env python3
"""Completion signal — stop exploring once a recorded check establishes the work.

Sources (round 167):
  * arXiv:2611.25896, "The Price of an Explanation" — a checkable artifact lets a
    run stop as soon as it is verified: sampling declines 38% of its budget and a
    search arm 49%, while an answer-only arm has no checked signal to stop on
    (`price-of-an-explanation_2611.25896.md:28`, `:115`). The same paper measures
    the cost of over-demanding artifacts (93 → 68 of 120 tasks), so this module
    never demands one; it only recognises a check the agent already ran.
  * arXiv:2611.25146, "EverydayBench" — completion is judged by fixed success
    criteria checked against the submission, not by the agent's claim
    (`everydaybench-live-work_2611.25146.md:32`, `:56`).
  * arXiv:2611.25380, "Beyond Weight Updates" — harness edits (prompt, tools,
    planning scaffolding) specialize behaviour without touching weights; a
    stopping policy is such an edit (`beyond-weight-updates-harness-evolution_2611.25380.md:36`).

The signal is deliberately narrow: a verification command in the turn's own trace
(through `memory.anchors.CHECK_RE`, the one owner of that list) that exited
successfully AND is followed by a pass marker in its own output, with no open
plan step. Then the harness replaces its "call the next tool" nudge with "the
recorded check passed — answer now". It never ends the turn itself and never
claims the task is done.

Pure: cards in, a signal out.
"""
from __future__ import annotations

import json
import re

from longrun.memory.anchors import CHECK_RE

FORMAT = "longrun-completion-signal/1"

#: What a PASSING check says in its own output. A bare exit code is not enough:
#: `make` exits 0 after "Nothing to be done", and a filtered log can hide a failure.
PASS = re.compile(
    r"(?i)(\b\d+\s+passed\b|\b0\s+failed\b|\ball tests pass|\bgreen\b|"
    r"\bok\b|\bsucceeded\b|\bsuccess\b|\bno (?:errors|failures|warnings)\b|"
    r"\bbattery:?\s*\d+/\d+\b|\b\d+/\d+\s+(?:tests?|checks?)\b)")
FAIL = re.compile(
    r"(?i)(\bfail(?:ed|ures?)?\b|\berror\b|\bnot ok\b|\bfailures\b|\b\d+\s+failed\b)")

#: The harness's OWN verdict banner — the first line of every observation
#: (`[<tool>] exit=… ok=… backend=… sandboxed=…`, JAG-523; and the background
#: variant `[<tool>] job … STARTED — …`). It is HARNESS metadata, not the
#: command's output: its `ok=True` is not a pass marker.
_BANNER = re.compile(r"^\[[^\]\n]{1,64}\]\s+(?:exit=\S+\s+ok=\S+|job\s+\S+\s+STARTED)")


def _args(card):
    raw = (card or {}).get("args")
    if isinstance(raw, dict):
        return raw
    try:
        got = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _command(card):
    args = _args(card)
    return str(args.get("command") or args.get("cmd") or "").strip()


def _output_only(text):
    """The command's OWN output — the observation minus the harness verdict line.

    Measured 2026-12-13 (session `dbg-claim`): a check
    `python -m pytest --collect-only -q 2>&1 | tail -5` whose REAL stdout was
    `/bin/bash: line 1: python: command not found` was reported to the model as
    "the recorded check … passed at step 1". The pipe's `tail` exited 0, so the
    observation's FIRST line read `[shell.exec] exit=0 ok=True …`, and PASS's
    `\\bok\\b` matched that `ok=True`. The banner is harness metadata, never
    evidence that a check passed — match the markers on the output alone.
    """
    return "\n".join(ln for ln in str(text or "").splitlines()
                     if not _BANNER.match(ln))


def detect(cards):
    """The LAST successful check in `cards`, or {"verified": False}."""
    found = {"format": FORMAT, "verified": False}
    for index, card in enumerate(cards or []):
        if not isinstance(card, dict) or card.get("ok") is False:
            continue
        command = _command(card)
        if not command or not CHECK_RE.search(command):
            continue
        output = _output_only(card.get("output") or card.get("result") or "")
        if not output or not PASS.search(output):
            continue
        # A pass marker next to a failure line is not a verified pass (a filtered
        # log can show "1 passed" while another test failed or errored). Only a
        # NONZERO count vetoes — "0 failed"/"0 errors" is still a pass.
        if re.search(r"(?i)\b[1-9]\d*\s+(?:failed|failures?|errors?)\b", output):
            continue
        found = {"format": FORMAT, "verified": True, "command": command[:200],
                 "step": index + 1, "evidence": output[:200]}
    return found


def text(record):
    """The replacement for the generic 'call the next tool' nudge, or ""."""
    if not (record or {}).get("verified"):
        return ""
    return ("The recorded check `%s` passed at step %s%s. If your plan has no open "
            "step, answer now with the result and that evidence — do NOT start "
            "another exploratory call." % (
                (record.get("command") or "the check")[:120],
                record.get("step"),
                (" (%s)" % record.get("evidence").strip()[:100])
                if record.get("evidence") else ""))


def should(record, open_steps=0, already=False):
    """Fire once, only for a verified check with no open plan step."""
    return bool((record or {}).get("verified")) and not int(open_steps or 0) \
        and not already


def summary(rows):
    """How often a turn had a verified check to stop on, and when it stopped."""
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return {"format": FORMAT, "verdict": "no-rows"}
    verified = sum(1 for r in rows if r.get("verified"))
    early = sum(1 for r in rows if r.get("verified") and r.get("stopped_after"))
    return {"format": FORMAT, "turns": len(rows), "verified": verified,
            "stopped_after": early,
            "stop_rate": round(early / verified, 4) if verified else None,
            "verdict": "verified-stop" if early else "no-early-stop"}
