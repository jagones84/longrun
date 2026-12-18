#!/usr/bin/env python3
"""3c4aadf2689b — jumping to the bottom survives `content-visibility` estimating heights.

WHY (measured 2026-12-08, the operator's own tab, session `architect`, 1.84 MB chat):
`app.css` gives every transcript group `content-visibility: auto` +
`contain-intrinsic-size: auto 320px` so a huge chat stays cheap to lay out (forced layout of
`#log` 8.7 ms -> 0.3 ms). That flag has ONE trap: while a group is off-screen its height is
an ESTIMATE, so `scrollHeight` is short. `_jumpLogToBottom()` wrote `scrollTop = scrollHeight`
ONCE, landed 730 px above the newest message (top 5553 of a real max 6285), and the NEXT
line — `_setStick(_nearBottom())` — then read "not at the bottom" and switched auto-scroll
OFF for the rest of the session. Reload showed the top of the transcript, not the answer.

Contract (static, because the defect lives in the ORDER of the DOM calls; the rendered proof
is the live probe recorded in the report):
  A the CSS keeps the optimization — the rule must still be there (a silent removal would
    "fix" the symptom by making the page heavy again)
  B `_jumpLogToBottom` RE-PINS while the container is short, bounded (no unbounded rAF loop)
  C it reports completion (`done`) so the caller can set stick only AFTER the height settled
  D the history rebuild uses that report: the jump path sets stick TRUE, and the restored
    -position path still decides with `_nearBottom()`
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read(path):
    with io.open(os.path.join(REPO, path), encoding="utf-8") as _f:
        return _f.read()


CSS = _read("webui/assets/app.css")
PWA = _read("webui/assets/app/03-pwa.js")
SESS = _read("webui/assets/app/10-session-actions.js")
TOOL = _read("webui/assets/app/04-toolcards.js")


def _body(src, header, span=2400):
    """The function body starting at `header` (a short, unique prefix)."""
    i = src.find(header)
    return src[i:i + span] if i >= 0 else ""


# 2026-12-17: the body grew when the chain learned to yield to the reader (`_mine`),
# so the measurement window has to cover the whole function or the settle exit is cut off.
JUMP = _body(PWA, "function _jumpLogToBottom", 2600)

# ---- A. the optimization is still declared ---------------------------------
check("A1 transcript groups skip off-screen layout (content-visibility: auto)",
      bool(re.search(r"#log\s*>\s*\.tgroup[\s\S]{0,200}?content-visibility:\s*auto", CSS)),
      "rule missing from app.css")
check("A2 the estimate is remembered, so the scrollbar cannot jump",
      "contain-intrinsic-size: auto" in CSS, CSS[-400:])

# ---- B. the jump re-pins while the height still grows, and is bounded ------
# The FIRST version of this pin asserted "loop while the container is short" and the loop
# could never run: writing `scrollTop = scrollHeight` makes the difference ZERO immediately,
# while the content keeps growing afterwards (measured: top 3821 of a real max 4403). The
# signal that actually moves is the HEIGHT, so the loop must watch `scrollHeight`.
check("B1 the loop watches the HEIGHT, not 'am I short right now'",
      "const _now = log.scrollHeight" in JUMP and "_quiet = _now === _h" in JUMP, JUMP[:700])
check("B2 the loop is bounded (quiet frames + a hard cap, no unbounded rAF)",
      bool(re.search(r"_quiet < 3 && \+\+n < \d+", JUMP)), JUMP[:700])
check("B3 it writes the position every pass (the estimate grows as groups are measured)",
      JUMP.count("log.scrollTop = log.scrollHeight") >= 1, JUMP[:700])

# ---- C. completion is reported to the caller -------------------------------
check("C1 the jump takes a completion callback", "function _jumpLogToBottom(done)" in PWA)
check("C2 it calls the callback AFTER restoring the scroll behaviour",
      # 2026-12-17: the chain can now also ABORT (the reader scrolled away, done(false)),
      # so the window between the restore and the callback is no longer 200 chars on the
      # settle path — pin the settle exit itself: restore, measure, then report.
      bool(re.search(r"log\.style\.scrollBehavior = behavior;\s*\n\s*updateJump\(\);\s*\n\s*if \(done\) done\(\);", JUMP)),
      JUMP[-500:])

# ---- D. the history rebuild decides stick from the SETTLED state ----------
check("D1 the rebuild passes a callback that turns stick ON",
      # 2026-12-17: the callback now takes the settle's verdict so an ABORTED settle
      # (the reader scrolled away) never re-arms stick — the yank the operator hit.
      bool(re.search(r"_jumpLogToBottom\(\(ok\) => \{ if \(ok !== false\) _setStick\(true\); \}\)", SESS)), SESS[400:700])
check("D2 a restored reading position still decides with _nearBottom()",
      # 2026-12-13 (JAG-667): the verdict moved INTO _restoreChatScrollState's
      # settle loop (04-toolcards.js) — judging synchronously in the caller read
      # half-laid content-visibility geometry and pinned the chat away from the
      # restored position. Pin the new home, not the old caller shape.
      "_setStick(_nearBottom())" in _body(TOOL, "function _restoreChatScrollState", 2400),
      SESS[400:800])
check("D3 the old one-shot call (jump then unconditional _nearBottom) is gone",
      "if (!_restoreChatScrollState(_historySid)) _jumpLogToBottom();" not in SESS, "old shape still present")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
