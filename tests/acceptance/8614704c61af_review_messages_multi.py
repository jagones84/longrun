#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (Source Control review: ONE-OR-MORE operator messages ("messaggi o piu' AI review").) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""8614704c61af — Source Control review: ONE-OR-MORE operator messages ("messaggi o piu' AI review").

Operator (2026-12-07): *"nella review la barra review devo poter mettere uno o piu'
messaggi per specializzare la review stessa fatta dalla AI. messaggi o piu' AI review.
… quelle funzioni sono chiamabili da TOOLS … con inputs i commit che si vuole
verificare etc"*.

Pinned here (deterministic, NO model call):
  * `repogit._as_messages` normalises instructions to a list of messages — a
    multi-line STRING (one message per line) or an explicit LIST, empty/blank
    lines dropped, each message capped;
  * the reviewer prompts render EVERY message, NUMBERED, so the model must apply
    them all (both `_review_prompt` for Review Diff and `_orient_prompt` for Orient);
  * `POST /api/git/review` accepts a `messages` list (falls back to `instructions`);
  * the `git.review` TOOL exposes a `messages` array and the structured handler
    passes it through — the same capability the panel has, callable by an agent;
  * the panel's instructions box is a MULTI-LINE textarea (`data-gitrev-instr`) and
    every Review Diff run is STACKED in `GIT_STATE.reviewRuns` (several AI reviews).

Run: python3 tests/acceptance/8614704c61af_review_messages_multi.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.core import git_analysis as GA  # split 2026-12-08: moved helpers

UI = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8").read()
CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()
API = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
           encoding="utf-8").read()
TOOLS = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"),
             encoding="utf-8").read()
REG = open(os.path.join(REPO, "src", "longrun", "tools", "registry.py"),
           encoding="utf-8").read()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- 1. _as_messages: str (multi-line) and list normalise to a list of messages -----
check("norm: a multi-line STRING becomes one message per non-empty line",
      GA.as_messages("focus on security\n\n  check error handling  \n") ==
      ["focus on security", "check error handling"])
check("norm: an explicit LIST is filtered (blank entries dropped)",
      GA.as_messages(["  keep it minimal ", "", "no typo"]) == ["keep it minimal", "no typo"])
check("norm: empty / falsy gives no messages",
      GA.as_messages(None) == [] and GA.as_messages("") == [] and GA.as_messages([]) == [])
check("norm: a single-line string is exactly one message",
      GA.as_messages("just review the auth flow") == ["just review the auth flow"])
check("norm: each message is capped to 1000 chars",
      len(GA.as_messages("x" * 5000)[0]) == 1000)

# --- 2. the prompts render EVERY message, numbered --------------------------------
_base = {"scope": {"range": "abc..def"}, "commits": [], "files": []}
p = G._review_prompt(_base, [], ["focus on security", "ignore formatting"])
check("prompt: Review Diff lists every operator message, numbered",
      "1. focus on security" in p and "2. ignore formatting" in p
      and "apply EVERY one of these" in p)
po = G._orient_prompt(_base, ["group by module", "tests last"])
check("prompt: Orient lists every operator message, numbered",
      "1. group by module" in po and "2. tests last" in po)
check("prompt: a multi-line STRING is treated the same as a list",
      G._review_prompt(_base, [], "a\nb").count("Extra instructions") == 1
      and "1. a" in G._review_prompt(_base, [], "a\nb"))

# --- 3. the API accepts `messages` ------------------------------------------------
check("api: POST /api/git/review reads `messages` (falls back to `instructions`)",
      'b.get("messages") if b.get("messages") is not None' in API)

# --- 4. the TOOL exposes + passes `messages` (agent-callable) ----------------------
check("tool: the git schema advertises a `messages` array",
      '"messages": {"type": "array", "items": {"type": "string"}' in REG)
check("tool: the review subtool field list carries messages + scope",
      '"review": ["repo", "shas", "scope", "mode", "instructions", "messages", "model"]' in REG)
check("tool: the structured handler passes `messages` to review_ai/review_orient",
      'args.get("messages") if args.get("messages") is not None' in TOOLS
      and "instructions=instr" in TOOLS)

# --- 5. the UI: multi-line box + stacked runs ------------------------------------
check("ui: the instructions box is a multi-line textarea (one message per line)",
      '<textarea class="gitrev-instr" data-gitrev-instr="1" rows="2"' in UI
      and 'aria-label="review instructions, one message per line"' in UI)
check("ui: Review Diff collects one message per line and sends `messages`",
      "function _gitReviewMsgs()" in UI and ".split(\"\\n\")" in UI
      and "messages: msgs" in UI)
check("ui: every run is STACKED so several AI reviews can be compared",
      "reviewRuns: []" in UI and "GIT_STATE.reviewRuns = [{" in UI
      and "gitrv-airuns" in UI and "AI reviews" in UI)
check("css: the multi-line box and the stacked AI-review cards are styled",
      ".gitsc .gitrev-instr { flex: 1 1 auto; min-width: 0; min-height: 40px;" in CSS
      and ".gitsc .gitrv-airuns {" in CSS and ".gitsc .gitrv-airun {" in CSS)
check("ui: Ctrl/Cmd+Enter runs the review (plain Enter stays a newline)",
      'ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)' in UI)

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
