#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (job links open the thread from anywhere; hover shows the job.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""9c53b7e999f9 — job links open the thread from anywhere; hover shows the job.

WHY: (1) a hyperlinked J-id must open the job panel wherever it appears — a
call site that links but never wires used to ship dead chips. (2) hovering a
J-id must show the whole job text + metadata + assignments, not a static
one-liner. (3) terminal log lines showed J-ids as dead text. (4) ringless rail
rows rendered no ctx slot, so their age jumped left and the rings lost their
column (operator: still not aligned).

Run: python3 tests/acceptance/9c53b7e999f9_job_chip_opens_thread_from_anywhere_with_hover_job_summary_terminal_linkifies_job_ids_ringless_rail_rows_keep_a_hidden_slot.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as _f:
        return _f.read()


CORE = _read("webui", "assets", "app", "01-core.js")
PLAN = _read("webui", "assets", "app", "13-plan-goal.js")
TERM = _read("webui", "assets", "app", "22-terminal-memory.js")
SESS = _read("webui", "assets", "app", "09-sessions.js")
CSS = _read("webui", "assets", "app.css")

# --- J: click opens the thread from anywhere ----------------------------------
check("J1 wired chips are marked so the net never double-opens",
      'j.dataset.jwired = "1"' in CORE)
check("J2 a document-level net opens unwired job chips",
      "__jobClickNet" in CORE and ".jt-job" in CORE
      and "_showJobThread(t.dataset.job)" in CORE
      and 't.dataset.jwired' in CORE)

# --- H: hover shows the whole job --------------------------------------------
check("H1 hover is delegated once for every chip on the page",
      "__jobTipDelegated" in PLAN and 'closest(".jt-job")' in PLAN
      and "mouseover" in PLAN and "focusin" in PLAN)
check("H2 the tip fetches the same job record the thread renders",
      'api("GET", "/api/jobs/"' in PLAN and "_jobTipText" in PLAN
      and "_jobTipCache" in PLAN)
check("H3 the tip carries text, meta, assignment and result",
      "aim: " in PLAN and "coordinator: " in PLAN and "workers: " in PLAN
      and "tasked: " in PLAN and "result: " in PLAN)

# --- T: terminal lines linkify job ids ---------------------------------------
check("T1 the terminal imports the linkifier and the wiring",
      "_linkJobs" in TERM and "_wireJobChips" in TERM)
check("T2 terminal lines with a J-id become wired chips",
      "_linkJobs(esc(clean))" in TERM and "_wireJobChips(d)" in TERM)
check("T3 lines without a J-id keep the plain text write",
      "d.textContent = clean" in TERM)

# --- R: ringless rows keep their slot -----------------------------------------
check("R1 a null ctx renders a same-geometry hidden placeholder",
      "sess-ctx empty" in SESS and 'aria-hidden="true"' in SESS
      and "_ringCircles(" in SESS)
check("R2 the placeholder keeps its layout slot",
      ".sess-ctx.empty" in CSS and "visibility: hidden" in CSS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
