#!/usr/bin/env python3
"""461e8e9a28ea — the state-check checker verifies the state an agent holds against its source, separates stale from wrong and followed-stale, and refuses a silent green when nothing was checked

Source: Wang, Yang, Wang et al., *Remembering Is Not Being Right: Long-Horizon
Agents Hold State but Do Not Check It* (arXiv:2612.11030, 2026-12-07), newly
searched for the 2026-12-27 auto-scheduled harness update. Longrun preserves
state (compaction, agent files on disk) but ships no checker that reconciles an
agent's held value against the source it came from — a step can be taken on
stale or wrong state with a green harness. `harness/checks/state_check.py` is
the pure, report-only half: a caller-supplied record of held items in, a
deterministic verdict out, reached through
`python3 forge.py state-check <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `classify` separates in-sync / stale / wrong / followed-stale /
     record-divergence by the paper's two patterns (a source that moved after
     the read; a value from a record the agent wrote itself);
  3. `drift` counts and rates the reconciliation over every item;
  4. `audit` is `state-drift` only when the agent ACTED on a value that
     disagrees with its source;
  5. a record with nothing comparable is `state-unchecked`, never a silent
     green, and an empty record is `insufficient-data`;
  6. `advise` maps a harness profile onto the state-checking it lacks;
  7. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `audit` is exercised on an empty record and `drift` on a single item.

Deterministic: no server, no model, no sandbox.
Run: python3 tests/acceptance/461e8e9a28ea_the_state_check_checker_verifies_the_state_an_agent_holds_against_its_source_separates_stale_from_wrong_and_followed_stale_and_refuses_a_silent_green_when_nothing_was_checked.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-190-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import state_check as SC  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


ITEMS = [
    {"key": "a", "held": 1, "source": 1},                                        # in-sync
    {"key": "b", "held": 1, "source": 2, "source_edited": True},                 # stale
    {"key": "c", "held": 1, "source": 2, "source_edited": True, "acted": True},  # followed-stale
    {"key": "d", "held": 1, "source": 2, "from_record": True, "acted": True},    # record-divergence
    {"key": "e", "held": 1, "source": 2},                                        # wrong
    {"key": "f", "held": 1},                                                     # unchecked
]

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: an empty record is insufficient-data",
      SC.audit({})["verdict"] == "insufficient-data")
check("self-test: drift of one in-sync item is a full rate",
      SC.drift({"items": [{"held": 9, "source": 9}]})["rate"] == 1.0)

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(SC.FORMAT, str) and SC.FORMAT.strip() != "")

# ---- 2. classify separates the paper's two patterns ------------------------
check("a value equal to its source is in-sync",
      SC.classify({"held": 5, "source": 5}) == "in-sync")
check("a value with no source is unchecked",
      SC.classify({"held": 5}) == "unchecked")
check("a value the source never had, no record, is wrong",
      SC.classify({"held": 5, "source": 6}) == "wrong")
check("a source edited after the read is stale when not acted on",
      SC.classify({"held": 5, "source": 6, "source_edited": True}) == "stale")
check("a stale value the agent acted on is followed-stale",
      SC.classify({"held": 5, "source": 6, "source_edited": True, "acted": True}) == "followed-stale")
check("a value from the agent's own record is record-divergence",
      SC.classify({"held": 5, "source": 6, "from_record": True}) == "record-divergence"
      and SC.classify({"held": 5, "source": 6, "from_record": True,
                       "acted": True}) == "record-divergence")

# ---- 3. drift counts and rates ---------------------------------------------
d = SC.drift({"items": ITEMS})
check("drift carries the module FORMAT and counts every item",
      d["format"] == SC.FORMAT and d["items"] == 6 and d["comparable"] == 5, d)
check("drift counts in-sync / stale / followed / record-divergence / wrong / unchecked",
      d["in_sync"] == 1 and d["stale"] == 2 and d["followed_stale"] == 1
      and d["record_divergence"] == 1 and d["wrong"] == 1 and d["unchecked"] == 1, d)
check("drift rate is in-sync over the comparable items",
      abs(d["rate"] - 0.2) < 1e-6, d)
check("drift with nothing comparable has no rate",
      SC.drift({"items": [{"held": 1}]})["rate"] is None)

# ---- 4. audit: an acted divergence reaches the world -----------------------
a = SC.audit({"items": ITEMS})
check("an acted divergence makes the record state-drift",
      a["verdict"] == "state-drift" and a["acted_divergence"] == 2, a)
check("each acted divergence is a finding",
      sum(1 for f in a["findings"] if f["kind"] == "acted-on-wrong-state") == 2, a)
check("state-checked when every comparable value is in-sync",
      SC.audit({"items": [{"held": 1, "source": 1}]})["verdict"] == "state-checked")
ok_stale = SC.audit({"items": [{"held": 1, "source": 2, "source_edited": True}]})
check("a stale value NOT acted on is not state-drift",
      ok_stale["verdict"] == "state-checked", ok_stale)
check("a record with nothing comparable is state-unchecked, never a green",
      SC.audit({"items": [{"held": 1}, {"held": 2}]})["verdict"] == "state-unchecked"
      and any(f["kind"] == "never-checked"
              for f in SC.audit({"items": [{"held": 1}]})["findings"]))
check("an empty record is insufficient-data with a no-items finding",
      SC.audit({})["verdict"] == "insufficient-data"
      and any(f["kind"] == "no-items" for f in SC.audit({})["findings"]))

# ---- 5. advise maps a harness profile onto the checking it lacks ------------
ready = {k: True for k in ("tracks_source_of_truth", "compares_before_act",
                           "checks_own_records", "rechecks_after_edit",
                           "surfaces_divergence")}
check("a state-checking harness has no gaps", SC.advise(ready)["findings"] == [])
gaps = SC.advise({})
check("an unchecked harness is told what it lacks",
      any(f["kind"] == "no-source" for f in gaps["findings"])
      and any(f["kind"] == "no-surface" for f in gaps["findings"]), gaps)

# ---- 6. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(x for x in ap._actions if hasattr(x, "choices") and x.choices)
check("forge.py exposes a state-check group", "state-check" in sub.choices)
cmd = sub.choices["state-check"].get_default("fn") if "state-check" in sub.choices else None
check("the state-check handler is a round group `cmd_harness` will list",
      cmd is not None
      and (getattr(cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([x.choices for x in sub.choices["state-check"]._actions
         if getattr(x, "choices", None)] or [()])[0]
check("the group reaches audit/drift/advise",
      {"audit", "drift", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
