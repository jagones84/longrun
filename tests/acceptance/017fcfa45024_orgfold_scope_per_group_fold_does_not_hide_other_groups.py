#!/usr/bin/env python3
"""org fold scoped per rail group — J30.1 defect 1

WHY: operator report "I cannot see the agents under team codebase update".
Root cause: fold state was a GLOBAL set keyed by boss session id
(`sf_org_collapsed_bosses`). Folding A1/A25 in Pinned hid every T6 member
row in the T6 group (display:none), while the undo arrow was not in T6.
Fix: fold keys are scoped `groupKey|bossSession`; a fold in one group
must never hide rows in another group, and the same boss folds
independently in each group that draws it. Legacy bare boss ids in
storage are ignored (self-healing: the hidden team reappears).

Run: python3 tests/acceptance/017fcfa45024_orgfold_scope_per_group_fold_does_not_hide_other_groups.py
"""
import os
import re
import shutil
import subprocess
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


js = _read("webui/assets/app/09-sessions.js")

check("fold key helper scopes by group (groupKey|bossSession)",
      "function _orgFoldKey(groupKey, bossSession)" in js
      and 'groupKey || "__none__"' in js and '"|"' in js)
check("_orgCollapsed can be scoped to one group",
      "function _orgCollapsed(groupKey)" in js)
check("row render scopes collapsed set to its own groupKey",
      "_orgCollapsed(groupKey" in js or "_orgCollapsed(_groupKey" in js)
check("toggle scopes key by the clicked row's group and repaints only that group",
      "_orgFoldKey(groupKey" in js or "_orgFoldKey(_groupKey" in js
      and "dataset.groupKey" in js)
check("storage key unchanged (old pin stays satisfiable)",
      "sf_org_collapsed_bosses" in js)
check("legacy bare boss ids are not treated as scoped folds",
      "startsWith(prefix)" in js or "indexOf(prefix)" in js)

# Functional: extract the pure helpers and run them under node with a
# localStorage stub. Folding boss A1 in __pinned__ must not appear in T6.
m = re.search(r"function _orgFoldKey.*?function _toggleOrgBoss", js, re.S)
node = shutil.which("node")
if m and node:
    helpers = m.group(0).split("function _toggleOrgBoss")[0]
    script = (
        "const _store={}; const localStorage={getItem:k=>(k in _store?_store[k]:null),"
        "setItem:(k,v)=>{_store[k]=String(v);}};\n"
        + helpers
        + "\n_orgSetCollapsed(new Set(['bossA1']), '__pinned__');\n"
        + "const pinned=_orgCollapsed('__pinned__'); const t6=_orgCollapsed('T6');\n"
        + "console.log(JSON.stringify({pinnedHas:pinned.has('bossA1'),"
        + "t6Has:t6.has('bossA1'), key:_orgFoldKey('T6','bossA1')}));\n"
    )
    try:
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, timeout=20)
        import json
        data = json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {}
        check("functional: fold in __pinned__ does not leak into T6",
              data.get("pinnedHas") is True and data.get("t6Has") is False
              and data.get("key") == "T6|bossA1", str(data) + out.stderr[:200])
    except Exception as e:  # noqa: BLE001
        check("functional: fold in __pinned__ does not leak into T6", False, repr(e))
else:
    check("functional: fold in __pinned__ does not leak into T6", False,
          "node or helpers not found")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
