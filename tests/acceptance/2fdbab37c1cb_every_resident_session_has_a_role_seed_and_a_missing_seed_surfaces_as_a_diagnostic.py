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
  A. EVERY id in `architect.RESIDENTS` has a non-empty `role_seeds.seed_for_session(id)`,
     and the two tables name exactly the same id set (no orphans either way).
  B. `role_seeds.missing_seed_issues()` reports a missing seed as an error issue
     naming the resident, and reports nothing when every seed exists.
  C. `diagnostics.resident_seed_issues()` returns [] when seeded and ONE error
     issue naming the residents when a seed is missing; `collect()` registers
     the check (asserted from its source, without running the whole collect).
  D. Behaviour, not source grep: `_ensure_resident_record` with a failing seed
     emits an ERROR log record naming the resident and still returns the session.

Missing seeds are simulated by monkeypatching the PUBLIC `seed_for_session`
(and restoring it) — never by reaching into private module state.

Run: python3 tests/acceptance/2fdbab37c1cb_every_resident_session_has_a_role_seed_and_a_missing_seed_surfaces_as_a_diagnostic.py
"""
import logging
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="role-seed-pin-")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import architect, role_seeds  # noqa: E402

# --- A: every resident has a seed; tables agree exactly ----------------------
resident_ids = [r[0] for r in architect.RESIDENTS]
check("A0 architect.RESIDENTS is the one table (sanity: >=2 residents)",
      len(resident_ids) >= 2, resident_ids)
for sid in resident_ids:
    body = role_seeds.seed_for_session(sid)
    check("A1 seed_for_session(%r) is non-empty" % sid,
          bool(body and body.strip()), "len=%d" % len(body or ""))
check("A2 role_seeds.RESIDENTS ids == architect.RESIDENTS ids (no orphans)",
      {s for s, _f in role_seeds.RESIDENTS} == set(resident_ids),
      (role_seeds.RESIDENTS, resident_ids))
check("A3 orphan_seed_sessions() is empty when the tables agree",
      role_seeds.orphan_seed_sessions() == [], role_seeds.orphan_seed_sessions())

# --- B: missing-seed helper (public monkeypatch, restored) -------------------
check("B0 role_seeds exposes missing_seed_issues()",
      callable(getattr(role_seeds, "missing_seed_issues", None)))
if callable(getattr(role_seeds, "missing_seed_issues", None)):
    check("B1 missing_seed_issues() is empty when every resident is seeded",
          role_seeds.missing_seed_issues() == [], role_seeds.missing_seed_issues())
    real_seed = role_seeds.seed_for_session
    try:
        role_seeds.seed_for_session = (
            lambda sid: "" if sid == "doc-keeper" else real_seed(sid))
        broken = role_seeds.missing_seed_issues()
    finally:
        role_seeds.seed_for_session = real_seed
    check("B2 a missing seed surfaces as an error issue naming the resident",
          bool(broken) and all(i.get("severity") == "error" for i in broken)
          and any("doc-keeper" in str(i.get("message", "")) for i in broken),
          broken)
    # Orphan direction: a seed entry naming no resident is reported too.
    real_table = role_seeds.RESIDENTS
    try:
        role_seeds.RESIDENTS = real_table + (("__orphan__", "architect.md"),)
        orphans = role_seeds.orphan_seed_sessions()
    finally:
        role_seeds.RESIDENTS = real_table
    check("B3 an orphan seed entry is reported by orphan_seed_sessions()",
          orphans == ["__orphan__"], orphans)

# --- C: diagnostics surface ---------------------------------------------------
try:
    from longrun.core import diagnostics
    check("C0 diagnostics exposes resident_seed_issues()",
          callable(getattr(diagnostics, "resident_seed_issues", None)))
    if callable(getattr(diagnostics, "resident_seed_issues", None)):
        check("C1 resident_seed_issues() is empty when seeded",
              diagnostics.resident_seed_issues() == [],
              diagnostics.resident_seed_issues())
        real_seed = role_seeds.seed_for_session
        try:
            role_seeds.seed_for_session = (
                lambda sid: "" if sid == "doc-keeper" else real_seed(sid))
            diags = diagnostics.resident_seed_issues()
        finally:
            role_seeds.seed_for_session = real_seed
        check("C2 a missing seed yields ONE error issue naming the resident",
              len(diags) == 1 and diags[0].get("severity") == "error"
              and diags[0].get("code") == "residents.role_seed_missing"
              and "doc-keeper" in str(diags[0].get("message", "")),
              diags)
        # Registration in collect(), asserted without running the whole
        # collect (slow/flaky: unrelated checks would fail this pin).
        import inspect
        check("C3 collect() registers the resident-seeds check",
              "resident_seed_issues" in inspect.getsource(diagnostics.collect))
except Exception as exc:  # noqa: BLE001
    check("C0 diagnostics exposes resident_seed_issues()", False, exc)

# --- D: boot behaviour — a failing seed logs ERROR, session still ensured ----
records = []


class _Capture(logging.Handler):
    def emit(self, record):
        records.append(record)


handler = _Capture(level=logging.ERROR)
alog = logging.getLogger("longrun.architect")
alog.addHandler(handler)
alog.setLevel(logging.ERROR)
real_seed_role = role_seeds.seed_session_role
try:
    role_seeds.seed_session_role = (
        lambda sid: {"ok": False, "error": "no seed for session %s" % sid})
    sess = architect._ensure_resident_record(
        "doc-keeper", "Doc Keeper", stateless=False, undeletable=True)
finally:
    role_seeds.seed_session_role = real_seed_role
    alog.removeHandler(handler)
check("D1 a failing seed emits an ERROR log naming the resident",
      any(r.levelno >= logging.ERROR and "doc-keeper" in r.getMessage()
          for r in records),
      [r.getMessage() for r in records])
check("D2 the session is still ensured despite the seed failure",
      isinstance(sess, dict) and sess.get("id") == "doc-keeper", sess)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
