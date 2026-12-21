#!/usr/bin/env python3
"""aa3d56ace414 — governance stage owners map names the interpreter of every guardrail stage

WHY: the Instagram-schema gap audit (2026-12-21, rows #8/#24) found the
guardrail stages NAMED in one place (`harness/governance.py` STAGES:
before / before_tool / after) but INTERPRETED in three different modules,
with no single map saying which module interprets which stage — the
`before` stage in particular was carried through governance records as
data and interpreted only inside `model/routing.route_step`, discoverable
only by grepping every caller. The consolidation is naming, not a second
filter system: `governance.STAGE_OWNERS` is the one canonical map, and
this pin keeps it TRUE:

  * its keys are EXACTLY `STAGES` (no stage without an owner, no owner
    without a stage);
  * each owner names a module that EXISTS and the entry point that
    interprets the stage, and that entry point exists too;
  * the stage vocabulary itself is unchanged.

Deterministic: imports only, no model, no network.
Run: python3 tests/acceptance/aa3d56ace414_governance_stage_owners_map_names_the_interpreter_of_every_guardrail_stage.py
"""
import importlib
import importlib.util
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import governance  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (((" :: " + str(detail)) if detail and not ok else "")))


check("S1 stage vocabulary unchanged",
      governance.STAGES == ("before", "before_tool", "after"),
      governance.STAGES)

owners = getattr(governance, "STAGE_OWNERS", None)
check("S2 stage owners map exists", isinstance(owners, dict), owners)
owners = owners or {}
check("S3 owners cover exactly the stages",
      set(owners.keys()) == set(governance.STAGES), sorted(owners.keys()))

for stage in governance.STAGES:
    row = owners.get(stage) or {}
    module_name = row.get("module") if isinstance(row, dict) else None
    entry = row.get("entry") if isinstance(row, dict) else None
    check("S4 %s owner module exists" % stage,
          bool(module_name) and importlib.util.find_spec(module_name) is not None,
          module_name)
    mod = importlib.import_module(module_name) if module_name else None
    check("S5 %s owner entry exists" % stage,
          mod is not None and entry is not None and hasattr(mod, entry),
          "%s.%s" % (module_name, entry))

print("TOTAL %d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
