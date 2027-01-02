#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a session switch keeps its restored position; a system card never yanks.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""84e72dc5b1ab — a session switch keeps its restored position; a system card never yanks.

Operator (2026-12-08): "la sessione si sposta il puntatore sulla chat thread" — switching
sessions moved the pointer, and a self-evolution message (the improvement proposal card)
"flickered" the transcript and dragged it to the end.

Traced causes, both pinned here:
  * DEFECT B: at the end of `loadHistory` (10-session-actions.js) `_setStick(_nearBottom())`
    was judged SYNCHRONOUSLY while `_restoreChatScrollState` re-wrote the saved position
    inside a requestAnimationFrame. With `content-visibility: auto` the height at that
    moment is an under-estimate, so `_nearBottom()` answered "at bottom" while the reader
    was mid-transcript -> `_stick=true` -> the next appended item pinned the chat away
    from the restored position. The verdict now lives INSIDE the restore's settle loop
    (`_restoreChatScrollState`, 04-toolcards.js) and is taken only after the height is
    real; the caller keeps the jump fallback for a session with no saved position.
  * DEFECT A: `improveCard` ended with `_logAppend(card); scroll()`
    (14-models-approvals.js). The append is legitimate work; `scroll()` is the
    pin-to-bottom path (03-pwa.js:266), so a card arriving mid-transcript pulled the
    reader to the end. The card now appends and measures once (`updateJump`), leaving
    the scroll decision to the reader's position.

Pinned as text/structure on the SHIPPED files (no browser): the restore owns the stick
verdict after the settle; the caller does not judge stick synchronously when a saved
position exists; the proposal card does not call the pin-to-bottom path.

Trace note (session.updated / evolve.merge, from the brief): NOT reproduced as a chat
rebuild. The only `session.updated` publisher is `architect.py:1673` (the
allow_architect flag, not every merge); `evolution.py` publishes only `evolve.merge`
(:1097); the handler at 15-feed.js:761 rebuilds the sessions rail, agents and the
settings forms, and NONE of those writes to `$("log")` (grep over loadAgents,
_loadSessionsOnce and loadSettingsForms body: no log/scrollTop/focus hits). The real
chat-touching event for a self-evolution message is `improve.proposal` (C below).

Deterministic. Run: python3 tests/acceptance/84e72dc5b1ab_...py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


RESTORE = _read("webui", "assets", "app", "04-toolcards.js")
SESSION = _read("webui", "assets", "app", "10-session-actions.js")
APPROVALS = _read("webui", "assets", "app", "14-models-approvals.js")

# ---- A. the restore OWNS the stick verdict, after the height is real --------
body = re.search(r"function _restoreChatScrollState\(sid\) \{\n(.*?)\n\}",
                 RESTORE, re.DOTALL)
check("A1 _restoreChatScrollState is locatable", bool(body))
b = body.group(1) if body else ""
check("A2 the verdict is taken inside the restore's own settle loop",
      re.search(r"_setStick\(_nearBottom\(\)\)", b) is not None,
      "verdict inside _restoreChatScrollState" if "_setStick" in b else "ABSENT")
check("A3 the settle keeps re-writing the saved position while the height grows",
      re.search(r"_now !== _lastH[\s\S]{0,200}log\.scrollTop", b, re.DOTALL) is not None)
check("A4 the verdict waits for the height to be REAL (quiet frames, capped)",
      re.search(r"_quiet < 3\s*&&\s*\+\+_n\s*<\s*60", b) is not None)

# ---- B. the caller never judges stick from half-laid geometry ---------------
call = re.search(r"_restoreChatScrollState\(_historySid\)\)([\s\S]{0,400})", SESSION)
check("B1 the caller is locatable", bool(call))
c = call.group(1) if call else ""
check("B2 NO synchronous _setStick(_nearBottom()) in the saved-position branch",
      "_setStick(_nearBottom())" not in c,
      c[:120] if "_setStick(_nearBottom())" in c else "no sync verdict")
check("B3 the no-saved-position fallback still settles through the jump",
      # 2026-12-17: the completion callback takes the settle's verdict so an ABORTED
      # settle (the reader scrolled away) never re-arms stick.
      "_jumpLogToBottom((ok) => { if (ok !== false) _setStick(true); })" in SESSION)

# ---- C. a system card appends WITHOUT the pin-to-bottom path ----------------
check("C1 improveCard appends and measures once, not scroll()",
      re.search(r"_logAppend\(card\);\s*updateJump\(\)", APPROVALS) is not None,
      "append + updateJump" if "updateJump();" in APPROVALS else "ABSENT")
# The pin reads CODE, not prose: a comment that NAMES the old line must not fail it.
_CODE = chr(10).join(l for l in APPROVALS.splitlines() if not l.lstrip().startswith(("//", "*", "/*")))
_hits = re.findall(r"_logAppend\(card\);\s*scroll\(\)", _CODE)
check("C2 no system card ends with the pin-to-bottom path (scroll())",
      not _hits, "%d card(s) still pin" % len(_hits))
check("C3 updateJump is imported from the scroll module",
      re.search(r"import \{[^}]*updateJump[^}]*\} from './03-pwa.js'", APPROVALS) is not None)

# ---- D. the claimed non-reproducible path is DOCUMENTED as such -------------
check("D1 the test docstring records the session.updated trace result",
      "NOT reproduced" in __doc__ or "none of these touches" in __doc__)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
