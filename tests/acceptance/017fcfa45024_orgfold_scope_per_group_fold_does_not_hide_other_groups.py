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
    helpers = m.group(0)  # includes _toggleOrgBoss body start; cut at its closing comment instead
    # helpers+toggle: take up to the ctx comment after _toggleOrgBoss
    m2 = re.search(r"function _orgFoldKey.*?/\* Every rail row", js, re.S)
    helpers = m2.group(0).rsplit("/* Every rail row",1)[0] if m2 else m.group(0)
    script = (
        "const _store={sf_org_collapsed_bosses: JSON.stringify(['legacyBoss'])}; "
        "const localStorage={getItem:k=>(k in _store?_store[k]:null),"
        "setItem:(k,v)=>{_store[k]=String(v);}};\n"
        + helpers
        + "\n"
        + "function _mkRow(gk,sid,anc){const r={dataset:{groupKey:gk,orgAncestors:anc,orgName:sid},"
        + "classList:{_s:new Set(),toggle(c,f){f?this._s.add(c):this._s.delete(c);},contains(c){return this._s.has(c);}},"
        + "style:{},querySelector:()=>null,closest:()=>null};return r;}\n"
        + "const bossRow=_mkRow('__pinned__','bossA1',''); const kidPinned=_mkRow('__pinned__','kid','bossA1');"
        + "const kidT6=_mkRow('T6','kid','bossA1');\n"
        + "const sec={querySelectorAll:(sel)=>[bossRow,kidPinned,kidT6]};\n"
        + "bossRow.closest=()=>sec; kidPinned.closest=()=>sec; kidT6.closest=()=>sec;\n"
        + "const folded=_toggleOrgBoss(bossRow,'bossA1');\n"
        + "const pinned=_orgCollapsed('__pinned__'); const t6=_orgCollapsed('T6');\n"
        + "const legacyInPinned=_orgCollapsed('__pinned__').has('legacyBoss');\n"
        + "console.log(JSON.stringify({pinnedHas:pinned.has('bossA1'),t6Has:t6.has('bossA1'),"
        + "key:_orgFoldKey('T6','bossA1'),kidPinnedHidden:kidPinned.classList.contains('orghidden'),"
        + "kidT6Hidden:kidT6.classList.contains('orghidden'),legacyInPinned:legacyInPinned,folded:folded}));\n"
    )
    try:
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, timeout=20)
        import json
        data = json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {}
        check("functional: fold in __pinned__ does not leak into T6",
              data.get("pinnedHas") is True and data.get("t6Has") is False
              and data.get("key") == "T6|bossA1", str(data) + out.stderr[:200])
        check("functional: _toggleOrgBoss repaints only its own group",
              data.get("kidPinnedHidden") is True and data.get("kidT6Hidden") is False
              and data.get("folded") is True, str(data))
        check("functional: legacy bare boss id ignored in scoped read",
              data.get("legacyInPinned") is False, str(data))
    except Exception as e:  # noqa: BLE001
        check("functional: fold in __pinned__ does not leak into T6", False, repr(e))
else:
    check("functional: fold in __pinned__ does not leak into T6", False,
          "node or helpers not found")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
