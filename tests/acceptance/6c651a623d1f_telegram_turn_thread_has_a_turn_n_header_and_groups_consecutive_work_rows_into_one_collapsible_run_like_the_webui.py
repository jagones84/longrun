#!/usr/bin/env python3
"""6c651a623d1f — telegram turn thread: a Turn.N header + grouped collapsible work runs

WHY: 2026-12-15 (operator): "Telegram chat session in telegram thread shall display
most similar possible chat thread and nesting (narrations, visible, identical chat
threads and collapsability) as the longrun webui chat thread also for tools
subwindow". The channel relayed FLAT rows — one message per tool call, harness notes
as loose lines, no per-turn header — while the WebUI paints a `details.tgroup`
header ("TURN.1 · WORKED FOR 0.0S · 2 STEPS · …", 02-chat-todos.js `_turnGroupNew`)
and groups each run of consecutive work rows into a `details.seqgroup` labelled
"1 command, 2 harness messages" (`_seqLabel`/`_SEQ_KIND`), the rows themselves being
friendly labels (`04-toolcards.js` `_toolUI`).

Pins (the WebUI rule → the Telegram twin, see `channel._turn_header`/`_run_html`):
1. the header = the tgroup summary (live + frozen: TURN.N, WORKED FOR, tally).
2. `_run_label` = `_seqLabel` (a single row keeps its own label; several rows are
   counted by kind in first-seen order).
3. a run is ONE message: a visible label + ONE `<blockquote expandable>` holding the
   rows; an over-budget run is cut with an EXPLICIT count (never a silent loss).
4. the turn sends its HEADER first, and the header never sets `_relayed` (a plain
   turn still edits its placeholder — no delete + re-send for nothing).
5. consecutive work rows are ONE message; a result EDITS that message.
6. a narration (`say`) is its own PROSE message and BREAKS the run (`_logAppend`:
   prose outside, the run holds only work).
7. the chain-of-thought is a Thought ROW of the run (`details.think`), flushed
   before the next row / the narration / the answer.
8. `finish()` freezes the header with the real duration + tally, and the answer
   lands LAST.

Deterministic: a recording fake Bot client, no network, no model.

Run: python3 tests/acceptance/6c651a623d1f_telegram_turn_thread_has_a_turn_n_header_and_groups_consecutive_work_rows_into_one_collapsible_run_like_the_webui.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

_tmp = tempfile.mkdtemp(prefix="tg-thread-")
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


from longrun.core.telegram import binding, channel  # noqa: E402

doc = binding.empty()          # verbose ON by default: the relay is armed
doc["enabled"] = True
doc["paired"] = [{"chat_id": 9, "user_id": 1, "username": "u", "title": "owner"}]
doc["active_chat"] = 9
binding.save(doc)


class Rec:
    """Records every Bot API call; Telegram-shaped results (no network)."""

    def __init__(self):
        self.calls = []            # (method, message_id, text)
        self.mid = 500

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


# ---- 1-3: the WebUI twins (pure renderers) -----------------------------------
check("H1 the live header names the turn",
      channel._turn_header(4) == "🔵 <b>TURN.4</b> · <i>working…</i>",
      channel._turn_header(4))
_h = channel._turn_header(4, 12.4, channel._tally_text({"read": 3, "cmd": 2, "other": 1}))
check("H2 the frozen header = TURN.N · WORKED FOR · uppercase tally",
      "TURN.4" in _h and "WORKED FOR 12.4s" in _h and "3 FILES READ" in _h
      and "2 COMMANDS" in _h and "1 STEP" in _h, _h)
check("H3 the duration label is the WebUI one (<60s one decimal, else m/ss)",
      channel._dur_label(0.0) == "0.0s" and channel._dur_label(65.2) == "1m 05s",
      channel._dur_label(65.2))

_CAP = channel._verbose_preview()
_one = channel._tool_row("shell.exec", {"command": "ls"}, "ok", cap=_CAP)
check("R1 a single row keeps its OWN label (the WebUI `_seqLabel` rule)",
      channel._run_label([_one]) == "Command executed", channel._run_label([_one]))
_rows = [channel._tool_row("shell.exec", {"command": "a"}, "ok", cap=_CAP),
         channel._tool_row("shell.exec", {"command": "b"}, "call", cap=_CAP),
         channel._harness_row("nudge", "still open: n1", cap=_CAP),
         channel._thought_row("thinking")]
check("R2 several rows are counted by kind in first-seen order",
      channel._run_label(_rows) == "2 commands, 1 harness message, 1 thought",
      channel._run_label(_rows))
_html = channel._run_html(_rows[:2], channel._max_chars())
check("R3 a run is ONE message: a label + ONE expandable fold holding its rows",
      _html.count("<blockquote expandable>") == 1 and _html.startswith("▾ ")
      and "2 commands" in _html and "<pre>" in _html, _html[:180])
_big = [channel._tool_row("shell.exec", {"command": "y" * 900}, "ok", cap=_CAP)
        for _ in range(8)]
_cut = channel._run_html(_big, channel._max_chars())
check("R4 an over-budget run is cut and the cut is COUNTED (never silent)",
      len(_cut) <= channel._max_chars() and "more row" in _cut, len(_cut))

# ---- 4-8: a live turn --------------------------------------------------------
channel._client = Rec()
live = channel._Live(9)
rec = channel._client
check("T1 the turn sends its HEADER first",
      rec.calls[0][0] == "sendMessage" and "TURN." in rec.calls[0][2], rec.calls[:1])
check("T2 the header does not set `_relayed` (a plain turn still edits in place)",
      live._relayed is False, live._relayed)
_placeholder = live.message_id

live.relay_tool({"kind": "tool.call", "tool": "shell.exec", "args": {"command": "ls -la"}})
live.relay_tool({"kind": "tool.call", "tool": "fs.read", "args": {"path": "/x/README.md"}})
_runs = [c for c in rec.calls if c[0] == "sendMessage"
         and c[1] != _placeholder and "TURN." not in c[2]]
_edits = [c for c in rec.calls if c[0] == "editMessageText"]
check("T3 two consecutive calls are ONE run message (the 2nd EDITS the 1st)",
      len(_runs) == 1 and len(_edits) == 1 and _edits[0][1] == _runs[0][1]
      and "1 command, 1 file read" in _edits[0][2]
      and "<blockquote expandable>" in _edits[0][2],
      [c[2][:90] for c in (_edits or _runs)])
_run_mid = _runs[0][1]
live.relay_tool({"kind": "tool.result", "tool": "shell.exec", "ok": True,
                 "exit_code": 0, "duration_ms": 7, "output": "ok"})
_ed = [c for c in rec.calls if c[0] == "editMessageText" and c[1] == _run_mid]
check("T4 the result EDITS that run message (never a second message)",
      len(_ed) == 2 and "✅" in _ed[-1][2], _ed[-1:])

_mark = len(rec.calls)
live.relay_tool({"kind": "tool.call", "tool": "grep", "args": {"query": "todo"},
                 "say": "Searching for the call sites."})
_tail = [c for c in rec.calls[_mark:] if c[0] == "sendMessage"]
check("T5 a narration is its own PROSE message and BREAKS the run "
      "(a fresh run follows with the card)",
      len(_tail) == 2 and _tail[0][2] == "<i>Searching for the call sites.</i>"
      and "Searched files" in _tail[1][2], [c[2][:80] for c in _tail])

_mark = len(rec.calls)
live.append_think("weighing the option")
live.relay_tool({"kind": "tool.call", "tool": "fs.read", "args": {"path": "/x/y.py"}})
_texts = [c[2] for c in rec.calls[_mark:] if c[0] in ("sendMessage", "editMessageText")]
check("T6 the chain-of-thought becomes a Thought ROW of the run "
      "(flushed before the next row)",
      any("💭" in t and "weighing the option" in t and "Thought" in t for t in _texts),
      (_texts[-1][:140] if _texts else "no message"))

_mark = len(rec.calls)
live.buf = "Done."
live.finish()
_tail = rec.calls[_mark:]
_hdr = [c for c in _tail if c[0] == "editMessageText" and c[1] == live.header_mid]
check("T7 finish() freezes the header with WORKED FOR + the tally",
      len(_hdr) == 1 and "WORKED FOR" in _hdr[0][2] and "COMMAND" in _hdr[0][2]
      and "FILES READ" in _hdr[0][2], _hdr[-1:] or _tail[-1:])
check("T8 the answer lands LAST (the placeholder is dropped, not edited)",
      any(c[0] == "deleteMessage" for c in _tail)
      and any(c[0] == "sendMessage" and "Done." in c[2] for c in _tail),
      [c[0] for c in _tail])
check("T9 finish() clears the open cards", live._open_cards == {}, live._open_cards)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
