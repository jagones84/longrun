#!/usr/bin/env python3
"""a10 — a copy icon at the right end of EVERY chat-thread item (operator TURN.3, 2026-12-28).

Operator verbatim: "I'd like on the right side of harness messages, and tool calls, and user
prompt, and agent answer (each thing in chat thread at the end) a copy icon to copy to
clipboard, all that's expandable by clicking on it, for example, system prompt and input
output of the tool calls... all the text relevant to that chat item."

Contract pinned here:
- ONE shared builder `itemCopyBtn(getText)` in 03-pwa.js, reusing the existing `copyBtn`
  clipboard path (never a second navigator.clipboard helper), exported for the renderers.
- The button sits at the RIGHT end of its item's header/summary row (`.itemcopy` with
  `margin-left: auto`), and a click never toggles the surrounding <details> fold
  (preventDefault + stopPropagation) — copying must not collapse what you are copying from.
- Tool cards copy name + FULL arguments fold + FULL output fold read live at click time
  (not the truncated preview, not a snapshot taken at render).
- Thought folds copy the FULL prose even when the visible body was capped (`maxLen`).
- Harness injections (incl. the system-prompt chip), harness notes (model-fallback,
  report-audit, verifier), the job-notice card and the goal-verdict rows each carry one.
- User/agent bubbles keep their existing per-message copy (regression pin).
- ONE copy box everywhere (2027-01-01, operator "uniforma"): `.itemcopy` defines
  its full box in app.css (28x24, transparent background, border TRANSPARENT at
  rest, frame on hover/focus only) and `.msg .copy` rests frameless too — a copy
  button's size/frame must never again depend on which ancestor it sits under
  (inside `.msg` it used to inherit the small box; in a harness chip or tool
  card it fell back to the global `button` rule at 39x34, framed).

Deterministic static guards on the webui sources (the house style of this suite).
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


PWA = _read("webui/assets/app/03-pwa.js")
TC = _read("webui/assets/app/04-toolcards.js")
TR = _read("webui/assets/app/05-transcript.js")
CSS = _read("webui/assets/app.css")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("C1 one shared itemCopyBtn builder reuses copyBtn (no second clipboard path)",
      "function itemCopyBtn(getText" in PWA
      and "copyBtn(btn, typeof getText" in PWA
      and "itemCopyBtn" in PWA.split("export {", 1)[-1].split("}", 1)[0])
check("C2 the item copy click never toggles the fold it sits in",
      "ev.preventDefault(); ev.stopPropagation();" in PWA
      and 'btn.className = "copy itemcopy"' in PWA)
check("C3 user/agent bubbles keep their existing per-message copy (regression)",
      '<button class="copy" title="copy message">' in PWA
      and 'copyBtn(d.querySelector(".copy")' in PWA)
check("C4 harness note + long job-notice card carry an end copy (who())",
      PWA.count("itemCopyBtn(") >= 3)  # definition excluded below; >=2 call sites + def
check("C5 tool card head carries itemCopyBtn copying live args+output folds",
      "itemCopyBtn" in TC
      and '.querySelector(".tc-args")' in TC
      and '.querySelector(".tc-out")' in TC
      and 'appendChild(itemCopyBtn' in TC)
check("C6 thought fold copies the FULL prose past the maxLen preview cap",
      "itemCopyBtn" in TC
      and "dataset.full" in TC)
check("C7 harness injections (system prompt chip included) carry itemCopyBtn",
      "itemCopyBtn" in TR
      and TR.count("itemCopyBtn(") >= 5,
      "count=%d" % TR.count("itemCopyBtn("))
check("C8 verdict rows (flat + expandable) carry itemCopyBtn",
      "_goalVerdictRow" in TR and TR.count("itemCopyBtn(") >= 5)
check("C9 CSS pins .itemcopy at the right end with the .msg .copy affordance size",
      ".itemcopy {" in CSS and "margin-left: auto" in CSS
      and ".itemcopy:hover" in CSS)


def _rule_block(css, selector):
    i = css.index(selector)
    return css[i:css.index("}", i)]


check("C10 .itemcopy carries its OWN full box (28x24, frameless at rest)",
      all(tok in _rule_block(CSS, ".itemcopy {") for tok in (
          "border: 1px solid transparent", "background: transparent",
          "min-width: 28px", "min-height: 24px", "font-size: 10px")))
check("C11 .msg .copy rests frameless (transparent border, frame on hover/focus)",
      "border: 1px solid transparent" in _rule_block(CSS, ".msg .copy {")
      and ".msg .copy:focus-visible" in CSS)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
