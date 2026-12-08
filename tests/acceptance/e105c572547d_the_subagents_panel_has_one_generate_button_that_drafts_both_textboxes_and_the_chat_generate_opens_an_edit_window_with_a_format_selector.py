#!/usr/bin/env python3
"""e105c572547d — one generate button drafts both role textboxes; the chat generate
opens an edit window with a format selector.

Operator: "why two buttons automate in the subagent panel? one shall make both the
edits textboxes" and "the auto-generate chat box message shall open edit so user can
paste what he wants ... two steps".

Measured: both halves landed with e67c703c (merged into Experimental-Refactor):
  * subRenderRoles mounts ONE sparkle per role card (the subagent.trigger sparkle is
    gone); its onText fills BOTH textareas and calls ta.oninput()/tg.oninput();
  * genBar carries the twoStep opt (chat.prompt pairs entry): the first click opens
    #cmpTwoStep (textarea + FORMAT selector detailed/formal/concise/humouristic), the
    editor's own sparkle runs the SAME surface with {instruction, format} and writes
    into the composer; the second click closes it.

This pin guards BOTH against regression, as text on the shipped JS (no browser).
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


P = os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js")
with open(P, encoding="utf-8") as fh:
    SRC = fh.read()

# ---- PART B: one sparkle, both textboxes ---------------------------------
i = SRC.find("function subRenderRoles")
j = SRC.find("function subAddRole", i)
seg = SRC[i:j if j > 0 else i + 6000]
check("B1 exactly ONE brief sparkle per role card",
      len(re.findall(r'mountSparkle\(row,\s*"subagent\.brief"', seg)) == 1,
      str(len(re.findall(r'mountSparkle\(row,\s*"subagent\.brief"', seg))))
check("B2 the trigger sparkle is gone",
      len(re.findall(r'mountSparkle\(row,\s*"subagent\.trigger"', seg)) == 0)
check("B3 the survivor drafts BOTH boxes and persists",
      re.search(r"ta\.value\s*=", seg) is not None
      and re.search(r"tg\.value\s*=", seg) is not None
      and re.search(r"ta\.oninput\(\)", seg) is not None
      and re.search(r"tg\.oninput\(\)", seg) is not None)

# ---- PART C: two-step edit-then-generate --------------------------------
bar = re.search(r"function genBar\(surfaceId, opts\) \{([\s\S]*?)\n\}", SRC)
GB = bar.group(1) if bar else ""
check("C1 genBar branches on the twoStep opt", "opts.twoStep" in GB)
check("C2 the editor holds a textarea and a format selector",
      'cmpTwoStep' in GB
      and re.search(r'createElement\("textarea"\)', GB) is not None
      and all(f in GB for f in ('"detailed"', '"formal"', '"concise"', '"humouristic"')))
check("C3 the editor's sparkle runs the SAME surface (no second route)",
      re.search(r"runGenerate\(surfaceId,\s*_inp", GB) is not None)
check("C4 the pair opts chat.prompt into twoStep",
      'chat.prompt' in SRC and 'twoStep' in SRC)
check("C5 a second click closes the editor",
      re.search(r"host\.remove\(\)", GB) is not None)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
