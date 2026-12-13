#!/usr/bin/env python3
"""1afa1f8ca9a2 — chat sequential batches collapsible, no todo grouping in chat, gradual level collapse

WHY: 2026-12-14 (operator): the chat nested tool work under random TODO task
groups ("positioning … under the TODO task is not straightforward and seems
random", "remove … the grouping by todo totally, remove todo task from the
chat thread"), while the TRAE IDE folds each run of sequential tool calls +
harness messages between two prose rows into one collapsible batch ("Read 1
file, Searched files 2 times >"). The sidebar ⊞/⊟ must fold gradually by
levels (batches, then turns), not all at once.

Run: python3 tests/acceptance/1afa1f8ca9a2_chat_sequential_batches_collapsible_no_todo_grouping_in_chat_gradual_level_collapse.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


def _fn(src, sig):
    i = src.find(sig)
    assert i >= 0, sig
    j = src.find("\nfunction ", i + 1)
    return src[i:j if j > 0 else len(src)]


T02 = _read("webui/assets/app/02-chat-todos.js")
T05 = _read("webui/assets/app/05-transcript.js")
T04 = _read("webui/assets/app/04-toolcards.js")
CSS = _read("webui/assets/app.css")

# --- A: sequential batches ARE the nesting (TRAE shape) ---
check("A1 work rows are batched via _isSeqWork (toolcard, hinj, think, hnote)",
      "_SEQ_WORK_SEL" in T02 and ".toolcard" in _fn(T02, "_SEQ_WORK_SEL")
      and "details.hinj" in _fn(T02, "_SEQ_WORK_SEL")
      and "div.hnote" in _fn(T02, "_SEQ_WORK_SEL")
      and ".msg.ai.think" in _fn(T02, "_SEQ_WORK_SEL"))
check("A2 a batch is a collapsible <details class=seqgroup> with a TRAE-style label",
      'det.className = "seqgroup"' in _fn(T02, "function _seqAppend")
      and "seqlabel" in _fn(T02, "function _seqAppend")
      and "files read" in _fn(T02, "_SEQ_KIND")
      and "searches" in _fn(T02, "_SEQ_KIND")
      and "harness message" in _fn(T02, "function _seqKindLabel"))
check("A3 _logAppend routes ONLY work rows into batches; prose breaks the run",
      "_isSeqWork(el)" in _fn(T02, "function _logAppend"))
check("A4 growing a batch repaints its summary (counts stay live)",
      "_seqPaint(last)" in _fn(T02, "function _seqAppend")
      and "_seqPaint(det)" in _fn(T02, "function _seqAppend"))
check("A5 dropping a harness row repaints / removes the batch it leaves",
      "closest(\"details.seqgroup\")" in T05
      and "seq.remove()" in _fn(T05, "function harnessDrop"))
check("A6 batch CSS exists (one fold row, indented kids)",
      ".seqgroup > summary" in CSS and ".seqgroup .seq-kids" in CSS)

# --- B: NO todo grouping in the chat thread ---
check("B1 the todo section record is never appended to the chat log",
      "$(\"log\").appendChild(det)" not in _fn(T05, "function _mkSection")
      and "_turnGroupKids" not in _fn(T05, "function _mkSection"))
check("B2 _openSection never wraps work in a todo section (tracks the id only)",
      "_mkSection" not in _fn(T02, "function _openSection")
      and "_activeScope = null" in _fn(T02, "function _openSection"))
check("B3 _logAppend never routes through a todo scope",
      "_activeScope" not in _fn(T02, "function _logAppend")
      and "_openSection(" in _fn(T02, "function _logAppend"))
check("B4 node scroll refuses detached records (no fake jump to the top)",
      "!det.isConnected" in _fn(T02, "function _scrollToNode"))
check("B5 _saveTodoOpenState listener also watches seqgroup folds",
      "details.seqgroup" in T04)

# --- C: gradual collapse by levels on the sidebar button ---
check("C1 the cycle walks batches, then turns, then expand",
      "collapse tool sequences" in _fn(T02, "_GROUP_CYCLE_LABELS")
      and "collapse turns" in _fn(T02, "_GROUP_CYCLE_LABELS")
      and "expand all turns and sequences" in _fn(T02, "_GROUP_CYCLE_LABELS"))
check("C2 level 1 folds ONLY batches (turns stay open), level 2 also folds turns",
      "_allSeqs().forEach" in _fn(T02, "function _applyGroupCycle")
      and "state === 0" in _fn(T02, "function _applyGroupCycle")
      and "state < 2" in _fn(T02, "function _applyGroupCycle"))
check("C3 the group button visibility follows batches+turns, not todos",
      'querySelectorAll("details.seqgroup, details.tgroup")' in T02)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
