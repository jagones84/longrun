#!/usr/bin/env python3
"""de09bf1c9e28 — mobile multi-select for the Orbit Agents table.

WHY: the Agents table already had Ctrl/Cmd+click multi-select + right-click
'Assign N selected to team…' (fbb13bb54ea5). Neither gesture exists on a touch
screen: no Ctrl key, and a long press is not a right-click there. So a phone or
tablet could never bulk-assign agents to a team.

This adds two TOUCH doors onto the SAME this.checked set (no second set, no new
endpoint, no duplicated membership logic):
  A  long press (~500ms, cancelled by a move or a lift) on a row toggles its
     membership, and the trailing synthesized click is swallowed;
  B  a visible SELECT toggle in the Agents panel header (#agSelect) switches the
     table into tap-to-toggle mode;
  C  one shared _toggleChecked keeps set + .msel class in step for Ctrl+click,
     long press and select-mode tap alike;
  D  the ⋮ menu (which already carries 'Assign N selected to team…' when N > 1)
     stays reachable in select mode, and the picker still loops setTeamMembership;
  E  desktop behaviour is unchanged: Ctrl/Cmd+click + right-click still wired.

Deterministic: static source pins, no model, no server, no network.
Run: python3 tests/acceptance/de09bf1c9e28_mobile_touch_long_press_and_select_mode_toggle_for_agents_multi_select.py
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


JS = _read("webui/assets/orbit/03-agents.js")
APP = _read("webui/assets/orbit/09-app.js")
CSS = _read("webui/assets/orbit/orbit.css")
HTML = _read("src/longrun/orbit/web/orbit.html")

# ---- A) long press ----------------------------------------------------------
check("A1 a long press toggles the SAME checked set",
      "_bindLongPress(tr)" in JS and "_bindLongPress(tr){" in JS)
check("A2 the press is timed (setTimeout ~500ms)",
      "timer = setTimeout(" in JS and ", 500);" in JS)
check("A3 a move or a lift cancels it (touchmove/touchcancel clear)",
      'tr.addEventListener("touchmove", clear' in JS
      and '"touchcancel"' in JS)
check("A4 the trailing click after a firing press is swallowed",
      'tr.addEventListener("touchend"' in JS and "ev.preventDefault(); fired = false;" in JS)
check("A5 the press is bound to every row in bind()",
      'body.querySelectorAll("tr[data-sid]").forEach(tr => this._bindLongPress(tr));' in JS)

# ---- B) the visible SELECT toggle -------------------------------------------
check("B1 the Agents panel header carries #agSelect",
      'id="agSelect"' in HTML)
check("B2 the toggle is a real pressed control (aria-pressed)",
      'id="agSelect" aria-pressed="false"' in HTML)
check("B3 the app wires the toggle to toggleSelectMode()",
      '$("agSelect").onclick = () => this.agents.toggleSelectMode();' in APP)
check("B4 toggleSelectMode flips this.selMode and repaints the button",
      "toggleSelectMode(on){" in JS and "this.selMode = (on == null) ? !this.selMode : !!on;" in JS
      and 'b.setAttribute("aria-pressed", this.selMode ? "true" : "false");' in JS)
check("B5 the table wrapper is marked so CSS can show the select row affordance",
      'wrap.classList.toggle("selmode", this.selMode);' in JS and ".scroll.selmode" in CSS)

# ---- C) ONE toggle home ------------------------------------------------------
check("C1 _toggleChecked owns the set + class flip",
      "_toggleChecked(sid, tr){" in JS
      and 'if (tr) tr.classList.toggle("msel", this.checked.has(sid));' in JS)
check("C2 Ctrl/Cmd+click delegates to it (behaviour unchanged)",
      "if (ev.ctrlKey || ev.metaKey){" in JS and "this._toggleChecked(sid, tr);" in JS)
check("C3 the long press delegates to it",
      "fired = true; this._toggleChecked(tr.dataset.sid, tr);" in JS)
check("C4 select-mode tap delegates to it",
      "this._toggleChecked(tr.dataset.sid, tr);" in JS
      and "if (!this.selMode) return;" in JS)

# ---- D) the ⋮ menu + picker stay reachable ---------------------------------
check("D1 the select-mode handler lets the ⋮ through",
      'ev.target.closest("[data-amore]")' in JS)
check("D2 the bulk menu item is still conditional on N > 1",
      "const multi = this.checked.has(a.session) && this.checked.size > 1;" in JS)
check("D3 the picker still loops setTeamMembership (no new endpoint)",
      "await this.setTeamMembership(sid, b.dataset.mt, true, true);" in JS)
check("D4 the row menu is still bound to the ⋮ button",
      'body.querySelectorAll("[data-amore]").forEach(b => { b.onclick = (ev) => {' in JS)

# ---- E) desktop unchanged ---------------------------------------------------
check("E1 right-click still opens the row menu",
      "tr.oncontextmenu = (ev) => {" in JS and "this.openAgentMenu(ev, a," in JS)
check("E2 a plain click still focuses the row",
      "this.focusAgent(sid, true);" in JS)
check("E3 the msel highlight rule is untouched",
      "table.at tr.msel" in CSS and "table.at tr.rowsel" in CSS)

print("---")
ok = sum(RESULTS)
print("mobile multiselect: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
