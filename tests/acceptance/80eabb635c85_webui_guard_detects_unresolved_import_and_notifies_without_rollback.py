#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (webui guard detects unresolved import and notifies without rollback) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""80eabb635c85 — webui guard detects unresolved import and notifies without rollback

WHY: measured 2026-12-08 — 04-toolcards.js imported `_attr` from 01-core.js
(which never exports it), so every page load threw `does not provide an export
named '_attr'` while the server stayed 200: the watchdog (HTTP-only) recorded
the broken HEAD as last_good and nobody told the Architect. `node --check`
stays green on this class (valid syntax, dead graph). This pins:
  * the audit resolves every import of the REAL tree (the merge gate — a future
    breakage reddens the suite instead of landing);
  * a synthetic broken tree is detected with the exact symbol named;
  * detection writes a detect-only record (no reset, no restart — the module
    has no such power) and the per-turn block carries it;
  * the record auto-clears on heal and via ack.

Run: python3 tests/acceptance/80eabb635c85_webui_guard_detects_unresolved_import_and_notifies_without_rollback.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import webui_guard as wg  # noqa: E402

# 1. the REAL tree must resolve — this IS the merge gate
err = wg.audit()
check("A the shipped WebUI module graph resolves (no missing import)",
      err == "", err[:200])

# 2. a synthetic broken tree names the exact symbol (the 2026-12-08 shape)
with tempfile.TemporaryDirectory() as d:
    app = os.path.join(d, "webui", "assets", "app")
    os.makedirs(app)
    with open(os.path.join(app, "01-core.js"), "w") as fh:
        fh.write("export function $(id) { return document.getElementById(id); }\n")
    with open(os.path.join(app, "04-toolcards.js"), "w") as fh:
        fh.write("import { $, _attr } from './01-core.js';\n"
                 "console.log($, _attr);\n")
    got = wg.audit(repo=d)
    check("B a broken import is detected with file, symbol and home named",
          "_attr" in got and "04-toolcards.js" in got and "01-core.js" in got,
          got[:200])

# 3. detect-only record: written on breakage, auto-cleared on heal, no reset
with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as s:
    app = os.path.join(d, "webui", "assets", "app")
    os.makedirs(app)
    with open(os.path.join(app, "a.js"), "w") as fh:
        fh.write("export const x = 1;\n")
    b = os.path.join(app, "b.js")
    with open(b, "w") as fh:
        fh.write("import { x, nope } from './a.js';\nconsole.log(x, nope);\n")
    env = {"LONGRUN_WEBUI_GUARD_REPO": d, "LONGRUN_WD_STATE": s}
    old = dict(os.environ)
    os.environ.update(env)
    try:
        e1 = wg.check_and_record()
        rec = wg.failure()
        block = wg.failure_block()
        check("C breakage writes a record naming the symbol (no reset involved)",
              bool(e1) and bool(rec) and "nope" in str(rec.get("error")),
              str(rec)[:200])
        check("D the per-turn block tells the Architect what broke, and that "
              "no rollback happened",
              "WebUI" in block and "nope" in block and "NOT roll back" in block,
              block[:200])
        with open(b, "w") as fh:
            fh.write("import { x } from './a.js';\nconsole.log(x);\n")
        e2 = wg.check_and_record()
        check("E healing clears the record (notice disappears by itself)",
              e2 == "" and wg.failure() is None and wg.failure_block() == "")
        with open(b, "w") as fh:
            fh.write("import { x, nope } from './a.js';\nconsole.log(x, nope);\n")
        wg.check_and_record()
        ack = wg.ack_failure()
        check("F ack clears the record",
              ack.get("ok") is True and wg.failure() is None)
    finally:
        os.environ.clear()
        os.environ.update(old)

# 4. the guard module has no rollback power by construction
src = open(os.path.join(REPO, "src", "longrun", "core", "webui_guard.py")).read()
check("G the guard cannot reset/restart (no such calls in the module)",
      '"--hard"' not in src and "systemctl" not in src and "restart(" not in src,
      "rollback power found")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
