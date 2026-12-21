#!/usr/bin/env python3
"""0342ea510974 — plan/task lists are compact, and the composer strip's panels
close when the sheet (bottom tab) changes.

Operator report (2026-12-21, phone screenshots):
  1) The Plan rows in the Inspector (Tasks sheet) and the compact task list
     above the message box read as widely spaced lines. Measured root cause:
     a `.task` row was 64-68px tall at a 363px viewport — the hover-only
     `.tmeta` strip (opacity:0) still took layout space (~84px wide plus a
     wrapped phantom line with the 24px rewind button), squeezing the label
     into extra wrapped lines.
  2) A panel opened from the strip above the message box (tasks/files/queue/
     background/goal — every `data-cs` tab) stayed painted over the next
     sheet after tapping the mobile bottom bar. The top-level page switches
     (Control/Market/Artifacts) already drop that chrome via
     `_closeSessionsChrome()`; the mobile sheet switch (`openTab`) did not.

Contract:
  A) `openTab` closes the sessions chrome (the ONE existing helper) on every
     sheet switch, and the helper is exported from 23-layout-boot.
  B) One shared compact rule at the end of app.css covers BOTH list surfaces
     (#inspector .task and .cs-body .task/.tb-row): tighter padding/margin/
     line-height, and `.tmeta` out of the flow (absolute overlay) so the
     invisible strip no longer sets the row height.
  C) The base `.task .tmeta` declaration other pins own stays untouched.

Run: python3 tests/acceptance/0342ea510974_plan_density_and_sheet_close.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


feed = src("webui", "assets", "app", "15-feed.js")
boot = src("webui", "assets", "app", "23-layout-boot.js")
css = src("webui", "assets", "app.css")

# ---- A. sheet switch closes the composer-strip panels -------------------------
m = re.search(r"function openTab\(name\)\s*\{(.*?)\n\}", feed, re.S)
check("A1 openTab exists", bool(m))
check("A2 openTab closes the sessions chrome on sheet switch",
      bool(m) and "_closeSessionsChrome();" in m.group(1))
check("A3 15-feed imports the ONE existing chrome closer from 23-layout-boot",
      "_closeSessionsChrome" in (re.search(r"import \{[^}]*\} from './23-layout-boot\.js'", feed, re.S).group(0)
                                 if re.search(r"import \{[^}]*\} from './23-layout-boot\.js'", feed, re.S) else ""))
check("A4 23-layout-boot exports _closeSessionsChrome",
      "_closeSessionsChrome" in boot.split("export {", 1)[1].split("};", 1)[0]
      if "export {" in boot else False)
check("A5 the closer still returns the borrowed strip panel (_csReturn)",
      "_csReturn();" in (re.search(r"function _closeSessionsChrome\(\)\s*\{(.*?)\n\}", boot, re.S).group(1)
                         if re.search(r"function _closeSessionsChrome\(\)\s*\{(.*?)\n\}", boot, re.S) else ""))
check("A6 every strip tab is a data-cs panel covered by the one closer (plan/files/queue/bg/goal)",
      all(('data-cs="%s"' % k) in src("webui", "index.html") for k in ("plan", "files", "queue", "bg", "goal")))

# ---- B. one shared compact rule for both list surfaces ------------------------
tail = css[css.rfind("2026-12-21"):] if "2026-12-21" in css else ""
check("B1 a dated compact block exists at the end of app.css", bool(tail))
check("B2 the compact block covers the Inspector Plan rows",
      "#inspector .task" in tail)
check("B3 the compact block covers the strip task rows (both .task and .tb-row)",
      ".cs-body .task" in tail and ".cs-body .tb-row" in tail)
check("B4 rows are tightened (line-height 1.3 and zero bottom margin in the block)",
      "line-height: 1.3" in tail and "margin-bottom: 0" in tail)
check("B5 the hover-only meta strip is out of flow in both surfaces (absolute overlay)",
      "#inspector .task .tmeta" in tail and ".cs-body .task .tmeta" in tail
      and "position: absolute" in tail)
check("B6 the compact strip rows lose their 26px floor",
      "min-height: 22px" in tail)

# ---- C. the base meta declaration other pins own is untouched ------------------
base = css.split(".task .tmeta {")[1].split("}")[0] if ".task .tmeta {" in css else ""
check("C1 base .task .tmeta keeps display:flex + margin-left:auto + opacity 0",
      "display: flex" in base and "margin-left: auto" in base and "opacity: 0" in base)

print("\n0342ea510974: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
