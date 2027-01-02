#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the REMAINS loop CONVERGES: reality-checked items, prior-task evidence, per-task cap reported.) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""86a3015f2d7b — the REMAINS loop CONVERGES: reality-checked items, prior-task evidence, per-task cap reported.

WHY (operator, 2026-12-30, live session ed002625fb17): the optional REMAINS
modality re-opened turns whose work was already finished:

  A) a closing block ``**REMAINS**`` + ``- nothing`` + a trailing ``STATUS: DONE``
     line was read as ONE open item ("STATUS: DONE"), so a turn that declared
     NOTHING open was re-opened on its own status line;
  B) an item whose cited branch was already merged into HEAD ("merge … is
     Architect's call; autodebug 20261229-1855 close-out") re-opened the turn on
     work the cited history already proves done;
  C) a REMAINS continuation turn that ran no tool tripped the EVIDENCE GATE and
     made the agent re-run `git merge-base` ancestry checks the TASK had already
     run one turn earlier.

This pins the converged contract: an empty word ENDS the block; every item is
checked against REALITY (a commit/branch already an ancestor of HEAD, a closed
register entry, an item that is not this agent's action) and resolved items are
dropped — with nothing genuinely open left there is NO re-open; the cap is per
TASK and its stop is REPORTED; and a continuation turn counts the task's prior
evidence so the gate never forces a redundant verification.

Run: python3 tests/acceptance/86a3015f2d7b_remains_loop_converges_reality_checked_items_prior_task_evidence_per_task_cap_reported.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

# Self-contained isolation (the battery already sets these; setdefault keeps its
# values, a direct run gets its own temp home instead of the operator's).
_TMP = tempfile.mkdtemp(prefix="remains-converge-")
for _k, _leaf in (("LONGRUN_REMAINS_DIR", "remains"), ("LONGRUN_DATA_DIR", "data"),
                  ("LONGRUN_DATA_HOME", "home"), ("LONGRUN_CONFIG_DIR", "cfg"),
                  ("LONGRUN_SESSIONS_DIR", "sessions"), ("LONGRUN_GRAPH_DIR", "graphs")):
    _p = os.path.join(_TMP, _leaf)
    os.environ.setdefault(_k, _p)
    os.makedirs(os.environ[_k], exist_ok=True)
os.environ.setdefault("LONGRUN_DB", os.path.join(_TMP, "events.db"))

from longrun.plan import remains_loop  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


#: The EXACT live closing block that re-opened the turn (session ed002625fb17).
ED002 = "**DONE**\n- landed the gate\n\n**VERIFIED**\nran the pins\n\n**REMAINS**\n- nothing\n\nSTATUS: DONE\n"

# ---- A) an empty word ENDS the block ---------------------------------------
check("A1 the live block (nothing + trailing STATUS line) yields NO items",
      remains_loop.parse_remains(ED002) == [], remains_loop.parse_remains(ED002))
check("A2 a real item BEFORE the empty word is still read",
      remains_loop.parse_remains("**REMAINS**\nwire the UI\nnothing\nSTATUS: DONE")
      == ["wire the UI"],
      remains_loop.parse_remains("**REMAINS**\nwire the UI\nnothing\nSTATUS: DONE"))
check("A3 a bare 'nothing' is unchanged",
      remains_loop.parse_remains("**REMAINS**\nnothing") == [])

# ---- B) the continuation mark has ONE home ---------------------------------
_CONT = remains_loop.message(["wire the UI"])
check("B1 message() carries the continuation mark",
      remains_loop.is_continuation_message(_CONT) is True)
check("B2 a real request is NOT a continuation",
      remains_loop.is_continuation_message("please fix the parser") is False)
check("B3 the exact live reopen sentence is recognised",
      remains_loop.is_continuation_message(
          "The previous turn closed with these items still OPEN (its own REMAINS "
          "block). Continue working on them; when nothing remains, report it in "
          "REMAINS as nothing.\n- STATUS: DONE") is True)

# ---- a throwaway repo: merged vs still-unmerged citations ------------------
def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=30,
                          env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


def _sha(cwd):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True,
                          text=True).stdout.strip()


GRO = tempfile.mkdtemp(prefix="remains-git-")
_git(GRO, "init", "-q")
_INIT_BRANCH = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=GRO,
                              capture_output=True, text=True).stdout.strip() or "master"
_git(GRO, "commit", "-q", "--allow-empty", "-m", "base")
_BASE = _sha(GRO)
_git(GRO, "branch", "evo/merged")
_git(GRO, "checkout", "-q", "-b", "evo/unmerged")
_git(GRO, "commit", "-q", "--allow-empty", "-m", "work")
_UNMERGED = _sha(GRO)
_git(GRO, "checkout", "-q", _INIT_BRANCH)

# ---- C) git-ancestry reality check -----------------------------------------
_o, _r = remains_loop.resolve_items(["merge evo/merged into the trunk"], repo_root=GRO)
check("C1 a branch already merged into HEAD is RESOLVED",
      _o == [] and _r and _r[0]["why"] == ["cited_done"], (_o, _r))
_o, _r = remains_loop.resolve_items(["finish evo/unmerged work"], repo_root=GRO)
check("C2 a still-unmerged branch keeps the item OPEN",
      _o == ["finish evo/unmerged work"] and _r == [], (_o, _r))
_o, _r = remains_loop.resolve_items(["verify commit " + _BASE], repo_root=GRO)
check("C3 a commit already in HEAD is RESOLVED", _o == [] and _r, (_o, _r))
_o, _r = remains_loop.resolve_items(["verify commit " + _UNMERGED], repo_root=GRO)
check("C4 a commit NOT in HEAD keeps the item OPEN",
      _o == ["verify commit " + _UNMERGED] and _r == [], (_o, _r))
_o, _r = remains_loop.resolve_items(
    ["re-read src/longrun/plan/remains_loop.py"], repo_root=GRO)
check("C5 a FILE PATH citation is neither resolved nor fatal (stays open)",
      _o == ["re-read src/longrun/plan/remains_loop.py"] and _r == [], (_o, _r))

# ---- D) register entry closed ----------------------------------------------
REG = tempfile.mkdtemp(prefix="remains-reg-")
with open(os.path.join(REG, "20261229-1855-agentcall-wait--FIXED-20261229.md"),
          "w", encoding="utf-8") as fh:
    fh.write("---\nstatus: fixed\n---\n")
with open(os.path.join(REG, "20261230-0100-still-open.md"), "w", encoding="utf-8") as fh:
    fh.write("---\nstatus: open\n---\n")
_o, _r = remains_loop.resolve_items(["close autodebug 20261229-1855"], register_dir=REG)
check("D1 a FIXED register entry is RESOLVED", _o == [] and _r, (_o, _r))
_o, _r = remains_loop.resolve_items(["close autodebug 20261230-0100"], register_dir=REG)
check("D2 an OPEN register entry keeps the item OPEN",
      _o == ["close autodebug 20261230-0100"] and _r == [], (_o, _r))

# ---- E) an item that is NOT this agent's action ----------------------------
_o, _r = remains_loop.resolve_items(["merge is Architect's call"], repo_root=GRO)
check("E1 a not-ours item is dropped (never re-opened)",
      _o == [] and _r and _r[0]["why"] == ["not_this_agent"], (_o, _r))

# ---- F) the EXACT live composite item --------------------------------------
LIVE_ITEM = ("merge is Architect's call; autodebug 20261229-1855 close-out after "
             "merge+restart proof.")
_o, _r = remains_loop.resolve_items([LIVE_ITEM], repo_root=GRO, register_dir=REG)
check("F1 the live composite item resolves on BOTH clauses",
      _o == [] and len(_r) == 1, (_o, _r))

# ---- G) decide(): the loop CONVERGES --------------------------------------
SID = "86a3015f2d7b-remains"
ON = {"enabled": True, "max_rounds": 3}
remains_loop.reset(SID)
_dec = remains_loop.decide(SID, "**REMAINS**\n- " + LIVE_ITEM, cfg=ON,
                           repo_root=GRO, register_dir=REG)
check("G1 already-done items => NO re-open (reason remains_resolved)",
      _dec.get("continue") is False and _dec.get("reason") == "remains_resolved", _dec)
check("G2 the resolved item is reported to the caller",
      (_dec.get("resolved") or [{}])[0].get("item") == LIVE_ITEM, _dec)
remains_loop.reset(SID)
_dec = remains_loop.decide(SID, "**REMAINS**\n- wire the UI widget", cfg=ON)
check("G3 a genuinely-open item still CONTINUES (loop not removed)",
      _dec.get("continue") is True and _dec.get("reason") == "remains_open", _dec)
remains_loop.reset(SID)
_dec = remains_loop.decide(SID, ED002, cfg=ON)
check("G4 the live block does NOT re-open (reason remains_empty)",
      _dec == {"continue": False, "reason": "remains_empty", "items": []}, _dec)
remains_loop.reset(SID)
for _ in range(3):
    remains_loop.bump(SID)
_dec = remains_loop.decide(SID, "**REMAINS**\n- wire the UI widget", cfg=ON)
check("G5 the per-task cap STOPS the loop (reason remains_max_rounds)",
      _dec.get("continue") is False and _dec.get("reason") == "remains_max_rounds"
      and _dec.get("rounds") == 3, _dec)
remains_loop.reset(SID)

# ---- H) the evidence gate stands down on a continuation --------------------
from longrun.agent import agent as A  # noqa: E402

_CONT = remains_loop.message(["wire the UI widget"])
_SESS_CONT = {"messages": [{"role": "user", "content": _CONT}],
              "tool_cards": [{"tool": "shell.exec", "ok": True}]}
check("H1 a continuation turn inherits the task's evidence",
      A._prior_task_evidence(_SESS_CONT, _CONT) is True)
check("H2 a REAL request starts a fresh task (no inherited evidence)",
      A._prior_task_evidence(_SESS_CONT, "please fix the parser") is False)
check("H3 a continuation with NO recorded tool evidence still gates",
      A._prior_task_evidence({"messages": [{"role": "user", "content": _CONT}],
                              "tool_cards": []}, _CONT) is False)

# ---- I) httpapi: continuation detection + reported stop --------------------
from longrun.core import httpapi as H  # noqa: E402

check("I1 the continuation mark as the last user message reads as a continuation",
      H._is_remains_continuation({"messages": [{"role": "user", "content": _CONT}]}) is True)
check("I2 a real request is NOT a continuation",
      H._is_remains_continuation({"messages": [{"role": "user", "content": "fix it"}]}) is False)
_HTTP = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8").read()
check("I3 a capped/resolved stop is REPORTED (remains.loop stopped)",
      'status="stopped"' in _HTTP and "remains_resolved" in _HTTP)

# ---- J) the source contract is complete ------------------------------------
_AG = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
check("J1 every evidence gate consults the prior-task evidence flag",
      _AG.count("not _prior_evidence") == 3, _AG.count("not _prior_evidence"))
_PROMPT = open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py"), encoding="utf-8").read()
check("J2 the reply-format spec states the reality-checked REMAINS rule",
      "the harness verifies each item and stops the loop when none is genuinely open" in _PROMPT
      and "an item the cited history already proves done" in _PROMPT.lower())

for _d in (_TMP, GRO, REG):
    shutil.rmtree(_d, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
