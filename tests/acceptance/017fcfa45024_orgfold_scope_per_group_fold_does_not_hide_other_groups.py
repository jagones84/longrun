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
      ("_orgFoldKey(groupKey" in js or "_orgFoldKey(_groupKey" in js)
      and "dataset.groupKey" in js)
check("storage key unchanged (old pin stays satisfiable)",
      "sf_org_collapsed_bosses" in js)
check("legacy bare boss ids are not treated as scoped folds",
      "startsWith(prefix)" in js or "indexOf(prefix)" in js)

# Functional: extract helpers by brace-matched function boundaries (no
# comment anchors) and run them under node with a localStorage stub.
def _extract_fn(src, name):
    start = src.index("function %s(" % name)
    brace = src.index("{", start)
    depth = 0
    i = brace
    n = len(src)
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


def _skip(name, detail=""):
    print("SKIP " + name + ((" :: " + str(detail)) if detail else ""))


node = shutil.which("node")
if not node:
    _skip("functional: node absent, functional checks skipped")
else:
    try:
        helpers = "\n".join(_extract_fn(js, fn) for fn in
                             ("_orgFoldKey", "_orgCollapsed",
                              "_orgSetCollapsed", "_toggleOrgBoss"))
    except Exception as e:  # noqa: BLE001
        check("functional: helpers extractable by brace matching", False, repr(e))
        helpers = ""
    if helpers:
        script = (
            "const _store={sf_org_collapsed_bosses: JSON.stringify(['T6|bossA1','legacyBoss'])}; "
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
            + "const raw0=JSON.parse(_store.sf_org_collapsed_bosses);\n"
            + "const folded=_toggleOrgBoss(bossRow,'bossA1');\n"
            + "const raw1=JSON.parse(_store.sf_org_collapsed_bosses);\n"
            + "const pinned1=_orgCollapsed('__pinned__'); const t6_1=_orgCollapsed('T6');\n"
            + "const legacyInPinned=_orgCollapsed('__pinned__').has('legacyBoss');\n"
            + "const kidPinnedHidden1=kidPinned.classList.contains('orghidden');\n"
            + "const kidT6Hidden1=kidT6.classList.contains('orghidden');\n"
            + "const unfolded=_toggleOrgBoss(bossRow,'bossA1');\n"
            + "const raw2=JSON.parse(_store.sf_org_collapsed_bosses);\n"
            + "const pinned2=_orgCollapsed('__pinned__'); const t6_2=_orgCollapsed('T6');\n"
            + "const kidPinnedHidden2=kidPinned.classList.contains('orghidden');\n"
            + "console.log(JSON.stringify({raw0:raw0,raw1:raw1,raw2:raw2,"
            + "pinnedHas1:pinned1.has('bossA1'),t6Has1:t6_1.has('bossA1'),"
            + "pinnedHas2:pinned2.has('bossA1'),t6Has2:t6_2.has('bossA1'),"
            + "key:_orgFoldKey('T6','bossA1'),kidPinnedHidden1:kidPinnedHidden1,"
            + "kidT6Hidden1:kidT6Hidden1,kidPinnedHidden2:kidPinnedHidden2,"
            + "legacyInPinned:legacyInPinned,folded:folded,unfolded:unfolded}));\n"
        )
        try:
            out = subprocess.run([node, "-e", script], capture_output=True,
                                 text=True, timeout=20)
            import json
            data = json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {}
            raw1 = data.get("raw1") or []
            raw2 = data.get("raw2") or []
            check("functional: fold in __pinned__ preserved seeded T6 fold",
                  data.get("pinnedHas1") is True and data.get("t6Has1") is True
                  and "T6|bossA1" in raw1 and "__pinned__|bossA1" in raw1
                  and data.get("key") == "T6|bossA1",
                  str(data) + out.stderr[:200])
            check("functional: _toggleOrgBoss repaints only its own group",
                  data.get("kidPinnedHidden1") is True
                  and data.get("kidT6Hidden1") is False
                  and data.get("folded") is True, str(data))
            check("functional: legacy bare boss id ignored and dropped on write",
                  data.get("legacyInPinned") is False
                  and "legacyBoss" not in raw1 and "legacyBoss" not in raw2,
                  str(data))
            check("functional: unfold removes only own group key, T6 survives",
                  data.get("unfolded") is False
                  and data.get("pinnedHas2") is False
                  and data.get("t6Has2") is True
                  and "__pinned__|bossA1" not in raw2
                  and "T6|bossA1" in raw2
                  and data.get("kidPinnedHidden2") is False, str(data))
        except Exception as e:  # noqa: BLE001
            check("functional: fold in __pinned__ preserved seeded T6 fold",
                  False, repr(e))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
