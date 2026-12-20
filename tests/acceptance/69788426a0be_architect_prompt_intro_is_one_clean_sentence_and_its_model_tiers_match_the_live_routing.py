#!/usr/bin/env python3
"""69788426a0be — the Architect prompt intro is ONE clean sentence, and its
model tiers match the live routing.

Measured 2026-12-20 (diagnosis of session `architect`, operator: "i suoi
prompt fanno schifo"): the built-in Architect intro in `model/prompt.py`
carried a duplicated, ungrammatical fragment — the identity sentence said
"the same word" TWICE ("same word in rail, API, — the same word in the rail,
in the API and in every report") and then broke off into "You own you act on
the backend state". The role seed's MODEL TIERS and the code twin
`PREFERRED_CHEAP_MODELS` still prescribed the pre-2026-12-20 routing
(deepseek-v4.1-flash, glm-5.3-flash, muse-spark contributor) — models that
are network-unreachable from the DGX or out of every chain since the routing
moved to Muse Ember 1.1.

  A  the rendered Architect section states the identity ONCE and the
     backend-state sentence is grammatical
  B  the role seed's MODEL TIERS names the live routing (Ember 1.1 primary,
     Ember fallback) and warns off the dead refs
  C  `PREFERRED_CHEAP_MODELS` offers only models the routing can resolve

Deterministic: temp dirs, no live model, no network.
Run: python3 tests/acceptance/69788426a0be_architect_prompt_intro_is_one_clean_sentence_and_its_model_tiers_match_the_live_routing.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="veo-tiers-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "ROLES_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k.lower())
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import prompt as P            # noqa: E402
from longrun.agent import architect as LRA       # noqa: E402

with open(os.path.join(REPO, "src", "longrun", "agent", "role_seeds_data",
                       "architect.md"), encoding="utf-8") as f:
    SEED = f.read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# ---- A) the intro sentence --------------------------------------------------
text = P._provider_architect({"id": "architect", "system": True}, None, None)
check("A1 the identity is stated once (no duplicated fragment)",
      text.count("the same word in the rail") == 1,
      text.count("the same word in the rail"))
check("A2 the broken fragment is gone",
      "You own" not in text and "same word in rail, API, —" not in text)
check("A3 the backend-state sentence reads whole",
      "You act on the backend state, never the graphical objects" in text)

# ---- B) the role seed's MODEL TIERS -----------------------------------------
tiers = next((ln for ln in SEED.splitlines() if "MODEL TIERS" in ln), "")
check("B1 the tiers name the live primary (Ember 1.1)",
      "openrouter:meta/muse-ember-1.1" in tiers, tiers[:120])
check("B2 the tiers name the quality fallback (Ember)",
      "openrouter:meta/muse-ember`" in tiers)
check("B3 no dead ref is prescribed any more",
      all(x not in tiers for x in ("deepseek-v4.1-flash", "glm-5.3-flash",
                                   "muse-spark-1.3-contributor")), tiers[:160])
check("B4 the tiers warn that DeepSeek direct is unreachable from this host",
      "deepseek:" in tiers and "unreachable" in tiers)

# ---- C) the code twin --------------------------------------------------------
models = list(LRA.PREFERRED_CHEAP_MODELS)
check("C1 the preferred list leads with the live workhorse",
      models[:1] == ["openrouter:meta/muse-ember-1.1"], models)
check("C2 no direct-DeepSeek ref is offered (network-unreachable)",
      all(not m.startswith("deepseek:") for m in models), models)
check("C3 no glm ref is offered (out of every routing chain)",
      all("glm" not in m for m in models), models)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
