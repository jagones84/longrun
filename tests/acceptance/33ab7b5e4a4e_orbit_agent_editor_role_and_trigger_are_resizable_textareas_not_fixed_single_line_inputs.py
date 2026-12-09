#!/usr/bin/env python3
"""33ab7b5e4a4e — orbit agent editor role and trigger are resizable textareas.

Operator (2026-12-10, screenshot): the agent editor's role and when-to-call
boxes are tiny fixed single-line inputs — a long prompt cannot be written in
them. They must be text editors: multi-line, resizable, roomy.

Contract:
  A) role and trigger edit as <textarea> (rows >= 2, resize:vertical), not
     <input> — name stays a single-line input;
  B) the popover is wide enough for the editors (min-width >= 320px);
  C) save + the AI draft still flow through `.value` (textareas carry it too).

Deterministic, offline: static pins on webui/assets/orbit/03-agents.js.
Run: python3 tests/acceptance/33ab7b5e4a4e_orbit_agent_editor_role_and_trigger_are_resizable_textareas_not_fixed_single_line_inputs.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:240]) if detail and not ok else ""))


with open(os.path.join(REPO, "webui", "assets", "orbit", "03-agents.js"),
          encoding="utf-8") as f:
    JS = f.read()

m_role = re.search(r'<textarea[^>]*data-aedit-f="role"[^>]*>', JS)
check("A1 role edits in a textarea, not a single-line input",
      m_role is not None and '<input class="inp" data-aedit-f="role"' not in JS,
      (m_role.group(0)[:160] if m_role else "no role textarea"))
check("A2 the role editor is roomy and resizable",
      bool(m_role) and 'rows="3"' in m_role.group(0)
      and "resize:vertical" in m_role.group(0),
      (m_role.group(0)[:200] if m_role else ""))

m_trig = re.search(r'<textarea[^>]*data-aedit-f="trigger"[^>]*>', JS)
check("A3 when-to-call edits in a textarea, not a single-line input",
      m_trig is not None and '<input class="inp" data-aedit-f="trigger"' not in JS,
      (m_trig.group(0)[:160] if m_trig else "no trigger textarea"))
check("A4 the when-to-call editor is roomy and resizable",
      bool(m_trig) and 'rows="3"' in m_trig.group(0)
      and "resize:vertical" in m_trig.group(0),
      (m_trig.group(0)[:200] if m_trig else ""))

check("A5 name stays a single-line input",
      '<input class="inp" data-aedit-f="name"' in JS)

_widths = [int(m.group(1)) for m in
           re.finditer(r"min-width:(\d+)px;white-space:normal", JS)]
check("B1 the editor popover fits the text editors (name form >= 320px wide)",
      bool(_widths) and max(_widths) >= 320, str(_widths))

check("C1 save reads .value (works for textareas too)",
      "m.querySelectorAll('[data-aedit-f]')" in JS
      and "patch[el.dataset.aeditF] = (el.value || \"\").trim()" in JS)
check("C2 the AI draft writes .value into the trigger field",
      "m.querySelector('[data-aedit-f=\"trigger\"]')" in JS
      and "inp.value = String(r.text || \"\").trim()" in JS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
