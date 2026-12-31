#!/usr/bin/env python3
"""d45625333452 - an agent row's trigger costs NO layout; hover + the row's own body.

WHY (operator, phone screenshot 2026-12-31): every agent row carried its "Call X when
…" sentence permanently. Measured live at 390px: the row was 160-177px tall and the
`.atrig` span alone was 132px - the 60-char trigger wrapped to ~8 lines in the narrow
agent cell, and 23 agents paid for it.

The trigger is now drawn ONLY where the operator asked for it:
  * `title="call when: <trigger>"` on the row itself - hover, desktop;
  * its full text as its own line in the row's expanded body (`.atrig-full`) - a tap or
    click opens the row, every width.
Nothing is lost: same source field `a.trigger`, same editor ("when to call").

Run: python3 tests/acceptance/d45625333452_an_agent_row_s_trigger_does_not_occupy_layout_hover_title_plus_the_expanded_body_only.py
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


AGENTS = _read("webui/assets/orbit/03-agents.js")
CSS = _read("webui/assets/orbit/orbit.css")

# --- A. the row no longer renders the trigger inline ------------------------
check("A1 the inline row trigger span is gone",
      'class="atrig muted small"' not in AGENTS and "\u21B3 ' + esc(a.trigger.length > 60" not in AGENTS)
check("A2 the row carries the trigger as a hover title instead",
      'const trigTitle = a.trigger ?' in AGENTS
      and 'esc("call when: " + a.trigger)' in AGENTS
      and "hid + trigTitle + '>' +" in AGENTS)

# --- B. the trigger keeps a home that costs layout only when opened --------
check("B1 the expanded body renders the full trigger on its own line",
      'class="small muted atrig-full"' in AGENTS and "esc(a.trigger)" in AGENTS)
check("B2 the expanded body is the row's own toggle (no new control)",
      'class="brief"' in AGENTS and "const open = this.open === a.session;" in AGENTS)

# --- C. the CSS keeps the row compact and lets the body line wrap ----------
check("C1 the trigger line wraps inside the expanded body",
      "table.at td.acell .atrig-full{white-space:normal;overflow-wrap:anywhere;margin-top:2px}"
      in CSS)
check("C2 the row cell itself still clips its single line",
      "table.at td.acell .linklike{display:block;width:100%;min-width:0;border:0;background:none;"
      in CSS and "white-space:nowrap}" in CSS)

# --- D. nothing was lost ----------------------------------------------------
check("D1 the field is still the same `a.trigger` from the API",
      "a.trigger" in AGENTS)
check("D2 the editor still asks for the trigger (when to call)",
      'aria-label="when to call this agent"' in AGENTS
      and 'data-aedit-f="trigger"' in AGENTS)
check("D3 the trigger is still persisted through the same writer",
      "trigger" in AGENTS and "data-aedit" in AGENTS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
