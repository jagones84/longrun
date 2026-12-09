#!/usr/bin/env python3
"""9c09d34083c7 — fresh install seeds a default ROLE.md for architect and telegram residents (non-destructive)

WHY: measured 2026-12-08 — an install from scratch created the resident sessions
(`ensure_system_session` / `ensure_telegram_session`) but wrote NO ROLE.md: the
orchestrator discipline (decompose, delegate, verify at the source) lived only in
one machine's runtime data (`~/.longrun/data/roles/architect.md`), so a fresh
clone got a VEO with no standing instructions. The seed now lives in the repo
(`src/longrun/agent/role_seeds.py` + `role_seeds_data/architect.md`) and the boot
path fills an EMPTY role — never one the operator or the agent has written.

Run: python3 tests/acceptance/9c09d34083c7_fresh_install_seeds_a_default_role_md_for_architect_and_telegram_residents_non_destructive.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="role-seed-test-")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate import roles as R          # noqa: E402
from longrun.agent import role_seeds, architect as LRA  # noqa: E402

# --- A: the seed body exists in the REPO (works on a fresh clone) ------------
body = role_seeds.seed_body("architect.md")
# 2026-12-09: this check used to demand the literal word "Architect" in the
# body. That pinned the seed to ONE agent while `RESIDENTS` hands the SAME body
# to BOTH residents (role_seeds.py:27-28), so the Telegram twin's default
# ROLE.md told it "You are Architect" — a false identity the operator asked to
# remove ("il workspace ... come l architect ... verifica che i tuoi prompt sono
# gli stessi dell architect incluso role.md di default"). The intent was never
# the proper noun: it is a NON-EMPTY body that still states the ROLE. The
# agent-agnostic wording is pinned by f1f996417112 C3/C6.
check("A1 the repo carries a non-empty role seed body that names the role",
      len(body) > 500 and "ORCHESTRATOR" in body.upper(), len(body))
check("A2 the seed body does not hard-code one machine's agent code",
      "(A1)" not in body and "(AX)" not in body, body[:80])

# --- B: fresh install — ensure_* fills the EMPTY role ------------------------
# Simulate a fresh data home: the roles dir is empty by construction.
arch = LRA.ensure_system_session()
check("B1 ensure_system_session() seeds the architect ROLE.md from the repo",
      R.read("architect") == body, len(R.read("architect")))
tel = LRA.ensure_telegram_session()
check("B2 ensure_telegram_session() seeds the telegram ROLE.md too",
      R.read("telegram") == body, len(R.read("telegram")))

# --- C: idempotent + non-destructive -----------------------------------------
r1 = role_seeds.seed_session_role("architect")
check("C1 re-running the seed is idempotent (action=seeded, no rewrite drift)",
      r1.get("ok") and r1.get("action") == "seeded", r1)
R.write("architect", "operator's own custom role text")
r2 = role_seeds.seed_session_role("architect")
check("C2 an operator-written role is KEPT (never clobbered by the seed)",
      r2.get("action") == "kept" and R.read("architect") == "operator's own custom role text",
      (r2, R.read("architect")[:60]))
# The boot path must also keep it: ensure_* again after the custom write.
LRA.ensure_system_session()
check("C3 ensure_system_session() still keeps the operator's custom role",
      R.read("architect") == "operator's own custom role text", R.read("architect")[:60])
# A cleared role is re-seeded on the next boot (self-healing, still non-destructive).
R.delete("architect")
LRA.ensure_system_session()
check("C4 a cleared role is re-seeded by the next boot",
      R.read("architect") == body, len(R.read("architect")))

# --- D: a broken seed data dir must never stop the boot ----------------------
role_seeds._DATA_DIR = os.path.join(TMP, "missing-seeds")
LRA.ensure_system_session()
check("D1 a missing seed file never crashes ensure_system_session()",
      isinstance(arch, dict) and arch.get("id") == "architect"
      and isinstance(tel, dict) and tel.get("id") == "telegram")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
