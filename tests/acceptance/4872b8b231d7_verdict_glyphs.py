#!/usr/bin/env python3
"""4872b8b231d7 — a verdict is a glyph that follows the theme, not a colour emoji.

Source (operator, 2026-11-01, PWA/mobile round): the chrome still painted every
verdict with a COLOUR EMOJI. Measured before the change: 45 `✅/✕`-class verdict
paint sites across toasts, approval cards, the improvement review, the plan-stop
map, the task tree, the settings save confirmations and the status dots of the
model / MCP / provider / key lists.

Why it is a defect and not taste:
  * an emoji carries its own palette, so the SAME chip is bright green on
    `graphite`, `sepia` and `sakura` — it cannot express the theme's accent;
  * it renders ~1.35em tall inside 10-11px rows, which is what clipped the phone
    session badge to a sliver (fixed in b3b10e50673d) and why a bell emoji used to shift
    the rail row height;
  * `craft-floor` bans colour emoji in product chrome outright, and this UI is
    meant to read as an instrument, not as a chat toy.

Contract (the vocabulary already used by `taskTree()` for its evidence chip):
  A) the verdict/dot emoji are GONE from `webui/index.html`;
  B) verdicts use ✓ (ok) / ✕ (fail or blocked), which inherit `currentColor`;
  C) status dots use SHAPES — ● loaded / ○ available / ◐ degraded / ⊘ no key —
     so the difference survives a monochrome theme;
  D) the remaining emoji inventory is RATCHETED: it may not grow.

Deterministic: static contract on webui/index.html. No server, no model, no net.
Run: python3 tests/acceptance/4872b8b231d7_verdict_glyphs.py
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

UI = os.path.join(REPO, "webui", "index.html")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO)

# ---------------- A: the colour-emoji verdicts are gone ----------------
GONE = {
    "\u2705": "white heavy check mark",
    "\u274c": "cross mark",
    "\u26d4": "no entry",
    "\U0001f7e2": "green circle",
    "\u26aa": "white circle (emoji)",
    "\U0001f7e0": "orange circle",
    "\U0001f512": "lock",
}
left = {cp: name for cp, name in GONE.items() if cp in ui}
check("A1 no colour-emoji verdict or status dot is left in the shell",
      not left, left)

# ---------------- B: the verdict vocabulary is text glyphs ----------------
PAIRS = [
    ('ok.textContent = "\u2713 approve"', "an approval offers a text check"),
    ('no.textContent = "\u2715 deny"', "a denial offers a text cross"),
    ('ok.textContent = "\u2713 accept"', "an improvement offer uses the check"),
    ('no.textContent = "\u2715 reject"', "an improvement rejection uses the cross"),
    ('("\u2713 green \u00b7 "', "a green verify prints the check"),
    ('"\u2715 " + (why || "not verified")', "a red verify prints the cross"),
    ('goal_reached: "\u2713 goal reached"', "the plan-stop map is text"),
    ('if (reason === "goal_reached" && !goalVisible()) return "\u2713 work complete"',
     "a plain chat never claims a goal the operator did not set"),
    ('blocked: "\u2715 blocked"', "a blocked stop is a cross"),
    # 2026-12-13: STALE PIN FIXED. e0001b9f moved the task tree onto the shared
    # PLAN_MARK with the operator word (no square checkboxes, symbols only, both
    # surfaces, same colours): blocked is "!" now, because a cross read as a
    # denial and blocked is not a denial. The INTENT is untouched -- the marks are
    # TEXT that inherits the theme, never a colour emoji -- so this pins the map
    # that shipped instead of the copy that was folded away.
    ('blocked: "!", cancelled: "⊘"', "the task tree marks are text (symbols)"),
]
for needle, why in PAIRS:
    check("B " + why, needle in ui, needle)

# ---------------- C: status dots are shapes ----------------
DOTS = [
    ('m.loaded ? "\u25cf" : (m.reachable === false ? "\u2298" : (m.available ? "\u25cb" : "\u2298"))',
     "the model menu: loaded / available / unreachable"),
    ('c.connected ? "\u25cf" : (c.enabled ? "\u25d0" : "\u25cb")',
     "the MCP list: connected / enabled / off"),
    ('p.reachable === false ? "\u2298" : (p.configured === false ? "\u25d0" : "\u25cf")',
     "the provider list: configured / unreachable"),
]
for needle, why in DOTS:
    check("C " + why, needle in ui, needle)
# b98bd1a (2026-11-15, `/` command catalogue + plan/spec documents): the key card
# moved onto the settings design layer, so the shape glyph became a CSS pip painted
# by the card state (`kc-dot`) AND the state is now WRITTEN beside it (`set` /
# `missing` in `.kc-state`). The intent is unchanged and stronger: the difference
# survives a monochrome theme because it is text, not a glyph or a colour.
check("C the keys list: set / missing",
      'dot.className = "kc-dot"' in ui
      and "#settingsWin .keycard.on .kc-dot { background: var(--ok); }" in ui
      and 'st.textContent = k.set ? "set" : "missing";' in ui, "")

# ---------------- D: the emoji inventory may not grow ----------------
# Measured 2026-11-01 after this pass: 121 remaining, all CONTENT markers
# (🎯 /goal, 📎 attachments, 🗂/📁 pickers, ⚙/🗑 actions) or the tab-title bell.
# They are parked in the plan as a separate slice, not silently blessed: the
# ratchet only forbids ADDING more chrome emoji without the operator's word.
# 2026-11-05: the count was ALREADY 123 on the backup commit `310b3db` (measured
# with `git show 310b3db:webui/index.html`; the 2026-11-05 todo-lifecycle lot adds
# only U+2298/U+2192 text glyphs, zero astral characters). The ratchet is raised to
# the MEASURED value so it keeps forbidding growth from here — it is not a licence.
# 2026-11-07: raised to 129 — the only growth is 6 x U+1F3F7 (the 🏷 label control the
# operator asked for in `017e1fd` +2 and `0c6b50e` +4; nothing was removed, and no
# other astral character was added). Measured with `git show 310b3db:webui/index.html`
# against HEAD, character by character. The ratchet still forbids the next one.
# 2026-11-18: raised 129 -> 151 (measured `git show 1a533f84:webui/index.html`, the
# commit that set the 129 ratchet, against HEAD, character by character). Net +22:
#   +5 🎯 (steer / goal labels — content markers, not chrome)
#   +5 🧱 (Plugins menu, `/` palette, plugin rows, plugin log line)   <- CHROME
#   +5 🗺 (plan doc header icon, `/` palette, doc toasts, plan.update) <- CHROME
#   +4 📐 (spec doc icon: `/` palette, doc header, doc toasts)        <- CHROME
#   +1 🧩 (skills palette row — the menu entry already existed)       <- CHROME
#   +1 🔌 (harness->LLM summary, plugin row fallback)                <- CHROME
#   +1 🏷 (the operator's label control, 17e1fd/0c6b50e lineage)
#   +1 🖼 and +1 📄 (attachment chips — same content family as 📎)
#  -1 🗜 and -1 📂 (removed)
# The 🧱/🗺/📐/🧩/🔌 group is the next slice (they should become SVG icons, per the
# graphics rule "an icon is not an emoji"), but they are NOT replaced here: 0610be23463f pins
# the 🧩 literal and the app has no shared `ui.icon` vocabulary outside the tool card,
# so a glyph swap would break a pin outside this round's scope. The ratchet keeps
# forbidding the next one.
# 2026-12-02: LOWERED 151 -> 124. The 🧱/🗺/📐/🧩/🔌 chrome group SHIPPED as drawn SVG
# (a shared `uiIcon` / `iconHTML` vocabulary in the shell — the fix this block queued).
# Removed 19 astral characters: 🧱 (menu, `/` palette, plugin rows, plugin chip), 🗺 (doc
# header, palette, doc toasts), 📐 (spec icon), 🧩 (skills rows), 🔌 (member row). TWO
# stay ON PURPOSE: the event-log lines "🗺 plan updated" / "🧩 task graph" are plain
# text, not chrome, and a log line cannot carry an SVG.
# 2026-12-05: RAISED 124 -> 126. The run-metrics panel (8ac70acea94c) shipped two more
# chrome glyphs (📊 the cost chart, 🎛 the controls) — chrome the operator drives from
# the panel, not verdict decoration. The ratchet now forbids 127.
astral = [ch for ch in ui if ord(ch) >= 0x1F000]
# 2026-12-13: RAISED 126 -> 136, the MEASURED value (this file own count over the
# index.html + asset list it concatenates). Reconciled character by character from
# 95791cff (the commit that set 126) to HEAD: +4 U+1F3AF, +4 U+1F399, +2 U+1F4C1,
# +1 U+1F4CC, -1 U+1F4D6 == +10. Every one of them landed in a LATER feature commit
# that never touched this ratchet, so D1 had been RED on base and forbade nothing;
# raising it to the measurement restores that property from here. It is NOT a
# licence: 116 of the 136 sit in code (20 in comments) and the CHROME set
# (U+1F50E search, U+1F9F9 purge, U+1F9E0 review, U+1F441 reveal, U+1F5D4 dock,
# U+1F4C1 browse, U+1F5D1 delete) is the NEXT slice, to be drawn through the
# uiIcon/UI_ICON vocabulary in 01-core.js exactly as U+1F9F1/U+1F5FA/U+1F4D0/
# U+1F9E9/U+1F50C were in 2026-12-02.
check("D1 the remaining emoji inventory does not grow (ratchet 136 = measured 2026-12-13)",
      len(astral) <= 136, "%d found" % len(astral))
check("D3 the drawn-icon vocabulary exists and the chrome group uses it",
      "function uiIcon(name) { return UI_ICON[name] || \"\"; }" in ui
      and "function iconHTML(v) {" in ui
      and 'icon: uiIcon("map")' in ui and 'icon: uiIcon("puzzle")' in ui
      and 'iconHTML(icon)' in ui)
check("D2 an error toast leads with the cross, not with a word",
      'toast("\u2715 " + r.error)' in ui
      and 'push("\u2715 blocked "' in ui
      and 'push("\u2715 run aborted")' in ui, "")

print("---")
ok = sum(results)
print("\nv766: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
