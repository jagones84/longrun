#!/usr/bin/env python3
"""f312d13bf35c — ARCHITECTURE.md first, editor header icons, non-modal diff, one mobile nav.

WHY (operator 2026-12-16, four points):
  0) docs/ARCHITECTURE.md has to be the FIRST thing read before a SELF change
     (the harness repo itself) — the system prompt now says it twice: in the docs
     list AND on the git/self-evolution line.
  1) the editor put text buttons in a FOOTER below the code while the tree
     controls were icons on top. The file actions are icons in the HEADER now, the
     rail's drawn 1.8-stroke recipe, and the row WRAPS (a narrow dock stacks them).
  2) the review diff opened with a full-screen backdrop, so a click outside was
     spent closing it and never reached the control behind it. The diff is NON-MODAL:
     no backdrop, the outside pointerdown closes it AND lands on the target; Escape
     closes it too.
  3) on a phone the bottom bar repeated the rail's inspector jumps, and the editor
     had no entry point at all. The bar is now the ONE navigation surface (chat ·
     sessions · editor · tasks · context · git · feed) and the rail drops the jumps
     it duplicated.

Run: python3 tests/acceptance/f312d13bf35c_arch_first_prompt_editor_header_icon_actions_non_modal_diff_panel_mobile_bottom_bar_is_the_single_navigation.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


prompts = _read("src/longrun/agent/prompts.py")
editor = _read("webui/assets/editor.js")
git = _read("webui/assets/app/20-git.js")
diffmd = _read("webui/assets/app/21-diff-markdown.js")
index = _read("webui/index.html")
feed = _read("webui/assets/app/15-feed.js")
css = _read("webui/assets/app.css")

# ---- 0: ARCHITECTURE.md is read FIRST before a SELF change -------------------
check("0a the docs list says ARCHITECTURE.md FIRST for a harness change",
      # 2026-12-29 (operator-ordered prompt halving): "the harness itself" was
      # condensed to "the harness".
      "`docs/ARCHITECTURE.md` FIRST" in prompts
      and "BEFORE any change to the harness" in prompts)
check("0b the git/self-evolution line names it too (one concept, two roads)",
      "docs/ARCHITECTURE.md` first" in prompts
      and "git and self-evolution (SELF change)" in prompts)

# ---- 1: editor file actions are HEADER icons, wrapping, no footer ------------
check("1a the text-button footer is gone", 'class="ed-foot"' not in editor)
check("1b the file actions live in ONE header row that WRAPS",
      'class="ed-hrow ed-acts"' in editor
      and "#editorDock .ed-hrow.ed-acts{flex-wrap:wrap" in editor)
check("1c every file action is an SVG icon button with a name",
      all(k in editor for k in ("ed-save", "ed-revert", "ed-copypath", "ed-download",
                                "ed-reveal", "ed-wrap", "ed-toggle"))
      and editor.count('class="ed-acts"') == 0
      and '<button class="ghost ed-save" title=' in editor
      and 'aria-label="save this file"' in editor)
check("1d the icon buttons wear the rail's drawn 1.8-stroke recipe",
      'stroke-width="1.8"' in editor.split('class="ed-hrow ed-acts"')[1].split("</div>")[0])
check("1e the render toggle is an ICON: aria-pressed carries its state",
      'setAttribute("aria-pressed", t.mode === "render"' in editor)

# ---- 2: the diff panel is NON-MODAL -----------------------------------------
check("2a opening the diff leaves the backdrop hidden (no modal catch)",
      '// 2026-12-16: NON-MODAL' in git
      and '$("diffBackdrop").hidden = true;\n  $("diffView").hidden = false;' in git)
check("2b an outside pointerdown closes it (capture, so the click still lands)",
      'document.addEventListener("pointerdown", e => {' in git
      and 'if (!v || v.hidden || v.contains(e.target)) return;\n  closeDiff();' in git
      and '}, true);' in git)
check("2c Escape closes it unless a dialog sits above",
      'const above = ["mcpJsonWin", "settingsWin", "gitView", "pvWin", "imgView"]' in git)
check("2d approving/rejecting never re-shows the backdrop",
      '$("diffBackdrop").hidden = false' not in diffmd)

# ---- 3: ONE mobile navigation surface (the bottom bar) ----------------------
_bar = index.split('id="tabbar"')[1].split("</div>")[0]
check("3a the phone bar gained an EDITOR tab (it had no entry point)",
      'data-tab="editor"' in _bar and 'aria-label="editor"' in _bar
      and "<span>editor</span>" in _bar)
composer = _read("webui/assets/app/06-composer.js")
check("3b the editor tab drives the ONE existing dock toggle (no second implementation)",
      'editor:   { dock: true }' in feed
      and 'window.SparkEditorToggle();' in feed
      # ONE hand-off in the whole SPA (96985810bfd4 D3): the bar calls the SAME
      # function the composer and the inspector call — never a second toggle path.
      and feed.count("SparkEditor.toggle()") == 0
      and (index + feed + composer).count("window.SparkEditor.toggle()") == 1
      and composer.count("function SparkEditorToggle()") == 1)
check("3c the phone rail drops the duplicated inspector jumps (and the dock button)",
      "#toolsBar #inspJump, #toolsBar #inspJumpRuntime, #toolsBar #dockBtn { display: none; }" in css)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
