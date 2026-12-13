# Frontier AI Harness Capabilities — Fresh Survey 2026-12-13

> Research round: 2026-12-13 (scheduled automatic session).
> Worktree: `~/.config/superpowers/worktrees/longrun/auto-scheduled-2026-12-13-harness-update`,
> branch `auto/scheduled-2026-12-13-harness-update`.
> **WT from an automatic time-scheduled session — NO MERGE; operator merges.**
> Complements `docs/RESEARCH-frontier-harnesses-2026-12-11.md` (A2A/ACP,
> permission modes, compaction cache) and
> `docs/ORCHESTRATION-PARITY-2026-12-05.md`. Nothing here was merged.

Web searches performed 2026-12-11 and 2026-12-13 across orchestration,
memory, evals, sandboxing, observability, protocols and context engineering.
All claims below carry dated sources in §7. No questions were asked during
this session (operator cannot respond); every change below is additive,
pure (stdlib-only) and pinned by its own acceptance test.

## 1. What the frontier added since the last round

- **Dreaming + Outcomes + Multi-Agent Orchestration (Anthropic, May 2026
  beta).** Memory captures per-session learnings; Dreaming refines memory
  between sessions pulling shared patterns across agents; Outcomes lets the
  developer write a rubric and a separate grader pushes the agent through
  revisions until criteria pass, budget exhausts, or it fails; orchestration
  gives each specialist its own context window. Netflix processes logs from
  hundreds of builds in parallel; Spiral (Every) scores each draft against an
  editorial rubric with memory-pulled voice. Outcomes ships with webhooks so
  callers fire-and-forget without polling.
- **Observational Memory (Mastra, 2026).** Background Observer turns older
  messages into short dated observations; Reflector condenses the log past
  `reflection.observationTokens` (default 40k), merging related items while
  keeping completion markers and dates. Same shape as Dreaming, vendor-neutral.
- **Out-of-order speculative execution (TomasuLLM, Sep 2026).** Predicts
  future tool calls, runs them early in copy-on-write sandboxes, commits in
  trajectory order only after validation — 1.31x SWE-bench Verified, 1.35x
  Terminal-Bench 2.0, zero false accepts over 4,010 validations. Needs
  sandbox-clone support (E2B 2.39.1); deliberately NOT implemented here
  (Longrun sandbox backends have no COW-clone primitive yet).
- **Zaninotto synthesis (Sep 2026, 246 repos + 57 pubs).** 60% of harnesses
  ship without tests/evals; machine-generated context reduces success while
  raising cost; **>4 agent-to-agent handoffs almost always fail**
  (Microsoft); reviewer agents can degrade performance. Directly actionable
  as deterministic guards.
- **Harness-only tuning beats model upgrades.** LangChain Jul 2026 playbook:
  harness-only tuning brought Nemotron 3 Ultra within one point of Opus 4.8
  on Deep Agents at ~1/10th cost; SWE-bench Pro: swapping the harness moved
  pass@1 more than many model upgrades. Longrun's stdlib-only harness-first
  stance is the right bet.
- **Sandboxing converged on secrets-at-egress.** E2B Firecracker microVM vs
  Daytona container/gVisor: the boundary differs, the control is the same —
  command-scoped env is NOT private in-OS, hostname allowlists are routing
  not a boundary, secrets belong at egress (vault/proxy/brokered creds) with
  escape instrumented as a first-class signal. Longrun (`tools/sandbox.py` +
  trust profiles + egress `allow_hosts` + taint block) already matches.
- **Observability converged on OTel.** Instrument OTel genAI conventions once,
  ship anywhere (Langfuse/LangSmith/Braintree/self-hosted); three eval layers
  (step, trace/thread, production drift) + trace sampling + per-tenant cost
  attribution. Longrun (`model/otel_tracing.py`) exports true OTel spans
  locally; sampling/attribution stays a follow-up.

## 2. Longrun comparison (2026-12-13 checkout, `Experimental-Refactor`)

| Frontier capability | Longrun status |
|---|---|
| A2A delegated-task handoff | DONE (in `interop/acp.py`: `a2a/send`, `a2a/status`, `a2a/1`, `session/new`, `session/history`, PROTOCOL 2026-12-01) |
| ACP MCP-server forwarding | DONE (same file) |
| Permission `denyInsteadOfPrompt` + strict auto-mode | DONE (`tools/permission_mode.py`) |
| Compaction cache-invalidation + tool-result clearing | DONE (`harness/compaction_cache.py`) |
| Observational memory / Dreaming | **GAP → fixed in this WT** (`harness/dreaming.py`) |
| Outcomes rubric + grader loop + webhook | **GAP → fixed in this WT** (`plan/outcome.py`) |
| Handoff-depth bound (>4 fails) | **GAP → fixed in this WT** (`harness/handoff_depth.py`) |
| Speculative execution (COW sandbox clone) | NOT DONE — needs sandbox-clone primitive; recorded, not attempted |
| OTel sampling + per-tenant cost attribution | NOT DONE — follow-up; spans already exported |
| Secrets-at-egress broker | NOT DONE — trust profiles + allowlist already cover the shape; broker is follow-up |

## 3. What this WT implements (additive, pure, pinned)

1. `src/longrun/harness/dreaming.py` — Observer (`extract_observations`),
   Reflector (`reflect`: dedupe/merge, keep markers + dates), Dreaming
   (`consolidate`: failure text seen in ≥2 sessions becomes a shared
   learning with a guardrail suggestion).
2. `src/longrun/plan/outcome.py` — `define_outcome` (rubric + 1..10 revision
   budget), `grade` (missing judgment = UNMET; `pass`/`revise`/`fail`),
   `webhook_payload` (`outcome.<verdict>` fire-and-forget event).
3. `src/longrun/harness/handoff_depth.py` — `check`: allow <4, warn at 4,
   block >4; `advise` static rules. Content governance stays in
   `checks/handoff_governance.py`; this is the depth half.

Three acceptance tests (content-hash ids via `scripts/new_test.py`) pin each
module; `scripts/check.sh` must stay green. No protocol, config, UI or
provider change; no migration; no merge (operator merges).

## 4. Deliberately not done (with reason)

- Speculative tool execution: real speedups (1.3x) but requires COW sandbox
  clone/promote/release — none of Longrun's backends (docker/bwrap/nsjail)
  exposes it. Attempting it without the primitive would be a fake.
- Reviewer-agent auto-throttle: the "reviewers degrade performance" finding is
  real but has no deterministic trigger yet (depends on task type); Longrun
  keeps reviewer selection explicit instead of adding a noisy heuristic.
- OTel sampling/attribution and egress secret broker: correct follow-ups,
  each bigger than this WT's pure-helper scope; recorded here so the next
  session can take them with measurements.

## 5. Verification

- New pins: dreaming / outcome / handoff-depth acceptance tests (see §3).
- `python3 -m py_compile` on the three new files.
- `bash scripts/check.sh` (ratchet: must not regress).
- Targeted battery for the three new pins + neighbours
  (`handoff_governance`, `rubric_verification`, `compaction_cache`).

## 6. Rollout / rollback

- Rollout: operator merges `auto/scheduled-2026-12-13-harness-update` into
  `Experimental-Refactor` with `merge --no-ff` when the tree is clean; no
  service restart semantics change (pure modules, imported on call).
- Rollback: revert the merge commit; each file is independently deletable
  (no importer was modified).

## 7. Sources (searched 2026-12-11 and 2026-12-13)

- [New in Claude Managed Agents: dreaming, outcomes, multi-agent (Anthropic)](https://claude.com/blog/new-in-claude-managed-agents)
- [Claude Agents Can Now Dream: How AI Engineers Should Use It](https://kenhuangus.substack.com/p/claude-agents-can-now-dream-how-ai)
- [Anthropic Wants to Own Your Agents Memory, Evals, Orchestration (VentureBeat)](https://venturebeat.com/orchestration/anthropic-wants-to-own-your-agents-memory-evals-and-orchestration-and-that-should-make-enterprises-nervous)
- [Anthropic introduces Dreaming (VentureBeat)](https://venturebeat.com/technology/anthropic-introduces-dreaming-a-system-that-lets-ai-agents-learn-from-their-own-mistakes)
- [Claude Managed Agents: Dreaming, Outcomes, Multi-Agent (DevelopersDigest)](https://www.developersdigest.tech/blog/claude-managed-agents-dreaming-outcomes-multi-agent)
- [TomasuLLM: Out-of-Order Speculative Execution for LLM Agents (arXiv 2609.38201)](https://arxiv.org/abs/2609.38201)
- [Observational Memory (Mastra Docs)](https://mastra.ai/docs/memory/observational-memory)
- [Anatomy of a harness: building a coding agent (Mastra)](https://mastra.ai/blog/anatomy-of-a-coding-agent)
- [Awesome Harness Engineering (ai-boost)](https://github.com/ai-boost/awesome-harness-engineering)
- [(PDF) A Survey on AI Agent Harness (ResearchGate)](https://www.researchgate.net/publication/404675561_A_Survey_on_AI_Agent_Harness)
- [Best of Agent Harnesses (ranked)](https://github.com/ryanalberts/best-of-agent-harnesses)
- [Awesome Agent Harness (Picrew)](https://github.com/Picrew/awesome-agent-harness)
- [Best Agent Harnesses for Enterprise AI in 2026 (Stacklok)](https://stacklok.com/blog/best-agent-harnesses-for-enterprise-ai-in-2026/)
- [Best AI Agent Harnesses in 2026: 32 Compared (ModernData101)](https://www.moderndata101.com/blogs/what-are-top-agent-harnesses)
- [Top AI Agent Harness Tools and Frameworks 2026 (Atlan)](https://atlan.com/know/best-ai-agent-harness-tools-2026/)
