#!/usr/bin/env python3
"""62f4b0bfa63e — the Architect's role seed states it ORGANISES and DELEGATES, and
never duplicates the identity the built-in prompt already pins.

WHY (2026-12-08, operator: *"why you do the work instead of delegating in parallel?
fix your default role.md / pormpt … i put you with glm5 expensive model so you cannot
do work, you shall organize and delegate with it"*, and *"hardcode pormpts architect
from role.md no duplication"* — `role.md` there is his own spelling of the role file: no such file is cited or read by this test).

The seed `role_seeds_data/architect.md` is the DEFAULT
body handed to the architect and the telegram resident at boot
(`role_seeds.py:seed_resident_roles`). It described the delivery loop but never stated
the ORCHESTRATION DUTY at its top, so the default role permitted — even implied — that
the Architect implements its own work: the exact failure the operator pays an expensive
model to avoid. It also RESTATED identity facts the built-in `prompt.py` architect
section already pins verbatim, i.e. two copies of one truth that drift.

Contract:
  A the section title is present verbatim
  B the orchestration duty is stated (orchestrator, decomposition + dispatch, STOP)
  C parallelism-by-default, one-worktree-per-delegate, the read-only/substrate
    exception, and the three model tiers are all stated
  D it sits NEAR THE TOP: before the operating principles
  E the built-in's duplicated identity strings are GONE (no second copy)

Deterministic and offline: it reads one file and asserts on its text.
Run: python3 tests/acceptance/62f4b0bfa63e_architect_role_seed_keeps_the_orchestration_and_delegation_discipline_and_does_not_duplicate_the_built_in_identity.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SEED = os.path.join(REPO, "src", "longrun", "agent", "role_seeds_data", "architect.md")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


with open(SEED, encoding="utf-8") as _f:
    BODY = _f.read()

TITLE = "## Organise and delegate — you do not do the work yourself"

# ---- A. the section exists, with the exact title ---------------------------
check("A1 the section title is present verbatim", TITLE in BODY,
      [ln for ln in BODY.splitlines() if ln.startswith("## ")])

# ---- B. the orchestration duty is stated -----------------------------------
check("B1 the role says it is an ORCHESTRATOR", "ORCHESTRATOR" in BODY)
check("B2 its output is a DECOMPOSITION plus a dispatch, not a diff",
      "DECOMPOSITION" in BODY and "dispatch" in BODY)
check("B3 it names the failure mode and the STOP",
      "STOP" in BODY and "failure mode this role exists to stop" in BODY)

# ---- C. the four disciplines + the model tiers -----------------------------
check("C1 parallelism is the default, in ONE batch",
      "PARALLELISM is the default" in BODY and "ONE batch" in BODY)
check("C2 one worktree per delegate, committed, then merge --no-ff",
      "ONE WORKTREE PER DELEGATE" in BODY and "worktree" in BODY
      and "merge --no-ff" in BODY and "COMMIT" in BODY.upper())
check("C3 the ONE exception: read-only verification + exclusive substrate tools",
      "READ-ONLY" in BODY and "WRITE THE SUBSTRATE" in BODY
      and "agent.*" in BODY and "webui.*" in BODY)
# 2026-12-20 (operator routing order, evo/arch-loop-fix): the tiers follow the
# LIVE routing — Ember 1.1 primary, Ember fallback. The three refs this check
# was written for (contributor / deepseek-v4.1-flash / glm-5.3-flash) are the
# previous roster: deepseek direct is network-unreachable from the DGX and glm
# is out of every chain, so the seed must not prescribe them any more.
check("C4 the model tiers are named (live routing)",
      all(ref in BODY for ref in (
          "openrouter:meta/muse-ember-1.1",
          "openrouter:meta/muse-ember")),
      [r for r in ("openrouter:meta/muse-ember-1.1",
                   "openrouter:meta/muse-ember") if r not in BODY])
check("C5 a heavy local GGUF is refused for a delegate",
      "Never pick a heavy local GGUF" in BODY)

# ---- D. it sits NEAR THE TOP, before the operating principles --------------
_i_new = BODY.find(TITLE)
_i_principles = BODY.find("## Operating principles")
check("D1 the section precedes 'Operating principles'",
      _i_new != -1 and _i_principles != -1 and _i_new < _i_principles,
      (_i_new, _i_principles))

# ---- E. no second copy of what the built-in prompt already pins -----------
# The built-in `prompt.py` architect section states: 'you act on the backend state,
# never on the graphical objects ... never try to "click" or scrape the UI', the
# 'PERMANENT, UNDELETABLE, STATELESS' identity, and the exclusive `namespace.tool`
# list. The seed must POINT at it, not restate it (operator: 'no duplication').
check("E1 the seed does NOT restate the built-in identity string",
      "act on the backend state, never on the graphical objects" not in BODY)
check("E2 the seed does NOT restate the backend-only automation core line",
      "backend-only automation core" not in BODY)
check("E3 the seed does NOT tell the agent to click/scrape the UI",
      "scrape the interface" not in BODY.lower()
      and "graphical objects" not in BODY.lower())
check("E4 the seed POINTS at the built-in instead",
      "pinned by the built-in section of your prompt" in BODY)

# ---- F. the operator-feedback closing rule lives in the SEED, not only in the
# runtime file. 2026-12-08: the section was written live into
# ~/.longrun/data/roles/architect.md by the operator's own instruction and never
# mirrored into the seed, so a FRESH INSTALL and the `POST /api/roles/restore`
# 'restore default' button would have DROPPED the rule (role_seeds.py seeds the
# runtime ROLE.md FROM this file). These two checks are what makes that impossible.
check("F1 the seed carries the operator-feedback heading",
      "## ALWAYS close with operator feedback" in BODY)
check("F2 the seed carries the closing-rule sentence verbatim",
      "A turn that only reports 'done' is incomplete." in BODY)

# ---- G. the seed stops restating what the LIVE delegation section computes.
# 2026-12-08 (operator: "non voglio duplicazioni … ognuno deve dire cose sue
# specifiche per il suo posto e livello"): the seed hand-wrote who the Architect can
# reach ('architect.py:1839') and the concurrency figure ('max_parallel: 8') — facts
# that go stale the moment the org chart or the config moves, while the built-in
# `delegation` section is generated at prompt time from the LIVE chart and cannot.
# The seed also sat EARLIER in the prompt than the correct, computed section, so a
# contradiction would resolve in favour of the stale copy.
check("G1 the stale computed facts are gone",
      "architect.py:1839" not in BODY and "max_parallel: 8" not in BODY,
      [ln for ln in BODY.splitlines()
       if "architect.py:1839" in ln or "max_parallel: 8" in ln])
check("G2 the discipline section points at the LIVE delegation section",
      "## Choosing the delegation surface" in BODY
      and "generated from the LIVE org chart" in BODY)

# ---- H. coordination + the restart fact the operator asked for. 2026-12-08:
# "deliver parallel agents with coordinating them — even if they run in parallel shall
# know exactly what to do, that's your job" and "sometimes the restart is needed to
# make a fix effective after a modification".
check("H1 the role COORDINATES parallel workers and serialises on overlap",
      "You COORDINATE the parallel workers" in BODY and "SERIALISE" in BODY)
check("H2 the Delivery section says a merge needs a restart, pointing at the built-in",
      "harness.restart" in BODY and "reload" in BODY
      and "ActiveEnterTimestamp" not in BODY)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
