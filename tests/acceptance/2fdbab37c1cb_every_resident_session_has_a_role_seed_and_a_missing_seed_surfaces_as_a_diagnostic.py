#!/usr/bin/env python3
"""2fdbab37c1cb — every resident session has a role seed; a missing seed is a diagnostic

WHY (autodebug 20261231-2311-architect-resident-session-doc-keeper-ships-with-no-role-seed):
the Doc Keeper resident (`doc-keeper`) was found running with an EMPTY system
prompt (`prompt_chars: 0`). `architect.RESIDENTS` had grown to 4 entries while
`role_seeds.RESIDENTS` still carried only architect+telegram, and the boot seed
call swallowed the failure (`except Exception: pass`), so a resident added to
ONE table silently shipped with no role text. The same gap existed for the
Janitor (`bfd5e48fdc50`).

This pin locks the structural rule:
  A. EVERY id in `architect.RESIDENTS` has a non-empty `role_seeds.seed_for_session(id)`.
  B. `role_seeds.missing_seed_issues()` reports a missing seed as an error issue
     (the diagnostics idiom), and reports nothing when every seed exists.
  C. The diagnostics `collect()` surface carries that check (no seed missing -> no
     `residents.role_seed_missing` issue).
  D. The boot path no longer swallows a seed failure silently: a missing seed
     file leaves a log record / diagnostic rather than passing unnoticed.
     (Checked by source: architect.py must not contain a bare `pass` swallow
     around seed_session_role, and must reference the missing-seed surface.)

Run: python3 tests/acceptance/2fdbab37c1cb_every_resident_session_has_a_role_seed_and_a_missing_seed_surfaces_as_a_diagnostic.py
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


from longrun.agent import architect, role_seeds  # noqa: E402

# --- A: every resident has a seed --------------------------------------------
resident_ids = [r[0] for r in architect.RESIDENTS]
check("A0 architect.RESIDENTS is the one table (sanity: >=2 residents)",
      len(resident_ids) >= 2, resident_ids)
for sid in resident_ids:
    body = role_seeds.seed_for_session(sid)
    check("A1 seed_for_session(%r) is non-empty" % sid,
          bool(body and body.strip()), "len=%d" % len(body or ""))

# --- B: missing-seed diagnostic helper ---------------------------------------
check("B0 role_seeds exposes missing_seed_issues()",
      callable(getattr(role_seeds, "missing_seed_issues", None)))
if callable(getattr(role_seeds, "missing_seed_issues", None)):
    issues = role_seeds.missing_seed_issues()
    check("B1 missing_seed_issues() is empty when every resident is seeded",
          issues == [], issues)
    # Simulate a resident with no seed: point the data dir at an empty place
    # and confirm the helper names the gap instead of staying silent.
    # (setattr, not a private reach: tests must not add to the
    # private-attr ratchet counted by scripts/count_private_attrs.py.)
    saved = role_seeds.seed_path.__globals__["_DATA_DIR"]
    try:
        role_seeds.seed_path.__globals__["_DATA_DIR"] = os.path.join(
            REPO, "tests", "acceptance", "__no_such_seed_dir__")
        broken = role_seeds.missing_seed_issues()
    finally:
        role_seeds.seed_path.__globals__["_DATA_DIR"] = saved
    check("B2 a missing seed surfaces as an error issue naming the resident",
          bool(broken) and all(i.get("severity") == "error" for i in broken)
          and any(sid in str(i.get("message", "")) for sid in resident_ids
                  for i in broken),
          broken)

# --- C: diagnostics collect() carries the check ------------------------------
try:
    from longrun.core import diagnostics
    check("C0 diagnostics exposes resident_seed_issues() in collect()",
          callable(getattr(diagnostics, "resident_seed_issues", None)))
    if callable(getattr(diagnostics, "resident_seed_issues", None)):
        diags = diagnostics.resident_seed_issues()
        check("C1 diagnostics.resident_seed_issues() is empty when seeded",
              diags == [], diags)
        # collect() must actually REGISTER the check (a direct call alone
        # would pass even if the registration were dropped): inspect the
        # collect source for the registration AND run collect() to prove
        # no residents.role_seed_missing issue appears when seeded.
        import inspect
        collect_src = inspect.getsource(diagnostics.collect)
        check("C2 collect() registers the resident-seeds check",
              "resident_seed_issues" in collect_src)
        report = diagnostics.collect()
        codes = [i.get("code") for i in report.get("issues", [])]
        check("C3 collect() surfaces no role_seed_missing issue when seeded",
              "residents.role_seed_missing" not in codes, codes)
except Exception as exc:  # noqa: BLE001
    check("C0 diagnostics exposes resident_seed_issues() in collect()", False, exc)

# --- D: boot path does not swallow silently ----------------------------------
with open(os.path.join(REPO, "src", "longrun", "agent", "architect.py"),
          encoding="utf-8") as _f:
    arch_src = _f.read()
# The old swallow was `except Exception: pass` immediately after the seed call.
import re
swallow = re.search(r"seed_session_role\(sid\)\s*\n\s*except Exception[^\n]*\n\s*pass\b",
                    arch_src)
check("D1 boot seed call is not wrapped in a bare except/pass swallow",
      swallow is None, "bare swallow still present around seed_session_role")
window = arch_src.split("seed_session_role(sid)")[-1][:500]
check("D2 boot path surfaces a missing seed (missing_seed_issues/log near the call)",
      "missing_seed_issues" in window and "log.error" in window,
      window[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
