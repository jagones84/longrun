#!/usr/bin/env python3
"""5b5d39201a4c — the diff of one edit resolves the exact recorded absolute worktree path.

MEASURED (operator, 2026-12-13): a chat `Edited <file> +30 −0` card opened the diff
panel with NO diff at all ("+0 −0", every row `ctx`). The edit had happened in an
evolution WORKTREE, so the journal entry's path was the ABSOLUTE worktree path while
the card passed the model's SHORT `src/longrun/agent/agent.py`. The API resolved the
short path by a tail match and rebuilt a context-only diff of the wrong entry:
GET /api/edits/diff?session=architect&path=src/longrun/agent/agent.py
  -> add:0 del:0, every row ctx.

Pins: the EXACT recorded absolute path (the one the card now passes) resolves to
THAT entry through the REAL handler, with add/del > 0 AND rows that contain the
change (`_counts` on the entry's own numbers, `rows` never all-context for a real
edit). Also the per-edit (`ts`) view.

Deterministic, offline: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/5b5d39201a4c_the_diff_of_one_edit_resolves_the_exact_recorded_absolute_worktree_path_and_shows_its_hunks.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v-lot-diff-a-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import edits          # noqa: E402
from longrun.core import api_v02          # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


KEY = "lot-a"
# The journal key the entry by the RESOLVED path — an ABSOLUTE worktree path.
WT = "/tmp/x/.config/superpowers/worktrees/longrun/evo-y/src/longrun/agent/agent.py"
before = "line 1\nOLD VALUE\nline 3\n"
after = "line 1\nNEW VALUE\nline 3\nan inserted line\n"

r = edits.record(KEY, WT, before, after, "modified")
check("record stored a real change on the absolute worktree path",
      r.get("ok") is True and r.get("add") == 2 and r.get("del") == 1, r)

# (A) the EXACT recorded path drives the REAL handler.
d = api_v02.edits_diff({"session": KEY, "path": WT})
check("A1 the handler resolves the exact absolute worktree path (no error)",
      not d.get("error") and d.get("path") == WT, d.get("error"))
check("A2 its add/del are the entry's, not recomputed to 0",
      (d.get("add") or 0) > 0 and (d.get("del") or 0) > 0, d)
check("A3 its rows carry the change (>=1 non-ctx row)",
      any(x.get("t") != "ctx" for x in (d.get("rows") or [])), (d.get("rows") or [])[:4])

# (B) the card's own (ts) view — one edit — resolves too.
d2 = api_v02.edits_diff({"session": KEY, "path": WT, "ts": r["ts"]})
check("B1 the per-edit (ts) view resolves the exact path",
      not d2.get("error") and d2.get("scope") == "edit", d2.get("error"))
check("B2 it shows this edit's counts and hunks",
      (d2.get("add") or 0) == 2 and (d2.get("del") or 0) == 1
      and any(x.get("t") != "ctx" for x in (d2.get("rows") or [])), d2)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
