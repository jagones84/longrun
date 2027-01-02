#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a compaction must trim the UI transcript, not only `messages` (JAG-485).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""dbeda5f5b005 — a compaction must trim the UI transcript, not only `messages` (JAG-485).

The WebUI transcript is the merge of three stores: `messages`, `tool_cards` and
`injects`. `compact_session` rewrote the first one only, so after a compaction a
reload replayed every card/inject of the compacted-away turns — the whole old chat
came back — and each card carrying a todo `node` re-opened that todo section (the
same 4 todos painted 4 times). This drives the REAL manual compaction and asserts
that the artifacts of the summarized region are dropped and the survivors are
re-anchored onto their message in the NEW list.

It also source-locks the two WebUI halves of the same report:
  * `loadHistory` is generation-guarded and clears the log, so the boot load and
    the `chat.done` feed-backlog replay can no longer paint the transcript twice;
  * a replayed compaction SUMMARY is labelled `compacted history` with NO fake
    "now" timestamp (it is the head of the retained window, not a live event).

Run: python3 tests/acceptance/dbeda5f5b005_compaction_transcript.py
"""
import os
import sys
import tempfile
import time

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

TMP = tempfile.mkdtemp(prefix="sf-v485-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("cfg", "sessions", "graphs", "threads"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores            # noqa: E402
from longrun.core import server as _srv      # noqa: E402,F401  (httpapi<->server import order)
from longrun.core import httpapi             # noqa: E402
from longrun.model import rllm               # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- 1. a session whose transcript carries cards + injects -------------------
sid = "v485-sess"
stores.save_session({"id": sid, "title": "dbeda5f5b005", "created": time.time(), "messages": []})
sess = stores.load_session(sid)
for i in range(10):
    stores.append_message(sess, "user" if i % 2 == 0 else "assistant", "message %d" % i)

# artifacts of the OLD (to-be-summarized) region and of the KEPT tail
stores.persist_tool_card(sess, "shell", True, args={"command": "old-1"}, result="old", after=1)
stores.persist_tool_card(sess, "fs.read", True, result="old", node="n1", after=3)
stores.persist_tool_card(sess, "shell", True, result="keep", node="n3", after=9)
stores.persist_tool_card(sess, "shell", True, result="tail", after=10)
stores.persist_tool_card(sess, "shell", True, result="ghost", after=99)   # anchor past the end
stores.persist_inject(sess, "nudge", "old nudge a", node="n1", after=2)
stores.persist_inject(sess, "observation", "old obs", node="n2", after=4)
stores.persist_inject(sess, "nudge", "kept nudge", node="n3", after=10)
stores.persist_inject(sess, "nudge", "tail nudge", after=10)
stores.persist_inject(sess, "nudge", "no anchor", after=None)
stores.save_session(sess)

before = stores.load_session(sid)
check("1a the fixture has 10 messages and 5 cards + 5 injects",
      len(before["messages"]) == 10 and len(before["tool_cards"]) == 5
      and len(before["injects"]) == 5,
      (len(before["messages"]), len(before["tool_cards"]), len(before["injects"])))

# ---- 2. the REAL manual compaction -------------------------------------------
httpapi._summarize_with_llm = lambda messages, model=None, meta=None: None
# JAG-526: the manual action now keeps the policy's `keep_recent` (default 8, a
# deliberate shrink no longer collapses a long chat). This fixture wants an
# unambiguous horizon — cards at 1/3 summarized, the rest kept — so it PINS the
# window to 2. 08648c157269 C3 owns the "policy keep_recent is honoured" contract.
rllm.set_policy_override(keep_recent=2, keep_recent_min_tokens=0)
try:
    stats = httpapi.compact_session(sid)
finally:
    rllm.clear_policy_override()
after = stores.load_session(sid)
n = len(after["messages"])
check("2a the transcript really shrank", stats.get("compacted", 0) > 0 and n < 10,
      (n, stats.get("compacted"), stats.get("kept")))
kept = int(stats.get("kept") or 0)
cut = 10 - kept
check("2b the summary is the head of the retained window",
      after["messages"][0]["role"] == "system"
      and str(after["messages"][0]["content"]).startswith("Earlier conversation (compacted):"),
      str(after["messages"][0]["content"])[:50])

# ---- 3. UI artifacts follow the same horizon ---------------------------------
cards = after.get("tool_cards") or []
injs = after.get("injects") or []
check("3a cards of the summarized region are GONE",
      not any(c.get("result") in ("old", "old") and c.get("args") for c in cards)
      and all(c.get("result") != "old" for c in cards),
      [(c.get("tool"), c.get("after"), c.get("result")) for c in cards])
check("3a2 an anchor past the end of the transcript is dropped as stale",
      not any(c.get("result") == "ghost" for c in cards),
      [(c.get("result"), c.get("after")) for c in cards])
check("3b injects of the summarized region are GONE",
      not any(str(r.get("text")) in ("old nudge a", "old obs") for r in injs),
      [(r.get("kind"), r.get("after")) for r in injs])
check("3c the kept tail artifacts SURVIVE with their todo node",
      any(c.get("result") == "keep" and c.get("node") == "n3" for c in cards)
      and any(c.get("result") == "tail" for c in cards)
      and any(r.get("text") == "kept nudge" and r.get("node") == "n3" for r in injs),
      ([c.get("result") for c in cards], [r.get("text") for r in injs]))
check("3d every survivor is re-anchored inside the NEW transcript (0 < after <= %d)" % n,
      all(isinstance(x.get("after"), int) and 0 <= x.get("after") <= n for x in cards + injs),
      [(x.get("after")) for x in cards + injs])
check("3e the tail compaction marker is present at the end",
      any(r.get("kind") == "compact" and r.get("after") == n for r in injs),
      [(r.get("kind"), r.get("after")) for r in injs])
check("3f an unanchored artifact (after=None) is kept and anchored at the tail",
      any(str(r.get("text")) == "no anchor" and r.get("after") == n for r in injs),
      [(r.get("text"), r.get("after")) for r in injs])
check("3g cut arithmetic is the one loadHistory uses", cut == 8,
      "cut=%d kept=%d" % (cut, kept))

# ---- 4. the WebUI halves ------------------------------------------------------
ui = _read_spa(REPO)
check("4a loadHistory is generation-guarded and clears the log FIRST",
      "let _historySeq = 0;" in ui
      # M3: cross-module writers go through exported setters.
      and "const _gen = _bumpHistorySeq();" in ui
      and "const _stale = () => _gen !== _historySeq" in ui
      # 2026-11-01: the clear moved into `_paintHistoryStart()` so the previous
      # transcript stays readable during the history/graph round-trips; the
      # generation guard and the "queue live node events from this instant" flag
      # are still the first two statements of the rebuild.
      and "_setHistoryReplaySession(_historySid);" in ui
      and "function _paintHistoryStart() {" in ui
      and '$("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();'
      in ui)
check("4b every await in loadHistory re-checks the generation",
      ui.count("if (_stale()) return;") >= 3)
check("4c a replayed summary is labelled 'compacted history' with no timestamp rendered",
      # 2026-11-22 (ROUND 177): the intermediate phases no longer render a clock at all.
      # The helper is `_dateSpan` (date-only, on the user/agent rows); the summary inject
      # passes its server ts straight through and no row prints a per-event time, so the
      # old `_tsSpan(d.ts)` render must be gone. Pin both halves so a re-added clock fails.
      'inject_kind: "compacted history"' in ui
      and "_tsSpan(d.ts)" not in ui and "function _dateSpan(ts)" in ui)
check("4d the compacted head is wrapped in a 'compacted history' group, not left at the root",
      # 2026-11-29: `_headGroup` now takes the compaction's token string ("10k → 2k
      # tokens") so the header shows the ENTITY of the compaction.
      "function _headGroup(tok)" in ui and 'det.className = "tgroup head"' in ui
      and "_headGroup(_cmpStr(s.compaction))" in ui)
check("4e the head group neither consumes a Turn.N ordinal nor is renamed by the ledger",
      ui.count('details.tgroup:not(.head)') >= 2)

# ---- 6. the compaction shows its ENTITY (before → after tokens, 2026-11-29) --
check("6a the session carries a durable compaction record (before→after)",
      isinstance(after.get("compaction"), dict)
      and after["compaction"].get("tokens_before", 0) > 0
      and "tokens_after" in after["compaction"]
      and stats.get("tokens_before") == after["compaction"]["tokens_before"],
      (stats.get("tokens_before"), stats.get("tokens_after"), after.get("compaction")))
check("6b the marker (WebUI tail card + Telegram) names the token pair",
      "→" in str(stats.get("marker") or "") and "tokens" in str(stats.get("marker") or ""),
      str(stats.get("marker") or "")[:100])
check("6c the WebUI formats and renders the token string in the compacted-history header",
      "function _shortTok(" in ui and "function _cmpStr(" in ui
      and "class=\"tgtok\"" in ui and "_cmpStr(s.compaction)" in ui)
check("6d the compact outcome (toast + SSE pushes) names the token pair",
      "_shortTok(r.tokens_before)" in ui and "_shortTok(d.tokens_before)" in ui
      and "_shortTok(d.before)" in ui)

# ---- 5. one wire message is ONE record (2026-11-05) --------------------------
# The old RH-9 merge dropped an identical second record so the chat stayed tidy —
# but that made the reloaded chat disagree with what the model received. Operator:
# "what i see in UI in the chat under harness label shall be EXACTLY what the LLM
# receives not else. it s need for debug." So a send is recorded every time.
_f = stores.get_or_create_session(None, "v485-wire")
_fs = stores.load_session(_f["id"])
_a = stores.persist_inject(_fs, "nudge", "same text", after=1)
_b = stores.persist_inject(_fs, "nudge", "same text", after=2)
check("5a two identical sends are TWO records (the wire had two messages)",
      len(_fs["injects"]) == 2 and _a is not _b, len(_fs["injects"]))
stores.persist_inject(_fs, "observation", "same text", after=2)
check("5b the SAME text under a DIFFERENT kind is its own record too",
      len(_fs["injects"]) == 3)
check("5c the earlier identical record is not lost",
      [r["text"] for r in _fs["injects"]].count("same text") == 3)

print("---")
okc = sum(results)
print("\nv485: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
