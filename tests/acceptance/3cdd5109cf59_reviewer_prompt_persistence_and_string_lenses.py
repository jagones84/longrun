#!/usr/bin/env python3
"""3cdd5109cf59 — the AI reviewer prompt carries two extra lenses.

WHY: the AI review prompt drove reviews that missed two defect classes seen in
review: (1) a save that writes the merged effective config back to disk — the
first save snapshots shipped/example values into the live file and a partial
save can truncate keys the caller did not render; (2) display text derived by
splitting/truncating strings, which breaks on abbreviations, a missing
delimiter, or text already ending with the delimiter. The prompt must name both
lenses and must KEEP the lenses it already had.

Run: python3 tests/acceptance/3cdd5109cf59_reviewer_prompt_persistence_and_string_lenses.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import repogit as G  # noqa: E402

low = G._REVIEW_SYSTEM.lower()

# --- lens (a): persistence semantics on save ---------------------------------
check("lens a: persistence semantics are judged",
      "persistence semantics" in low and "config" in low)
check("lens a: first save snapshots shipped/example/default values",
      "snapshot" in low and "shipped" in low and "example" in low)
check("lens a: freezing those values against future shipped updates",
      "fre" in low and "future shipped" in low)
check("lens a: partial save can truncate keys the caller did not render",
      "truncat" in low and "partial save" in low and "keys" in low)
check("lens a: merges with the live file vs overwrites it verbatim",
      "verbatim" in low and "live file" in low and "merge" in low)

# --- lens (b): string-derivation fragility in UI code ------------------------
check("lens b: string-derivation fragility in UI code is judged",
      "string-derivation fragility" in low and "ui code" in low)
check("lens b: splitting/truncating/re-punctuating is the trigger",
      "split" in low and ("truncat" in low or "repunctuat" in low
                         or "re-punctuat" in low))
check("lens b: breakage on abbreviations, missing delimiters, trailing delimiter",
      "abbreviation" in low and "missing delimiter" in low
      and "already ends with the delimiter" in low)
check("lens b: remedy — dedicated short field or a safer split",
      "dedicated short field" in low and "safer split" in low)

# --- the OLD phrases must survive -------------------------------------------
check("old phrase kept: 'Review the FULL spectrum'",
      "review the full spectrum" in low)
check("old lens kept: security", "security" in low)
check("old lens kept: correctness", "correctness" in low)

# --- the JSON answer shape is unchanged --------------------------------------
check("json shape kept: overview/focus_areas/findings/severity",
      all(k in G._REVIEW_SYSTEM for k in
          ('"overview"', '"focus_areas"', '"findings"', '"severity"')))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
