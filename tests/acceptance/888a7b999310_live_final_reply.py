#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the session shows EVERYTHING that happens, live (not only after a reload).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""888a7b999310 — the session shows EVERYTHING that happens, live (not only after a reload).

Operator, 2026-11-11: *"in sessione devo vedere tutto quello che succede, non è che le
cose compaiono"*. The transcript was faithful; the LIVE chat was not. The streamed
`chat.delta`s carry the model's own words, while the reply that gets PERSISTED is
sometimes synthesised after the stream ends: a `human.ask` stop, a goal stopped
incomplete, a JSON action replaced by a summary, an empty turn. The WebUI does not
reload the chat on `done`, so those texts existed only in the session, and appeared
in the chat only after a manual reload.

Now `chat.final` carries the stored reply; the client replaces the open answer's text
with it (or appends a bubble when the turn produced no answer at all), and the HITL
card stays the one owner of its stop.

Locks:
  A  the canonical reply is announced from ONE place, after the message is stored;
  B  the event carries the session, the text and the HITL flag (so the card is not
     duplicated), and a failing sink never breaks the turn;
  C  a re-attached stream replays it (`_ATTACH_KINDS`);
  D  the client applies it once: in place, deduped, and only one stream owns the
     bubble; the feed handles a turn this tab does not stream.

Deterministic: a collector sink, source pins, no server, no model, no network.
Run: python3 tests/acceptance/888a7b999310_live_final_reply.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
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


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

TMP = tempfile.mkdtemp(prefix="sf-v961-")
for _k in ("DATA_DIR", "SESSIONS_DIR", "GRAPH_DIR", "CONFIG_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401  (import order: agent needs it)
from longrun.agent import agent as A  # noqa: E402

results = []


def check(name, ok, detail=None):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


AGENT = read("src/longrun/agent/agent.py")
HTTP = read("src/longrun/core/httpapi.py")
GUI = _read_spa(REPO)

# --- A: one owner, after the store -------------------------------------------
check("A1 the canonical reply has one announcer", hasattr(A, "_emit_final_reply"))
_call = AGENT.index("_emit_final_reply(on_event, sess, content, _hitl")
_append = AGENT.index('reply = append_message(sess, "assistant", content')
# 2026-12-23 (W5 budget cap): `chat_once` gained a SECOND, legitimate call to the
# SAME announcer — the daily money cap refuses the turn and announces its
# synthesised refusal reply. The CANONICAL reply (the model's stored answer) is
# still announced exactly once, right after it is stored. Pin THAT, not the
# global call count.
check("A2 ... the CANONICAL reply is announced once, right after it is stored",
      AGENT.count("_emit_final_reply(on_event, sess, content, _hitl") == 1
      and _call > _append)
check("A3 it names the event `chat.final`", 'on_event("chat.final"' in AGENT)

# --- B: the payload ---------------------------------------------------------
seen = []
A._emit_final_reply(lambda kind, **d: seen.append((kind, d)),
                    {"id": "s1"}, "the stored reply", {"reason": "asked"},
                    node="n7", ts=12.5)
kind, payload = (seen or [("", {})])[0]
check("B1 the event is `chat.final` for THIS session", kind == "chat.final"
      and payload.get("session") == "s1")
check("B2 it carries the exact stored text", payload.get("text") == "the stored reply")
check("B3 it flags a HITL stop and its reason",
      payload.get("hitl") is True and payload.get("reason") == "asked")
check("B4 a normal turn is not flagged as HITL",
      (seen.clear() or A._emit_final_reply(lambda k, **d: seen.append((k, d)),
                                           {"id": "s1"}, "plain", None) is None)
      and bool(seen) and seen[0][1].get("hitl") is False)
seen.clear()
try:
    A._emit_final_reply(lambda kind, **d: (_ for _ in ()).throw(RuntimeError("sink down")),
                        {"id": "s1"}, "x", None)
    _survived = True
except Exception:  # noqa: BLE001
    _survived = False
check("B5 a failing sink never breaks the turn", _survived)

# --- C: a re-attached stream replays it --------------------------------------
check("C1 chat.final is in the re-attach kinds",
      '"chat.run", "chat.delta", "chat.done", "chat.user", "chat.final",' in HTTP)

# --- D: the client applies it once ------------------------------------------
_apply = GUI[GUI.index("function _applyFinalReply(d)"):GUI.index("function _resetChatTree()")]
check("D1 it filters by session", "d.session !== sessionId" in _apply)
check("D2 a HITL stop is left to the card", "if (d.hitl) return;" in _apply)
check("D3 the open answer is replaced IN PLACE",
      "curAns.querySelector(\".bubble\")" in _apply and "renderAnswerBubble(b)" in _apply)
check("D4 a turn with no answer still shows one", 'who("ai", t, d.ts || null)' in _apply)
check("D5 the feed's echo never doubles the bubble",
      "=== t.trim()) return;" in _apply)
_turn = GUI[GUI.index('es.addEventListener("chat.final"'):GUI.index('es.addEventListener("chat.final"') + 300]
check("D6 the turn stream applies it under `live()`", "if (!live()) return;" in _turn)
_feed = GUI[GUI.index('// 2026-11-11: the canonical reply of a turn this tab does not stream'):
            GUI.index('// 2026-11-11: the canonical reply of a turn this tab does not stream') + 500]
check("D7 the feed applies it only when no turn stream owns the session",
      "if (turnSSE[sessionId]) return;" in _feed)

ok = sum(1 for r in results if r)
print("\n%d/%d checks passed" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
