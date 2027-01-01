#!/usr/bin/env python3
"""e49d87829368 — a failed /api/context/items read names the failure, never 'no context yet'

WHY (autodebug 20270101-0110, second measure — the REAL live cause): with a session
SELECTED, `loadCtxItems()` swallowed the failed read (`catch { r = null }`, and `api()`
resolves 4xx/5xx as `{error}`) and then `renderCtxItems` printed `no context yet`
from the SAME branch it uses for an empty session. Measured live over authenticated
CDP on session `telegram`:

    BEFORE            chips 11, ctxCats 9148 chars
    AFTER_BLOCKED     chips 0,  ctxCats 43 chars, text 'no context yet'   <- the report
    AFTER_UNBLOCKED   chips 11, ctxCats 9148 chars

while the rail kept drawing `30% · 313.9k tok` from `/api/context` — the two halves
disagreed exactly as reported. So `_ctxItems === null` covered THREE causes and the
renderer had ONE string for them. Fixed: `_ctxItemsErr` records the failed read and
`_ctxEmptyState()` picks a message per cause (no session / failed read / truly empty).

Run: python3 tests/acceptance/e49d87829368_a_failed_context_items_read_names_the_failure_and_never_renders_as_an_empty_context.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
EMPTY = "no context yet"


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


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


# ── A: the cause is recorded, the failure is not swallowed ──────────────────
check("A1 a cause flag exists for a null _ctxItems",
      "let _ctxItemsErr" in js, "no _ctxItemsErr binding")

check("A2 a failed read sets the flag to a cause (not left null)",
      re.search(r'_ctxItemsErr = ok \? null :', js) is not None
      and '_ctxItemsErr = null;' in js, "the flag is never set on failure")

check("A3 `ok` also rejects a 4xx/5xx payload (`api()` resolves them as {error})",
      "r.available !== false && !r.error" in js,
      "an {error} response would still count as ok")

check("A4 the no-session branch clears the flag (stale cause cannot leak)",
      "_ctxItemsErr = null;\n    renderCtxItems(); return;" in js,
      "the flag is not reset when the session is unset")

check("A5 the flag is exported",
      "_ctxItemsErr" in js[js.rindex("export {"):], "missing from the export list")

# ── B: the three states are distinguishable at the render site ──────────────
check("B1 the empty message is still chosen by cause (one helper)",
      "function _ctxEmptyState()" in js and "_ctxEmptyState()" in js, "helper missing")

try:
    _helper_body = _extract_fn(js, "_ctxEmptyState")
except Exception as e:  # noqa: BLE001
    _helper_body = ""
    check("B2 the helper body is extractable", False, repr(e))
check("B2 the helper ITSELF names a failed read (scoped to its body)",
      "unavailable" in _helper_body or "retry" in _helper_body.lower(),
      _helper_body[:200])
check("B3 available:false and a failed read are two DIFFERENT messages",
      _helper_body.count("return") >= 4
      and "unavailable" in _helper_body and "not available" in _helper_body,
      _helper_body[:240])

# ── C: functional — the three states really render three different strings ──
node = shutil.which("node")
if not node:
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
            + "function render(sid, err){\n"
            + "  sessionId = sid; _ctxItemsErr = err; _ctxItems = null;\n"
            + "  const box = { innerHTML: '' };\n"
            + "  renderCtxItems(box);\n"
            + "  return box.innerHTML;\n"
            + "}\n"
            + "console.log(JSON.stringify({\n"
            + "  noSession: render(null, null),\n"
            + "  failed:    render('bfd5e48fdc50', 'error'),\n"
            + "  empty:     render('bfd5e48fdc50', null),\n"
            + "  unavail:   render('bfd5e48fdc50', 'unavailable')\n"
            + "}));\n"
        )
        try:
            out = subprocess.run([node, "-e", script], capture_output=True,
                                 text=True, timeout=20)
            data = json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {}
            no_sess = data.get("noSession", "")
            failed = data.get("failed", "")
            empty = data.get("empty", "")
            check("C1 a FAILED read does NOT render 'no context yet'",
                  failed and EMPTY not in failed, failed[:200])
            check("C2 a failed read says the breakdown is unavailable (names the cause)",
                  "unavailable" in failed or "failed" in failed.lower(), failed[:200])
            check("C3 a selected-but-truly-empty session STILL renders 'no context yet'",
                  EMPTY in empty, empty[:200])
            check("C4 an unset session still names the missing selection, not the failure",
                  EMPTY not in no_sess and "session" in no_sess.lower(), no_sess[:200])
            check("C5 all three states render three DIFFERENT messages",
                  len({no_sess, failed, empty}) == 3,
                  "%r | %r | %r" % (no_sess, failed, empty))
            unavail = data.get("unavail", "")
            check("C7 available:false is its own message, not the retry one",
                  unavail and EMPTY not in unavail and unavail != failed,
                  "%r vs %r" % (unavail, failed))
        except Exception as e:  # noqa: BLE001
            check("C1 a FAILED read does NOT render 'no context yet'", False, repr(e))

    chk = subprocess.run([node, "--check", JS_PATH], capture_output=True, text=True, timeout=20)
    check("C6 the module still parses (node --check)", chk.returncode == 0,
          (chk.stderr or "")[:300])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
