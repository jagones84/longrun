#!/usr/bin/env python3
"""03c0588cb5c1 — the capability ledger says when a promotion was never measured.

The 2026-11-24 design audit's decisive gap is measured TRANSFER: nothing in the
product states whether a promoted change was ever measured outside the loop
(the last capability run was 2026-11-13, before every RSI round). The ledger is
append-only; a status is derived, never stored; an older measurement does not
cover a newer promotion.

  A  a promotion is recorded and reported as unmeasured
  B  a newer measurement covers it; the value/reference are kept
  C  a later promotion for the same name is unmeasured again
  D  bad input is refused (no name / no metric / non-numeric value)
  E  the file is append-only JSONL (one row per event)
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v1324-")
DATA = os.path.join(TMP, "data")
os.environ["LONGRUN_DATA_DIR"] = DATA
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_PROPOSALS_DIR"] = os.path.join(DATA, "proposals")
os.environ["LONGRUN_SKILLS_DIR"] = os.path.join(TMP, "skills")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import improve  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail else ""))


r = improve.record_capability("skill", "alpha", proposal="p1", sha256="abc",
                              path="skills/created/alpha")
s1 = improve.capability_status()
check("A a promotion is recorded and reported as unmeasured",
      r.get("ok") is True and s1.get("promotions") == 1
      and s1.get("unmeasured_count") == 1 and s1.get("unmeasured") == ["alpha"], s1)

time.sleep(0.01)
m = improve.measure("alpha", "JobBench", "pass@1", 0.42, reference="reports/x.md")
s2 = improve.capability_status()
last = s2.get("last_measurement") or {}
check("B a newer measurement covers the promotion",
      m.get("ok") is True and s2.get("measured") == 1
      and s2.get("unmeasured_count") == 0
      and float(last.get("value") or 0) == 0.42
      and last.get("reference") == "reports/x.md", s2)

time.sleep(0.01)
improve.record_capability("matrix", "alpha", proposal="p2")
s3 = improve.capability_status()
check("C the older measurement does not cover the newer promotion",
      s3.get("promotions") == 1 and s3.get("unmeasured") == ["alpha"], s3)

bad = [improve.record_capability("", ""),
       improve.measure("alpha", "", "pass@1", 1),
       improve.measure("alpha", "JobBench", "pass@1", "not-a-number")]
check("D bad input is refused instead of writing a meaningless row",
      all(x.get("ok") is False for x in bad), bad)

path = improve._capability_path()
with open(path, encoding="utf-8") as f:
    rows = [json.loads(line) for line in f if line.strip()]
check("E the ledger is append-only JSONL, one row per event",
      [row.get("kind") for row in rows]
      == ["promotion", "measurement", "promotion"], rows)

shutil_ok = True
try:
    import shutil
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:  # noqa: BLE001
    shutil_ok = False
print("\n---")
print("03c0588cb5c1: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) and shutil_ok else 1)
