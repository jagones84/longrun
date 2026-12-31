#!/usr/bin/env python3
"""6b57a6797dcd — ctx missing file row label and badge are separated

WHY: in Context > Files, missing-file rows rendered glued
(`evolution.pyno longer on disk`, `SKILL.mdno longer on disk`) because the
`exists === false` branch in 11-context-costs.js emitted
`<span>${label}</span><span class="cn">no longer on disk</span>` with no
separator, and `.ctxitem` is display:block (no flex gap). The fix separates
label and badge in that one branch only; the row stays non-clickable.

Run: python3 tests/acceptance/6b57a6797dcd_ctx_missing_file_row_label_and_badge_are_separated.py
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


with open(os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js"), encoding="utf-8") as f:
    js = f.read()

lines = [ln for ln in js.splitlines() if "exists === false" in ln and "no longer on disk" in ln]
check("missing-file branch present exactly once", len(lines) == 1, lines)
line = lines[0] if lines else ""

check("label and badge separated by whitespace or margin class",
      bool(re.search(r"</span>\s+<span class=\"cn\">", line))
      or bool(re.search(r"</span>\s*<span class=\"[^\"]*(?:gap|ml-|ms-|me-|mx-)[^\"]*\">no longer on disk", line)),
      line.strip()[:300])
check("no glued </span><span between label and badge",
      '</span><span class="cn">no longer on disk' not in line,
      line.strip()[:300])
check("missing row is not a data-open button",
      "data-open" not in line and "no longer on disk" in line, line.strip()[:200])
check("missing branch precedes data-open file branch",
      js.find("exists === false") < js.find('if (it.path) return `<button type="button" class="ctxitem" data-open='))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
