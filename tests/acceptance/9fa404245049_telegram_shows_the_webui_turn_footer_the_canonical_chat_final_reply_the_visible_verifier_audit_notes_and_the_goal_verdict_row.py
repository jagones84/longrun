#!/usr/bin/env python3
"""9fa404245049 — telegram shows the webui turn footer, the canonical chat.final reply,
the visible verifier/audit notes and the goal verdict row

WHY: 2026-12-15 (operator): "Telegram chat session in telegram thread shall display most
similar possible chat thread and nesting (narrations, visible, identical chat threads and
collapsability) as the longrun webui chat thread also for tools subwindow". Three WebUI
elements of a turn's ANSWER BLOCK had no Telegram twin at all:

 (a) the answer's turn FOOTER — `_turnFoot` (`✓ work complete · turn took 12.4s ·
     2 rounds · 3 steps · 1.2k tok`, 05-transcript.js), carried by `chat.final`;
 (b) the CANONICAL reply — the WebUI `_applyFinalReply` REPLACES the streamed draft with
     the text the server STORED (they differ when the harness synthesised the ending), so
     a Telegram chat (never reloaded) used to keep a draft the session had dropped;
 (c) the independent VERIFIER verdicts — `div.hnote` (pinned by 0845e63b3781) and the
     expandable `details.verdictrow` the `goal.verified`/`goal.unverified` events paint
     right after the answer. Telegram relayed NEITHER event, and folded the verifier's
     sentence into a run (a collapsed fold), while the WebUI keeps it VISIBLE.

Pins:
1. `render.turn_foot`/`stop_label`/`tok_label` = the `_turnFoot`/`stopLabel`/
   `_turnTokLabel` twins (empty with no summary — never an invented number).
2. `render.note_row` = the `div.hnote` twins (verifier / report.audit / model-fallback
   VISIBLE, `None` for every other kind → it stays a run row).
3. `render.goal_verdict_html` = `_goalVerdictRow` (the state line + the folded detail).
4. `_Live.relay_harness` sends a note kind as its OWN message (visible, not a run).
5. `chat.final` is consumed: the STORED reply wins at `finish()` and the footer rides it.
6. `goal.verified`/`goal.unverified` reach the thread — stashed on the open turn and
   printed AFTER the answer; sent at once when no turn is in flight.

Deterministic: a recording fake Bot client, no network, no model.

Run: python3 tests/acceptance/9fa404245049_telegram_shows_the_webui_turn_footer_the_canonical_chat_final_reply_the_visible_verifier_audit_notes_and_the_goal_verdict_row.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

_tmp = tempfile.mkdtemp(prefix="tg-closing-")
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

doc = binding.empty()
doc["enabled"] = True
doc["paired"] = [{"chat_id": 9, "user_id": 1, "username": "u", "title": "owner"}]
doc["active_chat"] = 9
binding.save(doc)


class Rec:
    """Records every Bot API call; Telegram-shaped results (no network)."""

    def __init__(self):
        self.calls = []            # (method, message_id, text)
        self.mid = 700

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
_foot = render.turn_foot({"stop_reason": "goal_reached", "duration_s": 12.4,
                          "iterations": 2, "steps": 3, "tokens": 1234})
check("T1 the turn footer = the WebUI `_turnFoot` bits",
      _foot == "✓ work complete · turn took 12.4s · 2 rounds · 3 steps · 1.2k tok", _foot)
check("T2 no summary ⇒ NO footer (never an invented number)",
      render.turn_foot({}) == "" and render.turn_foot(None) == "", render.turn_foot({}))
check("T3 token + stop labels are the WebUI twins",
      [render.tok_label(x) for x in (512, 1234, 12345, 3400000)] == ["512", "1.2k", "12k", "3.40M"]
      and render.stop_label("open_todos") == "⏸ stopped with open steps"
      and render.stop_label("weird_reason") == "weird_reason",
      [render.tok_label(1234), render.stop_label("weird_reason")])

_nv = render.note_row("verifier", "[harness] CONTINUE — an INDEPENDENT verifier read your FINAL message")
check("N1 the verifier note is VISIBLE (tag + sentence, never a fold)",
      _nv is not None and _nv.startswith("<b>harness Verifier</b> ")
      and "CONTINUE" in _nv and "[harness]" not in _nv and "<blockquote" not in _nv, _nv)
_na = render.note_row("report.audit", "harness: claim X is unsupported")
_nf = render.note_row("model-fallback", "[harness] model fell back to glm")
check("N2 the audit + fallback notes are visible lines",
      _na is not None and _na.startswith("⚠ ") and "claim X" in _na and "harness:" not in _na
      and _nf is not None and _nf.startswith("⚠ ") and "fell back" in _nf, (_na, _nf))
check("N3 every other harness kind stays a RUN row (None)",
      render.note_row("nudge", "still open: n1") is None
      and render.note_row("closure-check", "x") is None, render.note_row("nudge", "x"))

_ok = render.goal_verdict_html(True, {"objective": "fix the thread", "how": "independent check passed"})
_bad = render.goal_verdict_html(False, {"objective": "o", "how": "the plan is complete, the check failed",
                                        "missing": ["a", "b"]})
check("G1 the goal verdict row = `_goalVerdictRow` (state line + folded detail)",
      _ok.startswith("✅ <b>harness Verifier</b> · goal verified")
      and "objective: fix the thread" in _ok and "<blockquote expandable><pre>" in _ok
      and _bad.startswith("⚠️ <b>harness Verifier</b> · goal NOT verified")
      and "missing:" in _bad and "• a" in _bad, (_ok[:80], _bad[:80]))

# ---- 4-6: a live turn --------------------------------------------------------
channel._client = Rec()
live = channel._Live(9)
rec = channel._client
_placeholder = live.message_id

live.relay_tool({"kind": "tool.call", "tool": "shell.exec", "args": {"command": "ls"}})
_mark = len(rec.calls)
live.relay_harness({"inject_kind": "verifier",
                    "text": "[harness] CONTINUE — an INDEPENDENT verifier read your FINAL message"})
_tail = rec.calls[_mark:]
check("L1 the verifier sentence is its OWN visible message, outside the run",
      len(_tail) == 1 and _tail[0][0] == "sendMessage"
      and "harness Verifier" in _tail[0][2] and "CONTINUE" in _tail[0][2]
      and "<blockquote" not in _tail[0][2] and "▾" not in _tail[0][2], _tail)
_mark = len(rec.calls)
live.relay_harness({"inject_kind": "nudge", "text": "[harness] still open: n1"})
_tail = rec.calls[_mark:]
check("L2 a note BREAKS the run: the next work row opens a NEW run message",
      len(_tail) == 1 and _tail[0][0] == "sendMessage" and _tail[0][2].startswith("▾ ")
      and "still open: n1" in _tail[0][2], _tail)

live.buf = "the streamed DRAFT"
live.take_final({"text": "the STORED reply", "duration_s": 12.4, "iterations": 2,
                 "steps": 3, "tokens": 1234, "stop_reason": "goal_reached"})
check("L3 chat.final sets the canonical reply + the summary",
      live.final_text == "the STORED reply" and live.summary.get("tokens") == 1234,
      (live.final_text, live.summary))
live.goal_verdict_row(False, {"objective": "o", "how": "the plan is complete, the check failed",
                              "missing": ["a"]})
_mark = len(rec.calls)
live.finish()
_tail = rec.calls[_mark:]
_texts = [c[2] for c in _tail]
check("L4 the answer is the STORED reply, with the WebUI turn footer on it",
      any("the STORED reply" in t for t in _texts)
      and any("turn took 12.4s" in t and "✓ work complete" in t and "1.2k tok" in t
              for t in _texts), _texts[-3:])
check("L5 the DRAFT is never what the chat is left with",
      not any(t.strip().endswith("the streamed DRAFT") for t in _texts), _texts[-1:])
_idx_ans = [i for i, c in enumerate(_tail) if "the STORED reply" in c[2]][-1]
_idx_vd = [i for i, c in enumerate(_tail) if "goal NOT verified" in c[2]][-1]
check("L6 the goal verdict row lands AFTER the answer (the WebUI position)",
      _idx_vd > _idx_ans and "missing:" in _tail[_idx_vd][2], (_idx_ans, _idx_vd))

# ---- 7-8: the relay wiring ---------------------------------------------------
channel._client = Rec()
channel._live["obj"] = None
channel._attach_listener()
try:
    channel._live["obj"] = None
    _events.publish("chat.run", session="telegram", run_id="r1")
    _events.publish("chat.delta", session="telegram", channel="answer", text="draft")
    _events.publish("chat.final", session="telegram", text="STORED",
                    duration_s=3.0, steps=1, stop_reason="goal_reached")
    _events.publish("goal.unverified", session="telegram", objective="o",
                    how="the plan is complete, the check failed", missing=["gap"])
    _events.publish("chat.done", session="telegram")
    channel._relay_flush(timeout=30)
    _texts = [c[2] for c in channel._client.calls if c[0] in ("sendMessage", "editMessageText")]
    check("R1 chat.final reaches the live reply, and its footer + canonical text ship",
          any("STORED" in t and "turn took 3.0s" in t for t in _texts), _texts[-3:])
    check("R2 the goal verdict reached the thread, after the answer",
          any("goal NOT verified" in t for t in _texts)
          and [i for i, t in enumerate(_texts) if "goal NOT verified" in t][-1]
          > [i for i, t in enumerate(_texts) if "STORED" in t][-1], _texts[-3:])
finally:
    channel._detach_listener()
    channel._live["obj"] = None

channel._client = Rec()
channel._attach_listener()
try:
    _events.publish("goal.verified", session="telegram", objective="o",
                    how="independent check passed")
    channel._relay_flush(timeout=30)
finally:
    channel._detach_listener()
_texts = [c[2] for c in channel._client.calls if c[0] == "sendMessage"]
check("R3 a verdict with NO turn in flight is sent at once, visibly",
      any("goal verified" in t for t in _texts), _texts[-2:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
