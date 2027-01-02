#!/usr/bin/env python3
# REPIN-LOG 2027-01-02 sha256=1c0f220184caea2f8a026e5f28f374ae62526b698cd37986bd0a7b3e0c7272a1 checks=16 justification: D3 semantics changed by the ui_from-wipe fix (pin edf05cde9c8d): a cutoff past the transcript end is a dead transcripts cutoff and is now ignored (fail visible) instead of clamping to hide-all — the clamp hid the operators live Architect thread forever on 2027-01-02 (ui_from=546 over 112 messages). The original guarantee (offset never out of range) is preserved and still asserted.
"""7c1d0e5a9b34 — `sessions.thread_hide`: a DISPLAY cutoff hides the chat, not the context.

WHY (operator, 2027-01-01): "I can't see any chat thread in you, but you still have more
than 100k context. Reset, delete thread, graphical, but not your context." The two halves
cannot both hold today: the WebUI thread is a VIEW over `sess["messages"]`, the same list
the model is sent, so wiping the thread wipes the context (measured: deleting
`data/threads/<sid>.json` just re-derives the same groups from `messages`).

The door this pin covers: `sess["ui_from"] = N` — `/api/history` renders only messages
from N on (and the chapters ledger drops groups that end before it) while `messages`,
`tool_cards` and `injects` are UNTOUCHED, so the model keeps the whole context.

Run: python3 tests/acceptance/7c1d0e5a9b34_ui_from_hides_the_graphical_thread_while_the_model_keeps_the_whole_context.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="pin-ui-from-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "WORKSPACES_ROOT"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — import order (agent cycle)
from longrun.core import httpapi  # noqa: E402
from longrun.memory import stores, threads  # noqa: E402

SID = "uiFromTest01"
now = time.time()
sess = {"id": SID, "title": "ui-from pin", "created": now, "workspace": REPO,
        "messages": [
            {"role": "user", "content": "first question", "ts": now},
            {"role": "assistant", "content": "first answer", "ts": now + 1},
            {"role": "user", "content": "second question", "ts": now + 2},
            {"role": "assistant", "content": "second answer", "ts": now + 3},
        ],
        "tool_cards": [], "injects": []}
stores.save_session(sess)

full = httpapi._history_window(stores.load_session(SID), 0)
check("A0 baseline: with no cutoff the whole thread renders",
      len(full["messages"]) == 4 and full["has_more"] is False,
      {"n": len(full["messages"]), "has_more": full["has_more"]})

# arm the display cutoff at the START of the second turn (index 2)
arm = stores.load_session(SID)
arm["ui_from"] = 2
stores.save_session(arm)

win = httpapi._history_window(stores.load_session(SID), 0)
check("B1 the graphical thread starts at the cutoff (only the last turn renders)",
      [m["content"] for m in win["messages"]] == ["second question", "second answer"],
      [m.get("content") for m in win.get("messages", [])])
check("B2 the hidden thread is not reported as 'more to scroll up'",
      win["has_more"] is False, win.get("has_more"))
check("B3 total/offset still describe the WHOLE transcript (nothing was deleted)",
      win["total"] == 4 and win["offset"] == 2 and win.get("ui_from") == 2,
      {k: win.get(k) for k in ("total", "offset", "ui_from")})

# THE POINT: the model's context is untouched.
back = stores.load_session(SID)
check("C1 the transcript keeps EVERY message — the model still gets the whole context",
      len(back.get("messages") or []) == 4,
      [m.get("content") for m in back.get("messages", [])])
check("C2 the message indices are unchanged (no renumbering, no truncation)",
      [m.get("content") for m in (back.get("messages") or [])]
      == ["first question", "first answer", "second question", "second answer"],
      back.get("messages"))

# the chapters ledger agrees with the chat view
ledger = threads.outline(SID)
check("D1 the thread ledger drops the groups the cutoff hides (none straddles it)",
      bool(ledger) and all(isinstance(g.get("from"), int) and g["from"] >= 2
                           for g in ledger),
      [(g.get("id"), g.get("from"), g.get("to")) for g in ledger])

# D2 — the cutoff keeps a LEADING cut and a paginated window honest
win_lim = httpapi._history_window(stores.load_session(SID), 1)
# a limited window snaps back to a TURN boundary by design (`_history_window`), so the
# invariant is not `offset == 3` — it is that NOTHING before the cutoff is ever rendered.
check("D2 a limited window inside the cutoff never renders a message before the cutoff",
      win_lim["offset"] >= 2
      and all(m.get("index", 0) >= 2 for m in win_lim["messages"])
      and [m["content"] for m in win_lim["messages"]] == ["second question", "second answer"],
      {k: win_lim.get(k) for k in ("offset", "total")})

# D3 — a cutoff past the end of the transcript is a DEAD transcript's cutoff.
# It cannot have been set against THIS transcript (the only writer sets it to
# len(messages) of its own moment; the transcript only shrinks via a wipe,
# which now pops it — pin edf05cde9c8d). The 2027-01-01 clamp (offset = the
# transcript length, render nothing) made that state hide a live thread
# FOREVER — measured live 2027-01-02 on session architect (ui_from=546 over
# 112 messages: the operator's new conversation was invisible). The cutoff is
# therefore IGNORED (fail VISIBLE), and the original guarantee — the offset
# is never out of range — still holds: it is 0.
past = stores.load_session(SID)
past["ui_from"] = 99
stores.save_session(past)
win_past = httpapi._history_window(stores.load_session(SID), 0)
check("D3 a cutoff past the transcript is ignored (fail visible), offset in range",
      win_past["offset"] == 0 and len(win_past["messages"]) == 4
      and win_past["ui_from"] == 0,
      {k: win_past.get(k) for k in ("offset", "total", "ui_from")})

# D4 — a corrupt ui_from is ignored, never an exception
bad = stores.load_session(SID)
bad["ui_from"] = "not-a-number"
stores.save_session(bad)
win_bad = httpapi._history_window(stores.load_session(SID), 0)
check("D4 a corrupt ui_from is ignored rather than crashing the meter",
      len(win_bad["messages"]) == 4, len(win_bad.get("messages", [])))
clean = stores.load_session(SID)
clean["ui_from"] = 2
stores.save_session(clean)

# undo restores the visible thread
un = stores.load_session(SID)
un.pop("ui_from", None)
stores.save_session(un)
again = httpapi._history_window(stores.load_session(SID), 0)
check("E1 removing the cutoff shows the whole thread again",
      len(again["messages"]) == 4, len(again.get("messages", [])))

# ---- G: a RUNNING turn must not revert the operator's cutoff -----------------
# 2027-01-01 (measured live): the `sessions.thread_hide` call returned
# `ui_from: 500, messages: 500`, and ONE save later the session file had
# `ui_from: None` again — the turn already running had loaded the session BEFORE the
# cutoff was armed and wrote its whole in-memory dict at its end. `ui_from` joins the
# live-operator fields so its own endpoint records the choice and every writer
# re-applies it.
cut = stores.load_session(SID)
cut.pop("ui_from", None)
stores.save_session(cut)

from longrun.tools import registry as _reg  # noqa: E402
from longrun.tools import tools as _tools  # noqa: E402

live_turn = dict(cut)                            # a turn that loaded BEFORE the cutoff
live_turn["messages"] = list(cut.get("messages") or [])
# DRIVE THE REAL VERB (not stores.live_fields_changed directly): the wiring IS the fix.
res = _tools.execute("sessions.thread_hide", {"session": SID}, run_id="architect")
check("G0 the thread_hide verb arms the cutoff", bool(res) and res.get("ok") is True
      and res.get("ui_from") == 4, res)
stores.save_session(live_turn)                   # ...and the stale turn saves at its end
back_live = stores.load_session(SID)
check("G1 a running turn cannot revert the operator's display cutoff",
      back_live.get("ui_from") == 4, back_live.get("ui_from"))
check("G2 the transcript is still whole after that live save",
      len(back_live.get("messages") or []) == 4, len(back_live.get("messages") or []))
# undo through the VERB, then SAVE the stale turn again and re-read the file
res2 = _tools.execute("sessions.thread_hide", {"session": SID, "undo": True},
                       run_id="architect")
stores.save_session(live_turn)
back_undo = stores.load_session(SID)
check("G3 removing the cutoff is a live choice too (undo survives a stale save)",
      not back_undo.get("ui_from"), back_undo.get("ui_from"))

print("---")
print("7c1d0e5a9b34: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
