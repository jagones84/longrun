#!/usr/bin/env python3
"""073626b884c7 — the git review model choice persists in the live blob and orient uses it

WHY: the Source panel's review-model selector existed (`_gitPickReviewModel`,
reusing `openModelMenu`), but `GIT_STATE.revModel` was ONLY in memory:
`_gitLiveSave` did not include it in the persisted live blob and
`_gitLiveApply` did not restore it, so every reload silently dropped the
choice and the selector looked hard-coded. Also `gitReviewOrient`
(mode:"orient") never sent `body.model`, so Orient ignored the choice that
`gitReviewAI` already honoured.

Pinned here:
  * source: `revModel` is written by `_gitLiveSave` and restored by
    `_gitLiveApply` (default "" = routing default);
  * behaviour (node, the real functions extracted from the shipped file):
    a save/apply round-trip through a localStorage stub carries revModel
    back into GIT_STATE, and a blob WITHOUT the field restores "";
  * source: Orient's request body carries `model` ONLY when revModel is set
    (same conditional shape as gitReviewAI);
  * the saved review pass still reports the model actually used
    (`run.model` from the response's `d.model`).

Run: python3 tests/acceptance/073626b884c7_the_git_review_model_choice_persists_in_the_live_blob_and_orient_uses_it.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(REPO, "webui", "assets", "app")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(n):
    with open(os.path.join(APP, n), encoding="utf-8") as fh:
        return fh.read()


def fn_body(src, sig, maxlen=8000):
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, min(len(src), j + maxlen)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    return src[i:i + maxlen]


GIT = read("20-git.js")
SAVE = fn_body(GIT, "function _gitLiveSave()")
APPLY = fn_body(GIT, "function _gitLiveApply(o)")
ORIENT = fn_body(GIT, "async function gitReviewOrient(repo)")
AI = fn_body(GIT, "async function gitReviewAI(repo)")

# ---- 1. source: revModel rides the persisted live blob ---------------------
check("1a _gitLiveSave persists revModel in the blob",
      re.search(r"revModel\s*:\s*GIT_STATE\.revModel", SAVE) is not None,
      "_gitLiveSave blob must carry revModel: GIT_STATE.revModel || \"\"")
check("1b _gitLiveApply restores revModel (default empty = routing default)",
      re.search(r"GIT_STATE\.revModel\s*=\s*o\.revModel", APPLY) is not None,
      "_gitLiveApply must set GIT_STATE.revModel from o.revModel")

# ---- 2. behaviour: save -> blob -> apply round-trips the choice (node) -----
HARNESS = r"""
const store = {};
global.localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
let GIT_STATE = { open: {}, review: { ok: true, repo: "r" }, compare: null,
  reviewRuns: [], plan: null, readPath: "", reviewView: false,
  viewed: {}, excluded: {}, revInstr: "", cmpInstr: "", revModel: "prov:chosen-1" };
let _gitLivePrev = "", _gitLivePrevKey = "";
function _gitLiveKey() { return "testkey"; }
function _gitLivePush() {}
function _gitRepo() { return "r"; }
__SAVE__
__APPLY__
_gitLiveSave();
const blob = JSON.parse(store["testkey"] || "null");
const out = { blobRev: blob && blob.revModel };
// simulate a reload: fresh state, then apply the persisted blob
GIT_STATE.revModel = "";
_gitLiveApply(blob);
out.restored = GIT_STATE.revModel;
// a blob written before this field existed restores the routing default
GIT_STATE.revModel = "prov:chosen-1";
_gitLiveApply({ review: null, reviewRuns: [] });
out.legacy = GIT_STATE.revModel;
console.log(JSON.stringify(out));
"""
js = (HARNESS.replace("__SAVE__", SAVE).replace("__APPLY__", APPLY))
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
    fh.write(js)
    jspath = fh.name
try:
    proc = subprocess.run(["node", jspath], capture_output=True, text=True, timeout=30)
    out = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
except Exception as e:  # node missing/failing is a FAIL, never a silent pass
    out = {}
    check("2x node harness runs", False, str(e))
check("2a the persisted blob carries revModel", out.get("blobRev") == "prov:chosen-1", out)
check("2b apply restores revModel after a reload", out.get("restored") == "prov:chosen-1", out)
check("2c a legacy blob without revModel restores the default (\"\")",
      out.get("legacy") == "", out)

# ---- 3. Orient honours the choice, conditionally (like gitReviewAI) --------
check("3a Orient sends body.model when revModel is set",
      re.search(r"if\s*\(GIT_STATE\.revModel\)\s*body\.model\s*=\s*GIT_STATE\.revModel",
                ORIENT) is not None,
      "gitReviewOrient must add body.model conditionally")
check("3b Orient still posts mode orient", '"orient"' in ORIENT or "'orient'" in ORIENT)
check("3c gitReviewAI keeps its conditional model (unchanged behaviour)",
      re.search(r"if\s*\(GIT_STATE\.revModel\)\s*body\.model\s*=\s*GIT_STATE\.revModel",
                AI) is not None)

# ---- 4. the saved pass still reports the model actually used ---------------
check("4a a saved review run records the response model (d.model)",
      re.search(r"model:\s*d\.model\s*\|\|\s*\"\"", AI) is not None)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
