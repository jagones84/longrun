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

# ---- D: the per-session row cache (2026-12-08) ------------------------------
# The inbox asks "does this session have a document?" for EVERY session; docs.status()
# parses the whole session JSON. A content stamp (session mtime/size + the document
# file's mtime) means a poll re-reads only what changed — so the cost follows the
# RUNNING turns, not the stored sessions ("running sessions make switching heavy").
import json as _json  # noqa: E402
import time as _time  # noqa: E402

_SDIR = os.environ["LONGRUN_SESSIONS_DIR"]
os.makedirs(_SDIR, exist_ok=True)
_DOC_PATH = os.path.join(TMP, "the-plan.md")


def _write_doc(text="# plan\n"):
    with open(_DOC_PATH, "w", encoding="utf-8") as f:
        f.write(text)


def _write_sess(row):
    with open(os.path.join(_SDIR, row["id"] + ".json"), "w", encoding="utf-8") as f:
        _json.dump(row, f)


_write_doc()
_DOC_ROW = {"id": "sessdoc", "title": "Doc session", "workspace": TMP,
            "plan": {"status": "proposed",
                     "doc": {"kind": "plan", "title": "T", "path": _DOC_PATH,
                             "rel_path": "the-plan.md", "ts": 123}}}
_write_sess(_DOC_ROW)
_DOC_SESSIONS = [{"id": "sessdoc", "title": "Doc session"}]
approvals._DOC_ROWS.clear()

_N = {"n": 0}
_real_status2 = docs.status


def _counting_status2(sid):
    _N["n"] += 1
    return _real_status2(sid)


docs.status = _counting_status2
_rows1 = approvals._document_records(None, _DOC_SESSIONS)
_c1 = _N["n"]
_rows2 = approvals._document_records(None, _DOC_SESSIONS)
_c2 = _N["n"] - _c1
check("D1 the first scan reads the session once", _c1 == 1, _c1)
check("D2 an unchanged store is NOT re-read (stamp cache)", _c2 == 0, _c2)
check("D3 the cache hit carries the same row", _rows1 == _rows2 and len(_rows1) == 1, _rows1)

_before = _N["n"]
_time.sleep(0.02)
_write_sess(dict(_DOC_ROW, title="Doc session v2"))
_DOC_SESSIONS_V2 = [{"id": "sessdoc", "title": "Doc session v2"}]
_rows3 = approvals._document_records(None, _DOC_SESSIONS_V2)
_c3 = _N["n"] - _before
check("D4 a changed session file is re-read exactly once", _c3 == 1, _c3)
check("D5 the re-read carries the fresh row",
      bool(_rows3) and _rows3[0]["session_title"] == "Doc session v2", _rows3)

_before = _N["n"]
_time.sleep(0.02)
_write_doc("# plan v2\n")
approvals._document_records(None, _DOC_SESSIONS_V2)
check("D6 a changed DOCUMENT file also invalidates the row", _N["n"] - _before == 1)

os.remove(_DOC_PATH)
_rows4 = approvals._document_records(None, _DOC_SESSIONS_V2)
check("D7 a vanished document flips the row to blocked (stale)",
      bool(_rows4) and _rows4[0]["blocked_reason"] != "", _rows4)
docs.status = _real_status2

# ---- E: docs.status parses the session ONCE --------------------------------
_load = {"n": 0}
_real_load = stores.load_session


def _counting_load(sid):
    _load["n"] += 1
    return _real_load(sid)


stores.load_session = _counting_load
try:
    docs.status("sessdoc")
finally:
    stores.load_session = _real_load
check("E1 docs.status parses the session ONCE, not twice", _load["n"] == 1, _load)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
