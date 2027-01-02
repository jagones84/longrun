#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the sessions endpoint paginates by cursor when `limit` is) — pins wording/structure/call-shape in core, memory, src/longrun/core; drift reddens it with the behaviour intact
"""67c688291bd0 — the sessions endpoint paginates by cursor when `limit` is
requested, else serves the full list unchanged, and the persisted metadata
index is loaded ONCE per process.

WHY: `/api/sessions` on a large store builds the row list from the persisted
metadata index (`data/sessions_index.json`, loaded once into `_SESSION_INDEX`)
and, WITHOUT a `limit`, serialises EVERY row (measured 2026-12-26 on a scratch
3 003-session store: 0.24–0.40 s, 2.37 MB payload). An explicit `?limit` walks
the SAME order in bounded pages and learns the total + the next cursor
(measured: 39 KB payload) — the operator's lever for a huge collection. Before
the index, every list re-read the store; the index is the ONE durable read
model and must not be re-parsed per call.

Contract:
  A  `_sessions_page(rows, qs)` is None when no positive `limit` is given
     (the caller serves the full list, byte-identical to before)
  B  with `limit` it returns {sessions: <page>, total, next_cursor}; the page
     follows the given order and `next_cursor` is the last row id of a FULL
     page, None on a short (last) page
  C  `after` is the previous page's last id: the next page starts right after
     it; an `after` that is not in the list starts from the head (no crash)
  D  the /api/sessions handler calls `_sessions_page` and returns its page
     when present, else the full `{"sessions": rows}` — one wiring, no fork
  E  the metadata index is cached in `_SESSION_INDEX` (parsed once) and its
     path is `data/sessions_index.json`

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/67c688291bd0_*.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.core import httpapi as H    # noqa: E402
from longrun.memory import stores as ST  # noqa: E402

HTTP = _read("src", "longrun", "core", "httpapi.py")
STORES = _read("src", "longrun", "memory", "stores.py")

_ROWS = [{"id": "s%02d" % i, "title": "t%02d" % i} for i in range(10)]


def _walk(rows, size=3):
    """Every page via `after`, exactly as a client walks the cursor."""
    pages, after = [], None
    for _ in range(100):
        qs = {"limit": str(size)}
        if after is not None:
            qs["after"] = after
        p = H._sessions_page(rows, qs)
        pages.append(p["sessions"])
        if not p["next_cursor"]:
            break
        after = p["next_cursor"]
    return pages

# ---- A) no limit -> None -----------------------------------------------------
check("A1 no limit returns None (the caller serves the full list)",
      H._sessions_page(_ROWS, {}) is None)
check("A2 a non-positive limit is treated as 'no page'",
      H._sessions_page(_ROWS, {"limit": "0"}) is None
      and H._sessions_page(_ROWS, {"limit": "-3"}) is None
      and H._sessions_page(_ROWS, {"limit": "abc"}) is None)

# ---- B) a page + total + next_cursor -----------------------------------------
_p1 = H._sessions_page(_ROWS, {"limit": "3"})
check("B1 a bounded page keeps the given order",
      isinstance(_p1, dict) and [r["id"] for r in _p1["sessions"]] == ["s00", "s01", "s02"], _p1)
check("B2 the total is the WHOLE collection size", _p1.get("total") == 10, _p1.get("total"))
check("B3 next_cursor is the last row id of a FULL page",
      _p1.get("next_cursor") == "s02", _p1.get("next_cursor"))

# ---- C) after = the previous page's last id ----------------------------------
_p2 = H._sessions_page(_ROWS, {"limit": "3", "after": "s02"})
check("C1 the next page starts right after `after`",
      [r["id"] for r in _p2["sessions"]] == ["s03", "s04", "s05"], _p2)
check("C2 a short (last) page has next_cursor None",
      H._sessions_page(_ROWS, {"limit": "5", "after": "s05"}).get("next_cursor") is None)
check("C3 an `after` not in the list starts from the head (no crash)",
      [r["id"] for r in H._sessions_page(_ROWS, {"limit": "2", "after": "nope"})["sessions"]]
      == ["s00", "s01"])
check("C4 walking every page yields each row exactly once and in order",
      [r["id"] for p in _walk(_ROWS) for r in p] == [r["id"] for r in _ROWS])

# ---- D) one wiring in the handler --------------------------------------------
check("D1 the handler calls _sessions_page(rows, qs)",
      "_page = _sessions_page(_rows, qs)" in HTTP)
check("D2 a page is returned when present, else the full list",
      "if _page is not None:" in HTTP and 'self._send(200, _page)' in HTTP
      and 'self._send(200, {"sessions": _rows})' in HTTP)
check("D3 the endpoint declares the cursor contract (limit/after)",
      "cursor pagination for /api/sessions" in HTTP and '"next_cursor"' in HTTP)

# ---- E) the metadata index is loaded ONCE ------------------------------------
check("E1 the index lives at data/sessions_index.json",
      'sessions_index.json' in STORES)
check("E2 the index is cached (parsed once, reused)",
      "_SESSION_INDEX = None" in STORES
      and "if _SESSION_INDEX is not None:" in STORES
      and "return _SESSION_INDEX" in STORES)
check("E3 the persist guard exists (dirty threshold + min gap)",
      "_SESSION_INDEX_DIRTY" in STORES and "_SESSION_INDEX_PERSIST_MIN_GAP" in STORES)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
