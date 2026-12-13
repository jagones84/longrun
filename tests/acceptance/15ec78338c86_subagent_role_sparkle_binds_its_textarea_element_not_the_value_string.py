#!/usr/bin/env python3
"""15ec78338c86 — subagent role sparkle binds its textarea element not the value string

WHY: opening Settings ▸ Subagents threw, in the console, four times per render:
`Uncaught (in promise) TypeError: _f.addEventListener is not a function`.

Measured live 2026-12-14 (Chrome DevTools MCP, served SHA afd74eb4): the role card's
✨ called `mountSparkle(row, "subagent.brief", { field: () => ta.value, … })`. In
`mountSparkle` the field is read as an ELEMENT — `const _f = field(); if (_f)
_f.addEventListener("input", _syncName);` and `runGenerate(surfaceId, field(), …)`
reads `field.value`. A string has no `addEventListener`, so the listener threw, and
`_name()` read `f.value` off a string (undefined) so the ✨ never saw the box as
filled. Every other caller passes an element (`field: _ta`, `field: f`).

The pin is source-structural (the mount is browser-only): one element contract, no
value-string caller left. Deterministic: reads one file, no server, no model.

Run: python3 tests/acceptance/15ec78338c86_subagent_role_sparkle_binds_its_textarea_element_not_the_value_string.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(SRC, encoding="utf-8") as _fh:
    JS = _fh.read()

# The subagent.brief mount block (from its mountSparkle( call to the next `context:`).
_m = re.search(r'mountSparkle\(row,\s*"subagent\.brief",\s*\{(.*?)context:', JS, re.S)
BLOCK = _m.group(1) if _m else ""

check("A1 the subagent.brief mount exists", bool(BLOCK), BLOCK[:120])
check("A2 its field is the textarea ELEMENT, not its value string",
      re.search(r"\bfield:\s*ta\b", BLOCK) is not None
      and "ta.value" not in re.sub(r"//[^\n]*", "", BLOCK),
      BLOCK[:200])
# No caller anywhere may pass a `.value` as the field (the mount reads it as an element).
_bad = [ln for ln in JS.splitlines()
        if re.search(r"\bfield:\s*\(?\s*\)?\s*=>\s*[\w.$]+\.value", ln)]
check("A3 no mountSparkle caller passes a value string as `field`", not _bad, _bad[:2])
check("A4 the mount still treats the field as an element",
      "const _f = field();" in JS and 'if (_f) _f.addEventListener("input", _syncName);' in JS)
check("A5 runGenerate still reads the field as an element",
      "current: field ? field.value : " in JS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
