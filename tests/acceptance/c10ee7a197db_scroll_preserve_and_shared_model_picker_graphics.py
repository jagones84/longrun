#!/usr/bin/env python3
"""c10ee7a197db — scroll preserve and shared model picker graphics

WHY: (1) The Prompt/ROLE.md panel (Orbit 03-agents + Sessions 11-context-costs)
is rebuilt by the 5s poll / roles.update events via innerHTML, which recreates
every textarea and resets its scrollTop to 0 — the operator scrolls, the panel
jumps back to the top. (2) The AI Review model picker and the Orbit agent model
editor used divergent graphics: review host had no .model-menu styling (CSS was
#modelMenu-only) and Orbit used a native <select> while chat uses a custom
grouped list with search. One shared .model-menu surface fixes both.

Run: python3 tests/acceptance/c10ee7a197db_scroll_preserve_and_shared_model_picker_graphics.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


css = _read("webui/assets/app.css")
orbit_css = _read("webui/assets/orbit/orbit.css")
models = _read("webui/assets/app/14-models-approvals.js")
agents = _read("webui/assets/orbit/03-agents.js")
rules = _read("webui/assets/app/11-context-costs.js")
git = _read("webui/assets/app/20-git.js")

# --- 1) Scroll preservation -------------------------------------------------
check("Orbit agents render preserves ROLE.md textarea scrollTop across poll rebuild",
      "_prevScroll" in agents and "scrollTop" in agents
      and "textarea[data-p='role']" in agents)
check("Orbit agents render preserves panel scroll (agTableWrap)",
      "_wrapScroll" in agents and "agTableWrap" in agents)
check("Rules panel preserves textarea scrollTop across rebuild",
      "_prevScrolls" in rules and "scrollTop" in rules)
check("Git review instructions preserve scroll across re-render",
      "_scrollTop" in git and "data-gitrev-instr" in git)

# --- 2) Shared model picker graphics ----------------------------------------
check("app.css defines generic .model-menu surface (not #modelMenu-only)",
      ".model-menu .mh" in css and ".model-menu .mi" in css
      and ".model-menu .mm-bar" in css)
check("orbit.css defines the same .model-menu surface",
      ".model-menu .mh" in orbit_css and ".model-menu .mi" in orbit_css)
check("chat picker tags its box with model-menu class",
      'classList.add("model-menu")' in models)
check("review picker host gets model-menu class and current ref",
      'classList.add("model-menu")' in git and "current:" in git)
check("non-chat hosts hide the compaction bar (pure model list)",
      'bar.style.display = "none"' in models)
check("Orbit agent model uses shared .model-menu list, not native select",
      'class="model-menu"' in agents and "data-aedit-f=\"model\"" in agents
      and "<select" not in agents.split("openAgentEditor")[1].split("openPrompt")[0].split("reports_to")[0]
      if "openAgentEditor" in agents else False)
check("Orbit model list supports search filter",
      "data-msearch" in agents and "data-mlist" in agents)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
