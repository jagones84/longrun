#!/usr/bin/env python3
"""f6d86d27e091 — goal AI drafts a future objective and the panel shows a readable verdict

WHY: the goal editor's ✨ returned a past-tense done report ("FATTO — review
completata …") because the prompt never forbade a verification/conformity shape,
the empty-field tooltip was the generic "write this field with AI", and the
verdict detail crammed verdict+clock+absolute path into one 11px yellow line
while the objective shrank to "A…" under the meta+badge. The verdict box also
stayed in the composer flow under the absolute dropup, so it overlapped the bar.

Run: python3 tests/acceptance/f6d86d27e091_goal_ai_drafts_a_future_objective_and_the_panel_shows_a_readable_verdict.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src"))

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.gen import surfaces as S      # noqa: E402
from longrun.gen import generate as GEN    # noqa: E402

_GOAL = S.SURFACES["goal.objective"].system

# ---- A. the AI writes a GOAL (future objective), never a verification --------
check("A1 the prompt forbids the done-report shape by name",
      "FATTO" in _GOAL and "COMPLETATO" in _GOAL and "conformity" in _GOAL.lower(),
      _GOAL[:300])
check("A2 the prompt names the goal a FUTURE outcome to produce",
      "FUTURE" in _GOAL and "outcome to PRODUCE" in _GOAL.replace("  ", " "))
check("A3 EMPTY field suggests from THIS chat's session information (open work first)",
      "EMPTY field" in _GOAL and "THIS chat" in _GOAL
      and "OPEN steps" in _GOAL and "operator's recent asks" in _GOAL
      and "Never summarize" in _GOAL)
check("A4 FILLED field first-checks goal-vs-verdict and converts a verdict, never repeats it",
      "FIRST apply STEP 0" in _GOAL and "do NOT repeat it" in _GOAL
      and "convert it into the objective that would PRODUCE" in _GOAL)
check("A5 the reorganize contract the panel pins still holds",
      "REORGANIZE that text" in _GOAL and "REPLACES" in _GOAL
      and "CURRENT CONTENT OF THE FIELD decides the job" in _GOAL)
# 2026-12-13 (operator, second pass): the reached-check is the FIRST thing the
# draft does — "run as first thing to see if the goal already present (if
# something written has been reached). then a new goal is the objective to
# produce" — and a reached goal yields the NEXT objective, never a certification.
check("A6 STEP 0 runs first: decide whether the goal is already reached, then write the next outcome",
      "STEP 0 — ALWAYS RUN THIS FIRST" in _GOAL
      and "ALREADY a finished goal" in _GOAL
      and "HAS BEEN REACHED" in _GOAL
      and "write instead the NEXT objective" in _GOAL
      and "do not certify it" in _GOAL
      and _GOAL.find("STEP 0") < _GOAL.find("EMPTY field")
      and _GOAL.find("STEP 0") < _GOAL.find("FILLED field"))

# ---- B. the AI sees whether the goal is ALREADY reached ----------------------
_src = _read("src/longrun/gen/generate.py")
check("B1 _session_ctx carries the verifier verdict into the goal context",
      '"verification"' in _src and '"missing"' in _src
      and "_goal_ctx" in _src, _src[_src.find("_goal_ctx") - 200:_src.find("_goal_ctx") + 300])

# ---- C. the editor's ✨ names its two jobs -----------------------------------
_ui17 = _read("webui/assets/app/17-settings-window.js")
_row = [ln for ln in _ui17.splitlines() if '"goal.objective"' in ln]
check("C1 the goal ✨ empty-name says suggest-from-this-chat (not the generic field name)",
      any("suggest a new goal objective from THIS chat" in ln for ln in _ui17.splitlines())
      and "never a done report" in _ui17)

# ---- D. the panel verdict is readable ----------------------------------------
_ui13 = _read("webui/assets/app/13-plan-goal.js")
check("D1 the badge is the verdict WORD only (clock lives in detail+title)",
      'badge.textContent = ok ? "✓ verified" : "✕ not verified";' in _ui13)
check("D2 the verdict detail lists one missing item per line, workspace on its own line",
      '_lines.push("• " + String(m))' in _ui13
      and '_lines.push("workspace: " + String(v.workspace))' in _ui13)
check("D3 opening the editor syncs the ✨ name (programmatic fill dispatches input)",
      'box.dispatchEvent(new Event("input", { bubbles: true }));' in _ui13)

_css = _read("webui/assets/app.css")
_ver = re.search(r"\.gb-verdict \{ position: relative;[^\}]*\}", _css)
check("D4 the verdict body is 12.5px readable text, not 11px dim/yellow",
      bool(_ver) and "font-size: 12.5px" in _ver.group(0)
      and "line-height: 1.55" in _ver.group(0)
      and "color: var(--txt)" in _ver.group(0)
      and "width: fit-content" in _ver.group(0)
      and "max-height: 140px" in _ver.group(0),
      (_ver.group(0)[:300] if _ver else "no rule"))
check("D5 the objective wraps to two lines with a real flex share (not 'A…')",
      "#goalBar .gb-text { flex: 1 1 200px;" in _css
      and "-webkit-line-clamp: 2" in _css)
check("D6 the goal editor field is 13px/1.55 with room to read",
      "font-size: 13px; line-height: 1.55" in _css)
check("D7 the borrowed goal bar keeps padding inside the dropup",
      ".cs-body #goalBar { border: 0; padding: 4px 2px;" in _css)

# ---- E. the verdict detail travels WITH its bar (no overlap) ------------------
_insp = _read("webui/assets/app/18-inspector.js")
check("E1 _csOpen borrows the verdict detail into the dropup with its bar",
      "_cs.verdictNode = vd" in _insp and "body.appendChild(vd)" in _insp)
check("E2 _csReturn puts the verdict home before the dropup is emptied",
      "if (_cs.verdictNode) {" in _insp
      and "_cs.verdictParent.insertBefore(_cs.verdictNode" in _insp)

# ---- F. every goal command is wired end to end --------------------------------
_api = _read("src/longrun/core/api_v02.py")
check("F1 backend handles start|verify|pause|resume|edit|delete for the durable goal",
      all('action == "%s"' % a in _api
          for a in ("start", "verify", "pause", "resume", "edit", "delete")))
check("F2 verify completes on pass and schedules the continuation on gap (same evaluator law as the turn)",
      'goal.verify(sid' in _api and 'goal.complete(sid, "verified by operator request")' in _api
      and "continue_goal_after_turn" in _api)
check("F3 resume starts the pursuing turn (not just the record)",
      'start_goal_turn(sid' in _api and 'goal.resume(sid)' in _api)
check("F4 the menu wires verify/resume(pause)/edit/delete to those actions",
      'goalAct("verify"' in _ui13 and 'goalAct(st === "paused" ? "resume" : "pause")' in _ui13
      and 'goalAct("edit"' in _ui13 and 'goalAct("delete")' in _ui13)

# ---- G. the frame hugs its text, and the sub-panels CHAIN (no overlap) --------
# 2026-12-13 (operator: the verdict frame still had a big empty band, and the editor
# covered the verdict). `pre-wrap` on the whole frame rendered the markup indentation
# as blank lines (measured 67 px); inside the dropup the sub-panels must be a flow.
check("G1 pre-wrap belongs to the verdict TEXT element, never to the frame",
      "white-space: normal; word-break: break-word" in _css
      and "#goalVerdictText { white-space: pre-wrap; }" in _css)
check("G2 inside the dropup the verdict grows (no 140px inner scroll; the panel scrolls)",
      ".cs-body .gb-verdict { width: auto; max-width: 100%; max-height: none;" in _css
      and "overflow: visible;" in _css)
check("G3 inside the dropup the editor is a FLOW row, not a fixed popover",
      ".cs-body .gb-editor { position: static;" in _css)
check("G4 the dropup borrows the EDITOR above the bar and returns it home",
      '_cs.editorNode = ed' in _insp and "body.insertBefore(ed, node)" in _insp
      and "if (_cs.editorNode) {" in _insp
      and "_cs.editorParent.insertBefore(_cs.editorNode" in _insp)
check("G5 the editor only uses the fixed placement OUTSIDE the dropup",
      'if (panel.parentElement !== $("csBody")) _gbPlaceDropup(panel, true);' in _ui13)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
