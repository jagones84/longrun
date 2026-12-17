#!/usr/bin/env python3
"""a36622d297bc — the chat model label says default or session override and loadmodels never persists an undeclared fallback

WHY: after a restart the composer model button showed a bare model name and
nobody could tell whether it was the routing default, a per-session
override, or an auto-picked fallback: `loadModels()` chose ANY model
(loaded || default || first of the list) when the current one was empty and
WROTE it into `localStorage.sf_model`, so the fallback masqueraded as a
deliberate choice; `modelLabel()` showed only the short name.

Pinned here:
  * source: `loadModels` never persists an auto-picked fallback — the only
    `sf_model` write left in it is for a pre-existing choice or the
    API-declared default (`_defaultModelRef` / `d.default`), and the
    loaded/first-of-list fallback chain is gone from it;
  * behaviour (node, the real `modelLabel`/`currentModel`/`_modelShort`
    extracted from the shipped file), operator 2026-12-18 ("i don't like
    'override' — put an asterisk if the model is the default"): the label
    is the bare short name, and a trailing " *" marks the DECLARED default;
    a session override shows the bare name (no word). The title still
    carries the full ref and explains the override.
  * source: `renderModelMenu` opens (chat mode) with a status row that uses
    the SAME mark (a trailing " *" = declared default), and when an override
    exists it offers a "use default" row wired to `useDefaultModel`, which
    clears the session override (server POST with an empty model, the
    existing clear path of the /model endpoint).

Run: python3 tests/acceptance/a36622d297bc_the_chat_model_label_says_default_or_session_override_and_loadmodels_never_persists_an_undeclared_fallback.py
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


def fn_body(src, sig, maxlen=9000):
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


M = read("14-models-approvals.js")
LOAD = fn_body(M, "async function loadModels()")
LABEL = fn_body(M, "function modelLabel()")
MENU = fn_body(M, "function renderModelMenu(q)")
CLEAR = fn_body(M, "function useDefaultModel()")
CUR = fn_body(M, "function currentModel()")
SHORT = fn_body(M, "function _modelShort(ref)")

# ---- 1. loadModels never persists an undeclared fallback -------------------
check("1a loadModels no longer auto-picks a loaded model as the current one",
      "x.loaded" not in LOAD and "flat.find" not in LOAD,
      "the loaded/first fallback chain must be gone from loadModels")
check("1b loadModels no longer falls back to the first listed model",
      "flat[0]" not in LOAD)
check("1c the only sf_model write in loadModels is the declared default / existing choice",
      LOAD.count('setItem("sf_model"') <= 1
      and ("_defaultModelRef" in LOAD),
      "loadModels may persist only _defaultModelRef (API d.default), never a fallback")

# ---- 2. behaviour: the label says WHY (node, real functions) ---------------
HARNESS = r"""
const store = {};
global.localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
let sessionId = "s1";
let _sessModel = {};
let _defaultModelRef = "prov:default-1";
const btn = { title: "", _n: { textContent: "" },
  querySelector: () => btn._n };
global.$ = () => btn;
__SHORT__
__CUR__
__LABEL__
const out = {};
modelLabel();
out.noOverride = btn._n.textContent; out.noOverrideTitle = btn.title;
_sessModel["s1"] = "prov:chosen-9";
modelLabel();
out.override = btn._n.textContent; out.overrideTitle = btn.title;
console.log(JSON.stringify(out));
"""
js = (HARNESS.replace("__SHORT__", SHORT).replace("__CUR__", CUR)
      .replace("__LABEL__", LABEL))
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
    fh.write(js)
    jspath = fh.name
try:
    proc = subprocess.run(["node", jspath], capture_output=True, text=True, timeout=30)
    out = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
except Exception as e:
    out = {}
    check("2x node harness runs", False, str(e))
check("2a no override -> label is the default name with the '*' mark",
      out.get("noOverride") == "default-1 *", out)
check("2b no override -> title carries the full default ref",
      "prov:default-1" in (out.get("noOverrideTitle") or ""), out)
check("2c session override -> label is the bare name, no word",
      out.get("override") == "chosen-9", out)
check("2d session override -> title explains the override",
      "override" in (out.get("overrideTitle") or "") and "prov:chosen-9" in (out.get("overrideTitle") or ""), out)

# ---- 3. the menu states what is in use, and offers the way back ------------
check("3a renderModelMenu carries a status row (mm-status)",
      "mm-status" in MENU)
check("3b the status row marks the declared default with the same ' *' (no words)",
      'eff === _defaultModelRef ? " *" : ""' in MENU and "session override: " not in MENU)
check("3c an override offers a 'use default' row wired to useDefaultModel",
      "useDefaultModel" in MENU and "use default" in MENU)
check("3d useDefaultModel clears the session override",
      bool(CLEAR) and "_sessModel[sessionId]" in CLEAR and 'model: ""' in CLEAR.replace(" ", "").replace("model:''", 'model:""') or ('model: ""' in CLEAR),
      "useDefaultModel must clear _sessModel[sessionId] and POST an empty model")
check("3e useDefaultModel restores the declared default as the global choice",
      "_defaultModelRef" in CLEAR and 'setItem("sf_model"' in CLEAR)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
