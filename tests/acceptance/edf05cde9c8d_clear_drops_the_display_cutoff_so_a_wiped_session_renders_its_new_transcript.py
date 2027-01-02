#!/usr/bin/env python3
"""edf05cde9c8d — a wipe kills the display cutoff with its transcript.

WHY (measured live, 2027-01-02, session `architect`): the operator watched
the Architect thread "reset itself": the chat rendered only the live tail
of the running turn, and NONE of the new conversation (his two messages
and their answers were all in the store). The session had been cleared at
05:30:27; the wipe emptied `messages` — and left `ui_from = 546` standing,
the graphical-hide cutoff set against the PREVIOUS transcript. The new
transcript had 112 messages, so `/api/history`'s window (`i >= ui_from`)
was empty by construction: everything the operator wrote after the clear
was invisible, forever.

The class (the wipe body's own doctrine, stores.wipe_transcript): a field
that describes the transcript is enrolled in the wipe the day it is born,
or it lies about the next transcript — the ctx meter survived a wipe the
same way on 2027-01-01 (pin 3e9b73d57159). `ui_from` (born 2027-01-01,
pin 7c1d0e5a9b34) was never enrolled.

  W1 `wipe_transcript` pops `ui_from` (and still empties the transcript);
  C1 the full door — `clear_session` on a saved session with a cutoff —
     reloads with NO `ui_from` and an empty transcript;
  H1 a session ALREADY poisoned (cutoff past the end of its transcript)
     renders its whole new transcript through `_history_window` — a
     display cutoff fails VISIBLE, never invisible;
  H2 a legitimate cutoff still hides exactly what it should;
  H3 a cutoff AT the end (just hidden, nothing new yet) still hides all.

Deterministic: throwaway dirs, no server, no network.
Run: python3 tests/acceptance/edf05cde9c8d_clear_drops_the_display_cutoff_so_a_wiped_session_renders_its_new_transcript.py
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
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="pin-uifrom-wipe-")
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
from longrun.memory import stores  # noqa: E402

now = time.time()


def _msgs(n_turns):
    out = []
    for i in range(n_turns):
        out.append({"role": "user", "content": "question %d" % i, "ts": now + 2 * i})
        out.append({"role": "assistant", "content": "answer %d" % i, "ts": now + 2 * i + 1})
    return out


# ---- W1: the wipe body drops the cutoff --------------------------------------
sess = {"id": "wipeBody01", "title": "t", "created": now, "workspace": REPO,
        "messages": _msgs(3), "tool_cards": [], "injects": [], "ui_from": 546}
out = stores.wipe_transcript("wipeBody01", dict(sess))
check("W1.1 wipe_transcript empties the transcript", out.get("messages") == [])
check("W1.2 wipe_transcript drops ui_from with it", "ui_from" not in out,
      out.get("ui_from"))

# ---- C1: the full clear door ---------------------------------------------------
SID = "wipeDoor01"
stores.save_session({"id": SID, "title": "t", "created": now, "workspace": REPO,
                     "messages": _msgs(4), "tool_cards": [], "injects": [],
                     "ui_from": 546})
stores.clear_session(SID)
back = stores.load_session(SID)
check("C1.1 clear_session leaves an empty transcript",
      (back or {}).get("messages") == [], (back or {}).get("messages"))
check("C1.2 clear_session leaves NO ui_from behind",
      "ui_from" not in (back or {}), (back or {}).get("ui_from"))

# ---- H1: an already-poisoned session renders again -----------------------------
poisoned = {"id": "poisoned01", "title": "t", "created": now, "workspace": REPO,
            "messages": _msgs(3), "tool_cards": [], "injects": [], "ui_from": 546}
w = httpapi._history_window(poisoned, 500)
check("H1.1 a cutoff past the transcript end hides NOTHING",
      len(w.get("messages") or []) == 6, len(w.get("messages") or []))
check("H1.2 the window reports the cutoff as cleared",
      w.get("ui_from") == 0, w.get("ui_from"))

# ---- H2/H3: the legitimate cutoff is untouched ---------------------------------
legit = {"id": "legit01", "title": "t", "created": now, "workspace": REPO,
         "messages": _msgs(3), "tool_cards": [], "injects": [], "ui_from": 2}
w = httpapi._history_window(legit, 500)
check("H2 a legitimate cutoff still hides the earlier turns",
      [m.get("index") for m in w.get("messages") or []] == [2, 3, 4, 5],
      [m.get("index") for m in w.get("messages") or []])
hidden = dict(legit, ui_from=6)
w = httpapi._history_window(hidden, 500)
check("H3 a cutoff AT the end still hides everything (nothing new yet)",
      (w.get("messages") or []) == [], w.get("messages"))

print("edf05cde9c8d: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
