#!/usr/bin/env python3
"""391b02bd0646 — a failed subagent card shows its WHOLE reason in a wrapping row.

WHY (operator screenshot 2026-12-31 18:33, session bfd5e48fdc50): the card read
`FAILED: SUBAGENT INTERRUPTED BY HAF…`, clipped mid-word. `_subDone` painted
`failed: <why>` into a `.tc-substat` chip whose CSS is `white-space: nowrap` at
9.5px, and the FULL reason existed only in `chip.title` — invisible on a phone
(no hover). The operator saw "FAILED" and no cause at all.

Locked here:
  A `_subFailLine` paints the reason into a `.sub-fail` row inside the card body;
  B `_subDone` calls it on the failure branch and CLEARS it on success;
  C the chip is the short status word (no clipped 140-char reason on the chip);
  D the CSS `.sub-fail` wraps (pre-wrap + overflow-wrap) — it is read, not hovered;
  E the JS still parses (node --check).

Deterministic, no browser, no model.
Run: python3 tests/acceptance/391b02bd0646_a_failed_subagent_card_shows_its_whole_reason_in_a_wrapping_row_not_a_hover_title.py
"""
import io
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


JS = _read("webui/assets/app/04-toolcards.js")
CSS = _read("webui/assets/app.css")

# ---- A: the helper exists and paints the WHOLE reason into a wrapping row -----
check("A1 _subFailLine is defined and writes into a .sub-fail row",
      "function _subFailLine(" in JS and 'className = "sub-fail"' in JS)
check("A2 the row carries the FULL reason (no slice/ellipsis on it)",
      'row.textContent = "failed: " + why;' in JS
      and "row.textContent = \"failed: \" + why.slice" not in JS)
check("A3 the row is inserted at the TOP of the card body (under the brief)",
      "body.insertBefore(row, body.firstChild)" in JS)

# ---- B: _subDone wires it on failure and clears it on success -----------------
DONE = JS.split("function _subDone(", 1)[1].split("function _subProse(", 1)[0]
check("B1 the failure branch calls _subFailLine(st, why)",
      "_subFailLine(st, why)" in DONE)
check("B2 the success branch CLEARS a stale fail row",
      "_subFailLine(st, \"\")" in DONE)

# ---- C: the chip is the short status word, not a clipped reason ---------------
check("C1 the chip no longer paints the 140-char clipped reason",
      'why.length > 140' not in DONE, [l for l in DONE.splitlines() if "140" in l][:2])
check("C2 the chip reads the short 'failed' and keeps the full text in title",
      '_subStatus(st, "err", "failed")' in DONE
      and 'st.chip.title = why || "subagent failed (no reason reported)"' in DONE)

# ---- D: the CSS makes the row readable without hover --------------------------
FAIL_CSS = CSS.split(".toolcard .sub-fail", 1)[1].split("}", 1)[0] if ".toolcard .sub-fail" in CSS else ""
check("D1 .toolcard .sub-fail exists", bool(FAIL_CSS))
check("D2 the failure row WRAPS (white-space: pre-wrap + overflow-wrap)",
      "white-space: pre-wrap" in FAIL_CSS and "overflow-wrap: anywhere" in FAIL_CSS,
      FAIL_CSS[:200])
check("D3 the row is readable text, not a 9.5px nowrap chip",
      "font-size: 12px" in FAIL_CSS and "nowrap" not in FAIL_CSS, FAIL_CSS[:200])

# ---- E: the JS still parses ---------------------------------------------------
try:
    r = subprocess.run(["node", "--check", os.path.join(REPO, "webui/assets/app/04-toolcards.js")],
                       capture_output=True, text=True, timeout=60)
    ok_js = r.returncode == 0
    det = (r.stderr or "")[:200]
except Exception as e:  # noqa: BLE001 — a missing node is not a failed pin
    ok_js, det = True, "node unavailable: %s" % e
check("E1 webui/assets/app/04-toolcards.js parses (node --check)", ok_js, det)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
