#!/usr/bin/env python3
"""fe32740e830a — shell can no longer curl around the dual-permission gate.

Incident: session b7329cccf94c got a correct 126 on job.get (no Teamorg
grant), then the agent lifted LONGRUN_TOKEN from the repo .env via shell
and curled POST /api/jobs/J22/dispatch around the gate. 79bc40383511 scrubbed
the token from observations but did NOT stop the bypass itself.

Fixes pinned:
  E1 denial message names FULL as non-bypass + tells operator the exact
     grant and states the gate is OPERATOR-ONLY: a teammate `dispatch` does
     NOT bypass it (the teammate's own session is gated identically), and
     never shell/curl. 7597c6d8188c: `job.*` is a DELEGATION gate now (org position,
     not a grant) — its own one-truth pair is pinned separately (E1e).
     v618-E1f (2026-12-02): the OLD copy advertised `dispatch` as a shortcut;
     measured live it is not (an org-split probe saw A54 -> A52 -> A48 all
     refuse kb.notebook_delete with exit=126), so the copy now says the
     truth and E1f pins the per-session denial on the exact live tool.
  E2 shell hard-deny blocks the bypass ingredients: LONGRUN_TOKEN,
     grep of .env, curl to the local API jobs/agents/teams/architect
     (both 127.0.0.1 and localhost).
  E3 prompt copy states the OTHER gated namespaces are OPERATOR-ONLY, that a
     missing grant there is NOT fixed by `dispatch`, and disambiguates it from
     `job.dispatch` (waves, coordinator-owned, no shell needed).

Deterministic: temp dirs, no server, no model, no network.
Run: python3 tests/acceptance/fe32740e830a_permit_shell_bypass.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v618-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.tools import registry as REG  # noqa: E402
from longrun.agent import architect as LRA  # noqa: E402
from longrun.memory import stores as STORES  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


SID = "v618-gate-probe"
STORES.get_or_create_session(SID)
LRA.set_session_access(SID, False)

# E1: denial is actionable (FULL named, grant path, alternative, no shell)
_ok, _why = LRA.check_dual_permission("team.member_add", SID)
check("E1a denial names FULL as non-bypass",
      _ok is False and "approvals.mode=full does NOT" in _why, _why)
check("E1b denial gives the exact grant call",
      "/api/architect/access" in _why and "allow_architect" in _why)
check("E1c denial states OPERATOR-ONLY (dispatch does not bypass) and forbids shell/curl",
      "`dispatch`" in _why and "OPERATOR-ONLY" in _why and "never shell/curl" in _why)
_d, _r = REG.classify("team.member_add", {"run_id": SID})
check("E1d classify and execute paths deny identically (one truth)",
      _d == "denied" and _r == _why)
# 7597c6d8188c: `job.*` is a DELEGATION tool now (org position, not a grant), so its gate
# is its own function — pinned here so the two classes cannot drift either.
_ok2, _why2 = LRA.check_delegation("job.get", SID)
_d2, _r2 = REG.classify("job.get", {"run_id": SID})
# 2026-12-19 (operator: *"the job tool namespace is no more achievable only by
# coordinators, but it's a baseline general tool"*): job.* now passes for any
# session, so the one-truth pair reads (allowed, not denied).
check("E1e the delegation gate is one truth too (job.get is baseline now)",
      _ok2 is True and _d2 != "denied" and "baseline tool" in _why2, _why2)
# A teammate's OWN session is gated identically: `dispatch` cannot bypass the
# exclusive gate. Measured live 2026-12-02 (A54 -> A52 -> A48 all exit=126 on
# kb.notebook_delete); pinned here on that exact tool so the copy and the code
# cannot drift back to advertising `dispatch` as a shortcut.
SID2 = "v618-teammate-probe"
STORES.get_or_create_session(SID2)
LRA.set_session_access(SID2, False)
_ok3, _why3 = LRA.check_dual_permission("kb.notebook_delete", SID2)
check("E1f a second (teammate-like) session is denied identically — dispatch cannot bypass",
      _ok3 is False and "OPERATOR-ONLY" in _why3, _why3)

# E2: shell bypass ingredients are hard-denied
J22_CMD = ("cd " + REPO + " && TOK=$(grep -oP "
           "'LONGRUN_TOKEN:\\K.*' .env | tr -d '\"'); "
           "curl -s -m 20 -X POST "
           "\"http://127.0.0.1:8790/api/jobs/J22/dispatch?token=$TOK\"")
_d0, _r0 = REG.classify("shell", {"command": J22_CMD})
check("E2a the exact J22 bypass command is hard-denied",
      _d0 == "denied" and "hard-deny" in _r0, _r0)
for label, cmd in [
    ("token name", "echo $LONGRUN_TOKEN"),
    ("grep .env", "grep -oP 'LONGRUN_TOKEN' .env"),
    ("curl localhost jobs", "curl http://localhost:8790/api/jobs/J22/dispatch"),
    ("curl 127 agents", "curl http://127.0.0.1:8790/api/agents"),
    ("curl 127 teams", "curl http://127.0.0.1:8790/api/teams/T1/reset"),
]:
    _d1, _r1 = REG.classify("shell", {"command": cmd})
    check("E2b hard-deny: %s" % label, _d1 == "denied", _r1)
_d2, _r2 = REG.classify("shell", {"command": "ls /tmp"})
check("E2c legit shell still auto-approved (no overblock)",
      _d2 == "auto", (_d2, _r2))

# E3: prompt copy states the exclusive namespaces are OPERATOR-ONLY and that
# delegation does NOT fix a missing grant (v618-E1f), still disambiguating
# `job.dispatch` (waves, coordinator-owned, no shell needed) from the retired
# `dispatch` verb (now the `agentcall` tool).
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the copy is found wherever the split put it (2026-12-08).
AGENT_SRC = _prompt_source.prompt_text()
check("E3 prompt names waves, FULL non-bypass, OPERATOR-ONLY, and delegation (not dispatch) fixes nothing",
      # 2026-12-29 (operator-ordered prompt halving): "NOT fixed by delegation" was
      # condensed to "escalate, never shell around a gate".
      "own subtree only, else permission_denied (126)" in AGENT_SRC
      and "OPERATOR-ONLY" in AGENT_SRC
      and "escalate, never shell around a gate" in AGENT_SRC)

print("---")
ok = sum(results)
print("\nv618: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
