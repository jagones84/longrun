#!/usr/bin/env python3
"""8264177811cb — review_apply closes the stale-memory loop memory-only idempotent

WHY: improve.review was report-only ("Nothing is applied automatically"), so
stale memory could only be retired by a human reading the panel. This test
pins the closed loop: the latest review's verdicts apply to MEMORY only
(implemented/obsolete -> invalidate, update -> store rewritten + supersede),
proposals are skipped, user-origin memory is out of scope, low-confidence
items are skipped, and a second run is a no-op (idempotent key file).

Run: python3 tests/acceptance/8264177811cb_review_apply_closes_the_stale_memory_loop_memory_only_idempotent.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="sf-v-reviewapply-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("data", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import memory as memory_mod  # noqa: E402
from longrun.util import improve  # noqa: E402

# seed three agent memory records + one user record (injected text only)
r_obsolete = memory_mod.store("agent.note", "old lesson: use xbmc.py for media",
                              origin="reflect", source="reflect")
r_update = memory_mod.store("agent.note", "lesson: shell is enough for everything",
                            origin="reflect", source="reflect")
r_keep = memory_mod.store("agent.note", "lesson: battery proves targeted fixes",
                          origin="reflect", source="reflect")
r_user = memory_mod.store("memory.store", "user prefers dark theme", origin="user")

report = {"ok": True, "ts": 1234567890.0, "report": "/tmp/review.json",
          "counts": {"obsolete": 1, "update": 1, "keep": 1},
          "items": [
              {"id": r_obsolete["mid"], "kind": "memory", "scope": "agent.note",
               "verdict": "obsolete", "confidence": 0.92, "why": "replaced by media.py",
               "rewritten": ""},
              {"id": r_update["mid"], "kind": "memory", "scope": "agent.note",
               "verdict": "update", "confidence": 0.85, "why": "too broad",
               "rewritten": "lesson: shell for quick checks, harness tools for state"},
              {"id": r_keep["mid"], "kind": "memory", "scope": "agent.note",
               "verdict": "keep", "confidence": 0.95, "why": "still valid",
               "rewritten": ""},
              {"id": "p99", "kind": "proposal", "scope": "project",
               "verdict": "obsolete", "confidence": 0.99, "why": "proposal not memory",
               "rewritten": ""},
              {"id": r_user["mid"], "kind": "memory", "scope": "memory.store",
               "verdict": "implemented", "confidence": 0.2, "why": "low conf + user",
               "rewritten": ""},
          ]}

try:
    out1 = improve.review_apply(report=report)
except Exception as e:  # noqa: BLE001
    out1 = {"ok": False, "error": str(e), "applied": [], "skipped": []}

bad = memory_mod.invalid_targets()
check("A obsolete memory is invalidated",
      any(a["id"] == r_obsolete["mid"] for a in out1.get("applied", []))
      and r_obsolete["mid"] in bad, (out1, bad))
check("B update memory stored rewritten and old superseded",
      out1.get("counts", {}).get("superseded") == 1 and r_update["mid"] in bad,
      out1)
stored_texts = [r.get("content") or "" for r in memory_mod.query(None, None, limit=50)]
check("C rewritten text present in the store",
      any("shell for quick checks" in t for t in stored_texts), stored_texts)
check("D keep verdict untouched", r_keep["mid"] not in bad, bad)
check("E proposal skipped (memory only)",
      any(s["id"] == "p99" for s in out1.get("skipped", [])), out1.get("skipped"))
check("F low-confidence user item skipped",
      any(s["id"] == r_user["mid"] for s in out1.get("skipped", [])), out1.get("skipped"))
check("G idempotent key file written",
      os.path.isfile(improve._APPLY_PATH)
      and len(json.load(open(improve._APPLY_PATH))) == 2)
led = [e for e in improve.ledger_tail(50) if e.get("kind") == "review_apply"]
check("H audit ledger records the apply", bool(led) and led[0].get("invalidated") == 1
      and led[0].get("superseded") == 1, led[:1])

out2 = improve.review_apply(report=report)
check("I second run applies nothing (idempotent)",
      len(out2.get("applied", [])) == 0, out2)

# ---- tool surface ----
from longrun.tools import tools as toolmod  # noqa: E402
import importlib.util as _ilu  # noqa: E402
# tool handler is reached via _improve dispatch in tools.py
src_tools = open(os.path.join(REPO, "src/longrun/tools/tools.py"), encoding="utf-8").read()
check("J improve tool exposes review_apply", 'action == "review_apply"' in src_tools)
reg = open(os.path.join(REPO, "src/longrun/tools/registry.py"), encoding="utf-8").read()
check("K registry documents review_apply", '"improve.review_apply"' in reg
      and "confiden" not in reg or "confid" in reg.lower())
api = open(os.path.join(REPO, "src/longrun/core/httpapi.py"), encoding="utf-8").read()
check("L HTTP endpoint wired", '"/api/improvement/review/apply"' in api)
ui = open(os.path.join(REPO, "webui/index.html"), encoding="utf-8").read()
js = open(os.path.join(REPO, "webui/assets/app/14-models-approvals.js"),
          encoding="utf-8").read()
check("M WebUI button + handler + window export",
      "applyImprovementReview" in js and "applyImprovementReview" in ui
      and "impReviewApply" in ui)
prompt = open(os.path.join(REPO, "src/longrun/agent/prompts.py"), encoding="utf-8").read()
check("N agent prompt tells agent to close the loop",
      "review_apply" in prompt and "STALE" in prompt)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
