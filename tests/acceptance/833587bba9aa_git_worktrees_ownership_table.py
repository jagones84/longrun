#!/usr/bin/env python3
"""833587bba9aa — `git.worktrees` answers the OWNERSHIP table, not just a path list.

The operator (2026-12-07): an agent must know WHO owns a worktree and whether
that owner is still ALIVE before touching it, and the check has to be a TOOL the
agent can call — not only a CLI. Pinned here:

  * `repogit.worktrees_report` exists and, EXECUTED on a throwaway repo with a
    linked worktree, returns per-tree `owner` (session/agent/main from the path),
    `dirty`, `ahead`/`behind` vs the target and `age_min`;
  * `alive` is True while the owner's session id is in `alive_sids`, and follows
    the session-file mtime when it is not;
  * the agent TOOL `git.worktrees` delegates to the report (owner+alive+drift),
    and the CLI `forge.py worktrees` shares the SAME source (no second truth);
  * the rule text names the tool and the decision (`alive` → hands off / adopt /
    unknown), and the battery-vs-restart distinction is written down. The operator
    rule file is gitignored, so those two text checks are skipped where it is absent
    (a linked worktree) instead of crashing the battery there.

Deterministic, no server, no network.
Run: python3 tests/acceptance/833587bba9aa_git_worktrees_ownership_table.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-v1701-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DATA_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def sh(*argv, cwd):
    p = subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# --- 1. the report exists and the two callers share it ------------------------
TOOLS = read("src/longrun/tools/tools.py")
FORGE = read("src/longrun/core/forge.py")
check("repogit: `worktrees_report` exists and `worktree_paths` stays light",
      "def worktrees_report(repo, target=None, alive_sids=None):" in read("src/longrun/core/repogit.py")
      and "def worktree_paths(repo):" in read("src/longrun/core/repogit.py"))
check("tool: `git.worktrees` delegates to the report (owner+alive+drift)",
      "worktrees_report(root, alive_sids=_alive)" in TOOLS
      and "active_sessions()" in TOOLS)
check("cli: `forge.py worktrees` shares the SAME source (no second truth)",
      "repogit.worktrees_report(str(REPO_ROOT), alive_sids=alive)" in FORGE)
check("registry: the description names OWNER/ALIVE and the decide-don't-wait rule",
      "OWNERSHIP row" in read("src/longrun/tools/registry.py")
      and "hands off" in read("src/longrun/tools/registry.py"))

# --- 2. EXECUTED on a throwaway repo with a linked worktree -------------------
root = os.path.join(TMP, "repo")
os.makedirs(root)
sh("init", "-q", "-b", "main", cwd=root)
sh("config", "user.email", "833587bba9aa@example.com", cwd=root)
sh("config", "user.name", "833587bba9aa", cwd=root)
sh("config", "commit.gpgsign", "false", cwd=root)
with open(os.path.join(root, "f.txt"), "w", encoding="utf-8") as f:
    f.write("a\n")
sh("add", "f.txt", cwd=root)
sh("commit", "-q", "-m", "c0", "--no-gpg-sign", cwd=root)

# A harness-style worktree whose path carries a SESSION id + a dirty file. It lives
# OUTSIDE `root` (as the real ones do, under `~/.longrun/…`), so the main checkout
# stays clean and the only dirty tree is the experiment's.
sid = "a1b2c3d4e5f6"
wt = os.path.join(TMP, "evo-worktrees", sid, "evo-x")
sh("worktree", "add", "-q", "-b", "evo/x", wt, cwd=root)
with open(os.path.join(wt, "dirty.txt"), "w", encoding="utf-8") as f:
    f.write("uncommitted\n")

rep = G.worktrees_report(root, alive_sids=set())
rows = {r["branch"]: r for r in rep.get("worktrees") or []}
check("report: the main checkout is owner=main, the evo tree owner=session",
      rows.get("main", {}).get("owner") == "main"
      and rows.get("evo/x", {}).get("owner") == "session"
      and rows.get("evo/x", {}).get("session") == sid,
      str([(r["branch"], r["owner"]) for r in rep.get("worktrees") or []])[:160])
check("report: the dirty worktree reports dirty>0 and the main is clean",
      rows.get("evo/x", {}).get("dirty") == 1 and rows.get("main", {}).get("dirty") == 0,
      str([(r["branch"], r["dirty"]) for r in rep.get("worktrees") or []])[:160])
check("report: `alive` follows `alive_sids` (absent -> not alive)",
      rows.get("evo/x", {}).get("alive") is False)
rep2 = G.worktrees_report(root, alive_sids={sid})
rows2 = {r["branch"]: r for r in rep2.get("worktrees") or []}
check("report: the same session id present makes `alive` True",
      rows2.get("evo/x", {}).get("alive") is True)
check("report: `orphan` is True for a DEAD owner with work left, False while alive",
      rows.get("evo/x", {}).get("orphan") is True
      and rows2.get("evo/x", {}).get("orphan") is False)
check("report: the main checkout is never an orphan row (owner=main)",
      rows.get("main", {}).get("orphan") is None)
check("report: `target` defaults to the main worktree's branch",
      rep.get("target") == "main")

# --- 3. the rule text names the tool and the decision -------------------------
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the rule is found wherever the split put it (2026-12-08).
AGENT = _prompt_source.prompt_text()
# 2026-12-14: the git-workflow rule's SINGLE source MOVED. `.trae/rules/git-workflows.md`
# now POINTS at the prompt + the `gitevolve` skill for the procedure, and `.trae/` is
# gitignored (never in a linked worktree). The pin asserts the ownership rule at its new
# TRACKED home: the `gitevolve` skill carries the tool + the decide-don't-wait rule, and
# the git tool docstring (`tools.py`) names the CLI.
SKILL = read("skills/core/gitevolve/SKILL.md")
check("rules: the ownership rule names the TOOL `git.worktrees` and the CLI",
      "`git.worktrees`" in SKILL and "forge.py worktrees" in TOOLS
      and "hands off" in SKILL.lower())
check("rules: the alive=false -> ADOPT path and the alive=null escalation are written",
      "ADOPT only if complete" in SKILL and "null = fix a COPY in your tree" in SKILL)
check("rules: the battery-needs-no-restart / restart-the-live-service rule exists",
      # 2026-12 (compressed prompt): the rule is now stated as the DISTINCTION that
      # matters — `webui/**` is disk-served, and after a webui change lands the agent
      # CALLS `harness.reload` so every open tab reloads itself (no operator click);
      # `src/**`/`config/**` DO need the live service restarted via `harness.restart`.
      # Same intent as the old "battery needs NO restart" pair: a test/battery-only
      # change never restarts the service, a code/config change always does.
      # 2026-12-27 (operator order): "agents shall reload the window autonomously, the
      # harness tool is present" — the old `click-to-reload`/`Ctrl+Shift+R` wording was
      # inverted: the agent must CALL the tool, never leave the operator a chip.
      # 2026-12-29 (operator-ordered prompt halving): the "disk-served" gloss was
      # trimmed; the distinction that matters survives — a webui change reloads
      # every open tab via `harness.reload`, `src/**`/`config/**` need a restart.
      "CALL `harness.reload`" in AGENT
      and "`src/**`/`config/**` need restart" in AGENT
      and "`harness.restart`" in AGENT)
# 2026-12-08: the old claim asked for the literal "never wait forever", a phrase that
# appears NOWHERE in the tree (measured: 0 hits in src/, skills/, config/, tests/ and in
# the assembled prompt) — so it described a rule that was never written and sat red for
# every agent. The prompt's REAL rule beside the tool is the decision it asks for: an
# alive owner is hands-off, a dead one is ADOPTED only when complete, else escalated.
# This asserts the sentence that actually ships, not a phrase nobody wrote.
check("agent prompt: the tool and the ADOPT-vs-escalate rule are aligned",
      "git.worktrees" in AGENT and "ADOPT only if complete" in AGENT)

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
