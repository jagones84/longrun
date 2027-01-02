#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (review checklist commit group header carries one disclosure caret not two) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""e7be27eb57df — review checklist commit group header carries one disclosure caret not two

WHY: operator (2026-12-16, screenshot of the Git panel's review CHECKLIST):
*"perché c'è una doppia freccetta … ne basta una"* — the per-commit group header
showed TWO carets. The panel's anatomy already paints ONE chevron for every
summary: `#inspector details > summary::before` in the rail and the twin
`.gitsc.wide details > summary::before` in the expanded window (the sections'
own comment says a second span "was the double arrow the operator kept
seeing"). But `_gitReviewCommitHtml` ALSO drew its own `<span
class="gitrv-chev">▾</span>` inside the commit group's summary, so that one
header carried both markers while every other disclosure in the panel
(checks, AI runs, findings, sections) carries only the painted one.

Pinned here:

  * the commit-group builder draws NO caret span of its own (`gitrv-chev`
    appears nowhere in the JS or the CSS);
  * the group stays ONE `<details class="gitrv-commit">` with a
    `<summary class="gitrv-ch">` — a single toggle, CLOSED by default (a commit
    click must not auto-expand findings), so the painted ::before is the only caret;
  * the group's file list still renders inside it (`gitrv-files` built from
    `_gitReviewFileRow`), so every file stays reachable under that one caret;
  * the ONE caret source is intact: both ::before rules still exist in the CSS;
  * the module still parses.

Deterministic, no server, no network.
Run: python3 tests/acceptance/e7be27eb57df_review_checklist_commit_group_header_carries_one_disclosure_caret_not_two.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8") as f:
    JS = f.read()
with open(os.path.join(REPO, "webui", "assets", "app.css"),
          encoding="utf-8") as f:
    CSS = f.read()

_b = JS.find("function _gitReviewCommitHtml")
_e = JS.find("function _gitReviewPlanHtml", _b)
BUILDER = JS[_b:_e] if 0 <= _b < _e else ""

check("builder: _gitReviewCommitHtml is found", bool(BUILDER))
check("caret: the commit group draws no caret span of its own",
      "gitrv-chev" not in BUILDER and "gitrv-chev" not in JS,
      "gitrv-chev still referenced in 20-git.js")
check("caret: no .gitrv-chev rule is left in the CSS", "gitrv-chev" not in CSS,
      "gitrv-chev still referenced in app.css")
check("toggle: the group is one <details class=\"gitrv-commit\"> (closed by default)",
      '<details class="gitrv-commit">' in BUILDER and '<details class="gitrv-commit" open>' not in BUILDER)
check("toggle: its header is the single <summary class=\"gitrv-ch\">",
      '<summary class="gitrv-ch">' in BUILDER)
check("files: the file list still renders inside the group",
      "gitrv-files" in BUILDER and "_gitReviewFileRow" in BUILDER)
check("caret source: the rail paints the one chevron for every summary",
      "#inspector details > summary::before" in CSS)
check("caret source: the expanded window paints the same one chevron",
      ".gitsc.wide details > summary::before" in CSS)

if shutil.which("node"):
    with tempfile.TemporaryDirectory() as tmp:
        mjs = os.path.join(tmp, "20-git.mjs")
        with open(mjs, "w", encoding="utf-8") as f:
            f.write(JS)
        p = subprocess.run(["node", "--check", mjs],
                           capture_output=True, text=True, timeout=60)
        check("js: 20-git.js still parses as a module", p.returncode == 0,
              (p.stderr or "")[:200])
else:
    print("SKIP js: node is not installed")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
