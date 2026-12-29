#!/usr/bin/env python3
"""e94969af6f50 — a parked subagent run is AUTO-RESUMED at boot and names the resume door.

WHY (measured 2026-12-29): every `harness.restart` parks the in-flight subagent
runs (`termination="parked"`). The old summary promised "the work resumes after
the restart" but NOTHING re-enters a parked run after boot (only the chat-turn
goal path resumes) — three children of one session died that way and the parent
re-dispatched from scratch. The parked text and the verdict must now tell the
truth and hand over the ONE call that continues the thread.

Deterministic: source pins + a real `_verdict` call, no model, no server.
Run: python3 tests/acceptance/e94969af6f50_a_parked_subagent_run_says_it_is_not_auto_resumed_and_names_the_resume_door.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
sub = open(os.path.join(REPO, "src", "longrun", "agent", "subagent.py"), encoding="utf-8").read()

check("A1 the parked summary no longer promises a resume that never happens",
      "the work resumes after the restart" not in api)
check("A2 the parked summary says the run IS re-entered at the next boot",
      "re-entered at the next boot (resume_parked)" in api)
check("A3 the parked summary also names subagent.resume",
      "subagent.resume" in api)

from longrun.agent import subagent as S  # noqa: E402
ok, err = S._verdict({"status": "done", "termination": "parked"})
check("B1 a parked result is still NOT a success", ok is False, ok)
check("B2 the verdict says the record keeps the history",
      "record keeps the history" in err, err)
check("B3 the verdict names subagent.resume", "subagent.resume" in err, err)
check("B4 the verdict still names the restart (not 'truncated')",
      "parked" in err and "truncated" not in err, err)

# ---- C: the auto-resume sweep (2026-12-29) --------------------------------
check("C1 subagent.py defines resume_parked", "def resume_parked(before=None, max_n=3, background=False" in sub)
check("C2 it scans for termination == 'parked'", 'rec.get("termination") != "parked"' in sub)
check("C3 it re-enters through the resume() door", "res = resume(sid, goal" in sub)
check("C4 it is bounded and fail-open", "max_n" in sub and "never break boot" in sub)
http = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8").read()
check("C5 the boot path calls resume_parked", "_sub.resume_parked(" in http)
check("C6 the boot path publishes the sweep result", 'publish("subagent.resume_parked"' in http)

# C7: the sweep on an empty dir returns the documented shape, never raises
import tempfile as _tf  # noqa: E402
_old = S.SUBAGENT_DIR
S.SUBAGENT_DIR = _tf.mkdtemp(prefix="sf-e94969-empty-")
try:
    _empty = S.resume_parked()
except Exception as _e:  # noqa: BLE001
    _empty = {"error": str(_e)}
finally:
    S.SUBAGENT_DIR = _old
check("C7 resume_parked on an empty dir returns {resumed:[], skipped:[]}",
      isinstance(_empty, dict) and _empty.get("resumed") == [] and _empty.get("skipped") == [],
      str(_empty)[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
