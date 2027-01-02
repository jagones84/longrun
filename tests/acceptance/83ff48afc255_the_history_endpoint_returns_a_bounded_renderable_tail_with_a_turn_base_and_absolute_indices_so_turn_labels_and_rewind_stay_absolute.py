#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`GET /api/history?limit=N` returns a bounded TAIL of the) — pins wording/structure/call-shape in core, src/longrun/core; drift reddens it with the behaviour intact
"""83ff48afc255 — `GET /api/history?limit=N` returns a bounded TAIL of the
RENDERABLE transcript (internal rows dropped), stamps every row with its
ABSOLUTE index, keeps cards/injects absolute and reports `turn_base`, so the
WebUI's Turn.N labels and per-turn rewind stay ABSOLUTE on a windowed load.

WHY: the transcript load fetched the WHOLE session doc. Measured 2026-12-28 on
the longest local session (`ed002625fb17.json`, 574 612 bytes): 98 messages of
which 72 were `internal` (158 623 bytes, 28 % of the 564 820-byte serialised
payload) the renderer skips outright (`10-session-actions.js` `if (m.internal)
return;`), plus the tool cards / injects of turns already scrolled away. None of
it is needed for the first paint. `?limit=N` keeps the last N renderable rows,
snapped back to a turn opener, and drops the cards/injects that belong to the
discarded turns; with `limit` >= the renderable count it still DROPS the
internal rows, so the saving is real on day one (564 820 -> 410 599 bytes) with
zero visible change. A window MUST NOT relabel the transcript: turn groups are
numbered by the client's per-load counter (`_turnN`) and rewound by DOM index,
so the server hands back `turn_base` (turn groups before the window) and each
message's `index`; the renderer seeds the counter and keys the event stream on
the ABSOLUTE index.

Contract:
  A  default route (no / non-positive / malformed `limit`) returns the session
     UNTOUCHED — CLI (`forge.py sessions history|use|card`) and Orbit, which
     share the endpoint, are unaffected
  B  `limit>0` returns the last N renderable messages, snapped back to a turn
     opener (a non-internal `user` message)
  C  every returned message carries its ABSOLUTE `index`; `internal` rows are
     gone; `tool_cards[].after` / `injects[].after` stay ABSOLUTE (never
     rebased) and only the ones at/after `offset` survive
  D  `total` is the session's FULL message count; `has_more` says a renderable
     row lies before the window; `turn_base` counts the turn openers before it
  E  the route wires `_int_arg(qs, "limit", 0)` + `_history_window(sess, limit)`
     on `limit>0`, else returns `sess`
  F  the WebUI: fetch keeps the `"/api/history?session="` literal with `&limit=`;
     `_turnNBase` exists and is seeded from `turn_base`; `applyThreadTitles` and
     `rewindTurnGroup` offset by it; the event stream keys on the ABSOLUTE index;
     a `has_more` affordance brings the hidden turns back

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/83ff48afc255_*.py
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

HTTP = _read("src", "longrun", "core", "httpapi.py")
CHAT = _read("webui", "assets", "app", "02-chat-todos.js")
SESS = _read("webui", "assets", "app", "10-session-actions.js")
TRAN = _read("webui", "assets", "app", "05-transcript.js")
CSS = _read("webui", "assets", "css", "app.css") if os.path.exists(
    os.path.join(REPO, "webui", "assets", "css", "app.css")) else _read(
    "webui", "assets", "app.css")

# A synthetic transcript: turn 1 opens at 0, turn 2 at 4, turn 3 at 7; index 3 is
# an INTERNAL user message (a mid-turn flush) and must not count as a turn opener.
_SESS = {
    "id": "synthetic",
    "messages": [
        {"role": "user", "ts": 1, "content": "u0"},            # 0 opener
        {"role": "assistant", "ts": 2, "content": "a0", "internal": True},
        {"role": "assistant", "ts": 3, "content": "a1"},        # 2
        {"role": "user", "ts": 4, "content": "steer", "internal": True},
        {"role": "user", "ts": 5, "content": "u1"},            # 4 opener
        {"role": "assistant", "ts": 6, "content": "a2", "internal": True},
        {"role": "assistant", "ts": 7, "content": "a3"},        # 6
        {"role": "user", "ts": 8, "content": "u2"},            # 7 opener
        {"role": "assistant", "ts": 9, "content": "a4"},        # 8
    ],
    "tool_cards": [{"after": 1, "tool": "t1"}, {"after": 5, "tool": "t2"},
                   {"after": 7, "tool": "t3"}, {"after": None, "tool": "tip"}],
    "injects": [{"after": 0, "kind": "inject", "text": "i0"},
                {"after": 6, "kind": "inject", "text": "i1"}],
}
_VIS = [0, 2, 4, 6, 7, 8]     # renderable absolute indices


def _win(limit):
    return H._history_window(_SESS, limit)


# ---- A) default route untouched ----------------------------------------------
check("A1 _int_arg falls back on malformed / missing (no raise)",
      H._int_arg({}, "limit", 0) == 0
      and H._int_arg({"limit": "abc"}, "limit", 0) == 0
      and H._int_arg({"limit": "-5"}, "limit", 0) == -5)
check("A2 the route honours limit only when POSITIVE, else returns sess",
      'limit = _int_arg(qs, "limit", 0)' in HTTP
      and "if limit > 0:" in HTTP
      and "_history_window(sess, limit)" in HTTP
      and "return self._send(200, sess)" in HTTP)

# ---- B) tail window snapped to a turn opener ---------------------------------
_w = _win(3)
check("B1 the window starts at a turn opener (snapped back)",
      _w["offset"] == 4 and [m["index"] for m in _w["messages"]] == [4, 6, 7, 8], _w["offset"])
check("B2 limit >= renderable count keeps them ALL and still drops internal",
      [m["index"] for m in _win(100)["messages"]] == _VIS)

# ---- C) absolute indices, no internal, absolute cards/injects -----------------
check("C1 every row carries its ABSOLUTE index",
      [m["index"] for m in _win(100)["messages"]] == _VIS
      and all(isinstance(m["index"], int) for m in _w["messages"]))
check("C2 no `internal` row survives any window",
      all(not m.get("internal") for m in _win(100)["messages"])
      and all(not m.get("internal") for m in _w["messages"]))
check("C3 cards survive only at/after offset; `after` stays ABSOLUTE",
      [c["after"] for c in _w["tool_cards"]] == [5, 7, None]
      and [c["after"] for c in _win(100)["tool_cards"]] == [1, 5, 7, None])
check("C4 injects survive only at/after offset; `after` stays ABSOLUTE",
      [r["after"] for r in _w["injects"]] == [6]
      and [r["after"] for r in _win(100)["injects"]] == [0, 6])

# ---- D) total / has_more / turn_base -----------------------------------------
check("D1 total is the FULL message count",
      _w["total"] == len(_SESS["messages"]) == _win(100)["total"] == 9)
check("D2 has_more tells whether a renderable row precedes the window",
      _w["has_more"] is True and _win(100)["has_more"] is False)
check("D3 turn_base counts the turn openers BEFORE the window",
      _w["turn_base"] == 1 and _win(100)["turn_base"] == 0)
_w1 = _win(1)
check("D4 a one-message window still snaps back to its turn opener",
      _w1["offset"] == 7 and [m["index"] for m in _w1["messages"]] == [7, 8]
      and _w1["turn_base"] == 2 and _w1["has_more"] is True)

# ---- E) the route wiring (one path, no fork) ---------------------------------
check("E1 the window helper documents the parity invariants",
      "_history_window" in HTTP and "turn_base" in HTTP
      and "ABSOLUTE `index`" in HTTP)

# ---- F) the WebUI honours the window -----------------------------------------
check("F1 the fetch keeps the literal and adds &limit=",
      '"/api/history?session="' in SESS
      and '+ "&limit=" + _historyLimit' in SESS)
check("F2 the turn base exists and is seeded from turn_base",
      "_turnNBase" in CHAT and "function _setTurnNBase" in CHAT
      and "_setTurnNBase(s.turn_base || 0)" in SESS
      and "_setTurnN(s.turn_base || 0)" in SESS)
check("F3 applyThreadTitles and rewindTurnGroup offset by the base",
      "_turnNBase + i + 1" in CHAT
      and "_threadGroups[i + _turnNBase]" in CHAT
      and "turnLedger[i + _turnNBase]" in CHAT
      and "[n - 1 - _turnNBase]" in CHAT)
check("F4 the reset zeroes the base with the counter",
      "_setTurnN(0); _setTurnNBase(0)" in TRAN)
check("F5 the event stream keys on the ABSOLUTE index, not the array position",
      'const _abs = (m, i) => (typeof m.index === "number" ? m.index : i);' in SESS
      and "typeof s.total === \"number\" ? s.total" in SESS)
check("F6 a `has_more` affordance offers the hidden turns back",
      "s.has_more" in SESS and "loadOlderHistory" in SESS
      and ".tgroup-more" in CSS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
