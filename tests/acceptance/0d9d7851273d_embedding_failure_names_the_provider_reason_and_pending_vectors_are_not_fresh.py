#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (embedding failure names the provider reason and pending vectors are not fresh) — pins wording/structure/call-shape in memory; drift reddens it with the behaviour intact
"""0d9d7851273d — embedding failure names the provider reason and pending vectors are not fresh

WHY (measured 2026-12-09, live panel): the workspace had 7,989 chunks, 3,179
vectors, 4,810 pending, and the panel said both "✓ no re-index needed" (files
unchanged) and "Embedding incomplete: 0 of 4810" with NO reason. `embed._post`
swallowed every provider failure into `return None`, so the index could not name
the 403/key limit; freshness answered FILES only, never PENDING VECTORS.

Run: python3 tests/acceptance/0d9d7851273d_embedding_failure_names_the_provider_reason_and_pending_vectors_are_not_fresh.py
"""
import os
import shutil
import sys
import tempfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
_tmp = tempfile.mkdtemp(prefix="idx-reason-")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "CODEBASE_DIR"):
    _p = os.path.join(_tmp, _key.lower())
    os.makedirs(_p, exist_ok=True)
    os.environ["LONGRUN_" + _key] = _p
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")

from longrun.memory import codeindex  # noqa: E402
from longrun.model import embed  # noqa: E402

_ws = os.path.join(_tmp, "ws")
os.makedirs(_ws, exist_ok=True)
with open(os.path.join(_ws, "a.py"), "w", encoding="utf-8") as f:
    f.write("def hello():\n    return 1\n" * 20)

REASON = "HTTP 403: Key limit exceeded (total limit)"
with mock.patch.object(codeindex._cfg, "load_config", lambda: {}), \
        mock.patch.object(codeindex._cfg, "embed_model", lambda: "openrouter:google/gemini-embedding-001"), \
        mock.patch.object(codeindex, "_embed_chunks", lambda *a, **k: 0), \
        mock.patch.object(embed, "last_error", lambda: REASON):
    res = codeindex.build(_ws)

check("A1 a build that embedded nothing records an incomplete index",
      "Embedding incomplete" in (res.get("embed_error") or ""), res.get("embed_error"))
check("A2 the incomplete line carries the PROVIDER's reason",
      "HTTP 403" in (res.get("embed_error") or "")
      and "Key limit exceeded" in (res.get("embed_error") or ""), res.get("embed_error"))
check("A3 the vectors already embedded are kept (not zeroed by the failure)",
      int(res.get("embedded") or 0) == 0 and int(res.get("chunks") or 0) > 0, res)

ui = open(os.path.join(REPO, "webui", "assets", "app", "18-inspector.js"),
          encoding="utf-8").read()
check("B1 the panel computes what is still PENDING",
      "const pending = Math.max(0, chunks - embedded);" in ui)
_branch = ui.find("} else if (pending > 0) {")
_lie = ui.find("\\u2713 no re-index needed")
check("B2 pending vectors are reported BEFORE the no-reindex claim",
      0 <= _branch < _lie, (_branch, _lie))
check("B3 the pending line is an alert, not a green check",
      "the auto pass retries" in ui and "cb-stale" in ui[_branch:_lie])

auto = open(os.path.join(REPO, "src", "longrun", "memory", "autoidx.py"),
            encoding="utf-8").read()
check("C1 a failed embedding pass backs off instead of hammering every 10 s",
      'if (res or {}).get("embed_error"):' in auto and "interval = _poll_max_s()" in auto)

shutil.rmtree(_tmp, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
