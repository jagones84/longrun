#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (subagent child edit card reuses same diff panel and stat as main thread) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""f6a5d3aa505c — subagent child edit card reuses same diff panel and stat as main thread

WHY (measured 2026-12-13): a subagent's fs.edit/fs.write painted a child card
with no +A −D stat and its diff button opened the PARENT session journal, so it
reported "no edits recorded". Root cause: the run loop dropped the tool's own
`data.edit`, the persisted trace slice dropped it too, and the frontend looked
the stat up under the parent session instead of the child run id. The fix
carries `data.edit` through the run loop + trace slice and scopes the SAME
`showDiff`/`_fillEditStat` to the child run id — no duplicate diff panel.

Run: python3 tests/acceptance/f6a5d3aa505c_subagent_child_edit_card_reuses_same_diff_panel_and_stat_as_main_thread.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py")) as f:
    API = f.read()
with open(os.path.join(REPO, "src", "longrun", "agent", "subagent.py")) as f:
    SUB = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")) as f:
    CARDS = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js")) as f:
    GIT = f.read()

# --- A: static wiring -------------------------------------------------------
check("A1 run-loop tool.result carries the tool data (edit ref survives live)",
      "data=_rdata" in API and 'meta["data"] = _rdata' in API,
      "tool_action drops data.edit")
check("A2 trace slice keeps the journal ref for replay",
      'step["edit"]' in SUB and "tool_action" in SUB,
      "_trace_slice drops edit")
check("A3 subagent status exposes the child run id (journal scope)",
      '"run_id": rec.get("run_id")' in SUB or "'run_id'" in SUB and "run_id" in SUB,
      "status() hides run_id")
# 2026-12-13 (integration): the guard pin 8d3d3439d4cc E1 pins the exact
# 3-param `_fillEditStat(card, path, er)`, so the child-run scope is read off
# `card.dataset.journal` (bound just before the call) instead of a 4th
# parameter — the ONE stat fn is still journal-scoped and still defaults to
# the parent session. Intent unchanged; only the parameter shape moved.
check("A4 same stat fn scopes by journal key, defaulting to parent session",
      "function _fillEditStat(card, path, er)" in CARDS
      and "card.dataset.journal" in CARDS
      and "const scope = card.dataset.journal || sessionId" in CARDS,
      "_fillEditStat not scope-aware")
check("A5 same diff panel takes an optional scope (child run id)",
      "async function showDiff(path, at, scopeKey)" in GIT,
      "showDiff has no scope param")
check("A6 child cards bind the journal scope, no duplicate diff builder",
      "card.dataset.journal = String(" in CARDS
      and "function showDiff(" not in CARDS
      and "function _openDiffView(" not in CARDS,
      "duplicate diff implementation or missing scope bind")
check("A7 replay forwards edit ref + child-run scope through live builders",
      "_subReplay(st, trace, 0, (rec && rec.run_id) || runId)" in CARDS
      and "run: runId, data: se" in CARDS,
      "replay drops edit/scope")

# --- B: EXECUTED backend slice ----------------------------------------------
sys.path.insert(0, os.path.join(REPO, "src"))
try:
    from longrun.agent import subagent as _sub
    _trace = [{"action": "tool", "tool": "fs.edit",
               "args": {"path": "a.py", "search": "x", "replace": "y"},
               "tool_result": {"ok": True, "data": {"edit": {
                   "ts": 1234.5, "add": 3, "del": 1, "action": "modified"}}},
               "observation": "edited"}]
    _sl = _sub._trace_slice(_trace)
    check("B1 _trace_slice keeps ts/add/del for an edit step",
          isinstance(_sl, list) and _sl and _sl[0].get("edit", {}).get("ts") == 1234.5
          and _sl[0].get("edit", {}).get("add") == 3,
          str(_sl)[:160])
    _batch = [{"action": "batch",
               "calls": [{"tool": "fs.write",
                          "args": {"path": "b.py", "content": "z"}}],
               "results": [{"tool": "fs.write", "ok": True,
                            "data": {"edit": {"ts": 9.5, "add": 1,
                                              "del": 0, "action": "created"}}}]}]
    _bl = _sub._trace_slice(_batch)
    _be = ((_bl or [{}])[0].get("calls") or [{}])[0].get("edit", {})
    check("B2 _trace_slice keeps a batched edit ref on its call",
          _be.get("ts") == 9.5, str(_be)[:120])
except Exception as e:  # noqa: BLE001 — the static pins above still count
    check("B1 _trace_slice keeps ts/add/del for an edit step", False, str(e)[:160])
    check("B2 _trace_slice keeps a batched edit ref on its call", False, str(e)[:160])

# --- C: EXECUTED frontend ref (both shapes, no DOM needed) -------------------
if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const _editRef = eval("(" + grab("_editRef") + ")");
const out = {};
out.nested = _editRef({ data: { edit: { ts: 1.5, add: 2, del: 0 } } });
out.flat = _editRef({ edit: { ts: 2.5, add: 1, del: 1 } });
out.none = _editRef({ data: {} });
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(js)
        jsfile = f.name
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("C0 the harness ran", bool(J.get("nested") or J.get("flat")),
          (p.stderr or p.stdout)[:160])
    check("C1 nested data.edit resolves (main-thread shape)",
          (J.get("nested") or {}).get("ts") == 1.5, str(J.get("nested"))[:80])
    check("C2 flat edit resolves (replayed child shape)",
          (J.get("flat") or {}).get("ts") == 2.5, str(J.get("flat"))[:80])
    check("C3 no ref without a ts (never an unopenable row)",
          J.get("none") is None, str(J.get("none"))[:80])
else:
    print("SKIP C: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
