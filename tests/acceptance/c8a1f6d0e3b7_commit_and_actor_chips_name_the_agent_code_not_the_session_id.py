#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the commit/actor chip names the AGENT code (A<n>), never a raw session id.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""c8a1f6d0e3b7 — the commit/actor chip names the AGENT code (A<n>), never a raw session id.

Operator (2026-12-31), on the green 12-char code the Source Control graph printed beside
every commit row: *"that green code in src panel what is? The commit code or the agent
code? Agent code shall be used, the brief A# code"*. The chip IS `_gitActorChip` over
`repogit._actor_of` — and the `Agent:` trailer that `evolve.commit` stamped carried the
calling run id (`0f3d55228d16`), so the graph repeated a session id instead of `A36`.

Contract:
  A  `_actor_label` turns an `A<n> · <session>` trailer into the bare agent code and
     keeps the session for the tooltip; a bare session id the registry knows resolves
     to its `A<n>`; an UNKNOWN string is passed through untouched (never clipped, it may
     be an explicit name);
  B  `session_label` writes `A<n> · <sid>` for BOTH commit doors (repogit.commit via
     `_commit_actor`, and the evolve tool via `evolution.commit`) so git history is
     readable, not only the panel;
  C  an already-`A<n>` value is never doubled;
  D  `_actor_of` resolves through the map it is GIVEN (one registry read per report);
  E  the renderer keeps the session in the tooltip when the label dropped it.

Deterministic: the real resolver over a stubbed registry map.
Run: python3 tests/acceptance/c8a1f6d0e3b7_commit_and_actor_chips_name_the_agent_code_not_the_session_id.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v-c8a1f6d0e3b7-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "no-such.db")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as R  # noqa: E402

RESULTS = []
SID = "0f3d55228d16aaaa"
MAP = {SID: "A36", "deadbeefcafe0000": "A25"}


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# --- A. the label the chip shows ------------------------------------------------
check("A1 an `A<n> · session` trailer shows the bare agent code",
      R._actor_label("A36 · " + SID, MAP) == ("A36", SID), R._actor_label("A36 · " + SID, MAP))
check("A2 a bare session id the registry knows resolves to its A<n>",
      R._actor_label(SID, MAP) == ("A36", SID), R._actor_label(SID, MAP))
check("A3 an UNKNOWN trailer string is passed through untouched (never clipped clobbering a name)",
      R._actor_label("A36 Web UI Engineer", MAP) == ("A36 Web UI Engineer", ""),
      R._actor_label("A36 Web UI Engineer", MAP))
check("A3b a BARE hex id the registry does NOT know keeps the short 8-char form",
      R._actor_label("deadbeefcafe9999", MAP) == ("deadbeef", ""),
      R._actor_label("deadbeefcafe9999", MAP))
orig_map = R._session_agent_ids
R._session_agent_ids = lambda: dict(MAP)      # stub the ONE registry read
check("A3c with NO map given the resolver still reads the registry (never a silent fragment)",
      R._actor_label(SID) == ("A36", SID), R._actor_label(SID))
check("A4 the actor object carries the session it resolved from",
      R._actor_of("jagones84", "a@b.c", "jagones84", "a@b.c",
                  "evo(x): s\n\nAgent: " + SID, sid2aid=MAP).get("session") == SID,
      R._actor_of("jagones84", "a@b.c", "jagones84", "a@b.c", "Agent: " + SID, sid2aid=MAP))
check("A5 the label the graph prints for that commit is the AGENT code, never the session id",
      R._actor_of("j", "a@b.c", "j", "a@b.c", "s\n\nAgent: " + SID, sid2aid=MAP)["label"] == "A36",
      R._actor_of("j", "a@b.c", "j", "a@b.c", "s\n\nAgent: " + SID, sid2aid=MAP))

# --- B. what the writers stamp --------------------------------------------------
check("B1 `session_label` writes `A<n> · <session>` so git history is readable too",
      R.session_label(SID, MAP) == "A36 · " + SID, R.session_label(SID, MAP))
check("B2 a session the registry does NOT know is left as the raw id (never guessed)",
      R.session_label("nosuchsession", MAP) == "nosuchsession",
      R.session_label("nosuchsession", MAP))
check("B3 an empty agent stamps nothing", R.session_label("", MAP) == "", "")

# --- C. never doubled -----------------------------------------------------------
check("C1 an already-`A<n> · session` value is not doubled",
      R.session_label("A36 · " + SID, MAP) == "A36 · " + SID,
      R.session_label("A36 · " + SID, MAP))

# --- D/E. the renderer keeps the provenance in the tooltip ---------------------
js = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
_actor = js[js.index("function _gitActorChip"):js.index("/* 2026-12-09 (operator: ", js.index("function _gitActorChip"))] if "function _gitActorChip" in js else ""
check("D1 the CHIP's own tooltip names the session the label dropped",
      "a.session" in _actor and "session " in _actor, _actor[:300])

# --- E. the evolve tool stamps the SAME shape as the repogit writer -------------
ev = open(os.path.join(REPO, "src", "longrun", "core", "evolution.py"), encoding="utf-8").read()
check("E1 `evolution.commit` resolves its agent through the ONE helper",
      ".session_label(" in ev and "from longrun.core import repogit as _rg" in ev
      and "._session_label(" not in ev, "")
# the SECRETARY of the report: the trailer text the evolve tool actually writes
# resolves to the A-code, not to the run id (the runtime half of E1).
check("E2 the resolved trailer the evolve tool stamps is `A<n> · <session>`",
      R.session_label(SID) == "A36 · " + SID, R.session_label(SID))
R._session_agent_ids = orig_map   # never leave the stub behind

print("\n---\nc8a1f6d0e3b7: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
