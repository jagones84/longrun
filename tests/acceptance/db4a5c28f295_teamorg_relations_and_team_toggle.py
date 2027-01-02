#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a team must end with reporting lines, and a team header must be clickable.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""db4a5c28f295 — a team must end with reporting lines, and a team header must be clickable.

Operator, 2026-11-08:
  *"the icon autogenerate shall animate when running the LLM generating"*
  *"i can't expand by mouse click the teams! expand collapse a single team — it's only
    grabbable"*
  *"I told to generate a team with 3 agents and he generated a research team but with no
    relations (reporting to), it's fundamental. It shall be written in the prompt used by
    the automate agent to create teams/agents; make sure all fields are filled by the
    agents (are mentioned). improve that please in general."*

The live ledger proved the report: run `architect_run_937b1769` wrote a team + three
agents with ROLE.md prompts and **no** `agent.update` at all — the prompt said the agent
MAY set `reports_to`, so nothing forced it.

Pinned here:
  A) the drag engine only arms click-suppression for TOUCH: a slow mouse click on a
     draggable header is still a click (this is why the team rows never toggled);
  B) the header reads as a disclosure (pointer) while the grip stays the drag handle;
  C) the ✨ pulses in place while the automation runs, and stops in `finally`;
  D) a team creation gets the step budget it actually needs;
  E) the Teamorg prompt REQUIRES the five fields and the reporting line, and still
     forbids models / cycles / out-of-scope managers.

Deterministic: reads the two files + the loaded prompt module, no browser, no network.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
sys.path.insert(0, os.path.join(REPO, "src"))

DRAG = open(os.path.join(REPO, "webui", "assets", "dragsort.js"), encoding="utf-8").read()
ORBIT = _read_deck(REPO)
from longrun.gen import surfaces  # noqa: E402
PROMPT = surfaces.SECTION_PROMPTS["teamorg"]

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A: a slow mouse click is still a click --------------------------------
hold = DRAG[DRAG.index("state.holdTimer = setTimeout"):DRAG.index("}, HOLD_MS);")]
# 2026-12-26 re-pin: the hold no longer suppresses ANY click (a hold alone must not
# — a slow tap on a header is still a tap). It only ARMS for touch; suppression is
# earned by a real move (`moveDrag` sets it once live). The guarantee A1 protects is
# unchanged and now stronger: a mouse long-press never suppresses the click.
check("A1 the long press arms ONLY for touch and never suppresses on its own",
      'if (pointerType !== "touch") return;' in hold
      and "state.suppressClick = true;" not in hold)
check("A2 a real drag still swallows its tail click",
      "state.live = true;\n    state.suppressClick = true;" in DRAG)

# ---- B: the header reads as a disclosure ----------------------------------
check("B1 the group toggle says click, not grab",
      "font:inherit;color:inherit;cursor:pointer;text-align:left}" in ORBIT)
check("B2 the grip is still the grab handle",
      ".rowgrip{display:inline-block;cursor:grab" in ORBIT)
check("B3 the toggle is still the same one control (kebab/assign stop the bubble)",
      'body.querySelectorAll("tr.grp-head .grp-toggle").forEach(h => {' in ORBIT
      and 'body.querySelectorAll("[data-tmadd]").forEach(b => { b.onclick = (ev) => {' in ORBIT
      and 'ev.stopPropagation();' in ORBIT)

# ---- C: the ✨ animates while the LLM runs --------------------------------
run = ORBIT[ORBIT.index("async runTeamorgAutomate(){"):ORBIT.index("async loadReport(open){")]
check("C1 it takes the same in-place pulse as every other ✨",
      'spark.classList.add("gen-busy")' in run and 'spark.setAttribute("aria-busy", "true")' in run)
check("C2 and it is released in finally, not on the happy path only",
      "} finally {" in run
      and 'spark.classList.remove("gen-busy")' in run
      and run.index("} finally {") < run.index('spark.classList.remove("gen-busy")'))

# ---- D: enough steps to finish the creation ------------------------------
check("D1 the run asks for the budget a team needs",
      "max_steps: 10," in run)

# ---- E: the prompt the automation really sends ----------------------------
check("E1 relations are MANDATORY, not optional",
      "RELATIONS ARE PART OF THE CREATION" in PROMPT
      and "INCOMPLETE result" in PROMPT
      and "You MAY set an agent's `reports_to`" not in PROMPT)
# 2026-12-06 (21ebc16e1cdf): "ALL FIVE" became "ALL SIX" — `trigger` (the when-to-call
# line) is now a REQUIRED agent.create field. Pin updated for the new behaviour.
check("E2 the six fields are named, in ONE call",
      "ALL SIX" in PROMPT and "`name`" in PROMPT and "`role`" in PROMPT
      and "`prompt`" in PROMPT and "`team`" in PROMPT and "`reports_to`" in PROMPT
      and "`trigger`" in PROMPT and "ONE call" in PROMPT)
check("E3 the root rule: the lead is the only agent without a manager",
      "the LEAD is the only agent without a manager" in PROMPT)
check("E4 the old guards survive (models / cycles / scope / empty-only)",
      "NEVER change an agent's model" in PROMPT
      and "never create a cycle" in PROMPT
      and "outside the scope" in PROMPT
      and "context.only_empty" in PROMPT)
check("E5 the budget rule tells it what to do first",
      "do the WRITES FIRST" in PROMPT and "one `team.create`" in PROMPT)
check("E6 a new team of N agents means N NEW agents (no borrowing from another team)",
      "never pad the count with" in PROMPT and "borrowed from another team" in PROMPT)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
