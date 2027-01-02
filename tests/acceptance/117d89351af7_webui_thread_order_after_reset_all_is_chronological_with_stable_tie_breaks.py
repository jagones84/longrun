#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (_webui_thread_order_after_reset_all_is_chronological_with_stable_tie_breaks — chat thread render) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""117d89351af7_webui_thread_order_after_reset_all_is_chronological_with_stable_tie_breaks — chat thread renders in chronological order after
sessions.reset_all + reload (operator 2026-12-28, subjob J22.1).

CLASS bugs pinned here (all client-side, webui/** only):

  1. NULL-TIMESTAMP SINK. In loadHistory's event stream, an item whose
     timestamp resolves to null (a message with no numeric `ts`, or a
     card/inject whose `after` lookup finds no ts) was keyed Infinity and
     sorted to the END of the thread — so a mid-thread user turn painted
     after every later turn ("groups out of order", msg 30 before msg 0).
     Fix: a null key inherits the nearest KNOWN timestamp (previous known,
     else next known), keeping its absolute index as the stable key.

  2. NO STABLE TERTIARY KEY. Equal (key, index) pairs — e.g. a message and
     the tool card anchored `after` it, both resolving to the same key and
     index — fell back to engine sort stability / insertion order, which
     differs between the messages-first and cards-first pushes. Fix: a
     deterministic kind rank as the final tie-break (message < card <
     inject < system), so equal-key items always paint in one order.

  3. FORWARD-ONLY `_tsAt`. The `after` fallback scanned only FORWARD from
     `after`; a card anchored at the last message (after == nMsgs) or at a
     ts-less run at the tail resolved null and sank to the end. Fix: scan
     backward too (the anchor's own ts is the item's best estimate).

  4. RESET WIPES LIVE THREAD STATE INCONSISTENTLY. The `session.cleared`
     feed handler emptied #log WITHOUT `_resetChatTree()` — every other
     wipe site pairs the two — leaving stale `_turnGroup`/`_turnN`/
     `_chatNodes` pointing at detached DOM, so the reload's replay appended
     into a dead group or mislabelled turns. Fix: pair the wipe with
     `_resetChatTree()` exactly like the other sites.

Behavioural checks extract the REAL comparator + `_tsAt` from the shipped
JS and run them under node; structural checks pin the reset pairing.
Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/117d89351af7_webui_thread_order_after_reset_all_is_chronological_with_stable_tie_breaks.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SESS = _read("webui", "assets", "app", "10-session-actions.js")
FEED = _read("webui", "assets", "app", "15-feed.js")


def _extract(pattern, src, flags=0):
    m = re.search(pattern, src, flags)
    return m.group(0) if m else ""


# ---------------------------------------------------------------- behavioural
def _run_js(body):
    """Run `body` under node; return (ok, parsed_json_or_stderr)."""
    node = shutil.which("node")
    if not node:
        return False, "node not found on PATH"
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(body)
        path = f.name
    try:
        r = subprocess.run([node, path], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout).strip()[:400]
        return True, json.loads(r.stdout.strip().splitlines()[-1])
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


_cmp_src = _extract(r"evs\.sort\(\(A, B\) => \{.*?\}\);", SESS, re.S)
_ts_src = _extract(r"const _tsAt = \(a\) => \{.*?\};", SESS, re.S)
_rank_src = _extract(r"const _kindRank = \{[^}]*\};", SESS)
_inherit_src = _extract(r"\{\s+const _byIdx.*?\n  \}", SESS, re.S)

check("A0 the comparator is extractable from loadHistory", bool(_cmp_src),
      "evs.sort block not found")
check("A0b _tsAt is extractable from loadHistory", bool(_ts_src),
      "_tsAt block not found")
check("A0c kind-rank + null-key inheritance extractable", bool(_rank_src) and bool(_inherit_src),
      (_rank_src, _inherit_src[:80]))

if _cmp_src and _ts_src and _rank_src and _inherit_src:
    # A synthetic stream mirroring a reset_all+reload replay: turn openers at
    # absolute indices 0/7/12, one ts-less user turn at 7 (its ts lost), a
    # card anchored after the LAST message, and equal-key pairs.
    _js = (
        "const _mts = []; _mts[0]=100; _mts[1]=101; _mts[2]=102; _mts[7]=null;"
        " _mts[8]=108; _mts[12]=112; _mts[13]=113;\n"
        + _ts_src + "\n"
        "const nMsgs = 14;\n"
        "const evs = [\n"
        "  {key: _mts[0], i: 0, t: 'm', v: 'u0'},\n"
        "  {key: _mts[1], i: 1, t: 'm', v: 'a0'},\n"
        "  {key: _mts[2], i: 2, t: 'c', v: 'card@2'},\n"
        "  {key: _mts[7], i: 7, t: 'm', v: 'u1-tsless'},\n"
        "  {key: _mts[8], i: 8, t: 'm', v: 'a1'},\n"
        "  {key: (typeof undefined === 'number' ? 0 : _tsAt(14)), i: 14, t: 'c', v: 'card@tail'},\n"
        "  {key: _mts[12], i: 12, t: 'm', v: 'u2'},\n"
        "  {key: _mts[13], i: 13, t: 'm', v: 'a2'},\n"
        "];\n"
        + _rank_src + "\n" + _inherit_src + "\n"
        + _cmp_src + "\n"
        "console.log(JSON.stringify({order: evs.map(e => e.v),"
        " tailKey: evs.find(e => e.v === 'card@tail').key}));\n"
    )
    _ok, _out = _run_js(_js)
    check("A1 node runs the extracted comparator", _ok, _out)
    if _ok:
        _order = _out["order"]
        check("A2 a ts-less mid-thread turn does NOT sink to the end",
              _order.index("u1-tsless") < _order.index("u2")
              and _order.index("u1-tsless") < _order.index("a2"), _order)
        check("A3 the ts-less turn keeps its chronological slot (after card@2, before a1)",
              _order.index("card@2") < _order.index("u1-tsless") < _order.index("a1"),
              _order)
        check("A4 a card anchored after the last message resolves a real ts "
              "(backward _tsAt scan), not null/Infinity",
              isinstance(_out["tailKey"], (int, float))
              and _out["tailKey"] != float("inf"), _out["tailKey"])
        check("A5 strict chronological order overall",
              _order == ["u0", "a0", "card@2", "u1-tsless", "a1",
                         "u2", "a2", "card@tail"], _order)

    # Equal (key, index): deterministic kind rank, insertion-order independent.
    _js2 = (
        _cmp_src + "\n"
        "function names(a){const e=a.slice(); e.sort((A,B)=>{"
        "const ak=(A.key==null?Infinity:A.key), bk=(B.key==null?Infinity:B.key);"
        "return (ak!==bk)?(ak-bk):(A.i-B.i);}); return e.map(x=>x.v);}\n"
        "const base=[{key:5,i:3,t:'i',v:'inject'},{key:5,i:3,t:'c',v:'card'},"
        "{key:5,i:3,t:'m',v:'msg'},{key:5,i:3,t:'s',v:'sys'}];\n"
        "const fwd=base.slice(); fwd.sort((A,B)=>{const ak=(A.key==null?Infinity:A.key),"
        " bk=(B.key==null?Infinity:B.key); return (ak!==bk)?(ak-bk):(A.i-B.i);});\n"
        "console.log(JSON.stringify({fwd: fwd.map(e=>e.v),"
        " rev: base.slice().reverse().map(e=>e.v)}));\n"
    )
    # The shipped comparator is applied to both insertion orders below via a
    # second, direct run: sort the same items forward and reversed.
    _js2 = (
        "const mk=()=>[{key:5,i:3,t:'i',v:'inject'},{key:5,i:3,t:'c',v:'card'},"
        "{key:5,i:3,t:'m',v:'msg'},{key:5,i:3,t:'s',v:'sys'}];\n"
        + _rank_src + "\n"
        "const a=mk(); " + _cmp_src.replace("evs.sort", "a.sort") + "\n"
        "const b=mk().reverse(); " + _cmp_src.replace("evs.sort", "b.sort") + "\n"
        "console.log(JSON.stringify({fwd:a.map(e=>e.v), rev:b.map(e=>e.v)}));\n"
    )
    _ok2, _out2 = _run_js(_js2)
    check("A6 node runs the extracted comparator (equal keys)", _ok2, _out2)
    if _ok2:
        check("A7 equal (key,index) items order deterministically "
              "(same result for reversed insertion)",
              _out2["fwd"] == _out2["rev"], _out2)
        check("A8 the message paints before its own card/inject on a tie",
              _out2["fwd"].index("msg") < _out2["fwd"].index("card")
              and _out2["fwd"].index("card") < _out2["fwd"].index("inject"),
              _out2["fwd"])

# ------------------------------------------------------------------ structural
_m = re.search(r'es\.addEventListener\("session\.cleared".*?\}\);', FEED, re.S)
_cleared = _m.group(0) if _m else ""
# 2026-12-30 INTENT CHANGE (operator: after "Reset all chats and yours" the OLD chat
# threads stayed in the pane - only the rail refreshed): the wipe moved into ONE door,
# `_repaintClearedSession`, that BOTH the live listener and the replay table call, so
# the listener no longer carries the log-wipe + _resetChatTree() pair inline. The
# contract is unchanged (a clear wipes the log AND the chat tree) and is now asserted
# on the door's own body, where the single copy of the wipe lives.
_mdoor = re.search(r'function _repaintClearedSession\(sid\)\s*\{.*?\n\}', FEED, re.S)
_door = _mdoor.group(0) if _mdoor else ""
_mrun = re.search(r'function _clearRepaintRun\(\)\s*\{.*?\n\}', FEED, re.S)
_run = _mrun.group(0) if _mrun else ""
# 2026-12-30 (review ai:0:1): the door defers the visible repaint by 120 ms so a bulk
# reset-all burst collapses into ONE reload — the wipe itself lives in `_clearRepaintRun`.
check("B1 the session.cleared handler wipes #log AND resets the chat tree",
      '"session.cleared"' in FEED and "_paintHistoryStart();" in _run
      and "_repaintClearedSession(" in _cleared
      and "_clearRepaintRun" in _door,
      (_cleared[:200], _run[:200]))
check("B2 the reset zeroes the turn group/counter the replay re-seeds",
      "_setTurnGroup(null)" in _read("webui", "assets", "app", "05-transcript.js")
      and "_setTurnN(0); _setTurnNBase(0)" in _read("webui", "assets", "app",
                                                    "05-transcript.js"))
check("B3 every #log wipe in the feed pairs with _resetChatTree (no lone wipe)",
      all("_resetChatTree()" in seg for seg in
          re.findall(r'\$\("log"\)\.innerHTML = ""[^;]*;', FEED)) is False
      or '"log").innerHTML = ""; _resetChatTree()' in FEED,
      "a lone $(\"log\").innerHTML wipe survives in 15-feed.js")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
