#!/usr/bin/env python3
"""18276d77a3f6 — review model picker: close control, backdrop, Esc, bounded height.

Operator screenshot 2026-12-26 (Source panel > AI Review): the model-picker
dropdown opened covering the entire panel/window height and on mobile there
was NO way to close it — no X, no backdrop/Esc affordance. It trapped the user.

Root cause measured in source:
  * `_gitPickReviewModel` (20-git.js) opens the shared chat menu into its own
    host, but the document outside-click closer only covered `#modelMenu`,
    never the hosted menu; Esc only fired from the search input; the trigger
    button never toggled closed; and the host span had no positioned wrapper
    or viewport-bounded height.
Locked here:
  * a visible `.mm-close` (X) header button in the hosted picker;
  * a `.mm-backdrop` element whose click closes the hosted picker;
  * Esc closes the hosted picker from the document, not only the input;
  * an outside click closes the hosted picker (trigger exempted);
  * the trigger toggles: clicking it while open closes;
  * max-height is viewport-bounded (`min(50dvh, …)`), internally scrollable;
  * selecting a model still closes AND applies via the original `onPick`.

Deterministic, no live server. Run:
  python3 tests/acceptance/18276d77a3f6_review_model_picker_has_close_control_backdrop_esc_and_bounded_height.py
"""
import os
import re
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


models_js = _read("webui/assets/app/14-models-approvals.js")
git_js = _read("webui/assets/app/20-git.js")
css = _read("webui/assets/app.css")

# --- close affordance in the shared menu builder ---------------------------
check("hosted picker renders a visible X close button (.mm-close)",
      "mm-close" in models_js and "Close model picker" in models_js)
check("close button is a real <button> with an aria-label",
      bool(re.search(r"mm-close[^>]*aria-label|aria-label[^>]*mm-close", models_js))
      or ('className = "mm-close"' in models_js and "aria-label" in models_js))
check("one shared close helper exists (closeModelMenuHost)",
      "function closeModelMenuHost" in models_js)
check("close helper is exported for the review caller",
      "closeModelMenuHost" in models_js.split("export {", 1)[-1]
      if "export {" in models_js else False)

# --- backdrop ---------------------------------------------------------------
check("a backdrop element is created for hosted pickers (.mm-backdrop)",
      "mm-backdrop" in models_js)
check("backdrop click closes the hosted picker",
      bool(re.search(r"mm-backdrop.*?onclick|onclick.*?closeModelMenuHost", models_js, re.S)))

# --- Esc from the document (not only the search input) ----------------------
check("document-level Esc closes the hosted picker",
      bool(re.search(r'addEventListener\("keydown".*?Escape.*?closeModelMenuHost', models_js, re.S))
      or bool(re.search(r'addEventListener\("keydown".*?Escape.*?_mmHost', models_js, re.S)))

# --- outside click closes hosted picker, trigger exempt ---------------------
check("outside click closes the hosted picker",
      "_mmHost" in models_js and "data-git-review-model" in models_js)
check("outside-click handler exempts the review trigger button",
      "[data-git-review-model]" in models_js)

# --- selecting still closes and applies (regression guard) ------------------
check("picking a model still hands the ref to onPick after closing",
      bool(re.search(r"onPick\(ref\)", models_js)))

# --- bounded height, never a full-screen takeover ---------------------------
check("review host max-height is viewport-bounded (min(50dvh, ...))",
      "min(50dvh" in git_js)
check("review host list scrolls internally (overflow:auto kept)",
      "overflow:auto" in git_js)
check("no unbounded fixed 340px-only max-height remains on the review host",
      "max-height:340px" not in git_js)
check("hosted menu CSS caps height at min(50dvh, ...)",
      bool(re.search(r"\.model-menu[^{]*\{[^}]*max-height:\s*min\(50dvh", css)))
check("hosted menu CSS scrolls internally",
      bool(re.search(r"\.model-menu[^{]*\{[^}]*overflow-y:\s*auto", css)))

# --- positioning + touch-reachable close ------------------------------------
check("review picker wrapper is a positioned anchor (.gitmsel-modelwrap)",
      bool(re.search(r"\.gitmsel-modelwrap\s*\{[^}]*position:\s*relative", css)))
check("backdrop CSS covers the viewport behind the picker",
      bool(re.search(r"\.mm-backdrop\s*\{[^}]*position:\s*fixed", css)))
check("close button CSS gives a touch-reachable target (>=32px)",
      bool(re.search(r"\.mm-close\s*\{[^}]*min-(width|height):\s*(3[2-9]|[4-9]\d)px", css))
      or bool(re.search(r"\.mm-close\s*\{[^}]*padding:\s*[6-9]px", css)))

# --- trigger toggles closed ---------------------------------------------------
check("review trigger toggles: second click closes via the shared helper",
      "closeModelMenuHost" in git_js)

# --- width bound vs the VIEWPORT (operator screenshot 2026-12-26, mobile) -----
# f32647ee bounded only the HEIGHT. The host is `position:absolute` with no
# left/right and shrink-to-fit, so it sized to its longest row and ran past the
# right edge of a phone viewport (✕ off-screen). Bound the WIDTH vs `100vw`,
# divided by `--zoom` like the other popover rules (app.css:209), and anchor the
# box to its trigger's right edge so it grows LEFTWARD, never off-screen.
check("review host width is viewport-bounded (100vw / --zoom) and narrowed to 300px",
      bool(re.search(r"width:\s*min\(300px,\s*calc\(100vw\s*/\s*var\(--zoom", git_js)))
check("review host max-width is viewport-bounded",
      bool(re.search(r"max-width:\s*calc\(100vw\s*/\s*var\(--zoom", git_js)))
check("review host min-width is viewport-bounded (never wider than the viewport)",
      bool(re.search(r"min-width:\s*min\(240px,\s*calc\(100vw\s*/\s*var\(--zoom", git_js)))
check("review host is right-anchored so it never runs past the right edge",
      bool(re.search(r"position:absolute;right:0", git_js)))
check("review host uses border-box sizing (padding stays inside the bound)",
      "box-sizing:border-box" in git_js)
check("shared .model-menu CSS caps width vs the viewport",
      bool(re.search(r"\.model-menu\s*\{[^}]*max-width:\s*min\(420px,\s*calc\(100vw\s*/\s*var\(--zoom", css)))
check("shared .model-menu rows can shrink (min-width:0)",
      bool(re.search(r"\.model-menu\s+\.mi\s*\{[^}]*min-width:\s*0", css)))
check("model name span ellipsizes (min-width:0 + overflow hidden + ellipsis + nowrap)",
      bool(re.search(r"min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", models_js)))
check("search input is border-box so it never overflows the box",
      bool(re.search(r"box-sizing:border-box;width:calc\(100% - 16px\)", models_js)))

# --- viewport CLAMP (operator screenshot 2026-12-26 16:59, mobile) -----------
# f32647ee's `right:0` anchors the box to its TRIGGER WRAPPER
# (.gitmsel-modelwrap, app.css:249), not the viewport — a mid/left-screen trigger
# pushed the box past x=0 (left edge + model names off-screen, only the right-hand
# "256k ctx" suffixes visible). Clamp the OPEN box to the viewport after render,
# for EVERY trigger position (left / centre / right edge).
check("review host is clamped to the viewport after render",
      "_gitClampReviewModelHost" in git_js and "getBoundingClientRect" in git_js)
check("clamp is invoked on the review host after openModelMenu renders",
      bool(re.search(r"openModelMenu\(\{.*?\}\);\s*_gitClampReviewModelHost\(host\)", git_js, re.S)))
check("clamp shifts the box back inside via translateX",
      bool(re.search(r"translateX\(", git_js)))
check("clamp keeps an 8px margin on BOTH edges",
      bool(re.search(r"margin\s*=\s*8", git_js))
      and bool(re.search(r"innerWidth\s*-\s*margin", git_js))
      and bool(re.search(r"r\.left\s*<\s*margin", git_js)))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
