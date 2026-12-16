#!/usr/bin/env python3
"""195b3277866a — agents role cell always opens role editor and dot menu expands group

WHY: the operator saw the edit dialog with ROLE void for GRAPHICS while the
session's ROLE.md existed (177 bytes), and for some agents the underneath
panel would not expand at all. Measured: `agents.json` carries the short
`role` label ONLY for `kind="team"` agents; every `kind="session"` record
(GRAPHICS A44, EVOLVE A43, DEBUGGER A45, GENERAL A25) has no `role` key at
all, while `~/.longrun/data/roles/<session>.md` exists for all of them.
In `03-agents.js` the role cell was a button only when `a.role` was truthy
(`a.role ? '<button … data-aprompt=…>' : '<span class="arole"></span>'`), so
those rows rendered an inert span: no door to the ROLE.md editor. The second
defect: the ⋮ menu called `togglePrompt()` directly, which never expands a
collapsed team group, so the editor landed inside `tr[hidden]` and looked
dead for every agent in a closed group.

Contract pinned here:
  * the role cell is ALWAYS the same `data-aprompt` button (empty label shows
    "—" but stays clickable) — one vocabulary, every cell opens its editor;
  * the ⋮ menu's "edit prompt" item goes through `openPrompt`, the door that
    expands the group first — no second implementation.

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/195b3277866a_agents_role_cell_always_opens_role_editor_and_dot_menu_expands_group.py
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


AGENTS_JS = _read("webui/assets/orbit/03-agents.js")


# ---- A) the role cell is ALWAYS a button ------------------------------------
check("A1 one role cell, always a data-aprompt button",
      AGENTS_JS.count('data-aprompt="') == 1, AGENTS_JS.count('data-aprompt="'))
check("A2 an empty label shows the em dash but stays clickable",
      'esc(a.role || "\\u2014")' in AGENTS_JS)
check("A3 the inert span is gone (no dead text cell)",
      '<span class="arole"></span>' not in AGENTS_JS)
check("A4 the role cell opens the same ROLE.md editor (one vocabulary)",
      'data-aprompt="' in AGENTS_JS
      and "this.openPrompt(a);" in AGENTS_JS)


# ---- B) the dot menu expands the group before opening ---------------------
check("B1 the dot-menu item goes through openPrompt (expands the group first)",
      "m.querySelector('[data-amenu=\"prompt\"]').onclick = () => { closePopover(); this.openPrompt(a); };"
      in AGENTS_JS)
check("B2 the dot menu no longer calls togglePrompt directly",
      "m.querySelector('[data-amenu=\"prompt\"]').onclick = () => { closePopover(); this.togglePrompt(a.session); };"
      not in AGENTS_JS)
check("B3 openPrompt still expands the group through the bound control",
      'head.querySelector(".grp-toggle")' in AGENTS_JS
      and "if (h && row.hidden) h.click();" in AGENTS_JS)


# ---- C) the dialog's `role` box is a LABEL, the prompt has its own door ----
check("C1 the box is named 'role label', not 'role'",
      '>role label</span>' in AGENTS_JS
      and '<span class="lbl" style="padding:0">role</span>' not in AGENTS_JS)
check("C2 the empty box explains where the prompt lives",
      'placeholder="a short label for the org table (the full prompt lives in ROLE.md)"'
      in AGENTS_JS)
check("C3 a door opens the real ROLE.md through the ONE opener",
      "data-aedit-openrole" in AGENTS_JS
      and "const openRole = m.querySelector('[data-aedit-openrole]');" in AGENTS_JS
      and "if (openRole) openRole.onclick = () => { closePopover(); this.openPrompt(a); };" in AGENTS_JS)
check("C4 the door flags an EMPTY ROLE.md instead of hiding it",
      r"\u270E open ROLE.md" in AGENTS_JS
      and r"(a.prompt_chars === 0) ? ' \u2731 empty'" in AGENTS_JS)


print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
