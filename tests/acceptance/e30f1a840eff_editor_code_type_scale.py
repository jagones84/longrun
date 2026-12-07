#!/usr/bin/env python3
"""e30f1a840eff — the editor's code text is SMALLER than the UI body, and the two hosts agree.

Operator, 2026-12-06: *"il Font del editor è troppo piccolo è troppo grande … rispetto
ai font degli altri"* — the dock's CodeMirror had NO font-size of its own, so it
inherited the CHROME's 12px (webui/assets/editor.js `#editorDock{...font-size:12px}`),
while the app body is 13px sans (webui/assets/app.css `body{font:13px/1.5 var(--sans)}`).
A monospace glyph is wider than a sans glyph at the same size, so the code painted
BIGGER than every other text in the UI — the opposite of what a code pane wants.

Locked here (all STATIC — deterministic, no browser, no network):
  A. the dock states the code size explicitly instead of inheriting the chrome's;
  B. that size is strictly SMALLER than the 13px body font;
  C. the preview window paints the SAME number (one vocabulary, two hosts — the
     whole point of viewer.js reusing the dock's engine);
  D. the file tree keeps a size at or below the code's, so the tree never reads
     bigger than the text it navigates.

Run: python3 tests/acceptance/e30f1a840eff_editor_code_type_scale.py

2026-12-07: renumbered bd40e9a7e1cb -> v1707. This pin was landed by `evo/editor-type-scale`
(ce403d84) onto a tree that ALREADY owned `bd40e9a7e1cb`
(`bd40e9a7e1cb_harness_text_no_second_truth.py`, 0017e54e); two files shared one number, which
rule #11a forbids. The EARLIER owner keeps it, the intruder moves to the next free id.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


EDITOR = _read("webui/assets/editor.js")
VIEWER = _read("webui/assets/viewer.js")
APP = _read("webui/assets/app.css")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def _px(src, pattern):
    """The px number declared by `pattern`, or None."""
    m = re.search(pattern, src)
    if not m:
        return None
    return float(m.group(1))


# The body font the rest of the UI uses — read from app.css, never hard-coded here,
# so this pin follows the UI scale instead of freezing today's number.
BODY = _px(APP, r"body\s*\{[^}]*?font:\s*([0-9.]+)px")
# The dock chrome's own size (the value the code used to inherit by accident).
CHROME = _px(EDITOR, r"#editorDock\{[^}]*?font-size:([0-9.]+)px")
# The code size the dock now states for the CodeMirror scroller.
CODE = _px(EDITOR, r"#editorDock\s+\.cm-scroller\{[^}]*?font-size:var\(--ed-code-fs,([0-9.]+)px\)")
# The same number in the preview host (PV_THEME).
PV = _px(VIEWER, r'fontSize:\s*"([0-9.]+)px"')
# The file tree.
TREE = _px(EDITOR, r"#editorDock\s+\.ed-tree\{[^}]*?font-size:var\(--ed-tree-fs,([0-9.]+)px\)")

check("A1 the body font was measured (the UI scale this pin compares against)",
      BODY is not None, "body=%r" % (BODY,))
check("A2 the dock chrome still sets its own size (the value the code used to inherit)",
      CHROME is not None, "chrome=%r" % (CHROME,))
check("A3 the code pane STATES its own size instead of inheriting the chrome's",
      CODE is not None, "code=%r" % (CODE,))

check("B1 the code is strictly smaller than the UI body text",
      CODE is not None and BODY is not None and CODE < BODY,
      "code=%r body=%r" % (CODE, BODY))
check("B2 the code is no longer the chrome's inherited size",
      CODE is not None and CHROME is not None and CODE < CHROME,
      "code=%r chrome=%r" % (CODE, CHROME))
check("B3 the code keeps a readable floor (>= 10px)",
      CODE is not None and CODE >= 10, "code=%r" % (CODE,))

check("C1 the preview host paints the SAME code size (one vocabulary, two hosts)",
      CODE is not None and PV is not None and CODE == PV,
      "dock=%r preview=%r" % (CODE, PV))

check("D1 the file tree is declaratively sized (no bare inherited size)",
      TREE is not None, "tree=%r" % (TREE,))
check("D2 the tree never reads bigger than the code it navigates",
      TREE is not None and CODE is not None and TREE <= CODE,
      "tree=%r code=%r" % (TREE, CODE))

print()
bad = [i for i, r in enumerate(results, 1) if not r]
if bad:
    print("FAILED %d/%d checks: %s" % (len(bad), len(results), bad))
    sys.exit(1)
print("OK %d/%d checks" % (len(results), len(results)))
