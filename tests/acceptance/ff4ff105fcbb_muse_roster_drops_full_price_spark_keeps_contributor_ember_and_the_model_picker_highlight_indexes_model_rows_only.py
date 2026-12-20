#!/usr/bin/env python3
"""ff4ff105fcbb — muse roster drops full-price Spark, keeps contributor + Ember; picker highlight indexes model rows only

WHY (operator, 2026-12-19):
  A) `meta/muse-spark-1.3` (full price, $1.25/$4.25 per M) must NOT be in the
     roster or any prompt/config reference. The ONLY muse models kept are
     `meta/muse-ember-1.1` and `meta/muse-spark-1.3-contributor` (the cheapest
     contributor tier, $0.10/$0.20 per M).
  B) In the chat model dropdown, selecting a model highlighted the WRONG row:
     `paintModelHi` called `box.querySelectorAll(".mi")`, but the box also
     holds the `use default` row (`.mi.mm-usedefault`) and the `no model`
     row — both `.mi` — so the highlight index was shifted by one whenever a
     session override existed. Model rows now carry `data-mref` and the
     highlight (and the scroll target) address ONLY `.mi[data-mref]`.

Run: python3 tests/acceptance/ff4ff105fcbb_muse_roster_drops_full_price_spark_keeps_contributor_ember_and_the_model_picker_highlight_indexes_model_rows_only.py
"""
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ---- A. the muse roster -----------------------------------------------------
prov = read("config/providers.yaml")
check("A1 providers.yaml no longer lists the full-price meta/muse-spark-1.3",
      '"meta/muse-spark-1.3"' not in prov)
check("A2 providers.yaml lists the contributor tier meta/muse-spark-1.3-contributor",
      "meta/muse-spark-1.3-contributor" in prov)
check("A3 providers.yaml lists meta/muse-ember-1.1 (the other kept muse model)",
      "meta/muse-ember-1.1" in prov)
check("A4 no reference to the full-price ref remains in src/ prompts or seeds",
      all("openrouter:meta/muse-spark-1.3\"" not in read(rel) for rel in (
          "src/longrun/agent/architect.py",
          "src/longrun/agent/role_seeds_data/architect.md",
          "src/longrun/gen/surfaces.py")))
# 2026-12-20 (operator routing order, evo/arch-loop-fix): the seed's tiers now
# name the LIVE routing default. The contributor tier this check was written
# for belonged to the previous roster; a seed still prescribing it would teach
# the Architect to delegate OFF the routing the operator actually runs.
check("A5 the architect seed names the live routing tier (Ember 1.1)",
      "openrouter:meta/muse-ember-1.1"
      in read("src/longrun/agent/role_seeds_data/architect.md"))

# ---- B. the picker highlight indexes MODEL rows only ------------------------
M = read("webui/assets/app/14-models-approvals.js")
check("B1 model rows are tagged with data-mref",
      "it.dataset.mref = m.ref;" in M)
check("B2 paintModelHi selects .mi[data-mref], not every .mi",
      'box.querySelectorAll(".mi[data-mref]")' in M
      and 'box.querySelectorAll(".mi")' not in M)
check("B3 the use-default row is still a plain .mi (not data-mref)",
      'back.className = "mi mm-usedefault";' in M
      and "back.dataset.mref" not in M)

# ---- C. JS syntax gate ------------------------------------------------------
try:
    r = subprocess.run(["node", "--check", os.path.join(
        REPO, "webui", "assets", "app", "14-models-approvals.js")],
        capture_output=True, text=True, timeout=30)
    check("C1 14-models-approvals.js still parses (node --check)",
          r.returncode == 0, (r.stderr or "")[:300])
except FileNotFoundError:
    print("SKIP C1 node not installed")

print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
