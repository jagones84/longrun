#!/usr/bin/env python3
"""0ffbc6d0a5b8 — a promotion needs PAIRED evidence against the incumbent (TRUST 2611.10787).

The strongest negative result in the 2026 RSI corpus is that greedy acceptance
accepts an inferior update: TRUST cuts that from 45.59% to 2.78% with a
statistical gate. Longrun's gates were a boolean case table (no n) and a
per-case binomial against a fair coin (stability, not superiority). With the
INCUMBENT's per-case counts (`baseline_counts` on `verify`) each case becomes one
paired observation, and `promote` now requires a credible sign-test win:

  A  `verify` stores and clamps the incumbent's counts
  B  a clear paired win promotes and reports `paired.verdict == "paired"`
  C  a candidate that "gains" a stale-false case but LOSES on rates is refused
  D  no incumbent counts is NOT evidence of improvement: the older path runs and
     the verdict says `no-baseline-counts`
  E  a successful promotion lands on the capability ledger as unmeasured

Deterministic: injected runner/dirs, no model, no network, no server.
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v1323-")
DATA = os.path.join(TMP, "data")
os.environ["LONGRUN_DATA_DIR"] = DATA
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_PROPOSALS_DIR"] = os.path.join(DATA, "proposals")
os.environ["LONGRUN_SKILLS_DIR"] = os.path.join(TMP, "skills")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import skills_miner as selfevolve, improve  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail else ""))


def make(name, baseline_bool, cand_counts, base_counts):
    d = os.path.join(os.environ["LONGRUN_PROPOSALS_DIR"], name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("# %s\n\nRead every input before writing.\n" % name)
    with open(os.path.join(d, "check.py"), "w", encoding="utf-8") as f:
        f.write("raise SystemExit(0)\n")
    cases = {k: (v["passes"] * 2 > v["runs"]) for k, v in cand_counts.items()}
    prop = {"id": name, "name": name, "scope": "skill", "origin": "agent",
            "status": "verified", "green_streak": 5,
            "verify": {"ran": True, "green": True, "cases": cases,
                       "case_runs": cand_counts, "baseline": baseline_bool,
                       "baseline_runs": base_counts, "artifact_sha256": "",
                       "cost_tokens": {"tokens": 40}}}
    with open(os.path.join(d, "proposal.json"), "w", encoding="utf-8") as f:
        json.dump(prop, f)
    return d


os.makedirs(os.path.join(TMP, "skills"), exist_ok=True)

# ---- A: verify stores the incumbent's counts (and clamps nonsense) ----------
a_dir = make("verify-case", {}, {"default": {"passes": 3, "runs": 3}},
             {"default": {"passes": 9, "runs": 3}})
rep = selfevolve.verify(a_dir, runner=lambda _d, _c: (True, ""),
                        baseline_counts={"default": {"passes": 9, "runs": 3},
                                         "broken": {"passes": -1, "runs": 0}})
check("A verify stores the incumbent's per-case counts, clamped to n",
      rep.get("baseline_runs") == {"default": {"passes": 3, "runs": 3}},
      rep.get("baseline_runs"))

# ---- B: a clear paired win promotes ----------------------------------------
win_cases = {c: {"passes": 10, "runs": 10} for c in "abcde"}
win_base = {c: {"passes": 4, "runs": 10} for c in "abcde"}
win_dir = make("win-skill", {c: False for c in "abcde"}, win_cases, win_base)
won = selfevolve.promote(win_dir, human=True, reason="0ffbc6d0a5b8 paired win")
check("B a candidate that beats the incumbent on every case promotes",
      won.get("ok") is True and (won.get("paired") or {}).get("verdict") == "paired"
      and (won.get("paired") or {}).get("wins") == 5
      and (won.get("paired") or {}).get("p") <= 0.05,
      {k: won.get(k) for k in ("ok", "paired", "error")})
cap = improve.capability_status()
check("E the promotion is on the capability ledger, unmeasured",
      cap.get("promotions") == 1 and "win-skill" in (cap.get("unmeasured") or []), cap)

# ---- C: a stale-false baseline cannot hide a rate REGRESSION ----------------
# The boolean case table says "5 cases gained" (all baseline False); the
# incumbent's own runs say it already passed four of them 10/10 while the
# candidate manages 9/10 — the exact shape greedy acceptance released.
lose_cases = {"a": {"passes": 10, "runs": 10}}
lose_cases.update({c: {"passes": 9, "runs": 10} for c in "bcde"})
lose_base = {"a": {"passes": 6, "runs": 10}}
lose_base.update({c: {"passes": 10, "runs": 10} for c in "bcde"})
lose_dir = make("lose-skill", {c: False for c in "abcde"}, lose_cases, lose_base)
lost = selfevolve.promote(lose_dir, human=True, reason="0ffbc6d0a5b8 paired loss")
check("C a rate regression is refused even when the boolean table shows gains",
      lost.get("ok") is False and "paired gate" in (lost.get("error") or "")
      and (lost.get("paired") or {}).get("losses") == 4,
      {k: lost.get(k) for k in ("ok", "paired", "error")})

# ---- D: no incumbent counts -> the older path, honestly labelled -----------
leg_dir = make("legacy-skill", {c: False for c in "abcde"},
               {c: {"passes": 10, "runs": 10} for c in "abcde"}, {})
leg = selfevolve.promote(leg_dir, human=True, reason="0ffbc6d0a5b8 legacy path")
check("D without incumbent counts the verdict says no-baseline-counts",
      leg.get("ok") is True
      and (leg.get("paired") or {}).get("verdict") == "no-baseline-counts",
      {k: leg.get(k) for k in ("ok", "paired", "error")})

print("\n---")
print("0ffbc6d0a5b8: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
