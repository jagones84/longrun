#!/usr/bin/env python3
"""fbb13bb54ea5 — Ctrl/Cmd+click multi-select agents + right-click Assign N to team.

WHY: assigning one agent to a team from the Orbit Agents table is a row-by-row
affair (`⊞ teams…` → one checkbox picker per agent). Bulk operations exist only
per-TEAM (the header kebab), never per-SELECTION: there was no way to grab a
handful of agents and put them all in one team. This adds a Ctrl/Cmd+click
multi-select (a `checked` Set of session ids, toggled WITHOUT moving the
`focusAgent` selection) and a right-click menu item that assigns every selected
session to one team through the SAME `setTeamMembership` — no new endpoint, no
duplicated membership logic.

Contract pinned here (static pins on webui/assets/orbit/03-agents.js + orbit.css):
  A  the view holds a `checked` Set and the row renderer tags selected rows with
     a `.msel` class (so the highlight survives every poll rebuild);
  B  Ctrl/Cmd+click (ev.ctrlKey || ev.metaKey) toggles membership and RETURNS
     (never calls focusAgent); a plain click still calls focusAgent;
  C  the row menu gains "Assign N selected to team…" ONLY when the right-clicked
     row is in the set AND size > 1; a single-agent menu is unchanged;
  D  the bulk item opens a team picker and loops `setTeamMembership` per session
     (keepOpen through the loop, ONE onChanged at the end) — no second endpoint;
  E  orbit.css carries a `.msel` rule distinct from `.rowsel`.

Deterministic: static source pins, no model, no server, no network.
Run: python3 tests/acceptance/fbb13bb54ea5_ctrl_click_multi_select_agents_and_right_click_assign_selected_to_team.py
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
CSS = _read("webui/assets/orbit/orbit.css")


# ---- A) the selected set and its render -------------------------------------
check("A1 the view holds a `checked` Set of session ids",
      "this.checked = new Set();" in JS)
check("A2 the row renderer tags a selected row with .msel",
      'class="msel"' in JS and "this.checked.has(a.session)" in JS)
check("A3 the .msel class is re-added on every rebuild (survives poll)",
      'class="msel"\' : \'\'' in JS
      and "this.checked.has(a.session) ?" in JS)

# ---- B) Ctrl/Cmd+click toggles, plain click focuses -------------------------
check("B1 Ctrl/Cmd+click toggles membership (ev.ctrlKey || ev.metaKey)",
      "(ev.ctrlKey || ev.metaKey)" in JS)
check("B2 the toggle never moves focusAgent (it returns after toggling)",
      "if (ev.ctrlKey || ev.metaKey){" in JS and "this.checked.add(sid);" in JS
      and "this.checked.delete(sid);" in JS)
check("B3 the class flips in place on toggle",
      'tr.classList.toggle("msel", this.checked.has(sid));' in JS)
check("B4 a plain click still calls focusAgent",
      "this.focusAgent(sid, true);" in JS)

# ---- C) the bulk menu item is conditional -----------------------------------
check("C1 the menu computes the multi condition (in-set AND size > 1)",
      "const multi = this.checked.has(a.session) && this.checked.size > 1;" in JS)
check("C2 the bulk item labels the count",
      "Assign ' + this.checked.size + ' selected to team" in JS)
check("C3 the bulk item is emitted only when `multi`",
      "multi ? '<button type=\"button\" class=\"btn ghost mi\" data-amenu=\"assignsel\">" in JS)
check("C4 the single-agent menu still carries the plain teams item",
      'data-amenu="teams">⊞ teams…</button>' in JS)

# ---- D) the picker loops the SAME setTeamMembership -------------------------
check("D1 the bulk item opens a team picker",
      "openMultiTeamPicker(ev)" in JS
      and 'data-amenu="assignsel"]\').onclick' in JS)
check("D2 the picker iterates the selected set",
      "const sids = [...this.checked];" in JS)
check("D3 one setTeamMembership call per selected session (no second endpoint)",
      "await this.setTeamMembership(sid, b.dataset.mt, true, true);" in JS)
check("D4 the loop refreshes ONCE (onChanged deferred through the loop)",
      "this.onChanged = null;" in JS and "this.onChanged = _oc;" in JS)
check("D5 the assign keeps the roster truthful (keepOpen=true)",
      ", true, true);" in JS)

# ---- E) the CSS --------------------------------------------------------------
check("E1 orbit.css carries a .msel rule distinct from .rowsel",
      "table.at tr.msel" in CSS and "table.at tr.rowsel" in CSS)

print("---")
ok = sum(RESULTS)
print("multiselect: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
