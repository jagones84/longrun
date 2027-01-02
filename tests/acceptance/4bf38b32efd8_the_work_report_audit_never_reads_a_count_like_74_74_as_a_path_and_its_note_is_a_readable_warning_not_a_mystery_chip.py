#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the work-report audit never reads a COUNT as a path, and its note is readable) — pins wording/structure/call-shape in harness; drift reddens it with the behaviour intact
"""4bf38b32efd8 — the work-report audit never reads a COUNT as a path, and its note is readable

WHY (operator, 2026-12-13, after a turn that deleted the NO-TEAM sessions):

  "why after final answers appear a sticking and blocking harness Report.audit?
   what is that? is it the verifier?"

`report.audit` is NOT the goal verifier. It is `harness/work_report.py` (Round 164,
arXiv:2611.25760): a DETERMINISTIC, no-model step that runs at the very end of every
turn and checks the answer's OWN claims (a passing test, a file produced/removed, a
command run, a commit, a push) against the turn's tool record. Measured on the live
session: the answer said

    "Deleted 74/74 sessions from the `__none__` (NO TEAM) scope via `session.delete`
     batch, 0 failed."

and the audit emitted

    "harness: this report makes 1 claim(s) its record does not establish —
     file-removed `74/74`. Required: a delete of that path this session."

— a FALSE ALARM: `74/74` is a COUNT, not a path. Two defects pinned here:

A. `_paths()` accepted any backticked `N/M` as a path, so a plain count became a
   "file-removed" claim. A checkable path names something and carries a LETTER.
B. the note rendered as a COLLAPSED `harness Report.audit · user` chip, so the operator
   could not tell what it was; it is a warning about the text above and must be readable.

Offline and deterministic: pure calls into `longrun.harness.work_report`; the two JS/CSS
checks are source pins (the renderer runs in the browser).

Run: python3 tests/acceptance/4bf38b32efd8_the_work_report_audit_never_reads_a_count_like_74_74_as_a_path_and_its_note_is_a_readable_warning_not_a_mystery_chip.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import work_report as W  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A. a count is not a path -------------------------------------------------
# The EXACT sentence the live audit misread (backticks included, as the answer had them).
_LIVE = ("DONE — Deleted 74/74 sessions from the `__none__` (NO TEAM) scope via "
         "`session.delete` batch, 0 failed.")
_claims = W.claims(_LIVE)
check("A1 the live sentence yields NO file claim",
      not [c for c in _claims if c["kind"] in ("file-removed", "file-produced")], _claims)
check("A2 and the audit of it is clean (no finding, no warning note)",
      W.audit(_LIVE, [])["unsupported"] == 0
      and W.message(W.audit(_LIVE, [])) == "", W.audit(_LIVE, []))

check("A3 a bare ratio is never a path", W._paths("done 1/2") == [], W._paths("done 1/2"))
check("A4 a dash ratio is never a path", W._paths("progress --/--") == [],
      W._paths("progress --/--"))

# ---- A4. …and a REAL path claim is still checked (no over-correction) ---------
check("A5 a real (lettered) path IS still a path",
      W._paths("Created `src/longrun/plan/goal.py`") == ["src/longrun/plan/goal.py"],
      W._paths("Created `src/longrun/plan/goal.py`"))
_ok_calls = [{"tool": "fs.write", "args": {"path": "src/x.py"}, "ok": True}]
check("A6 a real file claim with a WRITE in the record is supported",
      W.audit("Created `src/x.py`.", _ok_calls)["unsupported"] == 0,
      W.audit("Created `src/x.py`.", _ok_calls))
check("A7 the SAME claim with NOTHING in the record is still flagged (the audit still bites)",
      W.audit("Created `src/x.py`.", [])["unsupported"] == 1,
      W.audit("Created `src/x.py`.", []))

# ---- B. the note is readable, not a mystery chip ------------------------------
_JS = os.path.join(REPO, "webui", "assets", "app", "05-transcript.js")
_CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()
_js = open(_JS, encoding="utf-8").read()
check("B1 the renderer has a dedicated report.audit branch",
      'kind === "report.audit"' in _js)
check("B2 it renders a VISIBLE warning line (the `.hnote` rail), not a collapsed chip",
      'className = "hnote audit"' in _js and '\\u26a0 report audit: ' in _js)
check("B3 the note wraps instead of being a one-line row",
      ".hnote.audit { display: block; white-space: pre-wrap;" in _CSS)
check("B4 it says it is NOT the verifier (the operator's question, answered in the code)",
      "NOT the goal\n  // verifier" in _js or "is NOT the goal" in _js)

# ---- C. the audit stays deterministic (no model call in the module) -----------
_src = open(os.path.join(REPO, "src", "longrun", "harness", "work_report.py"),
            encoding="utf-8").read()
check("C1 no model/provider call anywhere in the audit module",
      "router_stream" not in _src and "from longrun.model" not in _src
      and "server.complete" not in _src)

print()
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
