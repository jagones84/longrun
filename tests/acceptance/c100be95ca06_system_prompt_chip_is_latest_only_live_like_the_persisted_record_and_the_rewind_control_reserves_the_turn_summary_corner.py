#!/usr/bin/env python3
"""c100be95ca06 — the system chip is LATEST-ONLY live, and the ⏮ reserves the corner.

2026-12-23 (operator, mobile screenshot of a live session): *"Why two harness
messages? Why rewind sign overwrite turnntime?"* — ONE turn group showed
`2 harness messages` (two `harness System · system` rows that look identical when
collapsed), and the per-turn rewind button painted OVER the "Worked for Xs" clock.

Measured on `livetest-stop-20261223-1208` (`~/.longrun/data/events.db`): the feed
carried TWO `harness.inject` `system` frames — `id=3396823` (turn_id b982b54e…,
len 74380) and `id=3397123` (empty turn_id, len 74364). The ONLY differing line is
`## Runtime (model and provider)` (`openrouter:deepseek/deepseek-v4.1-flash` vs
`openrouter:meta/muse-ember-1.1`), so the collapsed `harness System · system` rows
read as a duplicate. The PERSISTED record is LATEST-ONLY — `publish_system_prompt`
(`agent.py`) drops every prior `system` inject on each publish; the session store
held exactly ONE. The live transcript never applied that rule, so it ACCUMULATED a
chip per prompt change: live ≠ reload, and the operator saw two.

  A  `harnessInject` tags each chip with its kind (`data-hkind`)
  B  a `system` chip is LATEST-ONLY live: it removes every prior system chip first,
     exactly matching `publish_system_prompt`'s persisted record
  C  the turn summary reserves the top-right corner for the absolutely-positioned ⏮,
     so the timer is not overwritten

Deterministic, offline, no browser: text/structure pin on the SHIPPED files.
Run: python3 tests/acceptance/c100be95ca06_system_prompt_chip_is_latest_only_live_like_the_persisted_record_and_the_rewind_control_reserves_the_turn_summary_corner.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


TRANSCRIPT = _read("webui", "assets", "app", "05-transcript.js")
CSS = _read("webui", "assets", "app.css")

# ---- A. every chip carries its kind -----------------------------------------
check("A1 harnessInject tags each chip with data-chip-kind = kind",
      re.search(r'det\.dataset\.chipKind\s*=\s*kind', TRANSCRIPT) is not None)

# ---- B. the system chip is LATEST-ONLY live (== the persisted record) --------
body = re.search(r"function harnessInject\(d\) \{\n(.*?)\n\}", TRANSCRIPT, re.DOTALL)
check("B0 harnessInject is locatable", bool(body))
b = body.group(1) if body else ""
check("B1 a system chip targets every prior system chip by its kind tag",
      re.search(r'if\s*\(kind\s*===\s*"system"\)', b) is not None
      and 'details.hinj[data-chip-kind="system"]' in b,
      "system branch present" if "system" in b else "ABSENT")
check("B2 the prior chips are removed BEFORE the new chip is appended",
      (lambda i, j: i != -1 and j != -1 and i < j)(b.find('data-chip-kind="system"'),
                                                   b.find("_logAppend(det)")))
check("B3 a batch emptied by the replace is dropped, not left as a hollow fold",
      re.search(r'\.seq-kids"\)\.children\.length\)\s*seq\.remove\(\)', b) is not None)

# ---- C. the ⏮ reserves the turn-summary corner ------------------------------
check("C1 the summary of a turn that carries the rewind control reserves the top-right",
      re.search(r'\.tgroup:has\(>\s*\.tgroup-rw:not\(\[hidden\]\)\)\s*>\s*summary\s*\{[^}]*padding-right:',
                CSS, re.DOTALL) is not None)
check("C2 the rewind control IS absolute at the top-right (why the corner must be reserved)",
      re.search(r'\.tgroup\s*>\s*\.tgroup-rw\s*\{[^}]*position:\s*absolute[^}]*right:\s*6px',
                CSS, re.DOTALL) is not None
      and re.search(r'\.tgroup-rw\[hidden\]\s*\{\s*display:\s*none', CSS) is not None)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
