#!/usr/bin/env python3
# PIN-LANE: quarantine (enumeration-ratchet) — store-dir classification registry: a new *_DIR reddens it until classified (run 2027-01-01_030636Z)
"""0dc02b97af8a — the store-coverage RATCHET: a new store dir cannot appear unclassified.

The store deny (9735e7aaa98b→5318167158cb) is a hand-maintained enumeration, and by the time it
was complete it had missed FOURTEEN stores across twelve commits — every miss was
a store that already existed. A missing store is a real security hole (the
Nucleous write gate does not reach outside the repo, so the whole data home was
open to a raw `fs.write`/`fs.edit`/shell/`python.run`).

This pins the store surface so the next new store cannot be forgotten:
  * every `*_DIR` path constant in `util.paths` must be CLASSIFIED — either
    GUARDED (proved by `matrix_guard._is_store` / `is_nucleous_path`) or OPEN by
    an explicit allowlist that names WHY it is safe; and
  * the SET of `*_DIR` names is pinned, so adding a store dir FAILS here until it
    is classified.

Deterministic: temp data dir, no model, server or network.
Run: python3 tests/acceptance/0dc02b97af8a_store_coverage_ratchet.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1445-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import paths                # noqa: E402
from longrun.tools import matrix_guard as MG  # noqa: E402

#: A store dir that MUST be guarded (in `_store_targets()` or the Nucleous).
GUARDED = {
    "SESSIONS_DIR", "THREADS_DIR", "KNOWLEDGE_DIR",
    "PROPOSALS_DIR", "IMPROVEMENT_DIR", "GOALS_DIR",
    "WEBUI_DIR",
}
#: A store dir deliberately LEFT open, with the reason it is safe.
OPEN = {
    "HOME_DIR": "the container home; its record children are guarded individually",
    "DATA_DIR": "the container data home; its record children are guarded individually",
    "TARGET_DATA_DIR": "the resolved data home (same as DATA_DIR)",
    "WORKSPACES_DIR": "the agent's own workspaces (its legitimate output)",
    "MATRIX_SRC_DIR": "the Matrix zone (agent-owned by design, its own repo)",
    "MATRIX_DOT_DIR": "the Matrix runtime dir (agent-owned by design)",
    "MEMORY_DIR": "the agent's own memory content (its screen is report-only)",
    "MESSAGES_DIR": "the inbox idempotency map (no authority record)",
    "PROJECTS_DIR": "the rules-state MIRROR (the prompt reads the workspace copy)",
    "CODEBASE_DIR": "the regenerable per-workspace code index",
    "EMBEDDING_DIR": "holds only costs.db, which is denied (5318167158cb)",
    "ROLES_DIR": "the per-session role prompt (app-written in-process)",
    # 2027-01-01: the REMAINS-loop round counter (plan/remains_loop.py:177
    # writes <sid>.json; stores.py:290 declares it in the store table). A
    # per-session COUNTER, no authority record and no prompt text — the loop
    # reads it to bound re-entering the goal; an agent writing it can only
    # shorten its own loop, never widen an authority.
    "REMAINS_DIR": "the REMAINS-loop round counter (per-session integer)",
}

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ACTUAL = sorted(k for k in vars(paths)
                if k.endswith("_DIR") and k.isupper() and isinstance(getattr(paths, k), str))

# A. the set is pinned — a NEW store dir fails here until it is classified.
_unclassified = sorted(set(ACTUAL) - set(GUARDED) - set(OPEN))
check("A no NEW store dir appeared unclassified", _unclassified == [], _unclassified)
_stale = sorted((set(GUARDED) | set(OPEN)) - set(ACTUAL))
check("A2 the registry names no removed dir", _stale == [], _stale)

# B. every GUARDED dir is really guarded.
for k in sorted(GUARDED):
    p = getattr(paths, k, "")
    ok = bool(p) and (MG._is_store(p) or MG.is_nucleous_path(p))
    check("B %s is guarded" % k, ok,
          "store=%s nucleous=%s" % (MG._is_store(p), MG.is_nucleous_path(p)))

# C. every OPEN dir states a reason (the allowlist is the classification).
_short = sorted(k for k, why in OPEN.items() if len(str(why)) < 20)
check("C every OPEN dir carries a reason", _short == [], _short)

# D. the four 3c5f3c1434d2/5318167158cb record dirs are guarded (the ratchet covers them).
for k in ("GOALS_DIR", "KNOWLEDGE_DIR", "SESSIONS_DIR", "THREADS_DIR"):
    check("D %s guarded" % k, MG._is_store(getattr(paths, k)))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
