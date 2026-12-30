#!/usr/bin/env python3
"""b8e4c91a2f07 — the remains-loop pill reads at a glance, and its state survives saves.

Operator (2026-12-30, follow-up to the icon shipped in 127b4ffc), verbatim:
*"I can't understand if it's now on or off, it's not clear. I think it resets to off
automatically on restart; it doesn't remember the last state?"*

Measured causes (live code before this change):
  A · ON was a 16% accent tint + accent glyph, and it did not even win the cascade:
      a headless-Chromium probe of the shipped CSS measured the pill's computed
      background as transparent and its colour as the dim OFF colour in BOTH states
      (bgDistance 0, inkDistance 0) — `#topbar .pill.sbox { background: transparent }`
      (app.css ~5413) repainted the fill away. A tint that loses is indistinguishable
      from OFF, which is exactly what the operator reported.
  B · the state was silently reset by unrelated saves: `saveTurnVerify` posted ALL
      five turn_verify fields read from the DOM, so editing max-rounds or the model
      re-wrote `remains_loop` from a checkbox that may never have been loaded
      (loadTurnVerify only runs when the Models panel opens; the DOM default is
      unchecked). The event log showed remains_loop:true at 16:15:04 flipped to
      false at 16:54:39 by such a save. `toggleRemainsLoop` had the same shape
      (read-modify-write of the whole block). The backend already merges per key
      (api_v02.py turn_verify), so the client must send only what changed.
  C · the `tools.update` feed handler refreshed five Settings loaders but never
      `loadRemainsPill`, so a toggle from another tab or the Settings card left the
      topbar pill stale until reload.

Contract pinned here:
  A · ON is a SOLID accent fill (background var(--acc), glyph in var(--bg)) declared
      AFTER the `.pill.sbox` reset; OFF stays the bare transparent outline with the
      dim glyph at .55 opacity. (Proven by a real browser probe during development:
      painted bg distance 227, ink distance 259, ON ink contrast 6.84 on the fill.)
  B · saveTurnVerify sends ONLY the changed field (the control that fired, via the
      dispatcher's `this`); toggleRemainsLoop sends only {remains_loop: next}.
  C · tools.update repaints the pill (loadRemainsPill imported and called).

Deterministic: source contracts + the REAL saveTurnVerify driven under node with a
stubbed api/DOM. No browser, no server, no model.
Run: python3 tests/acceptance/b8e4c91a2f07_remains_pill_solid_fill_and_partial_turn_verify_save.py
"""
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R = []


def check(name, ok, detail=""):
    R.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:320]) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


CSS = read("webui", "assets", "app.css")
MODELS = read("webui", "assets", "app", "14-models-approvals.js")
PANELS = read("webui", "assets", "app", "16-tools-panels.js")
FEED = read("webui", "assets", "app", "15-feed.js")

# --------------------------------------------------------------- A · the ON fill wins
_sbox = CSS.find("#topbar .pill.sbox {")
_late = CSS.find('#topbar #remainsPill[aria-pressed="true"] { background: var(--acc);')
check("A1 the solid-fill ON rule is declared AFTER the .pill.sbox transparent reset",
      _sbox != -1 and _late > _sbox, (_sbox, _late))
_late_block = CSS[_late:CSS.find("}", _late)] if _late != -1 else ""
check("A2 ON is a fill, not a tint: solid accent background, dark-ink glyph colour",
      "background: var(--acc);" in _late_block
      and "border-color: var(--acc);" in _late_block
      and "color: var(--bg);" in _late_block, _late_block[:240])
check("A3 OFF stays the bare outline (transparent, dim glyph at .55)",
      '#topbar #remainsPill[aria-pressed="false"] { background: transparent;'
      in CSS and "#topbar #remainsPill svg { opacity: .55; }" in CSS, "")
_top = CSS.find('#topbar #remainsPill[aria-pressed="true"] {')
_top_block = CSS[_top:CSS.find("}", _top)] if _top != -1 else ""
check("A4 the early ON rule is a fill too (no 16% tint survives anywhere on the pill)",
      "background: var(--acc);" in _top_block and "16%" not in _top_block, _top_block[:240])

# ------------------------------------------------- B · saves send only what changed
_tv = PANELS[PANELS.find("async function saveTurnVerify()"):
             PANELS.find("async function loadDifficulty")]
check("B1 saveTurnVerify maps the fired control to ONE turn_verify key",
      "const key = _TV_KEYS[id];" in _tv and "_TV_FIELDS[id]()" in _tv, _tv[:300])
check("B2 saveTurnVerify no longer posts the whole block from the DOM",
      "enabled: !!" not in _tv and "remains_loop: !!" not in _tv
      and "max_rounds: parseInt" not in _tv, _tv[:300])
_tg = MODELS[MODELS.find("async function toggleRemainsLoop()"):
             MODELS.find("function openIssueTemplate")]
check("B3 toggleRemainsLoop posts ONLY remains_loop (no read-modify-write of the block)",
      "remains_loop: next" in _tg and "enabled:" not in _tg
      and "max_rounds:" not in _tg and "model:" not in _tg, _tg[:300])

# the REAL saveTurnVerify, driven under node: each control posts exactly one key
_consts = PANELS[PANELS.find("const _TV_FIELDS"):PANELS.find("async function saveTurnVerify()")]
_js = (
    "const calls = [];\n"
    "const fields = { tvOn: { checked: true }, tvModel: { value: 'm1' },\n"
    "  tvMax: { value: '4' }, tvRemains: { checked: true }, tvRemainsMax: { value: '7' },\n"
    "  tvResult: { textContent: '' } };\n"
    "function $(id) { return fields[id] || {}; }\n"
    "async function api(m, u, b) { calls.push(b); return { ok: true }; }\n"
    + _consts + "\n"
    + _tv + "\n"
    "(async () => {\n"
    "  await saveTurnVerify.call({ id: 'tvMax' });\n"
    "  await saveTurnVerify.call({ id: 'tvRemains' });\n"
    "  await saveTurnVerify.call({ id: 'tvOn' });\n"
    "  await saveTurnVerify.call({});\n"
    "  console.log(JSON.stringify(calls));\n"
    "})();\n"
)
_r = subprocess.run(["node", "-e", _js], capture_output=True, text=True, timeout=30)
_calls = None
if _r.returncode == 0:
    try:
        _calls = json.loads(_r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        _calls = None
check("B4 node: changing max-rounds posts ONLY max_rounds (remains_loop untouched)",
      _calls is not None and len(_calls) == 3
      and _calls[0] == {"turn_verify": {"max_rounds": 4}}, (_calls, _r.stderr[:200]))
check("B5 node: the remains checkbox posts ONLY remains_loop; a bare call posts nothing",
      _calls is not None and len(_calls) == 3
      and _calls[1] == {"turn_verify": {"remains_loop": True}}
      and _calls[2] == {"turn_verify": {"enabled": True}}, (_calls, _r.stderr[:200]))

# ------------------------------------------------------- C · the pill follows the server
check("C1 tools.update repaints the remains pill (loadRemainsPill in the refresh)",
      '"tools.update": () => {' in FEED
      and "loadRemainsPill();" in FEED.split('"tools.update"')[1].split("\n")[0]
      + FEED.split('"tools.update"')[1].split("\n")[1],
      FEED[FEED.find('"tools.update"'):][:300])
_imp = [l for l in FEED.splitlines() if "14-models-approvals" in l]
check("C2 loadRemainsPill is imported from the module that owns the pill",
      bool(_imp) and "loadRemainsPill" in _imp[0], _imp[:1])

print("\n---\nb8e4c91a2f07: %d/%d PASS" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
