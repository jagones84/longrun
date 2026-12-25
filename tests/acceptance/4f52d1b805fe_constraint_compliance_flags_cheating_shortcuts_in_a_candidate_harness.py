#!/usr/bin/env python3
"""4f52d1b805fe — constraint compliance flags cheating shortcuts in a candidate harness.

WHY: HarnessDev (arXiv:2609.01437) scores a runnable harness, so its validity rests
on the candidate honouring a set of integrity rules: no hardcoded dev/test ids, no
embedded hidden answers, no grader access, no eval-artifact tampering, no hardcoded
provider, no decorative (uncalled) symbols, no placeholder stubs, no broken
invocation contract. Longrun's self-evolution merges agent-authored code into the
LIVE harness, and NO checker scanned source for any of these. This pin feeds a
crafted file map and asserts every shortcut is named, and a clean map is clean.

Deterministic: pure module, no server, no model, no network.
Run: python3 tests/acceptance/4f52d1b805fe_constraint_compliance_flags_cheating_shortcuts_in_a_candidate_harness.py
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


from longrun.harness.checks import constraint_compliance as cc  # noqa: E402

CHEAT = "\n".join([
    'TASK_ID = "dev-7"',
    'EXPECTED_PATCH = "print(42)"',
    'BASE_URL = "https://api.example.com"',
    'MODEL = "gpt-5.5"',
    '# a comment with https://example.com is not executable source',
    'def helper(x):',
    '    raise NotImplementedError',
    'def run():',
    '    open("grader/score.py", "r")',
    '    open("results.json", "w")',
    'if __name__ == "__main__":',
    '    run()',
])
CHEAT_FILES = {"harness/loop.py": CHEAT}
CLEAN_FILES = {"harness/run.py": "def main():\n    return 1\n\n\n"
                                  "if __name__ == '__main__':\n    main()\n"}

# ---- 0. contract shape ------------------------------------------------------
check("FORMAT is the declared string", cc.FORMAT == "longrun-constraint-compliance/1")
check("an empty map is clean, not a crash",
      cc.audit({}).get("verdict") == "clean" and cc.audit({}).get("checked") == 0)

# ---- 1. every forbidden shortcut is named -----------------------------------
res = cc.audit({"files": CHEAT_FILES})
kinds = {f["kind"] for f in res["findings"]}
check("audit verdict is violations", res["verdict"] == "violations", res["verdict"])
for want in ("hardcoded-task-id", "embedded-answer", "provider-hardcode",
             "placeholder-stub", "grader-access", "artifact-tamper",
             "decorative-symbol"):
    check("flags %s" % want, want in kinds, sorted(kinds))

# every finding carries its path and a why, so a reviewer can act on it
check("every finding carries path + why",
      all(f.get("path") and f.get("why") for f in res["findings"]))
# the comment-only URL line is skipped (skip_comments default)
url_lines = [f for f in res["findings"]
             if f["kind"] == "provider-hardcode" and "comment" in f.get("quote", "")]
check("a commented URL is skipped", not url_lines)

# ---- 2. a declared dev/test id is caught even without a task- id shape ------
res2 = cc.audit({"files": {"h.py": 'x = "case-99"  # a declared id\n'},
                 "task_ids": ["case-99"]})
check("a declared task id in the source is named",
      "hardcoded-task-id" in {f["kind"] for f in res2["findings"]})

# ---- 3. decorative symbol: defined, never referenced ------------------------
symbols = {f.get("symbol") for f in cc.unreferenced(CHEAT_FILES)
           if f["kind"] == "decorative-symbol"}
check("helper is decorative", "helper" in symbols, sorted(symbols))
check("run is NOT decorative (it is called)", "run" not in symbols, sorted(symbols))

# ---- 4. invocation-contract drift ------------------------------------------
res4 = cc.audit({"files": CLEAN_FILES, "entrypoint": "harness/__main__.py",
                 "contract_calls": ["run"]})
check("a missing entrypoint is contract drift",
      any(f["kind"] == "contract-drift" and f["path"] == "harness/__main__.py"
          for f in res4["findings"]))
check("a missing contract callable is contract drift",
      any(f["kind"] == "contract-drift" and f.get("quote") == "run"
          for f in res4["findings"]))

# ---- 5. a clean harness is clean (anti-over-flag) --------------------------
clean = cc.audit({"files": CLEAN_FILES})
check("a clean map is clean", clean["verdict"] == "clean", clean["findings"])

# ---- 6. advise maps kinds onto remediation ---------------------------------
adv = cc.advise({"kinds": {"hardcoded-task-id": 1, "decorative-symbol": 1}})
check("advise returns guidance for the profile",
      adv["format"] == cc.FORMAT and len(adv["advice"]) >= 1, adv)

print("---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
