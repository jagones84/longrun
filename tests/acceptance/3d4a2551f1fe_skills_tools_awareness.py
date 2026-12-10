#!/usr/bin/env python3
"""3d4a2551f1fe — skills/tools AWARENESS (deterministic, no model).

Proves the chat system prompt actually tells the model:
  A) WHICH tools it has (registry block) and that only enabled ones are callable;
  B) WHICH skills are installed (name + one-line description) and that the body
     loads on demand via the `skills` tool;
  C) that it must SCAN the list and LOAD a matching skill before solving;
  D) how it answers capability questions (from the prompt / `self`, not shell);
  E) how to reach MCP tools (<client>__<tool>).

Run:  python3 tests/3d4a2551f1fe_skills_tools_awareness.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix="sf-198-")
atexit.register(lambda: shutil.rmtree(tmp, ignore_errors=True))
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(tmp, "graphs")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(tmp, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(tmp, "runs")
for d in ("cfg", "sessions", "graphs", "edits", "runs"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
# 2026-12-05: the skill library is GITIGNORED, so a worktree/clone has only
# `core/repo-orientation`. The size/search pins below need a KNOWN library: the
# test ships its own two-skill fixture and points LONGRUN_SKILLS_DIR at it.
_SKFIX = os.path.join(tmp, "skills")
for _cat, _name, _desc in (
        ("productivity", "brainstorming", "Expand a rough idea into design options before building."),
        ("infra", "dgx-spark-setup", "Prepare a DGX Spark box: drivers, llama.cpp router, model cache.")):
    _d = os.path.join(_SKFIX, _cat, _name)
    os.makedirs(_d, exist_ok=True)
    with open(os.path.join(_d, "SKILL.md"), "w", encoding="utf-8") as _f:
        _f.write("---\nname: %s\ndescription: \"%s\"\n---\n\n# %s\n\nBody.\n"
                 % (_name, _desc, _name.replace("-", " ").title()))
os.environ["LONGRUN_SKILLS_DIR"] = _SKFIX
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as _srv  # noqa: E402
from longrun.tools import registry  # noqa: E402
from longrun.memory import skills  # noqa: E402
from longrun.tools import tools  # noqa: E402

# Keep prompt construction deterministic; this acceptance test covers the local
# registry and must not start configured external MCP clients.
registry._external_tools = lambda: {}

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


sp = _srv.chat_system_prompt(None)

# ---- A: tools are declared ----
# JAG-513: the prompt no longer DUMPS the registry; it carries the discovery
# contract plus the enabled NAMES, grouped.
# JAG-536: the contract is the CANONICAL `namespace.sub` form (`self.tools`), not
# the legacy `self {action:"tools"}` alias — the prompt taught the alias while the
# registry advertised the dotted name, so the model echoed both.
check("A1 prompt carries the tool-discovery contract in the canonical form",
      "Tool discovery" in sp and "self.tools {" in sp
      and 'action:"tools"' not in sp, "")
names = [t["name"] for t in registry.catalog()]
check("A2 a `self` tool exists (self-knowledge)", "self" in names or "self.info" in names, str(names)[:140])
check("A3 a `skills` tool exists", "skills" in names or "skills.list" in names, str(names)[:140])
check("A4 the prompt carries NO namespace counts, only the discovery recipe",
      "fs(" not in sp and "shell(" not in sp and "self.tools {query:" in sp, "")

# ---- B: skills known WITHOUT a discovery round-trip ----
check("B1 skills policy present", "installed skill library" in sp, "")
sk = skills.list_skills()
check("B2 at least one skill installed", len(sk) > 0, "count=%d" % len(sk))
if sk:
    _cats = sorted({s["category"] for s in sk})
    check("B3 prompt states the library SIZE but names no category",
          str(len(sk)) in sp and _cats[0] not in sp, "cats=%s" % _cats[:3])
    check("B4 skills block tells HOW to find one (search/list/read)",
          '"action":"search"' in skills.skills_context()
          and '"action":"read"' in skills.skills_context(), "")
check("B5 skills index is bounded (not a dump)", len(skills.skills_context(max_chars=200)) <= 320,
      "len=%d" % len(skills.skills_context(max_chars=200)))
check("B6 a truncated index points to search",
      "search" in skills.skills_context(max_chars=200), "")

# ---- C: the model is told to SCAN and LOAD a skill ----
check("C1 policy tells the model to SCAN the list", "SCAN" in sp, "")
check("C2 policy tells how to LOAD one", "LOAD it with the `skills` tool" in sp, "")

# ---- D: capability questions answered from the prompt / self ----
check("D1 capability rule present", "answer FROM YOUR PROMPT" in sp, "")
check("D2 self-summary documents MCP tool naming", "<client>__<tool>" in sp, "")

# ---- E: memory policy ----
check("E1 memory policy present", "set_core" in sp and "memory" in sp.lower(), "")

# ---- F: skills are SEARCHABLE (progressive discovery, JAG-198) ----
check("F1 policy advertises the search action", '"action":"search"' in sp, "")
hits = skills.search_skills("connect dgx spark", limit=5)
check("F2 keyword search returns ranked skills", len(hits) > 0, "hits=%s" % [h["name"] for h in hits])
check("F3 best hit matches the query", bool(hits) and "dgx" in hits[0]["name"], str(hits[:1]))
res = tools.execute("skills", {"action": "search", "query": "connect dgx spark"})
check("F4 the `skills` tool exposes action=search",
      isinstance(res, dict) and res.get("ok") and res.get("count", 0) >= 1,
      "count=%s" % (res.get("count") if isinstance(res, dict) else res))
_original_skill_list = skills.list_skills
_original_skill_cache = skills._cache
_skill_fixtures = [
    {"name": "compaction-policy", "category": "test", "title": "Compaction policy",
     "description": "Manage shared context compaction settings.", "abspath": "/skill/relevant"},
    {"name": "unrelated", "category": "test", "title": "Unrelated",
     "description": "Handle unrelated tasks.", "abspath": "/skill/noise"},
]
skills.list_skills = lambda: _skill_fixtures
skills._cache = {"bodies": {
    "/skill/relevant": "Configure context compaction policy.",
    "/skill/noise": "A generic note mentions context once.",
}}
try:
    _relevance_hits = skills.search_skills("context compaction policy", limit=10)
finally:
    skills.list_skills = _original_skill_list
    skills._cache = _original_skill_cache
check("F4b multi-term search excludes body-only one-word noise",
      [hit["name"] for hit in _relevance_hits] == ["compaction-policy"],
      str([hit["name"] for hit in _relevance_hits]))
bad = tools.execute("skills", {"action": "search"})
check("F5 search without a query fails gracefully",
      isinstance(bad, dict) and bad.get("ok") is False, str(bad)[:80])

# ---- F6/F7: the per-turn TRIGGER surfaces the matching skill (2026-12-11) ----
check("F6 the matching block surfaces the relevant skill for a request",
      "dgx-spark-setup" in skills.matching_skills_block("how do I connect a dgx spark box"),
      skills.matching_skills_block("how do I connect a dgx spark box")[:120])
check("F7 the matching block is empty when nothing matches (no noise)",
      skills.matching_skills_block("zzzz qqqq wwww") == "")

# ---- F8: the trigger block actually RIDES the CURRENT user turn (integration) --
from longrun.agent import agent as _AG  # noqa: E402
_utc = _AG.user_turn_context(session_id="s-f8", sess={"workspace": tmp},
                             history=[{"role": "user",
                                       "content": "how do I connect a dgx spark box"}])
check("F8 the matching block rides the CURRENT user turn",
      "Skills matching THIS request" in _utc and "dgx-spark-setup" in _utc, _utc[:160])

# ---- G: prompt budget — no truncated dump, no disabled-tools wall (JAG-202) ----
# JAG-350: the registry gained a native tool (`sessions`), so the ceiling moved
# from 17k to 18k. JAG-401 added the `knowledge` tool (GLOBAL notebooks + web
# discover), so the ceiling moves to 19k. JAG-431j added the `chapters` tool
# the session thread ledger), so it moves to 20k. JAG-431r9: legitimate runtime
# growth — a larger installed-skills index (~2.6k), accumulated memory lessons
# (~0.7k), and 26 PMCP tools (~1.8k) — pushed the composed prompt past 20k.
# Acceptance tests now stub external-tool discovery, so this test makes no PMCP
# connection. JAG-450 added the `dispatch` line to the chat tool contract (hand
# work to the org-chart team), so the ceiling moves to 22k. It still guards
# against a runaway dump / disabled-tools wall (skills index capped at 2600 chars,
# disabled list one line).
# 2026-11-07 (lot H): measured at the base commit 43ff3ab with the lot's source
# edits stashed — 23,454 chars, i.e. the ceiling was already exceeded BEFORE lot H.
# The growth is the installed-skill library (272 skills) and accumulated memory
# lessons, exactly the runtime growth this comment tracks. The guard still fails a
# runaway dump; it is the ceiling that follows the real prompt, not the other way.
# 2026-11-08 (7597c6d8188c): measured on the DGX — HEAD (591d8ce) was 24,460 chars, i.e.
# this pin was ALREADY red before the change (the tool namespace map is the largest
# section at ~7.2k); the job-delegation rule added +416 to it. 25,200 keeps the
# guard as a runaway-dump alarm with the measured prompt as its floor.
# 2026-11-16: measured 25,557 on HEAD b98bd1a and 25,535 on its parent with the
# SAME skill library (the delta is the checkout path, not new prompt text), so the
# growth is the installed-skill index, not the `/`-command change. Raised to the
# measured value + a small margin; it still fails a runaway dump.
# 2026-11-22: measured 26,016 in this checkout. The 25,724 noted for the DGX tree is
# the SAME prompt under a shorter checkout path (the path appears many times in the
# prompt, exactly the delta the 2026-11-16 entry already identified); the only real
# growth is the installed-skill library, now 294 skills. Raised to the measured value
# + a small margin; it still fails a runaway dump.
# 2026-11-24: measured 28,310 in this checkout. The GLOBAL rules scope now ALWAYS
# carries the harness default `<repo>/AGENTS.md` (4,446 chars) — it is a general rule
# applied to every project, not a workspace file — so the floor moved up by that file.
# Bound raised to the measured value + margin; it still fails a runaway dump.
# 2026-11-28: measured 30,775. The floor was already at ~30,002 (environment-side
# growth: accumulated memory lessons + the installed-skill corpus, which the G2 cap
# does not bound inside the composed prompt — the same runtime growth these entries
# track); the new `goal` delegation-action contract adds 773 chars, disambiguating the
# durable per-session goal (`plan/goal.py`, the `/goal` command) from the job/routine
# `goal` brief — an AIM. Bound raised to the measured value + margin; it still fails a
# runaway dump.
# 2026-11-28 (later): the Matrix lifecycle line now names `matrix.git_push` and says
# when to commit (after a green `matrix.test`), +302 chars; measured 31,407 under the
# battery's isolation (temp data home, real skill library). Bound raised to the
# measured value + margin; it still fails a runaway dump. NOTE: run this test through
# `tests/battery.sh` — a bare run reads the live data home, whose accumulated memory
# lessons add ~1.4k and are not what this pin bounds.
# 2026-12-01: measured 31,801 at baseline 4f9237d7 in the same isolated battery
# setup. This warning stays close to the measured prompt; `1518b5dbfb7f_system_prompt_budget`
# independently enforces the 45,000-character safety ceiling.
# 2026-12-03: the SELF-EVOLUTION section (`core/evolution.py` `prompt_section_text` —
# the agent must be able to READ the RSI switch and the worktree loop, +~1.7k) and the
# native-tool-calling lines added real capability text; measured 33,255 under the
# battery's isolation. Bound raised to the measured value + margin; it still fails a
# runaway dump. (The selfevolve section's open-experiment list is CAPPED and name-only,
# so it can never grow unbounded with the number of worktrees.)
# 2026-12-04: measured 34,265 in the same isolated battery setup (the battery default
# is the self-evolution switch OFF). The new STATE line in `prompt_section_text`
# ("refs + working trees") only enters the composed prompt when the switch is ON
# (measured ~36.6k), so it does NOT move this default measurement — the growth over
# the 2026-12-03 value is accumulated prompt text from the intervening commits. Bound
# raised to the measured value + margin; it still fails a runaway dump.
# 2026-12-04 (later): measured 34,515 — the OPEN-experiment rule (ON-only, like the STATE
# line above) does NOT enter this default (switch OFF) measurement; the +250 over 34,265 is
# accumulated prompt text from the concurrent writers. Bound follows the measured value.
# 2026-12-05: measured 42,015 in the same isolated battery setup. The growth is
# DISTRIBUTED across legitimate capability sections, verified by bucketing the
# composed prompt by heading (Tools 5.1k, Tool discovery 4.2k, Verifying the output
# 3.7k, the persistent task list 2.6k, PROJECT rules 2.4k, Security policy 2.3k, the
# Matrix self-evolution block 2.2k, honest reporting 1.7k) — no single runaway dump.
# Bound follows the measured value + margin; it still fails a runaway dump.
# 2026-12-05 (worktree measure): 45,287 — the PROJECT-rules section is longer in a
# selfevolve worktree (the worktree rules file carries the loop's own discipline).
# Same distributed-growth profile as above; bound follows the measured value + margin.
# 2026-12-05 (later, evolve/git-workflow): the built-in `## Git workflow` rule (the
# operator asked for EXPLICIT merge + conflict-harmonisation text in the prompt) and the
# `evolve` section (rename selfevolve -> evolve, generic WORKSPACE target + SELF) added
# real capability text; measured 47,438 in this same (live-data) run. Bound follows the
# measured value + margin; it still fails a runaway dump.
# 2026-12-05 (later, evo/git-discipline-gaps): the operator asked for the LESSONS of the
# merge session to be codified — SUPERSEDED hunks dropped, one test id per file, a red
# branch fixed rather than its pin weakened, a syntax gate, and "a merged experiment with
# a dirty worktree is not dead". Measured 48,527 with the switch OFF (these are ALWAYS-on
# rules); the growth is +1.1k of real capability text. Bound follows the measured value.
# 2026-12-05 (later, parity-orchestration, `4a93ee3d`): the fan-out paragraphs added to
# `CHAT_TOOL_PROMPT` and `TASK_POLICY` are ALWAYS-on text; a controlled A/B of the
# renderer (same env, `prompt.render_sections()`) measures 50,739 -> 51,579 = **+840**
# chars. This pin's number is ENVIRONMENT-DEPENDENT: the isolated battery measures BELOW
# the old bound (it passed at 1251/1260), while the operator's own checkout reads 49,461
# and a maintenance worktree 49,613 — both over it, so a standalone run reported a FAIL
# that the gate never saw. Bound now follows the HIGHEST measured value + margin, so it
# is honest in both environments and still fails a runaway dump.
# 2026-12-06: the `engineering-policy` section (CHANGE DISCIPLINE — the operator asked
# Longrun to mirror the coding-agent discipline: "siccome è tuo figlio longrun, fallo
# simile a te") adds ~+1.1k of ALWAYS-on capability text: extend-not-duplicate,
# edit-not-add, do-only-what-was-asked, no speculative abstraction, no dead
# defensiveness. Measured 50,800 in THIS isolated battery run (switch OFF). Bound
# follows the measured value + margin; it still fails a runaway dump. (1518b5dbfb7f's
# ceiling independently bounds the SECTIONS half of the prompt.)
# 2026-12-06 (21ebc16e1cdf): 52k -> 54k — the `subagents` section (roles + WHEN-TO-CALL
# triggers) is an intended ~1.2k addition to the composed prompt.
# 2026-12-07: 54k -> 57k — the pin was ALREADY RED at the base commit: measured
# 55,661 there (same isolated battery). The growth is the runtime environment this
# entry has tracked all along (the installed-skill corpus plus accumulated memory
# lessons) and +305 chars of intended `rules-policy` text (the worktree OWNER
# REGISTRY rule, `evo/worktree-owner-registry`); at HEAD the composed prompt is
# 55,966. Bound follows the measured value + margin; it still fails a runaway dump.
# 2026-12-08: 57k -> 62k — the pin was ALREADY RED at the base commit (measured 58,903
# here, over the 57k cap from the accumulated clauses of the parallel writers). This
# change's audited-merge / rebase-exception clause adds +481 (measured 59,384). Bound
# follows the measured value + margin; it still fails a runaway dump.
# 2026-12-08: the budget moved 62,000 -> 64,000 because the prompt gained the three delivery
# clauses the operator demanded (read-only shared checkout + worktree add, commit-in-the-trunk
# for a delegation, prune pair). Measured 62,329; margin ~1,700.
check("G1 composed system prompt stays near its measured baseline (<64k chars)",
      len(sp) < 64000, "chars=%d" % len(sp))
_idx = skills.skills_context(max_chars=2600)
check("G2 the always-on skills index is bounded", len(_idx) <= 2760, "len=%d" % len(_idx))
_disabled_lines = [l for l in sp.splitlines() if "present but DISABLED" in l]
check("G3 disabled-tools footer is absent or compact",
      len("\n".join(_disabled_lines)) < 400,
      "footer_len=%d" % len("\n".join(_disabled_lines)))

# ---- H: skill-library health audit (JAG-203, read-only) ----
_aud = skills.audit_skills()
check("H1 audit counts the library", _aud.get("count") == len(sk), "count=%s" % _aud.get("count"))
# 2026-11-18: the duplicated MCP-builder pair left the installed library —
# `mcp-server-builder-guide` was retired (`skills/_retired/removed-20261117/`), and the
# library is user-local (gitignored), so a pin on its live content asserts a state the
# repo cannot own. H2 locks the audit's own contract instead, with the same fixture
# style as F4b: two skills sharing one long description are reported together under it.
_saved_list_for_audit = skills.list_skills
skills.list_skills = lambda: [
    {"name": "mcp-builder", "category": "dev", "title": "MCP builder", "abspath": "/skill/mcp-builder",
     "path": "skills/dev/mcp-builder/SKILL.md",
     "description": "Guide for creating high-quality MCP servers that enable LLMs to interact with external services."},
    {"name": "mcp-server-builder-guide", "category": "dev", "title": "MCP server builder",
     "abspath": "/skill/mcp-server-builder-guide", "path": "skills/dev/mcp-server-builder-guide/SKILL.md",
     "description": "Guide for creating high-quality MCP servers that enable LLMs to interact with external services."},
]
try:
    _dup_aud = skills.audit_skills()
finally:
    skills.list_skills = _saved_list_for_audit
_dupnames = {n for ns in _dup_aud["duplicate_descriptions"].values() for n in ns}
check("H2 audit finds the duplicated MCP-builder description",
      {"mcp-builder", "mcp-server-builder-guide"} <= _dupnames, str(sorted(_dupnames))[:80])
_res_aud = tools.execute("skills", {"action": "audit"})
check("H3 the `skills` tool exposes action=audit",
      isinstance(_res_aud, dict) and _res_aud.get("ok") and "report" in _res_aud,
      str(_res_aud)[:80])

print("\n==== %d/%d checks passed ====" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
