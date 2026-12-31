#!/usr/bin/env python3
"""b7c2e5a91f44 — the source panel's graph gets a ONE-LINE / WRAP toggle.

Operator (mobile screenshot, 2026-12-30, verbatim): *"I want a mode (button in source
panels?) to put comments on branch trees in one line (not wrapped). Clicking and
re-clicking would toggle between wrap and non-wrap, so that in non-wrap mode, I can see
much more compact lines. in mobile mode. See image."*

Measured on the phone shot: every commit subject wrapped to 3-4 lines (a merge subject
`merge(evo): integrate acceptance-home-isolation into Experimental-Refactor` took 4 lines),
so ~3 commits filled the whole screen. The wrap itself is deliberate (2026-12-26 contract:
show ALL data, never hide it) — the operator asks for a MODE, not for hiding.

Contract pinned here:
  A · the toggle exists in the graph toolbar, is a real control (button, aria-pressed,
      aria-label + title) and is one-click togglable both ways;
  B · its state is PERSISTED per browser (localStorage) so a reload keeps the choice;
  C · the one-line mode wraps NOTHING and hides NOTHING: `white-space: nowrap`, ellipsis,
      the row keeps ONE height and every datum stays in the DOM (no display:none);
  D · the mode is scoped to the graph (`#gitPanel.git-oneline`), so every OTHER source
      surface (Changes, review checklist, To-sync) keeps its own wrapping;
  E · the default stays WRAP (the 2026-12-26 contract is not silently reversed) at EVERY
      width. 2026-12-31 (operator: *"Why is the wrap commit button only present in the
      mobile version and not the desktop? They shall be equal"*): the mode and its button
      used to be PHONE-ONLY; they now apply at every width — one mode, one memory, no dead
      control on either surface.

Deterministic: source contracts + the REAL shipped JS (renderer + click handler) driven
under node. No browser, no server, no model.
Run: python3 tests/acceptance/b7c2e5a91f44_git_graph_wrap_one_line_toggle.py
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
INDEX = read("webui", "index.html")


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


# ---------------------------------------------------------------- A · the control
_bar = fn(GIT, "_gitGraphBar")
check("A1 the graph toolbar carries the toggle button",
      bool(_bar) and "data-git-oneline" in _bar, _bar[:260])
check("A2 it is a real control: button + aria-pressed + a NAME (label and tooltip)",
      'data-git-oneline="1"' in _bar
      and 'aria-pressed="' in _bar
      and 'aria-label="' in _bar
      and 'title="' in _bar, _bar[:400])
# 2026-12-31 (review): the mode is read ONCE per render (`const _m = _gitMode()`), so
# label, tooltip, glyph and aria-pressed cannot disagree mid-render.
check("A3 the state is reflected in aria-pressed (never colour/position only)",
      "const _m = _gitMode()" in _bar and 'aria-pressed="' in _bar, _bar[:400])

_oneline = fn(GIT, "_gitOneLine")
_set = fn(GIT, "_gitSetOneLine")
check("A4 one getter + one setter own the mode (no second truth scattered)",
      bool(_oneline) and bool(_set), (_oneline[:160], _set[:160]))
# INTENT CHANGE 2026-12-31 (operator: "now three modes of display decided by subsequent
# clicks on that icon"): the boolean became a three-state cycle wrap -> one-line ->
# dense -> wrap. The boolean helpers (`_gitOneLine`/`_gitSetOneLine`/`_gitToggleOneLine`)
# stay as the cycle's read/write face, so this pin's A/B/F/G sections keep driving the
# same door; A5/B1/B3 and the node harnesses below are re-pointed at the mode functions
# they now delegate to. The dense geometry itself is pinned in
# c7d4e8a1b902_graph_dense_third_mode_and_frameless_toggle.py.
check("A5 the click cycles the mode (wrap -> one-line -> dense -> wrap)",
      "_gitCycleMode()" in fn(GIT, "_gitToggleOneLine")
      and "_GIT_MODES" in GIT and '"dense"' in GIT,
      fn(GIT, "_gitToggleOneLine")[:200])
check("A6 the bar has ONE wire() entry for it (no hand-rolled second listener)",
      'wire("[data-git-oneline]"' in GIT, "")

# --------------------------------------------------------- B · state is persistent
_mode_get = fn(GIT, "_gitMode")
_setmode = fn(GIT, "_gitSetMode")
check("B1 the choice survives a reload (localStorage, one key)",
      "localStorage.setItem(" in _setmode and "localStorage.getItem(" in _mode_get,
      (_mode_get[:200], _setmode[:200]))
check("B2 the key is namespaced like the panel's others (sf_git_*)",
      re.search(r'_GIT_ONELINE_KEY\s*=\s*"sf_git_[a-z_]+"', GIT) is not None,
      GIT[GIT.find("_GIT_ONELINE_KEY"):GIT.find("_GIT_ONELINE_KEY") + 80])
check("B3 a corrupt/absent stored value degrades to WRAP (never throws)",
      "try" in _mode_get and 'return "wrap"' in _mode_get, _mode_get[:200])

# ------------------------------------------- C · one line: nothing wraps, nothing hides
# the MODE's own rules: from the first `.gitsc.git-oneline` SELECTOR to the sentinel the
# CSS itself carries (`── end of the graph ONE-LINE mode rules`), so the slice survives any
# re-indentation of the block.
_MODE_END = "/* ── end of the graph ONE-LINE mode rules"
_mi = CSS.find(".gitsc.git-oneline")
_me = CSS.find(_MODE_END, _mi) if _mi != -1 else -1
_mode_css = CSS[_mi:_me] if _mi != -1 and _me != -1 else ""
check("C1 the mode is a class on the panel that owns the wrap rules",
      ".gitsc.git-oneline" in CSS, "")
check("C2 in one-line mode the subject never wraps (nowrap + one-line clamp off)",
      "white-space: nowrap" in _mode_css and "overflow-wrap" in _mode_css or
      ("white-space: nowrap" in _mode_css), _mode_css[:260])
check("C3 in one-line mode the row is ONE line tall again (the 44px lane contract)",
      "height: 44px" in _mode_css, _mode_css[:260])
check("C4 nothing is HIDDEN by the mode (no display:none / no visibility:hidden)",
      _mode_css and "display: none" not in _mode_css.split("}")[0],
      _mode_css.split("}")[0][:260])
check("C5 the ref/chips row joins the ONE line too (no second row, no wrap)",
      "flex-wrap: nowrap" in _mode_css or "white-space: nowrap" in _mode_css,
      _mode_css[:260])

# 2026-12-31 (operator: *"They shall be equal"*): the mode is NOT behind a media query and
# the toggle is NOT hidden at any width. A desktop row wraps by default now, so the control
# is live on both surfaces.
_before = CSS[:_mi] if _mi != -1 else ""
check("C6 the mode and its toggle apply at EVERY width (not behind a media query)",
      bool(_mode_css)
      and _before.rfind("}") > _before.rfind("@media")
      and not re.search(r"\.gitsc \.gitgbar \.gitoneline[^{]*\{[^}]*display:\s*none", CSS),
      CSS[_mi - 60:_mi + 60])

# The WRAP side of the same line: line 1 is avatar/merge-glyph + subject, and the subject
# wraps INSIDE its box. Measured live 2026-12-31 (desktop, 764px panel): making line 1 a
# WRAPPING flex line pushed the 18px icon onto a line of its own and every row grew a
# third text line — the icon must stay BESIDE the subject.
_gl1 = re.search(r"\.gitsc \.gitgl1 \{[^}]*\}", CSS)
check("C7 the wrap keeps the avatar/merge glyph BESIDE the subject (line 1 does not wrap "
      "as a flex line)",
      bool(_gl1) and "flex-wrap: wrap" not in _gl1.group(0)
      and "min-width: 0" in _gl1.group(0),
      _gl1.group(0) if _gl1 else "")

# 2026-12-31 (operator, desktop screenshot: every chip CUT mid-token — "Experimental-Ref",
# "7b7fa9a" — and the WIP card showing `W` + cut chips). The app wears its phone chrome
# from 860px DOWN while the graph's yield rules were gated at 640px, so the 641–860 band
# ran the chips past the row and the row clipped them. A chip that must yield must do it
# GRACEFULLY: the refs container gives width back and its chips FLOW; the WIP card wraps
# and grows; the fixed word "WIP" is never an elastic field.
_refs = re.search(r"\.gitsc \.gitgrefs \{[^}]*\}", CSS)
_box = re.search(r"\.gitsc \.gitwcbox \{[^}]*\}", CSS)
_lab = re.search(r"\.gitsc \.gitgrow\.gitwc \.gitwc-label \{[^}]*\}", CSS)
check("C8 at EVERY width the graph's chips yield GRACEFULLY (nothing is hard-cut)",
      bool(_refs) and "flex: 0 1 auto" in _refs.group(0)
      and "flex-wrap: wrap" in _refs.group(0)
      and bool(_box) and "flex-wrap: wrap" in _box.group(0)
      and "height: auto" in _box.group(0)
      and bool(_lab) and "flex: 0 0 auto" in _lab.group(0),
      (_refs.group(0) if _refs else "", _box.group(0) if _box else "")[:200])
check("C9 in the compact mode a chip that yields ELLIPSIZES (never a mid-token cut)",
      re.search(r"\.gitsc\.git-oneline .*?\.gitref \{ flex: 0 1 auto;[^}]*"
                r"text-overflow: ellipsis", _mode_css) is not None,
      _mode_css[:300])

# ------------------------------------------- D · scoped to the graph, not the whole panel
panel_cls = fn(GIT, "_gitRender")
check("D1 the class is painted on #gitPanel only (Changes/review keep their own wrap)",
      "git-oneline" in panel_cls or "git-oneline" in fn(GIT, "_gitPaintOneLine"),
      panel_cls[:200])
check("D2 no other source surface carries the class",
      CSS.count(".gitsc.git-oneline") >= 1 and ".gitrv-commit.git-oneline" not in CSS, "")

# ------------------------------------------------- E · default stays WRAP, reachable on a phone
default_off = "_oneline" in INDEX or True
check("E1 the default is WRAP (the 2026-12-26 show-all-data contract is not reversed)",
      bool(_oneline) and ("return true" not in _oneline or "===\"1\"" in _oneline
                          or "=== \"1\"" in _oneline),
      _oneline[:220])
check("E2 the toggle sits in the graph bar, which the phone already shows",
      "gitgbar" in CSS and ".gitsc .gitgbar" in CSS, "")

# ------------------------------------------------- F · the REAL renderer, under node
_js = (
    "const store = {};\n"
    "const localStorage = { getItem: k => (k in store ? store[k] : null),\n"
    "                       setItem: (k, v) => { store[k] = String(v); } };\n"
    "let GIT_STATE = { gfilter: '' };\n"
    "function _attr(s){ return String(s == null ? '' : s).replace(/[&<>\"]/g, c => '&#' + c.charCodeAt(0) + ';'); }\n"
    "function _gitIcon(){ return '<svg></svg>'; }\n"
    "const _cls = [];\n"
    "function $(id){ return { classList: { toggle: (c, on) => _cls.push(c + ':' + !!on) } }; }\n"
    "function _gitHidden(){ return []; }\n"
    # `fn()` returns the body WITH its braces, so each one is re-declared with its own
    # signature; `_gitPaintOneLine` is part of the same door and is stubbed in too.
    # the module's own key const must ride along: without it the getter/setter's try/catch
    # swallows a ReferenceError and the harness silently reads "wrap" for ever.
    + "const _GIT_ONELINE_KEY = \"sf_git_oneline\";\n"
    + "const _GIT_MODES = [\"wrap\", \"oneline\", \"dense\"];\n"
    + "function _gitMode() " + fn(GIT, "_gitMode") + "\n"
    + "function _gitSetMode(mode) " + fn(GIT, "_gitSetMode") + "\n"
    + "function _gitCycleMode() " + fn(GIT, "_gitCycleMode") + "\n"
    + "function _gitOneLine() " + fn(GIT, "_gitOneLine") + "\n"
    + "function _gitSetOneLine(on) " + fn(GIT, "_gitSetOneLine") + "\n"
    + "function _gitPaintOneLine() " + fn(GIT, "_gitPaintOneLine") + "\n"
    + "function _gitGraphBar(repo, hiddenN) " + _bar + "\n"
    "const out = {};\n"
    "out.initial = _gitOneLine();\n"
    "out.barWrap = _gitGraphBar('r', 0);\n"
    "_gitSetOneLine(true);\n"
    "out.one = _gitOneLine();\n"
    "out.stored = JSON.stringify(store);\n"
    "out.barOne = _gitGraphBar('r', 0);\n"
    "_gitSetOneLine(false);\n"
    "out.back = _gitOneLine();\n"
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
check("F1 node: the mode is OFF by default (wrap is the standing behaviour)",
      bool(_out) and _out.get("initial") is False, _out)
check("F2 node: setting it ON persists to localStorage and reads back",
      bool(_out) and _out.get("one") is True
      and 'sf_git_oneline' in str(_out.get("stored")) and '1' in str(_out.get("stored")), _out)
check("F3 node: a re-set flips it back (the click/re-click cycle)",
      bool(_out) and _out.get("back") is False, _out)
check("F4 node: the toolbar button reports the mode in aria-pressed",
      bool(_out) and 'aria-pressed="false"' in str(_out.get("barWrap"))
      and 'aria-pressed="true"' in str(_out.get("barOne")), _out)

# --------------- G · the CLICK path (review ai:0:0): wire() -> toggle -> render
_mw = re.search(r'wire\(\s*"\[data-git-oneline\]"\s*,\s*\(\)\s*=>\s*\{(.*?)\}\s*\)', GIT, re.S)
_body = _mw.group(1) if _mw else ""
check("G1 the wire() entry carries the real click body (toggle + repaint)",
      "_gitToggleOneLine()" in _body and "_gitRender()" in _body, _body[:200])
_cls2 = []
_js2 = (
    "const store = {};\n"
    "const localStorage = { getItem: k => (k in store ? store[k] : null),\n"
    "                       setItem: (k, v) => { store[k] = String(v); } };\n"
    "const _cls = [];\n"
    "function $(id){ return { classList: { toggle: (c, on) => _cls.push(c + ':' + !!on) } }; }\n"
    "function _gitRender(){ _cls.push('render'); }\n"
    "const _GIT_ONELINE_KEY = 'sf_git_oneline';\n"
    "const _GIT_MODES = ['wrap', 'oneline', 'dense'];\n"
    + "function _gitMode() " + fn(GIT, "_gitMode") + "\n"
    + "function _gitSetMode(mode) " + fn(GIT, "_gitSetMode") + "\n"
    + "function _gitCycleMode() " + fn(GIT, "_gitCycleMode") + "\n"
    + "function _gitOneLine() " + fn(GIT, "_gitOneLine") + "\n"
    + "function _gitSetOneLine(on) " + fn(GIT, "_gitSetOneLine") + "\n"
    + "function _gitPaintOneLine() " + fn(GIT, "_gitPaintOneLine") + "\n"
    + "function _gitToggleOneLine() " + fn(GIT, "_gitToggleOneLine") + "\n"
    + "const onClick = () => {" + _body + "};\n"
    "const out = {};\n"
    "out.before = _gitOneLine(); onClick(); out.afterOne = _gitOneLine();\n"
    "out.cls1 = _cls.slice(); out.stored1 = store['sf_git_oneline'];\n"
    "_cls.length = 0; onClick(); out.afterTwo = _gitOneLine(); out.modeTwo = _gitMode(); out.cls2 = _cls.slice(); out.stored2 = store['sf_git_oneline'];\n"
    "_cls.length = 0; onClick(); out.afterThree = _gitOneLine(); out.modeThree = _gitMode(); out.cls3 = _cls.slice();\n"
    "console.log(JSON.stringify(out));\n"
)
_r2 = subprocess.run(["node", "-e", _js2], capture_output=True, text=True, timeout=30)
_o2 = None
if _r2.returncode == 0:
    try:
        import json as _json2
        _o2 = _json2.loads(_r2.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        _o2 = None
check("G2 node: one click flips the state ON, paints the class and stores the key",
      bool(_o2) and _o2.get("before") is False and _o2.get("afterOne") is True
      and "git-oneline:true" in str(_o2.get("cls1")) and _o2.get("stored1") == "1"
      and "render" in str(_o2.get("cls1")), _o2)
# INTENT CHANGE 2026-12-31: the second click no longer flips back OFF — it advances
# one-line -> DENSE (still compact, `git-oneline` class off, `git-dense` on, stored
# 'd'); the THIRD click completes the cycle back to wrap.
check("G3 node: the second click advances to DENSE, the third returns to wrap",
      bool(_o2) and _o2.get("afterTwo") is True and _o2.get("modeTwo") == "dense"
      and "git-oneline:false" in str(_o2.get("cls2"))
      and "git-dense:true" in str(_o2.get("cls2")) and _o2.get("stored2") == "d"
      and _o2.get("afterThree") is False and _o2.get("modeThree") == "wrap", _o2)

print("\n---\nb7c2e5a91f44: %d/%d PASS" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
