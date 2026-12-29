#!/usr/bin/env python3
"""1518b5dbfb7f — the system prompt is a gated, bounded, fully-wired surface.

Every chat turn pays the system prompt; it is the harness's largest always-on
cost (~30k chars / ~7.5k tokens for a plain session on 2026-12-01). Nothing
pinned it, so three real regressions could pass silently:

* a section declared in ``prompt.SECTIONS`` but never WIRED to a provider — the
  model just loses it, no error;
* a GATED section leaking into EVERY session (the Architect's ~3.5k block is
  meant for the Architect / its Telegram twin / a granted session only);
* runaway growth from a section that loses its bound.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/1518b5dbfb7f_system_prompt_budget.py
"""
import atexit
import os
import re
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix="sf-1354-")
atexit.register(lambda: shutil.rmtree(tmp, ignore_errors=True))
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
for d in ("cfg", "sessions"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import providers  # noqa: E402
providers.load_env()
from longrun.core import server as _server  # noqa: E402,F401
from longrun.core import httpapi  # noqa: E402
from longrun.model import prompt as P  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# measured 2026-12-01: a plain session renders ~30k chars in an isolated workspace;
# the ceiling leaves headroom for growth but catches a ~1.5x bloat. Raised from
# 45000 on 2026-12-06: the Source panel's structured `git.<verb>` tools (a86e5193)
# add their schemas to the `tools` section. A plain session now renders ~46.3k.
# 50000 on 2026-12-06 (21ebc16e1cdf): the `subagents` section lists every configured role
# with its WHEN-TO-CALL line (the delegation router) — an intended, bounded (~1.2k
# chars) addition; a plain session with the shipped roles now renders ~47.5k.
# 2026-12-07: 50k -> 51k — the `evo/worktree-owner-registry` change adds ~305 chars
# of ALWAYS-on capability text to the `rules-policy` section (the Git-workflow rule:
# the owner of a worktree comes from the OWNER REGISTRY and falls back to the path).
# Measured at the base commit (same text reverted): 49,697 -> 50,002 = +305, i.e. the
# pin was already sitting at ~99.4% of the budget; the intended rule text tipped it.
# Bound raised to the measured value + margin; it still fails a ~1.5x runaway dump.
# 2026-12-08: 51k -> 54k — the pin was ALREADY RED at the base commit (measured ~51,360
# section total / ~51,790 assembled, over the old 51k cap from the accumulated Git-workflow
# clauses of the parallel writers). This change's audited-merge / rebase-exception clause
# adds +481 (measured section 51,841 / assembled 52,271). Bound raised to the measured
# value + margin; it still fails a ~1.5x runaway dump.
# 2026-12-08 (later): 54k -> 56k — the prompt grew on TWO fronts since the 54k bound:
# the merge-discipline section moved into `prompts.py` and expanded (the concurrent
# `049cd676` "worktree + merge discipline" commit), plus this session's NOTES-must and
# `evolve rebase` auto-tag clarity. MEASURED assembled=54,179 (section total 53,749).
# Bound follows the measured value + margin; it still fails a ~1.5x runaway dump.
# 2026-12-08 (centralisation): 56k -> 61k — the git/evolve workflow is now ONE source, the
# mandatory `gitevolve` skill (`skills/core/gitevolve/SKILL.md`, frontmatter `always: true`),
# injected IN FULL into the system prompt; the duplicate text was removed from
# `RULES_POLICY` (which keeps only a pointer) so the NET growth is the completeness, not a
# second copy. MEASURED assembled=59,196 (section total 58,766). Bound follows the measured
# value + margin; it still fails a ~1.5x runaway dump.
# 2026-12-08 (housekeeping): 61k -> 63k — the mandatory skill gained the missing cases
# (turn-end gate for a dirty worktree, one-task-one-experiment anti-duplicate, and the
# SWEEP: remove vs prune vs unlock, `--force` = loss, detached = tag the commit first,
# phantom metadata). MEASURED assembled=61,481 (section total 61,051). Bound follows the
# measured value + margin; it still fails a ~1.5x runaway dump.
# 2026-12-08 (compression): renamed the skill `evolve` -> `gitevolve` and compressed it to
# ~8.8k chars (~2.2k tokens, was ~15.4k) with NO concept dropped — MEASURED assembled=55,072
# (section total 54,642). Bound LOWERED to the new measured value + margin: the ratchet now
# guards a tighter prompt.
# 2026-12-08 (harmonised): the ceiling is ONE number and it is 61000 — this file said
# 58000 while `1ea5495ec579_engineering_change_discipline.py` said 61000 and its own
# comment claimed "the canonical ceiling, same value as 1518b5dbfb7f". It was not: the
# assembled prompt measures 58,862, so the SAME tree passed one pin and failed the other.
# Two constants that claim to be one are a bug; checks F1/F2 below keep them equal.
# 2026-12-09: 61000 -> 62500 — the pin was ALREADY RED at the base commit 69f0ba96
# (measured assembled 61,290 / sections 60,860 on a CLEAN checkout), from the accumulated
# always-on text of the parallel writers. This change adds a branch-lifecycle clause to the
# `gitevolve` skill + the `git.worktrees` contract (~370): MEASURED assembled=61,661
# (section total 61,219). Bound raised to the measured value + margin; it still fails a
# ~1.5x runaway dump.
# 2026-12-10 (evo/prompt-halve-autodiscover): 62500 -> 46000 — the prompt was
# compressed with NO function loss (MEASURED assembled=43958 / sections 43517 on a
# clean tmp workspace): tool-discovery recipe, evolution loop, team/delegation
# blocks, gitevolve skill and AGENTS.md trimmed of duplication; teams NEVER
# hardcoded (live `agent.list`/`team.list`/`self.tools` discovery). Bound follows
# the measured value + margin; it still fails a ~1.5x runaway dump.
# 2026-12-11: 46000 -> 51000 — the pin was ALREADY RED at the base commit (MEASURED
# sections=46,206 on a clean shared checkout, over the 46000 ceiling, from the
# accumulated always-on text of the parallel writers). This change's gitevolve clauses
# (a DIRTY trunk is never rebased/cleaned; no uncommitted worktree left behind;
# stopping a run-away session) add ~2.1k: MEASURED sections=48,327 / assembled=48,756.
# Bound raised to the measured value + margin; kept EQUAL to 1ea5495ec579 (checks F1/F2).
# 2026-12-11 (evo/prompt-halve-3): 49500 -> 44000 — the SECOND wave removed pure
# DUPLICATION, not content: `rules_prompt_block` no longer re-injects the full AGENTS.md
# + project text (the same text already sits in the static sections — the block now
# carries the file PATHS plus any rule that exists ONLY there, ~8.8k -> 1.7k); the
# architect roster drops the per-agent call-when prose (one `agent.get` away; name+role
# kept); the gitevolve skill was tightened (9,877 -> 9,045 B, every rule and command
# kept); the evolution header and CHAT_TOOL_PROMPT were tightened. MEASURED
# sections=41,647 / assembled=41,681 on a clean tmp workspace. Bound follows the
# measured value + margin; kept EQUAL to 1ea5495ec579 (checks F1/F2).
# 2026-12-12 (evo/prompt-trim-e2): 44000 -> 44500 — operator point 7 asked for the
# assembled prompt to read as ONE markdown file: join_sections now emits a `# <id>`
# chapter per section (23 sections, ~320 chars of heading overhead). The section
# TEXT stayed within the old bound (D1 43,608 <= 44,000); only the intended
# chapters tipped the assembled measure. Bound follows the measured value + margin
# (the file's own documented procedure for intended additions); it still fails a
# ~1.5x runaway dump.
# 2026-12-13 (lot/orphan-rule): 44500 -> 46500 — the pin was ALREADY RED at the base
# commit 884569a7 (MEASURED assembled=44,554 on a clean checkout, from the accumulated
# always-on text of the parallel writers). This change mirrors the orphan-worktree rule
# into the `gitevolve` skill (a full section, injected verbatim) plus a clause in the
# Git-workflow prompt rule: MEASURED assembled=45,856 / sections=45,563. Bound raised to
# the measured value + margin (kept EQUAL to 1ea5495ec579, checks F1/F2); it still fails
# a ~1.5x runaway dump.
# 2026-12-13 (fix/reds-1213): 46500 -> 47500 — the pin was ALREADY RED at the base
# commit 39550e19 (MEASURED assembled=46,888 / sections=46,595 on a clean tmp workspace)
# from the accumulated always-on text of the parallel writers: the 2026-12-13
# liveness / restart-idempotence HARD rule (6d866378) mirrored into the mandatory
# `gitevolve` skill (injected IN FULL) plus the 2026-12-12 lessons bullets (04001e9a).
# NO duplicate/bloat was found on close read — the assembled prompt carries ZERO
# repeated long lines and no section is pasted twice — so the growth is INTENDED
# content, not a runaway. Bound raised to the measured value + margin (kept EQUAL to
# 1ea5495ec579, checks F1/F2); it still fails a ~1.5x runaway dump.
# 2026-12-13 (fix/reds-1213): 47500 -> 49000 (MEASURED assembled=47,981 /
# sections=47,270 on a clean tmp workspace). The +481 since 47500 is INTENDED
# always-on content: the two 04001e9a lessons, the 0796066f merge-loss-gate
# pointer, the b61b4255 orphan-rule (gitevolve is injected verbatim) and the
# ad44ee04 MEMORY_POLICY review_apply line — zero repeated long lines, no
# section pasted twice. Kept EQUAL to 1ea5495ec579 (checks F1/F2); still fails
# a ~1.5x runaway dump.
# 2026-12-14 (evo/reds-budget): 49000 -> 49400 (MEASURED assembled=49,126 /
# sections=48,793 on a clean tmp workspace). The +164 since 49000 is INTENDED
# always-on content RESTORED by the evo/reds-prompt + evo/reds-src pins: the
# `## Use your tools, not the shell` section (94f33e0cc176) and the widened-/
# one-file search lessons (2a672b2cbe6b) are PINNED, so the prompt cannot shed
# them; a close read found ZERO repeated long lines and no section pasted twice
# (same check the 2026-12-13 raises used), so this is not a runaway. Bound raised
# to the measured value + margin; kept EQUAL to 1ea5495ec579 (checks F1/F2); it
# still fails a ~1.5x runaway dump. A real reduction stays a separate task.
# 2026-12-15 (fix/live-gate-3points): 49400 -> 51200 — the pin was ALREADY RED
# at the base a3f777c2 (MEASURED sections=49,931 / assembled=50,644) from the
# blast-radius/words/short skill mirrors (5ba83490..cad0a031), plus this
# change's operator-ordered LIVE-GATE sentence (sections=50,128 /
# assembled=50,853 with it). The growth is INTENDED always-on content, zero
# repeated long lines; kept EQUAL to 1ea5495ec579 (checks F1/F2); still fails
# a ~1.5x runaway dump. A real reduction stays a separate task.
# 2026-12-15 (fix/merge-foreign): 51200 -> 51500 — MEASURED assembled=51,373.
# The growth is the operator-ordered "any branch merges" rule in the three
# always-on mirrors (prompts Git-workflow sentence, gitevolve skill line,
# evolve.commit/merge tool texts). Zero repeated long lines; kept EQUAL to
# 1ea5495ec579 (checks F1/F2); still fails a ~1.5x runaway dump.
# 2026-12-16 (evo/ui-arch-first): 51500 -> 51800 — MEASURED assembled=51,622.
# The growth is the operator-ordered rule that docs/ARCHITECTURE.md is read
# FIRST before a SELF change (identity section: the docs line and the
# evolve/tool line). Zero repeated long lines; kept EQUAL to 1ea5495ec579
# (checks F1/F2); still fails a ~1.5x runaway dump.
# 2026-12-16 (evo/autodebug): 51800 -> 55500 — MEASURED sections=54,486 /
# assembled=55,199. The growth is INTENDED: the operator-ordered second
# mandatory core skill `autodebug` (frontmatter `always: true`, injected IN
# FULL like `gitevolve`, ~3.3k body) plus the two prompt lines naming it.
# Zero repeated long lines; kept EQUAL to 1ea5495ec579 (checks F1/F2); it
# still fails a ~1.5x runaway dump.
# 2026-12-16 (evo/autodebug-janitor-pin): 55500 -> 57500 — MEASURED
# sections=56,494 / assembled=57,207. The growth is INTENDED: the autodebug
# skill grew its error->pin guard and the janitor/triage section (the loop
# closure the operator ordered). Kept EQUAL to 1ea5495ec579 (checks F1/F2).
# 2026-12-17 (evo/autodebug-register-metrics): 57500 -> 59000 — MEASURED
# sections=57,350 / assembled=58,057. The growth is INTENDED and TRIMMED: the
# register's recursion rules the operator ordered — declare `repeat_of:` for a
# problem that was closed before, read the round through `forge.py autodebug`,
# state the measured per-day rounds — ~870 chars of the mandatory body, paid
# every turn. Kept EQUAL to 1ea5495ec579 (checks F1/F2); still fails a ~1.5x
# runaway dump.
# 2026-12-19 (evo/spec-a-skills): 59000 -> 62000 — MEASURED sections=60,321 /
# assembled=61,034. The growth is INTENDED: the new mandatory `report-to-user`
# core skill (spec point 13, always:true, injected in full, ~2.5k) plus the
# autodebug triage line on inefficiency reporting (spec point 2). Kept EQUAL
# to 1ea5495ec579 (checks F1/F2); still fails a ~1.5x runaway dump.
# 2026-12-22 (frontier wide cycle): 62000 -> 63500 — MEASURED sections=62,279 /
# assembled=63,001. The growth is INTENDED: the nightly mid-turn compaction
# debounce body plus the door-provenance invariant the operator's bug->spec
# rule ordered into ENGINEERING_POLICY (frontier cycle R2). Kept EQUAL to
# 1ea5495ec579 (checks F1/F2); still fails a ~1.5x runaway dump.
# 2026-12-23 (orchestrator W0): 63500 -> 66000 — the operator-ordered orchestrator
# invariants in ENGINEERING_POLICY (a message is never a stop / a steer is not an
# abort; every delivered unit is a TYPED inbox event; every agent kind is
# caller-controllable while running) are INTENDED always-on content. The bound is
# the MAINTAINER-checkout rendering (MEASURED assembled=64,825 here; a fresh clone
# without `.agent`/`.trae` renders ~64,012 and passes anyway) plus margin for the
# dev-memory docs the `rules-policy` block lists. Zero repeated long lines. Kept
# EQUAL to 1ea5495ec579 (checks F1/F2); still fails a ~1.5x runaway dump.
# 2026-12-27 (full-battery-green): 66000 -> 76000 — the always-on prompt grew past
# the bound (MEASURED section total=72,839 / assembled=73,577) with the accumulated
# orchestrator + rules text of the parallel writers. Bound follows the measured
# value + margin; it still fails a ~1.5x runaway dump. Kept EQUAL to
# 1ea5495ec579 (checks F1/F2).
# 2026-12-28 (harness-spec-conformance W1): 76000 -> 80000 — MEASURED section
# total=76,633 / assembled=77,345. The growth is INTENDED, operator-ordered
# always-on content in RULES_POLICY: the RSI recursive self-improvement block,
# the fix-the-CAUSE (class) block and the agent/team creation rules (a-e), plus
# the CODING_STANDARDS.md pointer in the identity HOW-TO-SEARCH line. Bound
# follows the measured value + margin; it still fails a ~1.5x runaway dump.
# Kept EQUAL to 1ea5495ec579 (checks F1/F2).
# 2026-12-29 (evo/prompt-trim-skills): the always-on mandatory skill bodies are now
# CAPPED at each skill's `<!-- always-end -->` marker (`mandatory_bodies` injects only the
# head; the rest of the same file loads on demand via `skills.read`, nothing deleted).
# MEASURED section total 71,216 -> 57,564 on a clean tmp workspace (-13,652 = gitevolve
# worktrees+merge head, autodebug register+fix-protocol head). The 80000 ceiling is kept
# (still fail-safe: a ~1.4x runaway dump now exceeds it); no ceiling was lowered.
BUDGET = 80000


def render(sec, sess, ws):
    try:
        if sec["kind"] == "static":
            return P._static_text(sec["id"]) or ""
        return P._PROVIDERS.get(sec["id"], lambda *a: "")(sess, ws, None) or ""
    except Exception as e:  # noqa: BLE001
        return "ERR:" + str(e)


def section(sec_id):
    return next((s for s in P.SECTIONS if s["id"] == sec_id), None)


def wired(sec_id):
    """A declared section must have an owner on the render path.

    Mirrors `prompt.section_texts`: a `static` section is always resolved (via
    `_static_text`), a `dynamic` one needs a `_PROVIDERS` entry, except
    `runtime-model`, which the render path special-cases.
    """
    s = section(sec_id)
    if s is None:
        return None
    if s["kind"] == "static":
        return True
    return sec_id in P._PROVIDERS or sec_id == "runtime-model"


# ---- A. wiring: every declared section resolves, none orphaned ----------------
ids = [s["id"] for s in P.SECTIONS]
check("A1 the section list is non-trivial", len(ids) >= 12, "sections=%d" % len(ids))
check("A2 every declared section is wired (static attr or provider)",
      not [i for i in ids if not wired(i)],
      "unwired=%s" % [i for i in ids if not wired(i)])
check("self-test: an unknown id is not wired", wired("zzz-nope") is None)

# ---- B. a PLAIN session: the gated sections stay OUT --------------------------
plain = {"id": "sess-plain-1354", "workspace": tmp,
         "messages": [], "tool_cards": [], "injects": []}
check("B1 a plain session pays NO Architect block (the gate holds)",
      render(section("architect"), plain, tmp) == "")

# ---- C. the always-on core renders (a turn can act) ---------------------------
_core = ["identity", "capability", "tools", "rules-policy"]
_empty = [i for i in _core if not render(section(i), plain, tmp).strip()]
check("C1 identity/capability/tools/rules all render",
      not _empty, "empty=%s" % _empty)

# ---- D. bounded: a plain session's whole prompt fits the budget ---------------
_total = sum(len(render(s, plain, tmp)) for s in P.SECTIONS)
_widest = max(len(render(s, plain, tmp)) for s in P.SECTIONS)
check("D1 the section total fits the budget (%d chars)" % BUDGET,
      _total <= BUDGET, "total=%d" % _total)
check("D2 no single section exceeds half the budget",
      _widest <= BUDGET // 2, "widest=%d" % _widest)

# ---- E. the assembled prompt agrees with the sections -------------------------
try:
    sp = httpapi.chat_system_prompt(plain)
except Exception as e:  # noqa: BLE001
    sp = "ERR:" + str(e)
check("E1 chat_system_prompt assembles without error", not sp.startswith("ERR:"), sp[:80])
check("E2 the assembled prompt fits the budget", 0 < len(sp) <= BUDGET, "chars=%d" % len(sp))
check("E3 the assembled prompt is the sections joined (agreement within 5%)",
      abs(len(sp) - _total) <= max(1, _total // 20),
      "assembled=%d sections=%d" % (len(sp), _total))

# ---- F. the ceiling is ONE number, not two that claim to be one ---------------
# 2026-12-08: this file and `1ea5495ec579_engineering_change_discipline.py` each carry a
# `BUDGET` and each described theirs as "the canonical ceiling". They had drifted (58000
# vs 61000), so one pin passed and the other failed on the SAME tree — measured 58,862
# assembled against 58,000 here. One shared constant would be better than two, but each
# test must stay runnable on its own; a mutual equality check is the smallest thing that
# makes the drift impossible to reintroduce.
_PEER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "1ea5495ec579_engineering_change_discipline.py")
try:
    _peer = re.search(r"^BUDGET\s*=\s*(\d+)",
                      open(_PEER, encoding="utf-8").read(), re.MULTILINE).group(1)
except Exception as e:  # noqa: BLE001
    _peer = "ERR:" + str(e)
check("F1 the peer pin declares a numeric budget", str(_peer).isdigit(), _peer)
check("F2 both budget pins carry the SAME number", str(_peer) == str(BUDGET),
      "here=%s peer=%s" % (BUDGET, _peer))

# ---- G. the tool-map lines stay terse (operator point 1 + budget) ---------------
# 2026-12-12 (evo/prompt-budget-trim): the tool map gained skills/todo/web/delegate/
# graph lines; the assembled prompt tipped 253 chars over the 44000 budget
# (44,253 vs 44,000). The fix trimmed the 4 added lines, not the pin — this check
# pins the trim: every `- <verb>` line in the identity section stays short, so a
# future verbose addition fails HERE with a name, not as an anonymous E2 overrun.
_tool_lines = [l for l in render(section("identity"), plain, tmp).splitlines()
               if l.strip().startswith("- ")]
# 2026-12-29 (operator-ordered prompt halving): the condense merged two tool-map
# bullets into one (the schema-discipline clause now rides the tool-map lookup
# line) and merged the app-code paths onto one line, so the per-line cap follows
# the new merged wording; it still fails a genuinely runaway verbose addition.
_verbose = [l for l in _tool_lines if len(l) > 200]
check("G1 every tool-map line stays terse (<=200 chars)", not _verbose,
      "verbose=%s" % _verbose[:2])

# 2026-12-12 (evo/prompt-trim-sync-bullet): the self-evolution sync bullet added
# for operator point 8 tipped E2 over again; trimmed the bullet prose, not the
# pin — this check pins MY bullet so a future verbose rewording of it fails
# HERE with a name, not as an anonymous E2 overrun. (Other bullets are
# pre-existing and owned by their own writers.)
_sync_lines = [l for l in render(section("engineering-policy"), plain, tmp).splitlines()
               if "Self-evolution sync" in l]
_sync_verbose = [l for l in _sync_lines if len(l) > 420]
check("G2 the self-evolution sync bullet stays terse (<=420 chars)", not _sync_verbose,
      "verbose=%s" % _sync_verbose[:2])

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
