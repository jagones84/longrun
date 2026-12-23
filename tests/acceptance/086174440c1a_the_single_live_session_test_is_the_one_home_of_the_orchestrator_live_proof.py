#!/usr/bin/env python3
"""086174440c1a — the single live session test is the ONE home of the orchestrator live proof.

WHY (orchestrator protocol W6, 2026-12-23): pins and a green battery prove the
code RUNS; they say nothing about the session/steer/job/routine/peer BEHAVIOUR on
the real API. W6 names ONE home for that proof — `docs/TESTING-PLAYBOOK.md` §9
(S1–S7, fresh `livetest-<date-time>` session, verdict table DONE/VERIFIED/REMAINS)
— adds the ENGINEERING_POLICY invariant that points at it, and gives the CLI the
`control steer` verb that addresses a run's inbox. This is a docs/CLI pin (no
runtime behaviour): it keeps the one home, the invariant and the verb from
drifting apart.

Run: python3 tests/acceptance/086174440c1a_the_single_live_session_test_is_the_one_home_of_the_orchestrator_live_proof.py
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ---- A: the ONE home — the playbook §9 has the whole protocol ----------------
PLAY = _read("docs/TESTING-PLAYBOOK.md")
SEC9 = PLAY.split("## 9. The single live session test", 1)
check("A1 the playbook has a §9 'single live session test'", len(SEC9) == 2)
S9 = SEC9[1] if len(SEC9) == 2 else ""
check("A2 §9 names the fresh session + the drive-from-outside rule",
      "livetest-<YYYYMMDD-HHMM>" in S9 and "/api/chat/steer" in S9
      and "never grades itself" in S9)
check("A3 §9 carries S1–S7 in order",
      all(("| S%d |" % n) in S9 for n in range(1, 8)))
check("A4 §9 names the verdict table + its vocabulary",
      "VERIFIED" in S9 and "REMAINS" in S9 and "run_id" in S9)
check("A5 §9 states the stall rule + the bounds",
      "every 30 s" in S9 and "FAILED (stall)" in S9 and "≤15 min" in S9)
# ONE home: the method must NOT be duplicated in another doc.
check("A6 the method is not a second copy elsewhere (one home only)",
      PLAY.count("single live session test") == 1
      or _read("docs/CLI.md").count("livetest-<YYYYMMDD-HHMM>") == 0)

# ---- B: the ENGINEERING_POLICY invariant points at §9 ------------------------
PROMPTS = _read("src/longrun/agent/prompts.py")
check("B1 the live-proof invariant names the single fresh session",
      "Live proof is a single fresh session, not a green battery" in PROMPTS)
check("B2 the invariant points at the ONE home (§9 of the playbook)",
      "docs/TESTING-PLAYBOOK.md §9" in PROMPTS)
check("B3 the invariant names the verdict vocabulary",
      "DONE / VERIFIED" in PROMPTS and "REMAINS" in PROMPTS)

# ---- C: the CLI carries the `control steer` verb -----------------------------
FORGE = _read("src/longrun/core/forge.py")
CLI = _read("docs/CLI.md")
check("C1 `control` accepts the steer action + --message/--kind",
      '"pause", "resume", "abort", "steer"' in FORGE
      and '"--message"' in FORGE and '"--kind"' in FORGE)
check("C2 cmd_control sends the steer payload to /api/agent/control",
      'payload["message"]' in FORGE and 'payload["kind"]' in FORGE
      and '"runId": args.value2' in FORGE)
check("C3 docs/CLI.md documents the steer verb",
      "control steer RUN_ID --message" in CLI)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
