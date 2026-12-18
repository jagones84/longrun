#!/usr/bin/env python3
"""a36d67d0b0d1 — mobile approval pill is a direct touch toggle.

WHY: on a phone the #apprPill is a 30px glyph whose only door was
Settings > Tools & approvals > Approval mode — buried, and the autonomous
"FULL - never ask" mode was effectively unreachable by touch. Now a tap on a
coarse pointer / narrow viewport toggles normal<->full directly through the
SAME POST /api/tools {approvals:{mode}} the Settings seg uses, with a
uiConfirm guard before FULL. Desktop click still opens Settings.

Contract pinned here (static pins):
  A  touch detection: (pointer: coarse) or (max-width: 900px)
  B  capture-phase click handler swallows the tap on touch only (stopPropagation
     before the data-call dispatcher), desktop falls through
  C  toggle posts the same endpoint/shape as the Settings seg, partial merge
  D  FULL requires uiConfirm('FULL — never ask?'); back to normal is instant
  E  pill paints mode state: data-mode, aria-pressed, aria-label, title
  F  desktop path unchanged: data-call="openApprovalSettings" in index.html
  G  mobile CSS: [data-mode="full"] filled/warn vs [data-mode="normal"] outline

Deterministic: static source pins, no model, no server, no network.
Run: python3 tests/acceptance/a36d67d0b0d1_mobile_approval_pill_tap_toggles_full_never_ask_with_confirm.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


JS = _read("webui/assets/app/14-models-approvals.js")
CSS = _read("webui/assets/app.css")
HTML = _read("webui/index.html")
PANELS = _read("webui/assets/app/16-tools-panels.js")

# ---- A) touch detection -----------------------------------------------------
check("A1 touch = coarse pointer or narrow viewport",
      'window.matchMedia("(pointer: coarse)").matches' in JS
      and 'window.matchMedia("(max-width: 900px)").matches' in JS)

# ---- B) touch-only interception ---------------------------------------------
check("B1 a capture-phase click handler is bound once",
      'el.addEventListener("click", (ev) => {' in JS
      and "if (!el || el._apprTouchBound) return;" in JS)
check("B2 on touch the tap is swallowed before the data-call dispatcher",
      "ev.preventDefault(); ev.stopPropagation();" in JS
      and "_apprTouchToggle(el);" in JS)
check("B3 on desktop the handler returns without touching the event",
      "if (!_apprIsTouch()) return;" in JS)

# ---- C) same endpoint as the Settings seg -----------------------------------
check("C1 the toggle posts the policy endpoint with {approvals:{mode}}",
      'api("POST", "/api/tools", {approvals: {mode: next}})' in JS)
check("C2 the Settings seg uses the same endpoint/shape (one truth)",
      'api("POST", "/api/tools", {approvals})' in PANELS)

# ---- D) confirm guard for FULL ----------------------------------------------
check("D1 going FULL asks uiConfirm with the clear text",
      'window.uiConfirm("FULL — never ask?",' in JS)
check("D2 a declined confirm aborts before any save",
      "if (!ok) return;" in JS)
check("D3 returning to normal needs no confirm (instant)",
      'const next = cur === "full" ? "normal" : "full";' in JS
      and 'if (next === "full") {' in JS)

# ---- E) painted state --------------------------------------------------------
check("E1 the pill records the mode (data-mode + _apprMode)",
      "el.dataset.mode = mode;" in JS and "el._apprMode = mode;" in JS)
check("E2 aria-pressed reflects FULL",
      'el.setAttribute("aria-pressed", full ? "true" : "false");' in JS)
check("E3 aria-label names the mode and the tap action",
      '"approvals: " + mode +' in JS
      and '" — tap for FULL, never ask"' in JS
      and '" — tap to return to normal"' in JS)
check("E4 title states the mode",
      '"tool approval mode: " + mode' in JS)
check("E5 the pill repaints from the server reply after a save",
      "_paintApprPill(el, String((r.policy && r.policy.mode) || next));" in JS)

# ---- F) desktop unchanged ----------------------------------------------------
check("F1 index.html still routes the pill to openApprovalSettings",
      'id="apprPill" hidden data-call="openApprovalSettings"' in HTML)
check("F2 loadApprPill still fetches the live policy once",
      'api("GET", "/api/tools")' in JS and "_bindApprPillTouch(el);" in JS)

# ---- G) mobile CSS state -----------------------------------------------------
check("G1 FULL reads filled/warn on the squeezed pill",
      '#topbar #apprPill[data-mode="full"]' in CSS)
check("G2 normal reads outline/ok on the squeezed pill",
      '#topbar #apprPill[data-mode="normal"]' in CSS)

print("---")
ok = sum(RESULTS)
print("mobile appr pill: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
