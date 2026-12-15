#!/usr/bin/env python3
"""be5df4667e78 — telegram web tool rows show the webui hit list, and the answer
carries the Sources fold

WHY: 2026-12-15 (operator): "Telegram chat session in telegram thread shall display most
similar possible chat thread and nesting … as the longrun webui chat thread also for
tools subwindow". A WEB tool is the clearest "tools subwindow": the WebUI card is NOT a
blob of JSON — `_webBody` paints the HIT ROWS (title, host, the `wN` id, the snippet,
the first 5 + "show all N results"), and an answer that used the web carries a
`Sources · N` fold under it (`_attachSources`, cited hits first). Telegram showed the
raw `input: {...}` + stdout blob instead, and no sources at all — although the
`tool.result` event ALREADY carries the same structured `data` payload
(`tools.py:_web_search_call` → `data={action, engine, groups[{results[…]}]}`).

Pins:
1. `render.web_hits` = the `_webBody`/`_sourcesRows` twin (groups[].results[] + ok
   pages, deduped by URL).
2. `render.web_lines` = real `<a>` rows (`• <a>Title</a> — host · <code>wN</code>`, the
   snippet italic under it, `⋯ N more` past the limit) — never inside a `<pre>`, where
   Telegram would not linkify them.
3. `render.sources_html` = the `Sources · N` fold, the answer's cited ids first.
4. `render.tool_row(..., data=…)` renders the hits INSTEAD of the args/output blob and
   rides them on the row as `web`.
5. `_Live`: the web result row carries the links in the RUN message, and `finish()`
   sends the `Sources · N` fold right after the answer.

Deterministic: a recording fake Bot client, no network, no model.

Run: python3 tests/acceptance/be5df4667e78_telegram_web_tool_rows_show_the_webui_hit_list_and_the_answer_carries_the_sources_fold.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

_tmp = tempfile.mkdtemp(prefix="tg-web-")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    _p = os.path.join(_tmp, _key.lower())
    os.makedirs(_p, exist_ok=True)
    os.environ["LONGRUN_" + _key] = _p
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(_tmp, "agents.json")
os.environ["LONGRUN_TELEGRAM"] = os.path.join(_tmp, "telegram.json")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import events as _events  # noqa: E402
from longrun.core.telegram import binding, channel, render  # noqa: E402


class Rec:
    """Records every Bot API call; Telegram-shaped results (no network)."""

    def __init__(self):
        self.calls = []            # (method, message_id, text)
        self.mid = 900

    def send_message(self, chat_id, text, **kw):
        self.mid += 1
        self.calls.append(("sendMessage", self.mid, str(text)))
        return {"message_id": self.mid}

    def edit_message_text(self, chat_id, message_id, text, **kw):
        self.calls.append(("editMessageText", message_id, str(text)))
        return {"ok": True}

    def delete_message(self, chat_id, message_id):
        self.calls.append(("deleteMessage", message_id, ""))
        return {"ok": True}

    def send_chat_action(self, chat_id, action="typing"):
        return {"ok": True}


doc = binding.empty()
doc["enabled"] = True
doc["paired"] = [{"chat_id": 9, "user_id": 1, "username": "u", "title": "owner"}]
doc["active_chat"] = 9
binding.save(doc)

PAYLOAD = {"action": "search", "engine": "ddg", "groups": [
    {"query": "x", "engine": "ddg", "results": [
        {"id": "w1", "title": "Alpha & <beta>", "url": "https://a.example/x",
         "host": "a.example", "snippet": "all about alpha"},
        {"id": "w2", "title": "Gamma", "url": "https://b.example/y",
         "host": "b.example", "snippet": "g"},
    ]},
    {"query": "x", "engine": "brave", "results": [
        {"id": "w3", "title": "Dup", "url": "https://a.example/x", "host": "a.example",
         "snippet": "same url as w1"},
    ]},
], "pages": [{"ok": True, "url": "https://c.example/z", "host": "c.example"}]}

# ---- 1-3: the WebUI twins (pure renderers) -----------------------------------
_hits = render.web_hits(PAYLOAD)
check("W1 web_hits dedupes by URL and adds the fetched pages (the `_sourcesRows` twin)",
      [h["url"] for h in _hits] == ["https://a.example/x", "https://b.example/y",
                                    "https://c.example/z"], _hits)
check("W2 web_hits is empty for a non-web payload",
      render.web_hits(None) == [] and render.web_hits({"action": "fetch"}) == [])

_lines = render.web_lines(_hits, limit=2)
check("W3 the hits are REAL links (never inside a <pre>, so they open)",
      _lines[0].startswith('• <a href="https://a.example/x">')
      and "&amp;" in _lines[0] and "<code>w1</code>" in _lines[0]
      and _lines[1].strip().startswith("<i>") and "⋯ 1 more" in _lines[-1]
      and not any("<pre" in x for x in _lines), _lines)
_src = render.sources_html(_hits, answer="see [w2] then [w1]")
check("W4 the sources fold lists the CITED ids first, then the rest",
      _src.startswith("<b>Sources · 3</b>") and "<blockquote expandable>" in _src
      and _src.index("b.example") < _src.index("a.example") and "c.example" in _src, _src[:120])
check("W5 no hits ⇒ NO sources block", render.sources_html([]) == "" and render.sources_html(None) == "")

# ---- 4: the row renders the hits, not the blob -------------------------------
_row = render.tool_row("web.search", {"query": "x"}, "ok", "12ms", "RAW STDOUT BLOB",
                       cap=600, data=PAYLOAD)
check("T1 a web result row paints the HIT ROWS (never the raw args/output blob)",
      "<a href=" in _row["html"] and "Alpha" in _row["html"] and "3 results" in _row["html"]
      and "RAW STDOUT BLOB" not in _row["html"] and "<pre>" not in _row["html"]
      and len(_row.get("web") or []) == 3, _row["html"][:160])
_plain = render.tool_row("web.search", {"query": "x"}, "ok", "12ms", "OUT", cap=600)
check("T2 without a payload the row keeps the plain args/output detail",
      "<pre>" in _plain["html"] and "web" not in _plain, _plain["html"][:120])

# ---- 5: the live turn --------------------------------------------------------
channel._client = Rec()
live = channel._Live(9)
rec = channel._client
live.relay_tool({"kind": "tool.call", "tool": "web.search", "args": {"query": "x"}})
_mark = len(rec.calls)
live.relay_tool({"kind": "tool.result", "tool": "web.search", "ok": True, "data": PAYLOAD,
                 "output": "RAW STDOUT BLOB"})
_edits = [c[2] for c in rec.calls[_mark:] if c[0] == "editMessageText"]
check("L1 the RUN message is edited to carry the hit links",
      _edits and '<a href="https://a.example/x">' in _edits[-1]
      and "RAW STDOUT BLOB" not in _edits[-1], _edits[-1:])
check("L2 the hits are remembered for the answer's Sources fold",
      len(live._web) == 3, live._web)
live.buf = "answer citing [w2]"
_mark = len(rec.calls)
live.finish()
_texts = [c[2] for c in rec.calls[_mark:] if c[0] in ("sendMessage", "editMessageText")]
check("L3 finish() sends the `Sources · N` fold after the answer",
      any(t.startswith("<b>Sources · 3</b>") for t in _texts), _texts[-2:])
check("L4 a turn with no web row sends no sources block",
      not any("Sources ·" in t for t in
              [c[2] for c in rec.calls[:1]]), None)

# ---- 6: the relay wiring -----------------------------------------------------
channel._client = Rec()
channel._live["obj"] = None
channel._attach_listener()
try:
    _events.publish("chat.run", session="telegram", run_id="r2")
    _events.publish("tool.call", session="telegram", tool="web.search", args={"query": "x"})
    _events.publish("tool.result", session="telegram", tool="web.search", ok=True,
                    data=PAYLOAD, output="RAW STDOUT BLOB")
    _events.publish("chat.final", session="telegram", text="answer citing [w1]")
    _events.publish("chat.done", session="telegram")
    channel._relay_flush(timeout=30)
    _texts = [c[2] for c in channel._client.calls if c[0] in ("sendMessage", "editMessageText")]
    check("R1 the relayed web result carries the links and the answer its sources",
          any('<a href="https://a.example/x">' in t for t in _texts)
          and any(t.startswith("<b>Sources · 3</b>") for t in _texts), _texts[-3:])
    check("R2 the sources fold comes AFTER the answer",
          [i for i, t in enumerate(_texts) if t.startswith("<b>Sources · 3</b>")][-1]
          > [i for i, t in enumerate(_texts) if "answer citing" in t][-1], _texts[-3:])
finally:
    channel._detach_listener()
    channel._live["obj"] = None

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
