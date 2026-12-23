#!/usr/bin/env python3
"""706ef75d1914 — the orchestrator run-inbox accessor is public so the subagent handoff never reaches a private name across modules

WHY: `agent/subagent.py` reached `api_v02._run_inbox_id(...)` across modules — a
"private cross-module attribute reach". The guardrail ratchet
(`scripts/guardrail-baseline.txt`, `private_attrs=5`) counted 6 on the trunk
(37209c12), so `scripts/check.sh` step 6 FAILED: the recent orchestrator-protocol
merge (W5 run inbox) introduced the +1. The accessor is now PUBLIC
(`api_v02.run_inbox_id`), the one external caller names it publicly, and the
ratchet reads 5 again. This pin also stands guard: the accessor stays public and
the counted reaches stay at or below the baseline.

Run: python3 tests/acceptance/706ef75d1914_the_orchestrator_run_inbox_accessor_is_public_so_the_subagent_handoff_never_reaches_a_private_name_across_modules.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-inboxacc-")
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(TMP, "session_inbox")
for _k in ("CONFIG_DIR", "DATA_DIR", "SESSIONS_DIR"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.core import api_v02  # noqa: E402

# ---- A: the accessor is PUBLIC and still behaves -----------------------------
st = api_v02.new_run("inbox accessor goal", model="m", max_steps=1)
check("A1 api_v02.run_inbox_id is public and returns the run's inbox id",
      api_v02.run_inbox_id(st) == "run:" + st.id
      and api_v02.run_inbox_id(st) == st.inbox_id, api_v02.run_inbox_id(st))
check("A2 the private name is gone (no cross-module internal reach)",
      not hasattr(api_v02, "_run_inbox_id"))
api_v02.RUNS.pop(st.id, None)

# ---- B: the one external caller uses the PUBLIC name -------------------------
SUB = _read("src/longrun/agent/subagent.py")
check("B1 subagent calls api_v02.run_inbox_id(...)",
      "api_v02.run_inbox_id(_pst)" in SUB)
check("B2 subagent no longer reaches the private name",
      "_run_inbox_id" not in SUB)

# ---- C: the guardrail ratchet holds (private_attrs <= baseline 5) ------------
sys.path.insert(0, os.path.join(REPO, "scripts"))
import count_private_attrs  # noqa: E402
count = count_private_attrs.count(REPO)
check("C1 private cross-module attribute reaches <= baseline 5", count <= 5, count)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
