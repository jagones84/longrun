#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the chrome is legible and its targets are hittable (measured, not assumed).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
# REPIN-LOG 2027-01-02 sha256=60bfd95b85088c5531742c0bd9882eb6e20ada282451357af2d7d2d559b5269c checks=18 justification: focus-visible accessibility selector joined the copy-hover rule; accent colour unchanged
"""39b4919681df — the chrome is legible and its targets are hittable (measured, not assumed).

Source (operator, 2026-11-01): "see for any other things to change according to your
personal screenshots in desktop and mobile image view so you can decide. also menu
settings etcetera many are full of unuseful spacings and text".

Baseline measured live before the change (headless CDP, `ui_goldens.py`):
  * 419 interactive controls at 1440x1000, **372** of them under 24x24 — the WCAG 2.2
    AA minimum (2.5.8). The worst recurring ones: `.tgroup-rw` / `.tc-rw` at 20x15 and
    `.msg .copy` at 28x21, i.e. a hit area smaller than the glyph;
  * micro-type in the session rail: the role label at 9px, the message count at 10px,
    the id chip at 9.5px — three sizes for three facts in the same row;
  * the id chip was declared TWICE: once with `--acc2` text on an `--accent` border
    (two accents for a hex id) and once dim on a hairline. The second won, so the
    first was dead CSS pretending to be a design decision.

Contract:
  A) the session rail uses one type scale and ONE definition per piece of meta;
  B) the id chip is an identifier: dim text, hairline border, no accent;
  C) a pointer target is at least 24x24 where the control is a glyph.

Deterministic: static contract checks on webui/index.html. No server, no model.
Run: python3 tests/acceptance/39b4919681df_ui_targets.py
"""
import os
import re
import sys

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


def rule(selector):
    """The declarations of the FIRST rule whose selector list starts with `selector`."""
    i = ui.find(selector + " {")
    if i < 0:
        return ""
    return ui[i:ui.find("}", i)]


def rules(selector):
    """Every rule for `selector` (a base rule and a polish rule can both exist)."""
    out = []
    start = 0
    while True:
        i = ui.find(selector + " {", start)
        if i < 0:
            return out
        out.append(ui[i:ui.find("}", i)])
        start = i + 1


# ---- A. one type scale in the rail -------------------------------------------
jid = rule(".sess .jid")
check("A1 the id chip is declared once",
      ui.count(".sess .jid {") == 1)
check("A2 it is an identifier: dim on a hairline, no second accent",
      # 2026-12-13: the hairline token is now `--line-2` (still a hairline).
      "var(--dim)" in jid and "var(--line" in jid
      and "acc2" not in jid and "var(--accent)" not in jid,
      jid[:120])
check("A3 the rail meta is 11px (count) / 10.5px (id) — nothing at 9px",
      # 2026-11-16 (operator): the role label left the rail (one name per session — the
      # title), so its `.nrl` rule is gone and the pin covers the two that remain.
      "font-size: 11px" in rule(".sess .n")
      and "font-size: 10.5px" in jid
      and ".sess .nrl {" not in ui,
      rule(".sess .n")[:60])
check("A4 the row count is declared once too (the older 10px copy is gone)",
      ui.count(".sess .n {") == 1)

# ---- B. pointer targets ------------------------------------------------------
copy = rule(".msg .copy")
check("B1 the transcript copy button is at least 28x24",
      "min-height: 24px" in copy and "min-width: 28px" in copy, copy[:140])
rw = rule(".tc-rw, .task-rw, .tgroup-rw")
check("B2 the three group-rewind glyphs are 24x24 boxes",
      "width: 24px" in rw and "height: 24px" in rw
      and "align-items: center" in rw and "justify-content: center" in rw, rw[:160])
check("B3 the rewind rule is still ONE selector list (no per-class drift)",
      ui.count(".tc-rw, .task-rw, .tgroup-rw {") == 1)
check("B4 the rail head controls are 24x24 and sized in ONE place",
      any("width: 24px; height: 24px" in r for r in rules(".srail-tools button"))
      and sum(1 for r in rules(".srail-tools button") if "width:" in r) == 1,
      [r.split("{")[0].strip() for r in rules(".srail-tools button")])
check("B5 the tool-card disclosure is a 28px row, not an 18px strip",
      # 2026-11-22 round 169: the height moved to the ONE transcript rhythm token, shared
      # by a tool row, a thought row and a harness row — the pin follows the token.
      "--row-h: 28px" in ui and "min-height: var(--row-h)" in rule(".toolcard-head, details.think > summary, .hinj > summary"),
      rule(".toolcard-head, details.think > summary, .hinj > summary")[:80])
check("B6 the tool-card verdict is a pip painted by the row state",
      # 82c0397: the pip became a per-tool SVG icon (it also names the tool), so
      # the row state paints it through `color` + `stroke: currentColor` instead
      # of a background dot. The "no emoji text write" half is unchanged.
      '<span class="tc-ic" aria-hidden="true">${ui.icon}</span>' in ui
      and ".toolcard.ok .tc-ic { color: var(--dim); }" in ui
      and ".toolcard.err .tc-ic { color: var(--err); }" in ui
      and "stroke: currentColor" in rule(".tc-ic svg")
      and 'textContent = data.ok ? "✅" : "⛔"' not in ui)

# ---- C. no regression of the pins that matter --------------------------------
check("C1 the copy hover still uses the accent",
      ".msg .copy:hover, .msg .copy:focus-visible { color: var(--txt); border-color: var(--acc); }" in ui)
check("C2 the rail rewind buttons keep their class names (behaviour pins)",
      'class="tc-rw"' in ui and 'class="task-rw"' in ui and 'class="tgroup-rw"' in ui)

# ---- C2b. RH-13 (operator, 2026-11-03): a box fits its message ---------------
# "perché tutto sto spazio per il messaggio? le dimensioni finestra si adattino al
# messaggio! (con un massimo ovviamente)". Measured live before the change: a
# 3-character message ("hey") was painted in an 872px-wide bubble, because the
# bubble is a BLOCK. The yellow goal verdict was stretched the same way.
_bub = rule(".msg .bubble")
check("C2b the chat bubble hugs its text and stops at the log width",
      "width: fit-content" in _bub and "max-width: 100%" in _bub, _bub[-120:])
_ver = rule(".gb-verdict")
check("C2c the yellow goal verdict does the same (it is a message too)",
      "width: fit-content" in _ver and "max-width: 100%" in _ver
      and "max-height: 140px" in _ver, _ver[-140:])

# ---- D. the audit's own sanity: the rail has no text below 10.5px ------------
# Line-scoped: a selector never spans lines here, and the JS bundle mentions
# `.sessions` in strings, so an unanchored regex would match code.
rail_rules = re.findall(r"(?m)^[ \t]*\.(?:sess|sgroup)[^\n{}]*\{[^}]*\}", ui)
tiny = []
for r in rail_rules:
    if "::before" in r or "::after" in r:
        continue          # state pips carry no text
    for px in re.findall(r"font-size:\s*([\d.]+)px", r):
        if float(px) < 10.5:
            tiny.append((px, r.split("{")[0].strip()[:40]))
check("D1 the session rail carries no information text below 10.5px",
      not tiny, tiny[:6])
check("D2 the finished-turn marker is a monochrome pip, not a bell emoji",
      'content: ""; width: 11px; height: 11px' in rule(".sess.done::before")
      and 'class="rb-pip"' in ui
      and 'class="rp-ic" aria-hidden="true"></span>' in ui)
# The bell is allowed in exactly ONE place: the browser tab title, which lives outside
# the page's visual language (a tab has no tokens to paint with).
check("D3 the bell emoji survives only in the tab title",
      ui.count("🔔") == 1
      and 'document.title = n ? "(" + n + ") 🔔 " + base : base;' in ui,
      ui.count("🔔"))

print("---\n\nv765: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
