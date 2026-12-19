#!/usr/bin/env python3
"""164f062b5106 — delivery discipline in the prompt + architect role, one window per model id,
and an Agents-panel role editor that really opens.

WHY (operator, 2026-12-08). Three measured defects, one acceptance gate:

1. UNMERGED BRANCHES NOBODY OWNS. The hardcoded prompt already said "uncommitted work is not
   delivered", but it never gave the concrete mechanics (a READ-ONLY shared checkout, the
   `git worktree add` line, the prune pair, "re-read HEAD before the merge") and it never said
   the orchestrator must prove a DELEGATE's commit is in the trunk. The architect ROLE
   (`role_seeds_data/architect.md`) had ZERO git duties, though the architect is precisely the
   agent whose briefs leave work behind.
2. 121K COMPACTION ON A "1M" MODEL. `config/providers.local.yaml` declared `z-ai/glm-5` TWICE
   (1,048,576 at one line, 204,800 later); the merge is LAST-WINS, so the session ran on a
   200,704-token budget and compacted at 91% while the operator read the 1M row. A duplicate id
   inside ONE file is the defect: silently applied, invisible at the config's own surface.
3. "EDIT PROMPT ROLE DOES NOTHING". `AgentsView.openPrompt` clicked `.grp-h` (the wrapper)
   while the toggle handler is bound to `.grp-toggle` — a click bubbles UP, never down — so a
   collapsed team never opened and the editor stayed inside `tr[hidden]{display:none}`. The
   role label was inert text; the org-chart door never revealed the panel; the opener was a
   toggle (a second click closed it).

Contract:
  A the prompt carries the mechanics: read-only shared checkout, `git worktree add`, the
    `merge --no-ff` + HEAD re-read, `worktree remove` + `branch -d`
  B the prompt makes a delegation not-delivered until its COMMIT is an ancestor
  C the architect ROLE carries the same delivery loop (brief demands, verify, integrate, note)
  D no provider file declares the same model id twice; glm-5 is not the 200k duplicate
  E the Agents-panel opener expands via `.grp-toggle`, opens (never toggles), reveals the pane
    from the org door, and the role label is a button
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read(path, root=REPO):
    with io.open(os.path.join(root, path), encoding="utf-8") as _f:
        return _f.read()


# 2026-12-08: the git/evolve discipline moved into the mandatory `gitevolve` skill (injected
# VERBATIM into the prompt) — read the skill TOO, so the pin measures "is the rule in the
# prompt the model receives", not which file holds it.
PROMPTS = (_read("src/longrun/agent/prompts.py")
           + _read("skills/core/gitevolve/SKILL.md"))
ARCH = _read("src/longrun/agent/role_seeds_data/architect.md")
AGENTS_JS = _read("webui/assets/orbit/03-agents.js")
APP_JS = _read("webui/assets/orbit/09-app.js")
PROVIDERS = ""
_plocal = os.path.join(REPO, "config", "providers.local.yaml")
# `providers.local.yaml` is a LOCAL overlay (untracked): a fresh clone legitimately has none.
# When it exists, the duplicate check below is the one that would have caught the 200k glm-5.
if os.path.exists(_plocal):
    PROVIDERS = _read("config/providers.local.yaml")

# ---- A. the concrete mechanics are in the hardcoded prompt ------------------
check("A1 the shared checkout is declared READ-ONLY for agents",
      "The shared checkout is READ-ONLY for agents" in PROMPTS)
check("A2 the prompt shows the worktree command",
      "git worktree add ~/.config/superpowers/worktrees/" in PROMPTS)
check("A3 the merge is audited and HEAD is re-read around it",
      "evolve{action:'merge'" in PROMPTS and "--abbrev-ref HEAD" in PROMPTS)
check("A4 the prune pair is explicit (never -D, never a dirty tree)",
      "git worktree remove <path>" in PROMPTS and "git branch -d <branch>" in PROMPTS
      and "never `-D`" in PROMPTS)

# ---- B. a delegation is not delivery until the commit is in the trunk ------
check("B1 the prompt requires merge-base --is-ancestor on a delegate's commit",
      "A delegation is not delivery until its COMMIT is in the trunk" in PROMPTS
      and "merge-base --is-ancestor" in PROMPTS)
check("B2 an unmerged branch without a note is a defect",
      "git.note_add" in PROMPTS and "without a `git.note_add` reason is a defect" in PROMPTS)

# ---- C. the architect ROLE carries the delivery loop ----------------------
check("C1 the role has a delivery section",
      "nothing is done until it is MERGED" in ARCH)
check("C2 a brief must demand worktree + battery + commit",
      "worktree" in ARCH and "battery" in ARCH and "COMMIT" in ARCH)
check("C3 the role verifies the commit, and integrates or escalates",
      "merge-base --is-ancestor" in ARCH and "integrator of last resort" in ARCH)
check("C4 the role writes a note for a branch it leaves unmerged",
      "git.note_add" in ARCH)

# ---- C5/C6. the integration branch is READ, never hardcoded ----------------
# 2026-12-08 (operator: *"why all is warned about Experimental-Refactor is it hardcoded?
# in a general codebase the main repo could be another — check that generalization"*): the
# seed is the DEFAULT ROLE.md of EVERY architect/resident, so a literal branch name there
# points a delegate in any OTHER project at a ref that does not exist. The name is an
# EXAMPLE; the instruction must resolve the branch at runtime. Measured BEFORE the fix:
# `merge-base --is-ancestor <sha>\n   Experimental-Refactor` — a hardcoded merge target.
check("C5 the seed's ancestry check names a resolved <base>, not a literal branch",
      "merge-base --is-ancestor <sha> <base>" in ARCH
      and "merge-base --is-ancestor <sha>\n   Experimental-Refactor" not in ARCH)
check("C6 the seed says HOW to resolve it (the checkout's branch, or the config)",
      "rev-parse --abbrev-ref HEAD" in ARCH
      and ("base_branch" in ARCH or "merge_branch" in ARCH)
      and "the EXAMPLE, not the rule" in ARCH)

# ---- D. one declared window per model id ----------------------------------
if not PROVIDERS:
    print("SKIP D1/D2 local provider overlay absent (not applicable in a fresh clone)")
else:
    _ids = re.findall(r"^\s*-\s*id:\s*(\S+)\s*$", PROVIDERS, re.M)
    _dups = sorted({i for i in _ids if _ids.count(i) > 1})
    check("D1 no model id is declared twice in the local provider overlay",
          not _dups, "duplicates: %s" % (_dups,))
    _glm = re.findall(r"-\s*id:\s*z-ai/glm-5\s*\n\s*context_length:\s*(\d+)", PROVIDERS)
    check("D2 glm-5 keeps the 1M declaration (the 200k duplicate is gone)",
          _glm and all(int(v) >= 1048576 for v in _glm), _glm)

# ---- E. the Agents panel really opens the editor --------------------------
check("E1 the opener expands the group through the bound control (.grp-toggle)",
      'head.querySelector(".grp-toggle")' in AGENTS_JS
      and 'head.querySelector(".grp-h")' not in AGENTS_JS)
check("E2 the opener toggles: openPrompt delegates to the ONE togglePrompt",
      # 2026-12-16 (operator): openPrompt always toggles now — a second click on the
      # agent name/role CLOSES the editor. togglePrompt itself closes when open === sid.
      "this.togglePrompt(a.session);" in AGENTS_JS
      and "if (this.open === sid){ this.open = null; this.openText = null; this.render(null, null); return; }" in AGENTS_JS)
check("E3 a filtered-out agent is revealed by clearing the two filters",
      "app.fs.set({ team: \"ALL\", hideEmpty: false })" in AGENTS_JS)
check("E4 the org-chart door reveals the Agents pane before opening the editor",
      'this.applyView("agents"); this.agents.openPrompt(a);' in APP_JS)
check("E5 the role label is a button that opens the same editor",
      'data-aprompt="' in AGENTS_JS
      and 'body.querySelectorAll("[data-aprompt]")' in AGENTS_JS)

# ---- F. the meter and the compaction trigger resolve the SAME model -------
HTTPAPI = _read("src/longrun/core/httpapi.py")
_probe = HTTPAPI[HTTPAPI.find("def resolve_ctx_model"):][:1200]
check("F1 the meter's fallback is the turn's own model (routing.turn_model)",
      "routing.turn_model(sess, None)" in _probe, _probe[:400])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
