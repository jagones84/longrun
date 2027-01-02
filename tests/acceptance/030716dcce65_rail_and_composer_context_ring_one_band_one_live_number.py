#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the LH rail's ctx ring IS the composer's ring: one band, one number.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""030716dcce65 — the LH rail's ctx ring IS the composer's ring: one band, one number.

Operator, 2026-12-08: *"compatction circle in the LH panel not aligned ... leaving the
session change the value why that? its not same code aligned with the in msg box circle
saturation"*.

Two measured defects, both read from the code (not guessed):
  A) COLOUR: the rail ring (`_ctxRingHtml`) coloured only `hot` (>= 70) and used `--acc`
     below it, while the composer ring (`_setCmpRing`) used three bands (ok < 50,
     warn < 70, hot >= 70). One chat, one percentage, two colours — orange in the left
     panel, green in the message box.
  B) NUMBER: the composer read `/api/context` LIVE, the rail row re-used the last BACKFILL
     snapshot. The same function at two different times, so the row changed value the
     moment focus left the chat (measured: 12.2% in the rail vs 12.8% live for one chat).
     A live read is now recorded as the row's snapshot for THAT file version.

Contract:
  A) ONE `_ctxLvl` threshold rule feeds the rail ring AND the composer ring;
  B) the rail CSS paints the same ok/warn/hot bands as the composer;
  C) the live percentage is bound to the session it was measured on;
  D) `stores.remember_ctx` stores a live reading for the CURRENT file version only,
     and `context_status` (the meter door) calls it.

Run: python3 tests/acceptance/030716dcce65_rail_and_composer_context_ring_one_band_one_live_number.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (the pins' usual view)."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def function_body(src, name):
    """The brace-balanced body of `function name(...) { ... }` (comments included)."""
    import re as _re
    m = _re.search(r"function\s+" + _re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    start, depth = m.end(), 1
    for pos in range(start, len(src)):
        if src[pos] == "{":
            depth += 1
        elif src[pos] == "}":
            depth -= 1
            if depth == 0:
                return src[start:pos]
    return ""


UI = _read_spa(REPO)

# ---- A. ONE band rule for both rings ---------------------------------------
_LVL = function_body(UI, "_ctxLvl")
check("A1 ONE _ctxLvl rule holds the three bands (ok < 50, warn < 70, hot >= 70)",
      'pct >= 70 ? "hot" : (pct >= 50 ? "warn" : "ok")' in _LVL, _LVL)
check("A2 the rail ring takes its class from _ctxLvl",
      "_ctxLvl(pct)" in function_body(UI, "_ctxRingHtml"))
check("A3 the composer ring takes its class from the SAME _ctxLvl",
      'const lvl = "lvl-" + _ctxLvl(p);' in function_body(UI, "_setCmpRing"))
check("A4 the old accent-until-70 rail class is gone",
      'pill meter\' + (pct >= 70 ? " hot" : "")' not in UI)

# ---- B. the rail paints the composer's bands -------------------------------
check("B1 the rail ring has the same three saturation colours as the composer",
      ".pill.meter.ok .mfill { stroke: var(--ok); }" in UI
      and ".pill.meter.warn .mfill { stroke: var(--warn); }" in UI
      and ".pill.meter.hot .mfill { stroke: var(--err); }" in UI)
check("B2 the percentage text follows the warn/hot bands too",
      ".pill.meter.warn b { color: var(--warn); }" in UI
      and ".pill.meter.hot b { color: var(--err); }" in UI)

# ---- C. the live number belongs to ONE session -----------------------------
_SET = function_body(UI, "_setCtxPct")
check("C1 the live percentage records the session it was measured on",
      "_ctxPctSid" in _SET and "sid || sessionId" in _SET)
check("C2 the active-row override requires that SAME session",
      "_ctxPctSid === s.id" in function_body(UI, "_ctxRingHtml"))
_LOADCTX = function_body(UI, "loadCtx")
check("C3 loadCtx passes the RAW percentage and the session it belongs to",
      "const pct = (c.pct != null ? c.pct : 0);" in _LOADCTX
      and "_setCtxPct(pct, sid);" in _LOADCTX)

# ---- D. a live read is the row's snapshot (server) ------------------------
TMP = tempfile.mkdtemp(prefix="sf-ringband-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — import order (agent cycle)
from longrun.memory import stores  # noqa: E402
from longrun.core import httpapi  # noqa: E402

SID = "ringband00001"


def stamp():
    st = os.stat(os.path.join(stores.SESSIONS_DIR, SID + ".json"))
    return (st.st_mtime_ns, st.st_size)


def row():
    return next((r for r in stores.list_sessions() if r.get("id") == SID), {})


stores.save_session({"id": SID, "title": "ring", "created": 1.0,
                     "messages": [{"role": "user", "content": "hi"}],
                     "ctx": {"tokens_used": 5000, "budget_tokens": 10000, "pct": 50.0}})
stores._ctx_backfill_request = lambda sid, st=None: None   # no worker in a unit test

_st = stores.session_stamp(SID)
check("D1 session_stamp is the SAME (mtime_ns, size) the rail compares",
      _st == stamp(), (_st, stamp()))

stores.remember_ctx(SID, {"available": True, "pct": 9.6, "tokens_used": 96,
                          "budget_tokens": 1000}, _st)
r = row()
check("D2 the live reading IS the rail row's number for this file version",
      (r.get("ctx_pct"), r.get("ctx_tokens"), r.get("ctx_budget")) == (9.6, 96, 1000), r)

doc = stores.load_session(SID)
doc["messages"].append({"role": "assistant", "content": "ok"})
stores.save_session(doc)
r2 = row()
check("D3 a reading for an OLDER file version is not served (focus never lies)",
      r2.get("ctx_pct") == 50.0, r2)

stores._CTX_BACKFILL.pop(SID, None)
stores.remember_ctx(SID, {"available": False}, stores.session_stamp(SID))
check("D4 an unavailable reading never writes a row",
      SID not in stores._CTX_BACKFILL and row().get("ctx_pct") == 50.0)

# the meter DOOR records its own reading (the wire from /api/context to the rail)
httpapi.context_usage = lambda session_id=None, **_kw: {
    "available": True, "session": session_id, "pct": 42.0,
    "tokens_used": 420, "budget_tokens": 1000}
httpapi._CTX_CACHE.clear()
httpapi._CTX_LOCKS.clear()
httpapi.context_status(SID, None)
r3 = row()
check("D5 context_status stores its live reading as the row's snapshot",
      (r3.get("ctx_pct"), r3.get("ctx_tokens"), r3.get("ctx_budget")) == (42.0, 420, 1000), r3)

print("---")
print("030716dcce65: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
