#!/usr/bin/env python3
"""e61026f4cd56 — corpus reverify reopens a fixed entry whose pin fails

WHY: nothing re-ran the register's own regression pins, so a fix that stopped
holding (its pin went RED without a repeat being noticed) stayed `--FIXED`
forever. This pin locks the corpus re-verification: `reverify_plan` lists the
`--FIXED` entries with a runnable (minted-test) pin, `judge_pins` reopens exactly
the ones whose pin fails, and `reopen_text` flips the entry back to OPEN IN PLACE
(status open, occurrences bumped, `reopened_at`/`reopen_reason`), leaving a
passing entry closed. The CLI's `--reverify` dry plan rides the same read.

Deterministic: register files in a temp dir, no model, no server, no network.
Run: python3 tests/acceptance/e61026f4cd56_*.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.harness.checks import autodebug_register as R  # noqa: E402

PIN_A = "tests/acceptance/1e5e19dc76ba_a_filed_autodebug_entry_carries_an_in_enum_failure_mode_and_the_distribution_counts_it.py"
PIN_B = "tests/acceptance/d336111d478d_an_out_of_enum_autodebug_failure_mode_is_a_register_check_finding.py"
STEM_A = R.pin_tests(PIN_A)[0]
STEM_B = R.pin_tests(PIN_B)[0]

TMP = tempfile.mkdtemp(prefix="sf-e61026-")
REG = os.path.join(TMP, "autodebug")
os.makedirs(REG, exist_ok=True)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entry(fname, pin):
    body = ("---\nid: %s\nfound_at: 2026-12-30 08:00\nlast_seen: 2026-12-30 08:00\n"
            "session: s1 (test)\ntask_context: test\ncategory: harness\nseverity: medium\n"
            "status: fixed\noccurrences: 1\nfixed_at: 2026-12-30 09:00\npin: %s\n---\n"
            "# a fixed problem\n## Symptom\nx\n" % (os.path.splitext(fname)[0], pin))
    with open(os.path.join(REG, fname), "w", encoding="utf-8") as f:
        f.write(body)


entry("20261230-0800-s1-keeps--FIXED-20261230.md", PIN_A)
entry("20261230-0801-s2-regressed--FIXED-20261230.md", PIN_B)

ents = R.scan(REG)["entries"]
plan = R.reverify_plan(ents)
check("A1 the plan lists every FIXED entry with a runnable pin",
      len(plan) == 2 and STEM_A in {s for r in plan for s in r["tests"]}, plan)

# B's pin FAILED, A's passed: only B is reopened.
verdict = R.judge_pins(plan, {STEM_A: True, STEM_B: False})
by_id = {r["id"]: r for r in plan}
id_a = next(i for i in verdict["passed"])
id_b = next(i for i in verdict["reopened"])
check("B1 the failing pin's entry is the one reopened, the passing one stays closed",
      verdict["passed"] == [id_a] and verdict["reopened"] == [id_b], verdict)

# Apply the reopen to B's file and re-read: it is OPEN, occurrences bumped, marks set.
brow = next(r for r in plan if r["id"] == id_b)
with open(brow["path"], encoding="utf-8") as fh:
    text = fh.read()
before_occ = R.parse(text, brow["name"])["occurrences"]
new_text = R.reopen_text(text, "2026-12-31 10:00", "corpus reverify: pin FAILED")
with open(brow["path"], "w", encoding="utf-8") as fh:
    fh.write(new_text)
reopened = R.parse(new_text, brow["name"])
check("C1 the reopened entry reads OPEN despite the --FIXED name (in-place, no rename)",
      reopened["state"] == "open", reopened["state"])
check("C2 occurrences bumped and the reopen marks recorded",
      reopened["occurrences"] == before_occ + 1 and reopened["reopened_at"] == "2026-12-31 10:00"
      and "FAILED" in reopened["reopen_reason"],
      (reopened["occurrences"], reopened["reopened_at"], reopened["reopen_reason"]))
check("C3 the passing entry's file on disk is untouched (still fixed)",
      R.parse(open(next(r for r in plan if r["id"] == id_a)["path"], encoding="utf-8").read(),
              next(r for r in plan if r["id"] == id_a)["name"])["state"] == "fixed")

# The full re-read now sees the regression back in the OPEN queue.
re_ents = R.scan(REG)["entries"]
open_ids = {e["id"] for e in re_ents if e["state"] == "open"}
check("D1 the reopened entry is back in the open queue",
      id_b in open_ids and id_a not in open_ids, open_ids)

# ---- the CLI dry plan (no execution) ---------------------------------------
env = dict(os.environ)
env["LONGRUN_DATA_HOME"] = TMP
env["LONGRUN_OFFLINE"] = "1"
proc = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"), "autodebug",
                       "--reverify"], cwd=TMP, env=env, capture_output=True, text=True,
                      timeout=180)
out = (proc.stdout or "") + (proc.stderr or "")
check("E1 `forge.py autodebug --reverify` prints the plan and exits 0",
      proc.returncode == 0 and "reverify plan" in out, out[-300:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
