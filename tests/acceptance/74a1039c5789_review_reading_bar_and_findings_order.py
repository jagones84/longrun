"""74a1039c5789 — the review panel reads in order, never chaotically.

2026-12-17 (operator screenshots): the Reading bar wrapped into three ragged
rows — `Reading 1 of 11` + back-arrow + the wide `Mark Viewed & Next` button on
row 1, the forward-arrow orphaned on row 2, the file path dangling on row 3 —
and findings inside a focus area kept raw model order (a suggestion could sit
above a critical). The contract:

  A  findings are severity-ordered WITHIN each focus area
     (critical > warning > suggestion, then path, then line), while the
     focus areas themselves keep the model's own order.
  B  on a narrow panel the Reading bar is two clean rows: the nav row
     (Reading n of m + arrows), then the wide CTA on its own full-width row,
     then the path on its own full-width row — no orphaned arrow.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JS = os.path.join(ROOT, "webui", "assets", "app", "20-git.js")
CSS = os.path.join(ROOT, "webui", "assets", "app.css")

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (" :: " + str(detail) if detail else ""))


js = open(JS, encoding="utf-8").read()
css = open(CSS, encoding="utf-8").read()

# --- A: severity order inside a focus area, model order across areas --------
m = re.search(r"function _gitReviewGroups\(rv, vis\) \{[\s\S]*?\n\}", js)
check("A0 _gitReviewGroups is extractable", m is not None)
if m:
    harness = m.group(0) + """
const rv = { focus_areas: [{name: "Tests"}, {name: "Auth"}] };
const vis = [
  { id: "1", focus: "Auth", severity: "suggestion", path: "b.py", line: 5, source: "ai" },
  { id: "2", focus: "Auth", severity: "critical", path: "a.py", line: 9, source: "ai" },
  { id: "3", focus: "Auth", severity: "warning", path: "a.py", line: 2, source: "ai" },
  { id: "4", focus: "Tests", severity: "warning", path: "c.py", line: 1, source: "ai" },
  { id: "5", focus: "Tests", severity: "critical", path: "c.py", line: 3, source: "ai" },
  { id: "6", severity: "warning", path: "d.py", line: 1, source: "rule" },
];
console.log(JSON.stringify(_gitReviewGroups(rv, vis).map(g => ({
  name: g.name, ids: g.findings.map(f => f.id)
}))));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(harness)
        tmp = fh.name
    try:
        p = subprocess.run(["node", tmp], capture_output=True, text=True, timeout=30)
        groups = json.loads(p.stdout.strip()) if p.returncode == 0 else []
    finally:
        os.unlink(tmp)
    names = [g["name"] for g in groups]
    check("A1 focus areas keep the model's order", names[:2] == ["Tests", "Auth"], names)
    by = {g["name"]: g["ids"] for g in groups}
    check("A2 critical before warning before suggestion inside a focus area",
          by.get("Auth") == ["2", "3", "1"], by.get("Auth"))
    check("A3 severity order holds in every focus area",
          by.get("Tests") == ["5", "4"], by.get("Tests"))
    check("A4 rule findings still land in their own group",
          by.get("Rule checks") == ["6"], by)

# --- B: the narrow-panel Reading bar is two clean rows -----------------------
# The file carries several @media blocks: take the one that owns .gitrv-read.
block = ""
for m in re.finditer(r"@media \(max-width: 640px\) \{([\s\S]*?)\n  \}", css):
    if ".gitrv-read" in m.group(1):
        block = m.group(1)
        break
check("B1 narrow panel puts the wide CTA on its own full-width row",
      ".gitrv-next" in block and "flex: 1 1 100%" in block, block[:200])
check("B2 narrow panel puts the path on its own full-width row",
      ".gitrv-read-p" in block and "flex: 1 1 100%" in block)
check("B3 the nav arrows stay on the Reading row (not orphaned)",
      ".gitrv-read" in block and "order:" in block)
check("B4 the CTA label is still rendered (not deleted to fit)",
      "Mark Viewed &amp; Next" in js or "Mark Viewed & Next" in js)

print("\n---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
