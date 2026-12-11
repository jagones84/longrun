#!/usr/bin/env python3
"""4b95bb27557c — the AI Review panel offers the COMPOSER's model picker, and the
chosen model reaches the review API.

Operator: the AI Review button always used the default reviewer with no way to pick
another model, while the chatbox already had a model dropdown.

The fix reuses the ONE component (`openModelMenu`, 14-models-approvals.js) with an
optional host, so nothing is duplicated; the picked ref rides `GIT_STATE.revModel`
into `POST /api/git/review {..., model?}` (api_v02.py:6075 already documents the
field). An untouched menu sends NO model, so the routing reviewer is used exactly
as before.

This pin reads the shipped JS as text and asserts those five facts.
"""
import os
import re
import sys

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


def fn_body(src, sig, maxlen=6000):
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
                return src[j:k + 1]
    return src[j:j + maxlen]


GIT = read("20-git.js")
MODELS = read("14-models-approvals.js")

# ---- 1. the picker is the SAME component, now host-aware --------------------
OPEN = fn_body(MODELS, "function openModelMenu(opt)")
check("1a openModelMenu accepts an optional host", "opt" in OPEN and "opt.host" in OPEN)
check("1b without a host it still targets the chat menu", '$("modelMenu")' in OPEN)
check("1c the builder honours the external host",
      "_mmHost" in fn_body(MODELS, "function renderModelMenu(q)"),
      "renderModelMenu must read _mmHost, not a hardcoded id")
check("1d a pick from an external host does NOT change the chat model",
      re.search(r'if \(_mmHost && _mmHost\.host\)', fn_body(MODELS, "function chooseModel(ref)")) is not None)

# ---- 2. the panel offers the selector -------------------------------------
check("2a the selection toolbar carries a model control",
      'data-git-review-model="1"' in GIT)
check("2b it is wired to the picker helper",
      'wire("[data-git-review-model]"' in GIT and "_gitPickReviewModel(" in GIT)
check("2c the helper opens the COMPOSER picker (no duplicate menu)",
      "openModelMenu({" in fn_body(GIT, "function _gitPickReviewModel(repo)"))
check("2d the panel does not build its own model list",
      "_modelsCache" not in GIT and "/api/models" not in GIT,
      "a second model list is the duplication this pins against")

# ---- 3. the choice reaches the API, and the default is untouched -----------
AI = fn_body(GIT, "async function gitReviewAI(repo)")
check("3a the chosen model is sent on the review body",
      re.search(r'if \(GIT_STATE\.revModel\) body\.model = GIT_STATE\.revModel', AI) is not None)
check("3b an untouched menu sends NO model (routing default preserved)",
      "body.model = GIT_STATE.revModel" in AI
      and "if (GIT_STATE.revModel)" in AI)
check("3c the button shows the current choice or 'default'",
      'revModel ? _modelShort(revModel) : "default"' in GIT)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
