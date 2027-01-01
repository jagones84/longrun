# Research — frontier agent-harness capabilities vs Longrun (2027-01-01)

**Worktree:** `evo/auto-scheduled-session-2027-01-01-harness-gaps`
**Base:** `Experimental-Refactor` @ `19c965a5`
**WT from an automatic time-scheduled session — NO MERGE; the operator merges.**

This report owns the **Longrun verdicts** and the change log of this worktree.
The **source synthesis and retrieval trail** live in the research archive, one
copy only:
`/home/jagones/Repositories/MyRepos/Reserach/.agent/cycles/2027-01-01_longrun-harness-gaps/`.

## 0. Purpose test

*"Brought to the frontier"* here means Longrun gains a **decision gate** for a
capability the 2027 field treats as table stakes and Longrun today holds only as
an all-or-nothing switch: (a) network egress chosen by an allowlist instead of a
boolean, (b) a memory write that must be corroborated before it is believed,
(c) an assertion that the stable prompt prefix did not move under the cache.
Evidence that the mandate is met: each gate is a pure CLI check with an
acceptance pin, proven on the real surface, with the live code gap cited.

## 1. Class baseline (B0) — what the field says a harness must do in 2027

Four independent sources converge on the same three sentences.

1. **Isolation without egress control contains the code, not the data.** Every
   sandbox guide of 2026 states the rule identically: *deny egress by default,
   allowlist the destinations each agent needs, and log the denied requests* —
   an allowlist enforced at the network level, with new destinations requiring
   approval. A boolean "network on/off" is the pre-2026 posture.
2. **Memory is a write problem, not a storage problem.** A durable agent fact
   carries a *memory class*, the *source units* it came from, its *originating
   principal*, a *corroboration* requirement, a *scope*, a validity window and a
   *supersedes* chain; the gate sits in the harness, and it "does not corroborate
   its own proposal".
3. **Prefix-cache stability is a tool-interface contract.** The stable half of
   the prompt is held byte-stable across the loop, and the tool interface is
   shaped for it (poll cadence chosen so a long command keeps the provider's
   prompt cache warm) — a harness that mutates its own prefix pays a full
   re-read every turn.

## 2. Longrun verdict per axis

Verified against the worktree source, not from memory.

| # | Axis | Longrun today | Missing piece (cited) |
|---|---|---|---|
| 1 | Default-deny egress | **PARTIAL** | `sandbox.py` is a boolean: `"--network", "host" if cfg["sandbox"].get("network") else "none"`. `security_lattice.py` *classifies* `net_egress`; `intent_contract.py` *declares* `egress_hosts` as a subset relation. Neither enforces a host allowlist, and nothing flags a sandbox as **fail-open** (network on, no allowlist). |
| 2 | Governed memory write | **PARTIAL** | `memory/memory.py` has `origin`, `expires_ts`, `superseded_by`; `operator_memory.py` has an operator-only write path. Missing: a **corroboration requirement**, a **self-corroboration refusal**, and a promotion record carrying class/purpose/source-units/principal/scope/validity/retraction. `memory_commune.proposals()` is the nearest concept but has no corroboration gate. |
| 3 | Prefix-cache stability | **PARTIAL** | Ordering is already cache-safe (`model/prompt.py` "CACHE-SAFE ORDERING"; `context_engine.py` keeps volatile text last). Missing: any **assertion/measurement that the stable prefix is unchanged between turns**, and any **cache-bust detection** (a mid-conversation mutation inside the stable half). `context_cost.py` prices cached vs uncached but never asks why the cache moved. |

Axes 4-8 of the 2027 baseline were checked and found **DONE** in Longrun, so no
work was done on them: tool governance & effect classification
(`tools/registry.py` tool-effect table), evals as a CI gate
(`harness/checks/evals_baseline.py`, `eval_failures.py`, `regression_case.py`),
trace replay (`replay_parity.py`, `evidence_replay.py`), observability
(`otlp_export.py` + `util/tracing.py`), multi-agent orchestration
(`orchestrate/`, `multiagent_formation.py`).

Parked by operator order and deliberately **not** touched here: agentic-RAG
query routing, corrective RAG, and prompt-injection mitigation
(`docs/CONFORMANCE-AGENTIC-MAP.md` §5-§6).

## 3. What changed in this worktree

| Item | Module | Route | Pin |
|---|---|---|---|
| 1. Default-deny egress gate | `harness/checks/egress_policy.py` | `forge egress-policy` | `tests/acceptance/<id>_...py` |
| 2. Governed memory promotion gate | `harness/checks/memory_promotion.py` | `forge memory-promotion` | `tests/acceptance/<id>_...py` |
| 3. Prefix-cache stability | `harness/checks/prefix_stability.py` | `forge prefix-stability` | `tests/acceptance/<id>_...py` |

## 4. Sources

- [Practical Security Guidance for Sandboxing Agentic Workflows — NVIDIA](https://developer.nvidia.com/blog/practical-security-guidance-for-sandboxing-agentic-workflows-and-managing-execution-risk/) — network connections from sandbox processes should not be permitted without manual approval; tightly scoped allowlists via HTTP proxy, IP or port; restrict DNS to trusted resolvers to stop DNS-based exfiltration; enterprise denylists that user-level allowlists cannot override.
- [Agent sandbox management: security and lifecycle guide — Blaxel](https://blaxel.ai/blog/sandbox-management-for-ai-coding-agents) — "Isolation without egress control contains the code but not the data"; deny egress by default, per-agent allowlists, a proxy that injects credentials server-side for allowlisted hosts only.
- [AI Agent Sandboxing Best Practices (2026) — SILO](https://siloslabs.com/blog/agent-sandboxing-best-practices) — treat every agent as untrusted code; deny network egress by default; one way out through an egress proxy that checks each request against a policy and can allow-once or deny.
- [AI Agent Sandbox Egress Control — Minitap](https://www.minitap.ai/magazine/ai-agent-sandbox-egress-control-outbound-traffic) — default-deny outbound, explicit domain or CIDR allowlists, credentials injected at the egress layer, verified 2026-12-25.
- [What Is an Agent Execution Sandbox? — Augment Code](https://www.augmentcode.com/guides/agent-execution-sandbox) — default-deny egress, allowlist-only for required endpoints; sandboxes calibrated to 2023 capability are insufficient for 2026+ models.
- [AI Agent Memory Architecture: Governed Writes, Not Storage — Cohorte](https://cohorte.co/blog/ai-agent-memory-architecture-governed-writes) — the promotion record (class, purpose, source units, originating principal, corroboration, scope, valid_from/expires, supersedes, owner, retraction); "It does not corroborate its own proposal, it does not set the scope, and it cannot write the two classes that carry authority"; enforcement lives in the harness, not in belief of the model's summary.
- [Agent Memory Architectures: Episodic, Semantic & File-Backed (2027) — Developers Digest](https://www.developersdigest.tech/blog/agent-memory-architectures-episodic-semantic-and-file-backed-2027) — in 2027 working memory is primarily a prefix-stability problem; keep stable instructions and retrieved context at the top so provider or local prefix caches stay warm across multi-turn tool loops.
- [Awesome Harness Engineering — ai-boost](https://github.com/ai-boost/awesome-harness-engineering) — Perplexity Frontier Research (2026-12-17): prefix-cache stability treated as a tool-interface contract, `poll_command` defaulting to a 240 s interval so multi-minute commands keep the provider's 5-minute cache warm (zero cache misses).
- [How AI Agent Harnesses Work — State of Harness 2026 — Turing Post](https://www.turingpost.com/p/state-of-ai-agent-harnesses-2026) — the 2027 bet: immutable permission boundaries outside self-modifying loops.
- [Agent Harness — Microsoft Learn](https://learn.microsoft.com/en-us/agent-framework/concepts/harness) — the capability inventory a 2027 harness is expected to compose (function invocation, per-call history persistence, compaction, todos, modes, approval, OpenTelemetry).
- [Top 10 Open-Source AI Agent Harnesses in 2027 — DataCamp](https://www.datacamp.com/blog/top-open-source-ai-agent-harnesses) — performance comes from tools, workflows and context management, not the model alone.
- [AI Agent Harness: The Layer That Decides Whether AI Security Works — Cycode](https://cycode.com/blog/ai-agent-harness/) — the harness sets the ceiling; what separates platforms is what the system can verify and what it is allowed to do.
