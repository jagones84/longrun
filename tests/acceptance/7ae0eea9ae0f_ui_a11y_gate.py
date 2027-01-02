#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the accessibility gate: every control is named, every theme stays readable.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7ae0eea9ae0f — the accessibility gate: every control is named, every theme stays readable.

Source (operator, 2026-11-07): "which best and recent github repos can help for me in
this project". The answer was to stop guessing and measure. The earlier numbers in
`2026-11-01_webui-total-refactor.md` ("93 inputs without a name") and this plan's first
regex pass ("130") were both tag-regex artefacts — they cannot see `<label>text
<input></label>`, which is how most of Settings is written. Measured with `html.parser`:
49 of 114 static controls were anonymous.

Contract:
  A) the parse is complete (every `input|select|textarea` in the static markup is seen);
  B) each non-hidden one has a programmatic name — `aria-label`, `aria-labelledby`,
     `title`, an id targeted by `<label for>`, or an enclosing `<label>` with text —
     and a `title` ALONE is not enough (that is `label-title-only`, measured by axe);
  C) no icon-only `<button>` is anonymous (the vocabulary `b0844a242519` established);
  D) the four surfaces the operator touches every turn are named by name;
  E) every theme keeps `--dim` at >= 4.5:1 on a SELECTED row (`--sel` over the panel)
     AND at the opacity `.mts` paints it on a plain panel, because those were the two
     contrast failures axe found live on 2026-11-07 (haze 4.16:1, timestamps 4.07:1)
     and the battery has no browser to see them.
  F) the in-chat tool card's disclosure is a native <button>: axe found a
     `nested-interactive` violation in the LIVE transcript (a `role="button"` row
     that contained the diff/open buttons), which no static rule would see — the
     markup that caused it is built in a template string, so this pins its shape.

JS-inserted controls (the Settings forms built in template strings) are created inside
`<label>` wrappers `(index.html:8333-8335, 11551-11557)`, so they are covered by the same
rule and would be reported if that changed.

Deterministic: static contract on webui/index.html. No server, no model, no network.
Run: python3 tests/acceptance/7ae0eea9ae0f_ui_a11y_gate.py
"""
import os
import re
import sys
from html.parser import HTMLParser

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)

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


class Audit(HTMLParser):
    """Collects form controls and buttons with their labelling context."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []          # open <label> frames: [marker, text]
        self.for_ids = set()     # ids targeted by <label for="...">
        self.controls = []       # (line, tag, attrs, enclosing label frame)
        self.buttons = []        # [attrs, text]

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "label":
            if a.get("for"):
                self.for_ids.add(a["for"])
            self.stack.append(["label", ""])
        elif tag in ("input", "select", "textarea"):
            frame = self.stack[-1] if self.stack and self.stack[-1][0] == "label" else None
            self.controls.append((self.getpos()[0], tag, a, frame))
        elif tag == "button":
            self.buttons.append([a, ""])

    def handle_endtag(self, tag):
        if tag == "label" and self.stack:
            self.stack.pop()

    def handle_data(self, data):
        if self.stack:
            self.stack[-1][1] += data
        if self.buttons:
            self.buttons[-1][1] += data


html = _read_spa(REPO)
audit = Audit()
audit.feed(html)

static = [c for c in audit.controls if c[2].get("type") != "hidden"]


def why_unnamed(tag, a, frame, scope=None):
    """None when the control has a name, else the reason it does not."""
    scope = scope or audit
    if (a.get("aria-label") or "").strip():
        return None
    if (a.get("aria-labelledby") or "").strip():
        return None
    # B: `title` alone is not a label — axe rule `label-title-only`.
    if a.get("id") and a["id"] in scope.for_ids:
        return None
    if frame is not None and frame[1].strip():
        return None
    return "unnamed: <%s> id=%s title=%r" % (tag, a.get("id", "-"), (a.get("title") or "")[:20])


# ---- A: the parse is complete ------------------------------------------------
check("A1 every static form control was visited (%d, floor 110)" % len(static),
      len(static) >= 110, len(static))

# ---- B: no control is anonymous ---------------------------------------------
offenders = []
for line, tag, a, frame in static:
    why = why_unnamed(tag, a, frame)
    if why:
        offenders.append("line %d %s" % (line, why))
check("B1 no form control is anonymous", not offenders,
      "; ".join(offenders[:6]) + (" (+%d more)" % (len(offenders) - 6) if len(offenders) > 6 else ""))

# ---- C: no icon-only button is anonymous ------------------------------------
anon_buttons = ["id=" + (b[0].get("id") or "-") for b in audit.buttons
                if not b[1].strip() and not (b[0].get("aria-label") or b[0].get("title"))]
check("C1 every button has text or a name (%d buttons)" % len(audit.buttons),
      not anon_buttons, ", ".join(anon_buttons[:6]))

# ---- D: the four daily surfaces are named by name ---------------------------
DAILY = {
    "inp": "message composer",
    "palette-input": "command palette",
    "termInp": "terminal command",
    "memQuery": "memory search",
}
by_id = {c[2].get("id"): c for c in static if c[2].get("id")}
for cid, what in DAILY.items():
    c = by_id.get(cid)
    label = (c[2].get("aria-label") or "") if c else ""
    check("D1 the %s has an explicit aria-label (%s)" % (what, cid),
          bool(c) and bool(label.strip()), label or "missing")

# ---- E: the muted text is readable on a selected row, in EVERY theme --------
def _block(src, pattern):
    m = re.search(pattern, src, re.S)
    return m.group(1) if m else ""


def _vars(block):
    return {k: v.strip() for k, v in re.findall(r"--([a-z0-9-]+):\s*([^;]+);", block)}


def _rgb(value):
    value = value.strip()
    if value.startswith("#"):
        h = value[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (1.0,)
    m = re.match(r"rgba?\(([^)]+)\)", value)
    nums = [float(x) for x in m.group(1).split(",")]
    return tuple(nums[:3]) + ((nums[3],) if len(nums) > 3 else (1.0,))


def _luminance(c):
    def channel(v):
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(c[0]) + 0.7152 * channel(c[1]) + 0.0722 * channel(c[2])


def _contrast(fg, bg):
    a, b = _luminance(fg), _luminance(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _over(fg, bg):
    alpha = fg[3]
    return tuple(fg[i] * alpha + bg[i] * (1 - alpha) for i in range(3))


ROOT = _vars(_block(html, r":root\s*\{(.*?)\}"))
THEMES = {name: _vars(body) for name, body in
          re.findall(r'html\[data-theme="([a-z0-9-]+)"\]\s*\{(.*?)\n\s*\}', html, re.S)}
check("E0 every theme block was found (%d)" % len(THEMES), len(THEMES) >= 6, sorted(THEMES))

failures = []
ts_failures = []
_mts = re.search(r"\.mts\s*\{[^}]*opacity:\s*([0-9.]+)", html)
MTS_ALPHA = float(_mts.group(1)) if _mts else 1.0
for name in sorted(THEMES):
    vars_ = dict(ROOT)
    vars_.update(THEMES[name])
    try:
        panel = _rgb(vars_.get("panel") or vars_.get("bg2") or vars_["bg"])
        sel = _rgb(vars_.get("sel") or "rgba(255,255,255,.10)")
        row = _over(sel, panel)
        ratio = _contrast(_rgb(vars_["dim"]), row)
        # E2: `.mts` paints --dim at an opacity on the plain panel; compositing is
        # what axe measures, so the token alone does not prove anything.
        stamp = _over(_rgb(vars_["dim"])[:3] + (MTS_ALPHA,), panel)
        ts_ratio = _contrast(stamp, panel)
    except KeyError as exc:
        failures.append("%s missing %s" % (name, exc))
        continue
    if ratio < 4.5:
        failures.append("%s %.2f:1 (%s on row)" % (name, ratio, vars_["dim"]))
    if ts_ratio < 4.5:
        ts_failures.append("%s %.2f:1 (--dim at %s over panel)" % (name, ts_ratio, MTS_ALPHA))
check("E1 muted text reaches 4.5:1 on a selected row in every theme",
      not failures, ", ".join(failures))
check("E2 the timestamp (--dim at opacity %s) reaches 4.5:1 in every theme" % MTS_ALPHA,
      not ts_failures, ", ".join(ts_failures))

# ---- F: no disclosure is a button that CONTAINS buttons ---------------------
# axe `nested-interactive`, found live in the transcript on 2026-11-07: the tool
# card's head was `role="button"` and the diff/open buttons were appended INSIDE it.
# 2026-11-28 (c83220692a03): the Source Control rows are `role="button"` disclosures WITH
# `aria-expanded` (a commit / a repository row) — legitimate, as long as they hold
# spans only. The pin now names that invariant instead of banning the attribute
# everywhere (the tool card is still a native button, first clause unchanged).
# 2026-12-04: the repository/worktree row markup moved into its own builder
# (`_gitRepoRowHtml`, drawn once per row) so a worktree can nest under its repo.
# The invariant is unchanged; the region starts at that builder now.
_gitrows = html[html.index("function _gitRepoRowHtml"):html.index("function _gitGroupHtml")]
_graphrow = html[html.index("function _gitGraphRow"):html.index("function _gitCommitRow")]
check("F1 the tool-card disclosure is a native button (no nested interactive)",
      '<div class="toolcard-head"><button type="button" class="tc-toggle"' in html
      and 'role="button"' in _gitrows and "<button" not in _gitrows
      and 'role="button"' in _graphrow and "<button" not in _graphrow
      and ".tc-toggle:focus-visible" in html)


def _el(cid):
    """The opening tag of the element with this id (attribute order is free)."""
    m = re.search(r'<div\b[^>]*\bid="%s"[^>]*>' % cid, html)
    return m.group(0) if m else ""


# axe `region` (live, 2026-11-07): both overlay viewers sit directly on <body>, so
# their text was outside every landmark. A named region is the truthful shape —
# neither traps focus, so `aria-modal` would be a lie.
check("F2 the two overlay viewers are named landmarks",
      all('role="region"' in _el(cid) and "aria-label=" in _el(cid)
          for cid in ("diffView", "imgView")),
      " | ".join(_el(cid)[:60] for cid in ("diffView", "imgView")))

# F3: a `role="button"` is a promise of keyboard operability. Either it is a real
# <button>, or it carries tabindex (the handlers follow it). The attachment chip's
# small ✕ was a span with a click handler only — unreachable by Tab/Enter.
_ROLE_BUTTONS = re.findall(r"<(?!button)\w+[^>]*\brole=\"button\"[^>]*>", html)
check("F3 every role=button is keyboard-reachable, and the chip's ✕ is a real button",
      all("tabindex" in t for t in _ROLE_BUTTONS)
      and bool(re.search(r'<button[^>]*class="x"[^>]*data-i=', html)),
      "%d role=button tag(s)" % len(_ROLE_BUTTONS))

# axe `aria-prohibited-attr` (live, 2026-11-08): a generic <div> may not carry an
# aria-label. The two rail jump groups name themselves, so they declare role=group.
check("F4 a rail group that names itself declares role=group",
      all('role="group"' in _el(cid) and "aria-label=" in _el(cid)
          for cid in ("inspJump", "inspJumpRuntime")),
      " | ".join(_el(cid)[:60] for cid in ("inspJump", "inspJumpRuntime")))

# ---- G: the Control deck is the SAME product, so it is the same contract ----
# Measured 2026-11-07: 12 of its 13 static controls were named by `title` or a
# placeholder only (a title is not a name); its JS-built table inputs were already
# named. Placeholders are a hint, never an accessible name.
DECK = _read_deck(REPO)
deck_audit = Audit()
deck_audit.feed(DECK)
deck_static = [c for c in deck_audit.controls if c[2].get("type") != "hidden"]
deck_bad = []
for line, tag, a, frame in deck_static:
    why = why_unnamed(tag, a, frame, scope=deck_audit)
    if why:
        deck_bad.append("line %d %s" % (line, why))
deck_anon = ["id=" + (b[0].get("id") or "-") for b in deck_audit.buttons
             if not b[1].strip() and not (b[0].get("aria-label") or b[0].get("title"))]
check("G1 the Control deck names every static control (%d controls)" % len(deck_static),
      not deck_bad, "; ".join(deck_bad[:6]))
check("G2 the Control deck has no anonymous icon button (%d)" % len(deck_audit.buttons),
      not deck_anon, ", ".join(deck_anon[:6]))

# ---- H: the Settings window, the plan-id chips, the deck's primary button ----
# All five below come from axe runs on 2026-11-07 that the static questions above
# could not ask: `region` inside Settings, `color-contrast` on the .tcid chips and
# on the deck's primary button, `page-has-heading-one`, `empty-table-header`.
check("H1 the Settings window is a named dialog",
      'id="settingsWin" role="dialog" aria-labelledby="settingsTitle"' in html
      and 'id="settingsTitle"' in html)
_tids = re.search(r"#inspector \.task \.tids \{ opacity: \.(\d+)", html)
check("H2 the plan-id chips use the quiet text token, and stay readable at rest",
      ".task .tcid { font-family: ui-monospace, monospace; font-size: 10px; color: var(--dim)" in html
      and ".tctree .tcid { font-family: ui-monospace, monospace; font-size: 10px; color: var(--dim)" in html
      and _tids is not None and float("0." + _tids.group(1)) >= 0.9,
      _tids.group(0) if _tids else "no .tids opacity")

DROOT = _vars(re.search(r":root\{(.*?)\}", DECK, re.S).group(1))
DTHEMES = {n: _vars(b) for n, b in
           re.findall(r'html\[data-theme="([a-z0-9-]+)"\]\{([^}]*)\}', DECK, re.S)}
check("H3 the deck has ONE primary-button rule and its text is --onacc",
      # `.toolbar>.btn.primary` is a separate, scoped rule; the BASE one must exist once.
      len(re.findall(r"(?m)^\s*\.btn\.primary\{", DECK)) == 1
      and ".btn.primary{background:var(--acc);border-color:var(--acc);color:var(--onacc)}" in DECK
      and ".toolbar>.btn.primary{background:var(--acc);border-color:var(--acc);color:var(--onacc)" in DECK,
      len(re.findall(r"(?m)^\s*\.btn\.primary\{", DECK)))
check("H4 --onacc is defined for the deck root and all %d themes" % len(DTHEMES),
      "onacc" in DROOT and len(DTHEMES) >= 6
      and all("onacc" in v for v in DTHEMES.values()),
      sorted(DTHEMES))

deck_contrast = []
for name in sorted(DTHEMES):
    merged = dict(DROOT)
    merged.update(DTHEMES[name])
    if not ("onacc" in merged and "acc" in merged):
        deck_contrast.append("%s missing token" % name)
        continue
    ratio = _contrast(_rgb(merged["onacc"]), _rgb(merged["acc"]))
    if ratio < 4.5:
        deck_contrast.append("%s %.2f:1" % (name, ratio))
check("H5 --onacc reaches 4.5:1 on --acc in every deck theme",
      not deck_contrast, ", ".join(deck_contrast))
check("H6 the deck has a level-one heading and no empty column header",
      '<h1 class="logo"' in DECK and "<th></th>" not in DECK)
# axe `nested-interactive` + `label-content-name-mismatch` on the team group header
# (live, 2026-11-07): the disclosure contained the assign/kebab buttons and carried an
# aria-label that disagreed with its own glyphs. The toggle is now a leaf control whose
# own text is its name, and the actions are its siblings.
check("H7 the group disclosure is a control that CONTAINS no action button",
      '<div class="grp-toggle" tabindex="0" role="button" aria-expanded="' in DECK
      and '<div class="grp-h" tabindex' not in DECK
      and 0 < DECK.index("</div>' +") < DECK.index("data-tmadd"))
check("H8 the actions column header carries text a screen reader can announce",
      '<th scope="col"><span class="sr-only">row actions</span></th>' in DECK
      and ".sr-only{" in DECK)

print("\nv851: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
