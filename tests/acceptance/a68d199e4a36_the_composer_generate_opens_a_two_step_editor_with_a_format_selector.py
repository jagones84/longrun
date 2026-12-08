#!/usr/bin/env python3
"""a68d199e4a36 - the composer generate opens a TWO-STEP editor.

Operator: "the autogenerate chat box message shall open edit so user can paste what
he want the prompt to be generated ... different format already present selectable:
detailed, formal, humoristic ... and after that the generate can start by clicking
again the generate icon in the new open window".

Measured: the composer sparkle (`chat.prompt`, hosted at #cmpSpark) generated
IMMEDIATELY on the first click (genBar btn.onclick -> runGenerate). The fix adds a
`twoStep` opt consumed by genBar: the first click opens a small editor (textarea +
FORMAT selector: detailed/formal/concise/humouristic) and the editor's OWN sparkle
runs the SAME surface (`chat.prompt`, one generation route) with the operator's text
+ the chosen format as context, writing the result into THE COMPOSER.

Pinned as text on the shipped JS: the pairs entry carries twoStep; genBar branches on
it; the editor holds a textarea + a 4-format selector; the editor sparkle calls
runGenerate with the SAME surface id and no twoStep (no second route).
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

# ---- A. the pairs entry is two-step --------------------------------------
pairs_i = SRC.find('["chat.prompt", "#inp", "#cmpSpark"')
pairs_end = SRC.find("]", pairs_i) + 1   # include the closing bracket
row = pairs_i >= 0 and SRC[pairs_i:pairs_end].rstrip().endswith("true]")
check("A1 the chat.prompt pair opts into twoStep", bool(row),
      "twoStep entry present" if row else "ABSENT")

# ---- B. genBar branches on it -------------------------------------------
bar = re.search(r"function genBar\(surfaceId, opts\) \{([\s\S]*?)\n\}", SRC)
check("B1 genBar is locatable", bool(bar))
GB = bar.group(1) if bar else ""
check("B2 genBar reads the twoStep opt",
      "opts.twoStep" in GB or "twoStep" in GB)
check("B3 the plain path still runs immediately when NOT twoStep",
      re.search(r"if \(!opts\.twoStep\) \{ runGenerate\(", GB) is not None)

# ---- C. the editor: textarea + format selector ---------------------------
check("C1 the editor holds a textarea (the paste box)",
      'cmpTwoStep' in GB and re.search(r'createElement\("textarea"\)', GB) is not None)
check("C2 the editor offers the four formats",
      all(f in GB for f in ('"detailed"', '"formal"', '"concise"', '"humouristic"')))
check("C3 the editor has its OWN sparkle",
      re.search(r'_spark', GB) is not None and "gen-spark" in GB)

# ---- D. ONE generation route --------------------------------------------
check("D1 the editor sparkle runs the SAME surface id (no second route)",
      re.search(r"_spark\.onclick\s*=\s*\(\)\s*=>\s*runGenerate\(surfaceId", GB) is not None)
check("D2 the result lands in the COMPOSER field",
      re.search(r"const _inp = field\(\);", GB) is not None
      and re.search(r"runGenerate\(surfaceId, _inp", GB) is not None)
check("D3 a second click while open CLOSES the editor (idempotent toggle)",
      re.search(r'getElementById\("cmpTwoStep"\)', GB) is not None
      and re.search(r"host\.remove\(\)", GB) is not None)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
