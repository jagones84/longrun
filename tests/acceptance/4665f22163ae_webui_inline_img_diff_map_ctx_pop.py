#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (three WebUI surfaces the operator asked for (2026-11-20).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""4665f22163ae — three WebUI surfaces the operator asked for (2026-11-20).

  1. An image the agent SHOWS is previewed INLINE as a medium box (not only a path
     link). "se chiedo fammi vedere una foto X, me la fai vedere in chat oltre che
     darmi il iperlink path".
  2. The diff viewer LANDS on the first change and maps the changes on the
     scrollbar, so the operator knows where to scroll. "non mostra ... dove sono le
     modifiche così non so dove scrollare per trovarle".
  3. Clicking the composer context ring opens a MINIMAL popover (the numbers + the
     `compact` action). "se ci clicchi sopra devono uscire più dettagli minimali
     più il tasto ... compact".

Deterministic and offline: static pins on `webui/index.html` (the render surface).
Live rendering is verified separately (screenshot + getComputedStyle).
"""
import os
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

HTML = _read_spa(REPO)
# 2026-12-05: `.trae/` is GITIGNORED (.gitignore:173), so this file does not exist
# in a selfevolve worktree or any clean clone. A missing LOCAL rules file is not a
# defect of the product: read it when present, else fall back to the tracked rules.
# 2026-12-13: project_rules.md is now an INDEX — the rule text lives in the topic
# files (.trae/rules/*.md). Read the whole dir, not just the index.
import glob as _glob
_rules_path = os.path.join(REPO, ".trae", "rules", "project_rules.md")
if os.path.isdir(os.path.join(REPO, ".trae", "rules")):
    RULES = "\n".join(
        open(_p, encoding="utf-8").read()
        for _p in sorted(_glob.glob(os.path.join(REPO, ".trae", "rules", "*.md"))))
else:
    _alt = os.path.join(REPO, ".longrun", "rules", "Project_rules.md")
    RULES = open(_alt, encoding="utf-8").read() if os.path.isfile(_alt) else ""

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:200]) if detail and not ok else ""))


# ---- 1: inline image preview ------------------------------------------------
check("1a the inline-image box exists (css + builder)",
      # 2026-12-09: the box also PLAYS a video, and a bare markdown image takes the same
      # cap — the size rule is ONE selector list (`.chatimg img, .chatimg video, .bubble img`).
      ".chatimgs {" in HTML and ".chatimg img, .chatimg video, .bubble img {" in HTML and "function _inlineImages(" in HTML)
check("1b it reads the images the reply referenced and opens the image window",
      "a.imglink" in HTML and "showImage(src)" in HTML and "_rawUrl(u)" in HTML)
# 2026-12-04: linkifyNodes took a wantPreview flag (the bubble decides ONCE whether
# its images become thumbnails), so the render path passes it through.
check("1c it is wired into the render path (live + reload)",
      "linkifyNodes(b, wantPreview);\n  _inlineImages(b);" in HTML)
check("1d fail-safe: an unservable path does not render a broken box",
      # 2026-12-09: one builder now serves BOTH media, so the removal logic was hoisted
      # into a single `drop` closure used by img and video alike (no second copy). The
      # fail-safe is unchanged — the cell (and an empty box) still goes away on error.
      "const drop = () => { cell.remove(); if (!box.children.length) box.remove(); };" in HTML
      and "m.onerror = drop;" in HTML)

# ---- 2: diff viewer lands on + maps the changes ----------------------------
check("2a a change map is added to the diff modal",
      # 2026-11-29: the ticks became merged bands (`.dm-band`, 2b6afea328a8); the mount is the same.
      'id="diffWrap"' in HTML and 'id="diffMap"' in HTML and "#diffMap .dm-band {" in HTML)
check("2b the map is built from the add/del/change rows",
      # The skip/ctx kinds joined the regex so the rail can place changes on the FILE grid.
      "function _buildDiffMap()" in HTML and "r-(add|del|chg|skip|ctx)" in HTML)
check("2c the close LANDS on the first change (scroll, not just render)",
      "const first = body.querySelector(\".diffrow.r-add, .diffrow.r-del, .diffrow.r-chg\")" in HTML)
check("2d the map is called from showDiff and reset on error",
      "_buildDiffMap();" in HTML
      # 2026-12-08: the reset guard widened from `if (o.error)` to
      # `if (o.error || (secs && secs.length))` — the rail is also hidden when the diff
      # has named sections (they render their own grid). The ERROR path (o.error) still
      # hides the map and returns, so the intent is intact; follow the real guard.
      and 'if (o.error || (secs && secs.length)) { $("diffMap").hidden = true; return; }' in HTML)

# ---- 3: context-ring popover + compact -------------------------------------
check("3a a ctx popover surface exists and is styled like the other popovers",
      # 2026-11-22 (ROUND 172): the builder takes the ring that was clicked (`anchor`), so
      # its signature is `_ctxPopover(anchor)`. The surface (`.ctxpop`) and the shared-anatomy
      # styling (`.ctxpop .ctxhead`) are unchanged — re-pointed, not dropped.
      ".ctxpop {" in HTML and "function _ctxPopover(anchor)" in HTML
      and ".ctxpop .ctxhead {" in HTML)
check("3b it shows the three values the panel shows (messages / tokens / budget)",
      # 2026-11-21 (round 165): the stub rows became the inspector's OWN card, so the
      # values are read from the same `/api/context` display instead of hand-rolled
      # `<span>tokens</span>` labels. Re-pointed, not weakened: same three numbers,
      # now one vocabulary with the panel (see 3bcc06f145c4).
      "esc(d.messages" in HTML and "esc(d.tokens" in HTML and "esc(d.budget" in HTML)
check("3c it reuses the ONE compaction door (no second mechanism)",
      'pop.querySelector(".cp-compact").onclick = () => { _closeCtxPop(); compactNow(); }' in HTML
      and "async function compactNow(sid)" in HTML)
check("3d the ring is clickable and the numbers are kept",
      # 2026-11-22 (ROUND 172): the ring's click is a DELEGATED listener now (a re-rendered
      # composer can never leave `#cmpCtx` without a handler), so `_cc.onclick` is gone.
      # Assert the delegated form; the `#cmpCtx` surface and `_ctxDisplay` are unchanged.
      '$("cmpCtx")' in HTML and 'e.target.closest && e.target.closest("#cmpCtx")' in HTML
      and "_ctxPopover(onRing)" in HTML and "_setCtxDisplay(d);" in HTML)
check("3e it closes on an outside click", '_closeCtxPop();\n});' in HTML)

# ---- rules the operator asked to record ------------------------------------
# 2026-12-05: `.trae/rules/` is GITIGNORED, so these two content pins can only hold
# in the operator's own checkout. Where the file is absent the check is SKIPPED (not
# failed) — the rule text is not part of the repository.
if not RULES:
    print("SKIP R1/R2: .trae/rules/project_rules.md is gitignored and absent here")
else:
    check("R1 the impeccable/frontendui rule is recorded",
          # 2026-12-14: the concept moved into the topic file `.trae/rules/webui.md`
          # (§Graphics rules #10 "Read the neighbours first") — the old doc phrase
          # and casing changed with the reword; the rule itself is unchanged.
          "impeccab" in RULES and "frontendui" in RULES
          and "Read the neighbours first" in RULES)
    check("R2 the close-your-todos rule is recorded",
          # 2026-12-14: same reworded rule (#11) — an abandoned step needs a
          # written reason, it is never left open.
          "A task is not finished until its todo list is closed" in RULES
          and "closed with a written reason" in RULES)

print("\n---")
print("4665f22163ae: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
