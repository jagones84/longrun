#!/usr/bin/env python3
"""add4ec784bf3 — plan rows: deps hover-only, peek/hover carry deps+evidence, detail compact.

Operator report (2026-12-21, phone screenshot): the Plan panel looked
confusing — each row wrapped its deps chip (`↪ n1, n2, n3`) onto its own
line under the label, and the detail below repeated label + full evidence
text. The `.tmeta` strip was already hover-only (app.css), but `deps` was
left in the `.tmain` label flow, so it cost a line on narrow viewports.

Contract:
  A) `deps` renders inside `.tmeta` (hover/focus-only strip), NOT in `.tmain`.
  B) The row hover title (`_hover`) carries deps + evidence counts, so desktop
     hover loses nothing when deps leaves the flow.
  C) The touch long-press peek (`_todoPeek`) carries deps + evidence counts,
     so phone users keep that information without hover.
  D) `showNodeDetail` puts the full evidence text behind a collapsed
     `<details>` ("evidence details") instead of always-expanded repetition.

Run: python3 tests/acceptance/add4ec784bf3_plan_rows_deps_hover_only_peek_evidence_compact_detail.py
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


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


def body_of(text, start_marker, end_marker=None):
    i = text.find(start_marker)
    if i < 0:
        return ""
    j = text.find(end_marker, i) if end_marker else len(text)
    return text[i:j if j > 0 else len(text)]


rows = src("webui", "assets", "app", "14-models-approvals.js")
plan = src("webui", "assets", "app", "13-plan-goal.js")

one = body_of(rows, "const one = (n, depth)", "const seen = new Set();")
check("A0 taskTree/one found", bool(one))
check("A1 deps chip is inside the meta strip (ids + deps + ev)",
      "${ids}${deps}${ev}" in one)
check("A2 deps is NOT appended to the label body (.tmain flow)",
      "${esc(n.label)}</span>`;" in one and "${deps}`" not in one.split("const body =", 1)[-1].split(";", 1)[0]
      if "const body =" in one else False)
check("B1 _hover carries deps", "deps ${n.deps.join" in one)
check("B2 _hover carries evidence + source counts",
      "evidence" in one.split("_hover", 1)[-1].split("\n", 1)[0]
      and "source(s)" in one.split("_hover", 1)[-1].split("\n", 1)[0])

peek = body_of(plan, "function _todoPeek(n, anchor)", "function _longPress")
check("C0 _todoPeek found", bool(peek))
check("C1 peek shows deps", "deps: " in peek)
check("C2 peek shows evidence counts", "evidence: " in peek and "source(s)" in peek)

detail = body_of(plan, "function showNodeDetail(n)", "function _nodeJob")
check("D0 showNodeDetail found", bool(detail))
check("D1 evidence text is behind a collapsed <details>",
      "<details" in detail and "evidence details" in detail)
check("D2 the evidence div is nested in the details, not a bare sibling",
      '<details style="margin:4px 0"><summary class="remaining u-ptr">evidence details</summary><div style="white-space:pre-wrap;margin:4px 0">${esc(ev)}</div></details>' in detail)

print("\nadd4ec784bf3: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
