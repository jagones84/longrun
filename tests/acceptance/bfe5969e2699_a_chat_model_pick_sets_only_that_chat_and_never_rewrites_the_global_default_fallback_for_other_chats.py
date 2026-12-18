#!/usr/bin/env python3
"""bfe5969e2699 — a chat model pick sets only that chat and never rewrites the global default fallback for other chats

WHY: the WebUI composer's `chooseModel()` wrote the picked ref to the
GLOBAL `localStorage.sf_model` unconditionally. `currentModel()` falls back
to `sf_model` for every chat that has no model of its own, so ONE pick while
a chat was open became the effective model of EVERY other chat — the
operator saw all chats "switch to the local model" after asking only the
Telegram chat (events: only session "telegram" changed server-side; the
leak was client-side). Proven by executing the real shipped functions
(pick for "telegram" -> `currentModel()` of another chat returned the pick).

Pinned here:
  * source: `chooseModel` writes `sf_model` ONLY when no chat is open (the
    new-chat case); `_ensureAvailableModel` never writes it;
  * behaviour (node, the real `currentModel`/`chooseModel` extracted from the
    shipped file): a pick with a chat open must not change another chat's
    fallback nor `sf_model`; a pick with no chat open still records the
    global choice for the chat about to be created.

Run: python3 tests/acceptance/bfe5969e2699_a_chat_model_pick_sets_only_that_chat_and_never_rewrites_the_global_default_fallback_for_other_chats.py
"""
import json
import os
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
CUR = fn_body(M, "function currentModel()")
CHOOSE = fn_body(M, "function chooseModel(ref)")
ENSURE = fn_body(M, "async function _ensureAvailableModel()")

# ---- 1. source: the global write is confined to the no-chat branch --------
check("1a chooseModel still has the caller-host (review picker) guard",
      "if (_mmHost && _mmHost.host)" in CHOOSE)
check("1b chooseModel writes sf_model exactly once",
      CHOOSE.count('setItem("sf_model"') == 1,
      "expected exactly one sf_model write in chooseModel")
check("1c that write lives in the no-session (else) branch, not before the session guard",
      ("} else {" in CHOOSE and CHOOSE.index('setItem("sf_model"') > CHOOSE.index("} else {")
       and CHOOSE.index('setItem("sf_model"') > CHOOSE.index("if (sessionId)")),
      "sf_model must be written only when there is no chat open yet")
check("1d _ensureAvailableModel never rewrites the global fallback",
      'setItem("sf_model"' not in ENSURE)

# ---- 2. behaviour: the real functions, executed --------------------------
HARNESS = r"""
const store = {};
global.localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
let sessionId = "s1";
let _sessModel = {};
let _mmHost = null;
const noop = () => {};
global.$ = () => null;
global.modelLabel = noop;
global.scheduleDiagnosticsRefresh = noop;
global.renderModelMenu = noop;
global.loadCtx = noop;
global.api = () => ({ catch() {} });
__CUR__
__CHOOSE__
const out = {};
chooseModel("prov:local-1");                 // pick while chat "s1" is open
out.sess = JSON.parse(JSON.stringify(_sessModel));
out.sfAfterPick = ("sf_model" in store) ? store["sf_model"] : null;
sessionId = "s2";                            // a different chat, no model of its own
out.otherFallback = currentModel();
sessionId = "";
chooseModel("prov:local-2");                 // pick with NO chat open yet
out.sfNoSession = ("sf_model" in store) ? store["sf_model"] : null;
console.log(JSON.stringify(out));
"""
js = HARNESS.replace("__CUR__", CUR).replace("__CHOOSE__", CHOOSE)
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
    fh.write(js)
    jspath = fh.name
try:
    proc = subprocess.run(["node", jspath], capture_output=True, text=True, timeout=30)
    out = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
except Exception as e:
    out = {}
    check("2x node harness runs", False, str(e))

check("2a a chat pick lands on the session's own model",
      out.get("sess") == {"s1": "prov:local-1"}, out)
check("2b a chat pick does NOT rewrite the global fallback",
      out.get("sfAfterPick") is None, out)
check("2c another chat (no model of its own) does not inherit the pick",
      out.get("otherFallback") == "", out)
check("2d a pick with no chat open still records the global choice",
      out.get("sfNoSession") == "prov:local-2", out)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
