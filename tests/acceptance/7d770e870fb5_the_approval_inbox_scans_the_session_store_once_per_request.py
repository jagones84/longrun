#!/usr/bin/env python3
"""7d770e870fb5 — the approval inbox scans the session store once per request

WHY: measured 2026-12-08 on the live DGX (131 sessions). `GET /api/approvals` called
`approvals.list_unified` AND `approvals.stats_unified` back to back, and EACH walked the
whole session store twice (`_session_titles` + `docs.status` per session): 610 ms per
poll, on an endpoint the WebUI refreshes on every session switch. `unified_bundle`
answers rows and stats from ONE scan; the two public readers delegate to it.

Pins: (a) one session scan and one `docs.status` per session per request, (b) the two
public readers still return exactly what the bundle computes, (c) the HTTP handler uses
the single bundle instead of the two-call pair.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/7d770e870fb5_the_approval_inbox_scans_the_session_store_once_per_request.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-approvals-onescan-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data",
    "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_DB": "events.db",
    "LONGRUN_SESSIONS_DIR": "sessions",
    "LONGRUN_GRAPH_DIR": "graphs",
    "LONGRUN_EDITS_DIR": "edits",
    "LONGRUN_RUNS_DIR": "runs",
    "LONGRUN_ROLES_DIR": "roles",
    "LONGRUN_COSTS_DIR": "costs",
    "LONGRUN_THREADS_DIR": "threads",
    "LONGRUN_APPROVALS": "approvals.json",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores  # noqa: E402
from longrun.plan import docs  # noqa: E402
from longrun.tools import approvals  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SESSIONS = [{"id": "sess%d" % i, "title": "Session %d" % i} for i in range(6)]
COUNTS = {"scan": 0, "status": 0}
_real_ls, _real_status = stores.list_sessions, docs.status


def _counting_ls():
    COUNTS["scan"] += 1
    return list(SESSIONS)


def _counting_status(sid):
    COUNTS["status"] += 1
    return {}


def _reset():
    COUNTS["scan"] = COUNTS["status"] = 0


# ---- A: the static contract ------------------------------------------------
_APPR = open(os.path.join(REPO, "src/longrun/tools/approvals.py"), encoding="utf-8").read()
check("A1 one bundle owns the scan", "def unified_bundle(status=None, limit=100):" in _APPR)
check("A2 the inbox reader delegates to it",
      "return unified_bundle(status, limit)[0]" in _APPR)
check("A3 the stats reader delegates to it",
      "return unified_bundle(None, 100000)[1]" in _APPR)

_APIV = open(os.path.join(REPO, "src/longrun/core/api_v02.py"), encoding="utf-8").read()
_seg = _APIV[_APIV.find('if path == "/api/approvals":'):]
_seg = _seg[:_seg.find('if path.startswith("/api/approvals/")')]
check("A4 the handler answers rows+stats from ONE bundle",
      "approvals.unified_bundle(" in _seg and "stats_unified()" not in _seg)

# ---- B: one scan, one status read per session -----------------------------
stores.list_sessions = _counting_ls
docs.status = _counting_status
_reset()
rows, st = approvals.unified_bundle("pending")
check("B1 ONE session-store scan per request", COUNTS["scan"] == 1, COUNTS)
check("B2 docs.status once per session, never twice",
      COUNTS["status"] == len(SESSIONS), COUNTS)
check("B3 the bundle still returns rows and stats", isinstance(rows, list) and isinstance(st, dict))

_reset()
approvals.list_unified("pending")
check("B4 list_unified alone is still one scan", COUNTS["scan"] == 1, COUNTS)

_reset()
approvals.stats_unified()
check("B5 stats_unified alone is still one scan", COUNTS["scan"] == 1, COUNTS)

# ---- C: the readers agree with the bundle ---------------------------------
stores.list_sessions, docs.status = _real_ls, _real_status
_rows, _st = approvals.unified_bundle("pending")
check("C1 list_unified returns the bundle's rows", approvals.list_unified("pending") == _rows)
check("C2 stats_unified returns the bundle's stats", approvals.stats_unified() == _st)
check("C3 pending_total is the sum of its three parts",
      _st["pending_total"] == (_st["pending"] + _st["improvement_pending"]
                               + _st["documents_pending"]), _st)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
