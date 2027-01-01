#!/usr/bin/env python3
"""c7d4e8a1b902 — the graph toggle is frameless and cycles THREE modes.

Operator (2026-12-31, phone screenshot with the toggle circled in red): *"i want
that icon image to be better done … and non-frame. i want a third mode on click on
that icon that makes much more compact: one line per text beside the bullet graph
so graph lines appear much more compact, that bullet in charts much more close
each other. a very compact format, so now three modes of display decided by
subsequent clicks on that icon"* — plus: *"top bar in mobile is not fully visible,
reduce space waste horizontal between icons and normalize it. also dimensions icon
maybe are not all coherent"*.

Measured live before this change (390/360/320px, CDP): the topbar content ended
5-7px from the edge; the tab strip kept its 52px base height against 30px
controls; `#palette-open` stayed 30px tall by its own min-height while its tier
said 28px; glyphs were 17px except 16px at <=340px.

Contract:
  A · ONE control cycles wrap -> one-line -> dense -> wrap; the glyph IS the state
      (three drawn glyphs), aria-pressed + aria-label + title name the mode and
      the NEXT one; the state persists in the same key (`1`/`0` keep reading as
      one-line/wrap, so a saved choice survives the upgrade).
  B · the toggle is FRAMELESS: no border, no box, no shadow — the glyph is the
      control, the accent tint is the state (the topbar-pill pattern).
  C · dense is ONE 22px line per commit beside the lanes: the second text line
      folds into the first (`display: contents`), the avatar/merge glyph goes,
      the subject ellipsizes, the meta parks right; the lane svg stretches to the
      22px row and the node layer stays centred, so lanes stay continuous at
      half the 44px pitch. The day header drops to 16px. Beyond the glyph + spacer
      it hides ONLY the two provenance codes (the commit worker/session code and
      the WIP agent code) — 2026-12-31, see C6.
  D · the phone topbar is ONE 30px box (28px at <=360, 25px at <=340) for every
      control INCLUDING the tabs, gap 3px, and ONE 17px glyph size at every tier.

Deterministic: source contracts + the real mode functions driven under node.
Run: python3 tests/acceptance/c7d4e8a1b902_graph_dense_third_mode_and_frameless_toggle.py
"""
import os
import re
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


GIT = read("webui", "assets", "app", "20-git.js")
CSS = read("webui", "assets", "app.css")


def _strip_js(src):
    out, i, n = list(src), 0, len(src)
    while i < n:
        c = src[i]
        if c in ('"', "'", "`"):
            q = c
            i += 1
            while i < n and src[i] != q:
                if src[i] == "\\":
                    out[i] = " "
                    i += 1
                    if i < n:
                        out[i] = " "
                        i += 1
                    continue
                out[i] = " "
                i += 1
            i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                out[i] = " "
                i += 1
            i += 2
            continue
        i += 1
    return "".join(out)


def fn(src, name):
    m = re.search(r"(?:async\s+)?function\s*\*?\s+" + re.escape(name)
                  + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    clean, i = _strip_js(src), m.end() - 1
    dep = 0
    for j in range(i, len(clean)):
        dep += (clean[j] == "{") - (clean[j] == "}")
        if dep == 0 and j > i:
            return src[i:j + 1]
    return ""


# --------------------------------------------------------------- A · the cycle
check("A1 three modes, one cycle list (wrap, oneline, dense)",
      '_GIT_MODES = ["wrap", "oneline", "dense"]' in GIT)
check("A2 the old stored values keep reading (1/o = one-line, d = dense, else wrap)",
      'v === "d"' in fn(GIT, "_gitMode") and 'v === "1" || v === "o"' in fn(GIT, "_gitMode")
      and 'return "wrap"' in fn(GIT, "_gitMode"))
check("A3 the painter toggles BOTH classes from the one mode",
      'classList.toggle("git-oneline"' in fn(GIT, "_gitPaintOneLine")
      and 'classList.toggle("git-dense"' in fn(GIT, "_gitPaintOneLine"))
_bar = fn(GIT, "_gitGraphBar")
check("A4 the button names the mode and the NEXT one (label + tooltip)",
      "graph display mode: " in _bar and "_gitMode()" in _bar
      and "Click for dense" in _bar and "Click for wrapped" in _bar, _bar[:400])
check("A5 three glyphs, one per mode (the state is drawn, not coloured only)",
      "dense:" in GIT and "oneline:" in GIT and "wrap:" in GIT
      and "_gitIcon(_m)" in _bar and "const _m = _gitMode()" in _bar)

# ------------------------------------------------------- B · frameless toggle
_tog = re.search(r"\.gitsc \.gitgbar \.gitoneline, #inspector \.gitsc \.gitgbar \.gitoneline \{([^}]*)\}", CSS)
check("B1 the toggle has NO frame (border 0, transparent, no shadow)",
      bool(_tog) and "border: 0" in _tog.group(1)
      and "background: transparent" in _tog.group(1)
      and "box-shadow: none" in _tog.group(1), _tog.group(1)[:200] if _tog else "rule not found")
check("B2 the glyph is drawn at 18px (the circled speck is gone)",
      re.search(r"\.gitgbar \.gitoneline svg \{[^}]*width: 18px", CSS) is not None)
check("B3 the pressed state is a tint, not a frame (no border-color rule left)",
      "border-color: color-mix" not in CSS.split(".gitgbar .gitoneline[aria-pressed")[1].split("}")[0]
      if ".gitgbar .gitoneline[aria-pressed" in CSS else False)

# ------------------------------------------------------------ C · dense geometry
_DMI = CSS.find(".gitsc.git-dense")
_DME = CSS.find("/* ── end of the graph DENSE mode rules", _DMI) if _DMI != -1 else -1
_dense = CSS[_DMI:_DME] if _DMI != -1 and _DME != -1 else ""
check("C1 dense rows are ONE 22px line (half the 44px pitch)",
      "min-height: 22px" in _dense, _dense[:260])
check("C2 the second text line folds into the first (display: contents)",
      ".gitgl2 { display: contents; }" in _dense)
check("C3 the avatar/merge glyph goes in dense (chrome, not data)",
      ".gitgl1 .gitgav { display: none; }" in _dense)
check("C4 the subject ellipsizes on the one line (never wraps, never cuts)",
      re.search(r"\.gitgsub \{[^}]*white-space: nowrap;[^}]*text-overflow: ellipsis", _dense, re.S) is not None,
      _dense[:300])
# INTENT CHANGE 2026-12-31 (operator: *"wip detach lines"*): the day header stays at
# the lane's 22px. Measured: at 16px the row was shorter than its own 22px lane svg
# (laneTop -3, gapToPrev -3 — the line jumped at every header). Dense keeps ONE
# 22px pitch for all three row kinds.
check("C5 the meta parks right and the day header keeps the 22px lane pitch",
      "margin-left: auto" in _dense and ".gitgday { height: 22px; }" in _dense)
# INTENT CHANGE 2026-12-31 (operator: *"in dense mode the graph row shows NEITHER the
# session-provenance code NOR the agent code — they eat the row's scarce horizontal
# space"*): the dense block now ALSO hides the commit worker/session code
# (`.gitgactor`) and the WIP agent code (`.gitwc-owner`) — two codes added to the
# glyph + spacer, so the display:none count is 4. The codes stay in the DOM (a mode
# switch is a class toggle, no re-render). The dedicated pin is `55bd118c79be`.
check("C6 dense hides only chrome + the two codes (display:none count is 4)",
      _dense.count("display: none") == 4, _dense[:300])
# 2026-12-31 (operator: *"wip detach lines. and text is weird in new modality"*):
# measured in dense at 390px before this fix — the day row was 16px against its 22px
# lane svg (laneTop -3, gapToPrev -3), the WIP row was 34px against a 22px cell
# (nodeOff -6, gapToPrev 12 — the lane broke 12px under the card), the WIP label
# clipped to 19px, and the AUTHOR/TIME collapsed to ZERO width (gitgau 0x13) while
# the subject held 180px. AFTER: every row 22px, gapToPrev 0, nodeOff 0, meta 130px.
check("C10 dense keeps ONE 22px pitch for the WIP card too (box height 22, label rigid)",
      ".gitgrow.gitwc .gitwcbox {\n    height: 22px; min-height: 0;" in _dense
      and ".gitwc-label { flex: 0 0 auto; }" in _dense, _dense[:400])
check("C11 dense identifiers keep a FLOOR (meta 0 1 auto, author >= 40px, time rigid)",
      ".gitgmeta { flex: 0 1 auto;" in _dense
      and ".gitgau { flex: 0 1 auto; min-width: 40px;" in _dense
      and ".gitgtime { flex: 0 0 auto;" in _dense, _dense[:400])
check("C12 a ref keeps a 44px floor so it never collapses to an empty 1px chip",
      ".gitgrefs { flex: 0 1 auto; min-width: 44px;" in _dense, _dense[:400])
# 2027-01-01 (operator, phone screenshot: the dense WIP row's meta — `3 changed`,
# `no changes` — wrapped mid-word and clipped across rows): the phone wrap block
# sets `.gitgmeta { white-space: normal }` (the WRAP mode's contract) and the
# dense block never restated `nowrap` for the WIP card's meta, so at phone width
# it wrapped inside the 22px box (measured live: meta 30px tall, second line
# spilling 8px into the next row) while the lifecycle chip shrank to a fragment.
# The dense WIP contract is now: the branch name is the ONLY elastic field and
# the meta + lifecycle never wrap, never shrink.
check("C13 the dense WIP meta never wraps and never shrinks (nowrap, flex none)",
      ".gitgrow.gitwc .gitgmeta { flex: 0 0 auto; white-space: nowrap; }" in _dense,
      _dense[:400])
check("C14 inside the dense WIP card the branch name yields FIRST (shrink 100, no floor) and the lifecycle is rigid",
      ".gitgrow.gitwc .gitgrefs { flex: 0 100 auto; min-width: 0; }" in _dense
      and ".gitwc-life { flex: 0 0 auto;" in _dense, _dense[:400])

# -------------------------------------------------- D · the normalized topbar
check("D1 the 480 band is one 30px box for tabs too (strip at bar height)",
      "#topbar .topTabs { height: 30px; gap: 1px; }" in CSS
      and "#topbar #topTabs .ttab { width: 30px; height: 30px; }" in CSS)
# INTENT CHANGE 2027-01-01 (operator: "ristretto spazio tra icone per farlo entrare in
# mobile senza scroll"): measured with the issue icon ON, the row was 6px over at
# 360/320 — gap 2px + padding 4px + the zero-width spacer dropped buys it back.
check("D2 the bar gap/padding tightened (2px / 4px) — no horizontal waste",
      "#topbar { gap: 2px; padding: 8px 4px; }" in CSS)
check("D3 ONE 17px glyph for every topbar icon at every tier (no 16px tier)",
      "width: 17px; height: 17px" in CSS
      and "#topbar #changelogBtn svg { width: 16px" not in CSS)
check("D4 palette-open carries min-height too (it cannot stay 30px tall in a 28px tier)",
      "width: 30px; min-width: 30px; height: 30px; min-height: 30px;" in CSS)

# ------------------------------------------- E · the REAL cycle, under node
_js = (
    "const store = {};\n"
    "const localStorage = { getItem: k => (k in store ? store[k] : null),\n"
    "                       setItem: (k, v) => { store[k] = String(v); } };\n"
    "const _cls = [];\n"
    "function $(id){ return { classList: { toggle: (c, on) => _cls.push(c + ':' + !!on) } }; }\n"
    "const _GIT_ONELINE_KEY = 'sf_git_oneline';\n"
    "const _GIT_MODES = ['wrap', 'oneline', 'dense'];\n"
    + "function _gitMode() " + fn(GIT, "_gitMode") + "\n"
    + "function _gitSetMode(mode) " + fn(GIT, "_gitSetMode") + "\n"
    + "function _gitCycleMode() " + fn(GIT, "_gitCycleMode") + "\n"
    + "function _gitOneLine() " + fn(GIT, "_gitOneLine") + "\n"
    + "function _gitPaintOneLine() " + fn(GIT, "_gitPaintOneLine") + "\n"
    "const out = {};\n"
    "out.m0 = _gitMode(); out.c0 = _gitOneLine();\n"
    "_gitCycleMode(); out.m1 = _gitMode(); out.c1 = _gitOneLine(); out.s1 = store['sf_git_oneline'];\n"
    "_gitCycleMode(); out.m2 = _gitMode(); out.c2 = _gitOneLine(); out.s2 = store['sf_git_oneline'];\n"
    "_gitCycleMode(); out.m3 = _gitMode(); out.c3 = _gitOneLine(); out.s3 = store['sf_git_oneline'];\n"
    "store['sf_git_oneline'] = '1'; out.legacy1 = _gitMode();\n"
    "store['sf_git_oneline'] = 'garbage'; out.legacyBad = _gitMode();\n"
    "out.cls = _cls.slice();\n"
    "console.log(JSON.stringify(out));\n"
)
_r = subprocess.run(["node", "-e", _js], capture_output=True, text=True, timeout=30)
_out = None
if _r.returncode == 0:
    try:
        import json as _json
        _out = _json.loads(_r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        _out = None
check("E1 node: wrap -> one-line -> dense -> wrap, stored 0/1/d/0",
      bool(_out) and _out.get("m0") == "wrap" and _out.get("c0") is False
      and _out.get("m1") == "oneline" and _out.get("c1") is True and _out.get("s1") == "1"
      and _out.get("m2") == "dense" and _out.get("c2") is True and _out.get("s2") == "d"
      and _out.get("m3") == "wrap" and _out.get("c3") is False and _out.get("s3") == "0", _out)
check("E2 node: a legacy '1' still reads one-line; garbage degrades to wrap",
      bool(_out) and _out.get("legacy1") == "oneline" and _out.get("legacyBad") == "wrap", _out)
check("E3 node: the painter toggles git-oneline and git-dense from the one mode",
      bool(_out) and "git-oneline:true" in str(_out.get("cls"))
      and "git-dense:true" in str(_out.get("cls"))
      and "git-dense:false" in str(_out.get("cls")), _out)

print("\n---\nc7d4e8a1b902: %d/%d PASS" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
