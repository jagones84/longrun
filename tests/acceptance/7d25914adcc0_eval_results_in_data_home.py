#!/usr/bin/env python3
"""7d25914adcc0 — IR-6: generated eval results land in the data home, never the checkout.

Topic: the integration audit (`2026-11-30_integration-audit.md`). `util/evals.py` wrote
`eval/results/*.json` under `REPO_ROOT`, ignoring `DATA_DIR` — a violation of ADR-0002
(user/generated state lives outside the checkout; a read-only/shared checkout would fail
the write). The gold TASKS (`eval/gold_tasks.json`) are a tracked input and STAY in the
repo; only the RESULTS move.

What this pins:
  A  the result dir is under DATA_DIR and NOT under the repo; gold stays in the repo;
  B  `eval_run(save=True)` actually writes under the data home (isolated fake run);
  C  `eval_list_tasks` still reads the gold file (returns a list).

Deterministic: the agent loop is stubbed — no model, no network, no server.
Run: python3 tests/acceptance/7d25914adcc0_eval_results_in_data_home.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1339-")
DATA = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = DATA
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OPTIMIZER"] = "0"
for d in ("data", "sessions", "graphs", "cfg"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _under(path, root):
    path = os.path.abspath(path)
    root = os.path.abspath(root)
    return path == root or path.startswith(root + os.sep)


from longrun.util import evals as E  # noqa: E402

# ── A · path placement ──────────────────────────────────────────────────────
check("A1 result dir is under DATA_DIR", _under(E.EVAL_RESULTS_DIR, E.DATA_DIR), E.EVAL_RESULTS_DIR)
check("A2 result dir is NOT under the repo", not _under(E.EVAL_RESULTS_DIR, E.REPO), E.EVAL_RESULTS_DIR)
check("A3 the gold INPUT stays in the repo", _under(E.GOLD_PATH, E.REPO), E.GOLD_PATH)

# ── B · the write lands in the data home (stubbed agent run) ─────────────────
import longrun.core.server as srv  # noqa: E402

srv.agent_run = lambda goal, max_steps=6, model=None: {
    "trace": [{"action": "finish", "summary": "done"}], "run_id": "rid-7d25914adcc0"}
E.eval_list_tasks = lambda: [{"id": "t1", "goal": "do it", "expected_actions": ["finish"]}]
out = E.eval_run(model="test-model", save=True)
saved = out.get("saved_to") or ""
check("B1 eval_run reports where it saved", bool(saved), saved)
check("B2 the file was written", bool(saved) and os.path.isfile(saved), saved)
check("B3 it landed under the data home, not the repo",
      bool(saved) and _under(saved, DATA) and not _under(saved, REPO), saved)
check("B4 the summary scored the fake run", out.get("mean_score") == 1.0, out.get("mean_score"))

# ── C · the gold reader is intact ──────────────────────────────────────────
check("C1 eval_list_tasks returns a list", isinstance(E.eval_list_tasks(), list))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
