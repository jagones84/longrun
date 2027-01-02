#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a batched subagent item recalls an existing child and keeps its thread) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""c71d139d0ee8 — a batched subagent item recalls an existing child and keeps its thread

WHY (operator follow-up 2026-12-17): the SINGLE `subagent` action became
recallable (`subagent.resume` + `seed_history`), but a `batch` SUBAGENT item runs
as a Session-Job subjob (`session_jobs.run` -> `spawn_fn`), so a batched child was
still one-shot: a batch item could not name a prior child and continue its thread.

Contract pinned here:
  A. `session_jobs.create` stores a subjob's `subagent_id`/`recall` as `recall_id`
     (distinct from the `subagent_id` RESULT field).
  B. `session_jobs.run` routes a `recall_id` subjob through `resume_fn` (not
     `spawn_fn`), passing the id + the aim; a normal subjob still spawns.
  C. the recall subjob's card (`_sj_hook`) exposes `subagent_id` + `recalled`.

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/c71d139d0ee8_a_batched_subagent_item_recalls_an_existing_child_and_keeps_its_thread.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-c71d139d0ee8-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.environ["LONGRUN_SJ_DIR"] = os.path.join(TMP, "sj")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as _server  # noqa: E402,F401 — import order
from longrun.agent import session_jobs as SJ  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SID = "s_c71d139d0ee8"
SJ.delete(SID)

# ---- A. the recall id survives into the subjob row -------------------------
plan = SJ.create(SID, "recall batch", [
    {"label": "fresh", "action": "subagent", "aim": "TASK fresh"},
    {"label": "again", "action": "subagent", "aim": "TASK again",
     "subagent_id": "sub_prior001"}])
doc = SJ._load(SID)
rows = doc.get("subjobs") or {}
_row_again = next((s for s in rows.values() if s.get("label") == "again"), {})
_row_fresh = next((s for s in rows.values() if s.get("label") == "fresh"), {})
check("A1 a batch item's subagent_id is stored as recall_id",
      _row_again.get("recall_id") == "sub_prior001", _row_again.get("recall_id"))
check("A2 a fresh item has no recall_id",
      _row_fresh.get("recall_id") in (None, ""), _row_fresh.get("recall_id"))
check("A3 the RESULT field is still separate (None at create)",
      _row_again.get("subagent_id") is None, _row_again.get("subagent_id"))


# ---- B. run routes the recall subjob through resume_fn ---------------------
class Fake:
    def __init__(self):
        self.spawned = []      # goals spawned fresh
        self.resumed = []      # args for each resume
        self.by_id = {}

    def spawn(self, goal, parent_run_id=None, max_steps=4, model=None, depth=0,
              role=None, session=None, on_event=None, seed_history=None,
              worktree=None):
        # 2026-12-21: `session_jobs.run` forwards `worktree=` since 635e1cf2
        # (evo/autodebug-janitor-20261220); the double mirrors the real spawn
        # signature like `resume` below already did — without it a fresh item
        # raised TypeError and never spawned (B2/B4 red).
        tid = "sb_%d" % (len(self.by_id) + 1)
        self.spawned.append(goal)
        self.by_id[tid] = goal
        return {"subagent_id": tid, "run_id": "run_" + tid}

    def resume(self, sub_id, goal, parent_run_id=None, max_steps=None, model=None,
               on_event=None, depth=0, role=None, session=None, worktree=None):
        self.resumed.append((sub_id, goal))
        self.by_id[sub_id] = goal
        return {"subagent_id": sub_id, "run_id": "run_new_" + sub_id}

    def collect(self, sub_id, timeout=None):
        return {"ok": True, "summary": "out:%s" % str(self.by_id.get(sub_id, ""))[:40],
                "result": {"termination": "completed"}}


SJ.delete(SID)
plan = SJ.create(SID, "recall batch", [
    {"label": "fresh", "action": "subagent", "aim": "TASK fresh"},
    {"label": "again", "action": "subagent", "aim": "TASK again",
     "subagent_id": "sub_prior001"}])
hooks = []
w = Fake()
res = SJ.run(SID, plan["job"], hook=lambda k, s: hooks.append((k, s)),
             spawn_fn=w.spawn, collect_fn=w.collect, resume_fn=w.resume, cap=4)

check("B1 the recall subjob called resume_fn with the prior id + the aim",
      ("sub_prior001", "TASK again") in w.resumed, w.resumed)
check("B2 the fresh subjob still SPAWNED",
      any("TASK fresh" in g for g in w.spawned), w.spawned)
check("B3 a recall is NOT counted as a fresh spawn",
      not any("TASK again" in g for g in w.spawned), w.spawned)
check("B4 the SJ still finishes done",
      res.get("status") == "done", res.get("status"))

# ---- C. the card hook exposes the recall marker ----------------------------
_starts = [s for k, s in hooks if k == "start"]
_recall_start = next((s for s in _starts if s.get("label") == "again"), {})
check("C1 the recall subjob's start spec carries recall_id",
      _recall_start.get("recall_id") == "sub_prior001", _recall_start.get("recall_id"))


# ---- source contract: the chat hook reads recall_id -------------------------
with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
          encoding="utf-8") as _f:
    _agent_src = _f.read()
_i = _agent_src.find("def _apply_chat_batch(")
_seg = _agent_src[_i:] if _i >= 0 else ""
check("D1 the batch hook surfaces subagent_id/recalled from recall_id",
      '"subagent_id": spec.get("recall_id")' in _seg
      and '"recalled": bool(spec.get("recall_id"))' in _seg, "")
with open(os.path.join(REPO, "src", "longrun", "agent", "session_jobs.py"),
          encoding="utf-8") as _f:
    _sj_src = _f.read()
check("D2 session_jobs.run branches on recall_id via resume_fn",
      "resume_fn(" in _sj_src and "_recall = str(spec.get(\"recall_id\")" in _sj_src, "")

_bad = RESULTS.count(False)
print("\n%d/%d PASS" % (len(RESULTS) - _bad, len(RESULTS)))
sys.exit(1 if _bad else 0)
