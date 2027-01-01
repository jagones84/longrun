#!/usr/bin/env python3
"""b6fb35141bc9 — context empty state distinguishes 'no session selected' from 'no context yet'

WHY (autodebug 20270101-0110): on a page that booted without a session, the
Inspector's Context section rendered
`<div id="ctxCats"><div class="remaining">no context yet</div></div>` in the SAME
page where `/api/context/items?session=bfd5e48fdc50` returned filesN 33 / missingN
17 and the context rail drew `36% · 380423 tok` from `_ctxDisplay`. Cause:
`loadCtxItems()` short-circuits on the module binding `sessionId` being falsy and
nulls the data, then `renderCtxItems` printed the SAME string it uses for a session
that genuinely carries nothing — so a MISSING session selection was indistinguishable
from an EMPTY context. Fixed by choosing the message at the render site
(`_ctxEmptyState()`): an unset session says so, a real empty session still says
'no context yet'.

Run: python3 tests/acceptance/b6fb35141bc9_context_empty_state_distinguishes_no_session_selected_from_no_context_yet.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
EMPTY_STRING = "no context yet"


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _skip(name, detail=""):
    print("SKIP " + name + ((" :: " + str(detail)) if detail else ""))


JS_PATH = os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js")
with open(JS_PATH, encoding="utf-8") as f:
    js = f.read()


def _extract_fn(src, name):
    """Brace-matched function body (comments and strings skipped)."""
    start = src.index("function %s(" % name)
    brace = src.index("{", start)
    depth, i, n = 0, brace, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i)
            i = n if j < 0 else j + 2
            continue
        if c in ("'", '"', "`"):
            q = c
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == q:
                    break
                i += 1
            i += 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1
    raise ValueError("unterminated function " + name)


# ── A: the message is chosen by its real cause, not hardcoded ───────────────
check("A1 the empty-state message is a named helper",
      "function _ctxEmptyState()" in js, "no _ctxEmptyState() in 11-context-costs.js")

empty_line = [ln for ln in js.splitlines() if "ctxEmptyState()" in ln and "innerHTML" in ln]
check("A2 the empty render uses the helper instead of the bare string",
      len(empty_line) == 1, empty_line[:2])

# the classic regression: the early-return branch printing the empty-session string
check("A3 no render branch hardcodes the bare 'no context yet' literal into the box",
      "'<div class=\"remaining\">%s</div>'" % EMPTY_STRING not in js
      and '>%s</div>' % EMPTY_STRING not in js, "bare literal still assigned")

check("A4 the helper is exported (the /context window host renders through it too)",
      "_ctxEmptyState" in js[js.rindex("export {"):], "missing from the export list")

# the /context window is the SECOND home of the same renderer: it must keep going
# through renderCtxItems (which picks the message), never build its own copy.
_win = os.path.join(REPO, "webui", "assets", "app", "14-models-approvals.js")
with open(_win, encoding="utf-8") as f:
    win_js = f.read()
check("A6 the /context window host renders its breakdown through renderCtxItems",
      "renderCtxItems(brk)" in win_js, "the window host stopped using the one renderer")

check("A5 loadCtxItems still clears the data on a falsy session (unchanged guard)",
      "if (!sessionId) {" in js and "renderCtxItems(); return;" in js)


# ── B: the b0ef219d missing-file branch is untouched ────────────────────────
missing = [ln for ln in js.splitlines() if "exists === false" in ln and "no longer on disk" in ln]
check("B1 the missing-file branch is still present exactly once", len(missing) == 1, missing)


# ── C: functional — the two states really render differently ───────────────
node = shutil.which("node")
if not node:
    # the functional half IS the primary evidence: an absent runtime must not turn
    # this pin into a vacuous green.
    check("C-func node available (the functional half is the primary evidence)",
          False, "node absent from PATH")
else:
    try:
        helpers = "\n".join(_extract_fn(js, fn) for fn in ("_ctxEmptyState", "renderCtxItems"))
    except Exception as e:  # noqa: BLE001
        helpers = ""
        check("C0 helpers extractable by brace matching", False, repr(e))
    if helpers:
        script = (
            "let sessionId = null;\n"
            "let _ctxItems = null;\n"
            "let _ctxItemsErr = null;\n"
            "const $ = (id) => null;\n"
            "const _pendingCtxItems = () => [];\n"
            + helpers + "\n"
            + "function render(sid){\n"
            + "  sessionId = sid;\n"
            + "  const box = { innerHTML: '' };\n"
            + "  renderCtxItems(box);\n"
            + "  return box.innerHTML;\n"
            + "}\n"
            + "console.log(JSON.stringify({none: render(null), empty: render(''), "
            + "live: render('bfd5e48fdc50'), "
            + "msgNone: (sessionId = null, _ctxEmptyState()), "
            + "msgLive: (sessionId = 'x', _ctxEmptyState())}));\n"
        )
        try:
            out = subprocess.run([node, "-e", script], capture_output=True,
                                 text=True, timeout=20)
            data = json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {}
            none_html = data.get("none", "")
            live_html = data.get("live", "")
            check("C1 an unset session render does NOT print 'no context yet'",
                  none_html and EMPTY_STRING not in none_html, none_html[:200])
            check("C2 an unset session says what is actually missing (names the session)",
                  "session" in none_html.lower(), none_html[:200])
            check("C3 a selected-but-empty session still prints 'no context yet'",
                  EMPTY_STRING in live_html, live_html[:200])
            check("C4 the two states are distinguishable (different markup)",
                  none_html != live_html, "%r vs %r" % (none_html, live_html))
            check("C5 the empty-string session id behaves like an unset one",
                  EMPTY_STRING not in data.get("empty", ""), data.get("empty", "")[:200])
            check("C6 the helper itself returns two different messages",
                  data.get("msgNone") and data.get("msgLive") == EMPTY_STRING
                  and data.get("msgNone") != data.get("msgLive"),
                  "%r vs %r" % (data.get("msgNone"), data.get("msgLive")))
        except Exception as e:  # noqa: BLE001
            check("C1 an unset session render does NOT print 'no context yet'", False, repr(e))

    chk = subprocess.run([node, "--check", JS_PATH], capture_output=True, text=True, timeout=20)
    check("C7 the module still parses (node --check)", chk.returncode == 0,
          (chk.stderr or "")[:300])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
