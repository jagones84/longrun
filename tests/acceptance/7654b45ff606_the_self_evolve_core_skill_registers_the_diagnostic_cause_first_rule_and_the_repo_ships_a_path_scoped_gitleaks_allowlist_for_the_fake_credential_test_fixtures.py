#!/usr/bin/env python3
"""7654b45ff606 — the diagnostic rule is registered + the gitleaks gate is clean

WHY: spec addendum (diagnostic tool and testability) demands a GENERAL rule —
fix the cause why an error was not auto-fixed BEFORE the instance, and do not
trust a diagnostic until it isolates its own fault — registered in the
self-evolve core skill; and the mandate requires `gitleaks` clean before push,
which the repo was NOT (24 findings, ALL deliberate fake credentials in
redaction test fixtures + historical scratch scripts). This pin locks the rule
and the path-scoped allowlist that makes the scan clean without weakening
detection.

Deterministic: file reads only, no model, no server, no network.
Run: python3 tests/acceptance/7654b45ff606_*.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    p = os.path.join(REPO, rel)
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


# --- A. the diagnostic cause-first rule is registered in the self-evolve skill
ge = read("skills/core/gitevolve/SKILL.md")
check("A1 the self-evolve skill exists", bool(ge))
check("A2 it states a land is blocked by a standing diagnostic error",
      "No land with a diagnostic error standing" in ge)
check("A3 it names the design ratchet that blocks the land",
      "check.sh" in ge and "coupling" in ge and "cohesion" in ge)
check("A4 it registers the CAUSE-FIRST rule (fix why it was not auto-caught first)",
      "Diagnostic cause-first" in ge and "BEFORE fixing the reported instance" in ge)
check("A5 it demands the diagnostic isolate its OWN fault",
      "isolate the CHECKER first" in ge or "name its OWN fault" in ge)

# --- B. the gitleaks allowlist is path-scoped and keeps default detection ----
gl = read(".gitleaks.toml")
check("B1 the repo ships a .gitleaks.toml", bool(gl))
check("B2 it EXTENDS the default ruleset (real secrets still detected)",
      "useDefault = true" in gl)
check("B3 it is allowlisted by PATH, not by disabling rules",
      "paths" in gl and "[[allowlists]]" in gl and "[[rules]]" not in gl)
check("B4 it names the fake-credential fixtures and the scratch scripts",
      "policy_hit_samples" in gl and "trash/verify_" in gl)
check("B5 it does NOT blank out the whole tests tree (a broad allow is a weakening)",
      "tests/**" not in gl and "tests/acceptance/**" not in gl)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
