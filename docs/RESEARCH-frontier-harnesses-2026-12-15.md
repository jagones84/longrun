# Frontier AI Harness Capabilities — Fresh Survey 2026-12-15

> Research round: 2026-12-15 (automatic time-scheduled session).
> Worktree: `~/.config/superpowers/worktrees/longrun/auto-scheduled-2026-12-15-harness-update`,
> branch `auto/scheduled-2026-12-15-harness-update`.
> **WT from an automatic time-scheduled session — NO MERGE; operator merges.**
> Supersedes nothing; complements `docs/RESEARCH-frontier-harnesses-2026-12-11.md`
> (2026-12-11) and `docs/RESEARCH-frontier-harnesses-2026.md` (2026-09-28).

Web search performed 2026-12-15 across orchestration, protocols (MCP/A2A/ACP),
sandboxing, observability/evals, context engineering, and approval gates. All
claims below carry dated sources in §8. Gap verdicts were re-verified against
live `src/` in THIS worktree before any edit (code wins over proposals).

## 1. Handoff orchestration is now declared topology + hard budgets

- Microsoft Agent Framework at BUILD 2026: handoff orchestration — declare the
  agents and the DIRECTED EDGES between them; the framework injects the handoff
  tools. Topology and guardrails stay with the developer; routing stays with
  the agents. MAF reached 1.0 GA 2026-04-02 (AutoGen + Semantic Kernel merge).
- Dec-2026 orchestration shifts: hard execution budgets (cap maximum handoff
  hops — an uncapped supervisor/verifier bounce silently drains budgets),
  typed input/output schemas validated before advancing state (Pydantic/JSON
  Schema), SCOPED context passing (forward only verified fields, never the
  whole transcript), per-worker scoped permissions, parent-child OpenTelemetry
  spans across workers, autonomy spectrum human-in/on/out-of-loop with
  outcome tracing + orchestration visualisation.
- Atlan 2026 gap (structural): no orchestration framework certifies its own
  inputs — memory poisoning + cascading failures (OWASP Top 10 for Agentic
  Apps) come from bad data entering the harness context; concurrent crews make
  provenance harder.

**Longrun verdict:** PARTIAL. `orchestrate/jobs.py` persists handoff injects +
delivery receipts (`record_handoff`/`handoff_state`) but accepts ANY
sender→recipient pair, counts NO hops, validates NO payload shape.
**Fix in this WT:** NEW pure `orchestrate/handoff_policy.py` — `allowed()`
directed-edge check (fail-closed on undeclared topology), `budget_ok()` hard
hop budget (0 = no cap, Longrun convention), `validate_payload()` typed I/O
check, `scoped_forward()` verified-field projection.

## 2. Protocols: A2A v1.0.1 + MCP stateless + Agent Skills

- Dec-12-2026 standards map: MCP is the tool protocol (2026-07-28 spec made
  the core STATELESS and deprecated HTTP+SSE); A2A is agent-to-agent (v1.0
  2026-03-12, v1.0.1 2026-05-28; three bindings JSON-RPC/gRPC/HTTP+JSON, SIGNED
  Agent Cards, multi-tenancy, extension mechanism: Agent Card `extensions`
  with `required` flag + `A2A-Extensions` request header); ACP = Zed's Agent
  Client Protocol (editor↔coding-agent); Agent Skills = packaging format for
  instructions+files; AGENTS.md = repo-level agent instructions.
- 2026-12-07 joint letter (OpenAI/Microsoft/NVIDIA/Notion): build agents on
  shared foundations; does NOT name A2A — primary sources win over coverage.
  Since 2026-08, MCP + A2A share a steward (Agentic AI Foundation / Linux
  Foundation).
- Governance-gap preprint (Kang & Diponegoro, arXiv:2606.31498): MCP/A2A/ACP
  are individually + jointly silent about authority — maturity ≠ governance
  maturity. Longrun's `bind_authority` intersection is the answer; expose it
  in cross-harness bundles rather than assuming the peer enforces it.

**Longrun verdict:** PARTIAL. `interop/acp.py` (2026-12-01) has `a2a/send` +
`a2a/status` with trace join, but NO `a2a/cancel`, NO Agent Card, NO
extensions, NO traceparent.
**Fix in this WT:** additive `interop/acp.py` — `agent_card()` (signed
HMAC-SHA256 Agent Card, protocolVersion 1.0.1, 3 bindings, extensions),
`a2a/cancel` (+ `agent-card`/`a2a/card` methods), `A2A-Extensions` echo in
`initialize`, W3C `traceparent` build/propagate in `a2a/send` (via the new
`harness/conversation_health.py`). Old clients unaffected.

## 3. Approval gates: consequence-triggered, structural, fatigue-measured

- OWASP 2026 (ASI09): missing final verification before execution is a top
  agent risk. EU AI Act Art. 14 human oversight stands; Digital Omnibus
  moved Annex III to 2026-12-02 / Annex I to 2028-08-02.
- Dec-2026 HITL consensus: gate BY CONSEQUENCE (irreversible/costly/regulated/
  high-blast-radius), gate IN THE WORKFLOW not the prompt (the model must not
  talk itself out of approval), three layers per gate (trigger → review
  package → resume policy with policy_version + external_state_version +
  required_role), safe timeout + backup reviewer, and MEASURE the gate
  (approval rate, reversal/edit rate, reviewer time). Anthropic Mar-2026:
  93% prompt-accept → approval fatigue; unchecked humans rubber-stamp.

**Longrun verdict:** DONE — no new module. `tools/approvals.py` already has
the durable queue + timeout/expired, and `_fatigue()` (RUBBER_STAMP_MIN=10,
RUBBER_STAMP_RATE=0.9, accept rate, median time-to-decision, per-tool split,
rubber-stamped tools) plus `tools/permission_mode.py` (denyInsteadOfPrompt +
gateway-strict no-classifier-approve). Not duplicated in this WT.

## 4. Sandboxing: per-agent worktrees + egress proxy + escape as signal

- Oct–Dec 2026 guides (Amux, Northflank, Blaxel, Manux): run each agent in its
  own container/microVM (network off, only project dir mounted) AND give each
  parallel agent its OWN GIT WORKTREE so agents never share files; Docker+gVisor
  covers most teams, Firecracker/microVM for untrusted code (125ms boot,
  <5MiB); gVisor = syscall interposition (10–30% I/O overhead), weaker than a
  hardware boundary; CVE-2024-2126-class escapes + May-2026 Semantic Kernel
  prompt-injection→RCE CVEs are the blast radius argument.
- Converged control: secrets NEVER enter the sandbox OS — opaque placeholder
  in-band, controlled egress proxy substitutes the real secret into HTTPS
  headers (Daytona/E2B pattern); domain allowlists are routing, not a strict
  boundary.
- 2026 shift: labs place tripwires around escape attempts; buyers instrument
  for escape as a FIRST-CLASS signal. Indirect prompt injection is the main
  coding-agent threat (CSA Jul-2026 note on Pillar sandbox-escapes).

**Longrun verdict:** PARTIAL. `tools/sandbox.py` (docker/bwrap/nsjail, trust
profiles, `allow_hosts` egress, taint block, `sandboxed: false` labelling)
covers isolation — but has NO escape-attempt event and NO placeholder-based
egress redaction.
**Fix in this WT:** NEW pure `tools/sandbox_escape.py` — `scan()` tripwire
(container-recon, metadata-service probe, namespace-escape, docker-socket,
injection syscalls, prompt-override, exfil directives), `redact()` longest-
first secret→`[SECRET-REDACTED]` substitution, `evidence_record()` portable
bundle (sandboxed/backend/signals/trace_id/worktree) a peer re-verifies.

## 5. Observability: OTel native + whole-conversation judging

- Langfuse Dec 2026 (now part of ClickHouse since Jan 2026, 50k+ companies,
  ClickHouse backend, MIT, OTel-native): 10 observation types (event, span,
  generation, agent, tool, chain, retriever, evaluator, embedding, guardrail),
  agent-graph view inferred from timings/nesting, trace propagation via
  standard OTel context, DETERMINISTIC trace ids from a seed, Gateway keys +
  per-user cost, MCP server so IDE agents run evals/query traces.
- 2026 monitoring split: LLM observability (per-call traces/costs) vs agent
  monitoring (did the WHOLE conversation finish the task?). Leaders judge
  whole conversations for failures/loops/frustration and open a fix PR on a
  recurring failure. Three eval layers: step, trace/thread, production drift;
  sampling + per-tenant cost attribution.

**Longrun verdict:** PARTIAL. `model/otel_tracing.py` exports true OTel spans
to the local SQLite store (graceful fallback) but carries NO traceparent, NO
observation-type taxonomy, NOTHING judges a conversation.
**Fix in this WT:** NEW pure `harness/conversation_health.py` —
`trace_id_from_seed()` (SHA-256, recomputable join key), `build/parse_traceparent()`
(W3C, zero-id rejecting, never raises), `judge()` (consecutive repeat-run
loop detector, denial-burst frustration, abort_rate, worst_run). The A2A path
(§2) propagates the traceparent; eval pipelines recompute the trace id.

## 6. Context: cheap tier first, static head, dynamic tail

- CompactionBench (Microsoft Research, Nov 2026, 13.5M sessions / 760M calls):
  only 7.8% of coding sessions trigger compaction yet they burn 44.2% of
  tokens — synchronous HEAVY-MODEL summarisation on the critical path that
  also breaks prefix-cache reuse. Fix: async + SMALL summariser models, cheap
  tier first.
- Dec-2026 placement rule (LangChain Deep Agents, WeWork Engram, Regolo
  measurements on OpenCode/Claude Code/Codex): keep System + standing
  AGENTS.md 100% STATIC at the FRONT of messages[] (prefix reuse), append
  dynamic memories at the TAIL — mutating the head invalidates ~100% of the
  KV prefix (measured 3.37s→0.64s, 5.27x on Qwen3-class routers); reversible
  Brick −66.4% main/−45.1% net. Cheap tier that pays: tool-result DEDUP
  (same file read N times → keep newest, `[deduplicated:]` markers) +
  CANONICALISATION (JSON→compact, stacktrace head-20 + tail-5) WITHOUT a
  model call. Claude Code compacts rarely/structurally, trims tool outputs
  without a model call, summarises only near the limit.
- Zylos Apr-2026 edge case still binding: compaction WITHOUT a cache-
  invalidation trigger serves stale pre-compaction prefixes.

**Longrun verdict:** PARTIAL. `harness/compaction_cache.py` has
`invalidation_record()` + `clear_tool_results()` but NO dedup, NO
canonicalisation, NO static-prefix guard.
**Fix in this WT:** additive `harness/compaction_cache.py` —
`deduplicate_tool_results()` (keep newest identical tool output, tombstone
older), `canonicalize_output()` (JSON-compact, CRLF normalise, head/tail
truncate, no model), `static_prefix_guard()` (system-past-head detector +
head fingerprint).

## 7. What changed in this WT (no merge)

| # | File | Change |
|---|------|--------|
| 1 | `src/longrun/orchestrate/handoff_policy.py` | NEW pure: allowed/budget_ok/validate_payload/scoped_forward |
| 2 | `src/longrun/tools/sandbox_escape.py` | NEW pure: scan/redact/evidence_record |
| 3 | `src/longrun/harness/conversation_health.py` | NEW pure: trace_id_from_seed/traceparent/judge + OBSERVATION_TYPES |
| 4 | `src/longrun/harness/compaction_cache.py` | ADDITIVE: deduplicate_tool_results/canonicalize_output/static_prefix_guard + doc |
| 5 | `src/longrun/interop/acp.py` | ADDITIVE: agent_card/A2A_EXTENSIONS/a2a/cancel/agent-card/traceparent/extensions echo; version 0.3.0-acp-a2a |
| 6 | `tests/acceptance/<id>_*.py` ×6 | NEW pins, one per item above + ACP surface |
| 7 | this report | NEW research-archive record |

Out of scope (evaluated, deliberately untouched): MCP 2026-07-28 stateless
transport migration (needs live-gateway interop proof, not a pure helper);
cloud sandbox vendors (Longrun is self-hosted by design — evidence bundle
instead); vendor eval suites (local SQLite join key instead of lock-in).

## 8. Sources (searched 2026-12-15)

- [Unlocking exponential value with AI agent orchestration](https://www.deloitte.com/us/en/insights/industry/technology/technology-media-and-telecom-predictions/2026/ai-agent-orchestration.html)
- [Top AI Agent Harness Tools and Frameworks 2026](https://atlan.com/know/best-ai-agent-harness-tools-2026/)
- [Microsoft Agent Framework at BUILD 2026](https://devblogs.microsoft.com/agent-framework/microsoft-agent-framework-at-build-2026-announce/)
- [Top 16 Agentic AI Trends to Watch in 2026](https://www.firecrawl.dev/blog/agentic-ai-trends)
- [Multi-Agent Workflow Orchestration: 6 Bold Shifts 2026](https://www.aitechboss.com/multi-agent-workflow-orchestration/)
- [AI agent standards in December 2026](https://dev.to/kanukkr/ai-agent-standards-in-december-2026-mcp-agent-skills-a2a-and-the-new-interoperable-context-3d2b)
- [AI Agent Protocols in 2026: MCP vs A2A vs ACP vs WebMCP](https://www.danilchenko.dev/posts/ai-agent-protocols/)
- [MCP, A2A, UCP, AP2 … map November 2026](https://dev.to/gde/mcp-a2a-ucp-ap2-confused-a-simple-map-of-ai-agent-protocols-november-2026-3ph)
- [The Agent Protocol Stack in 2026](https://www.agenticfabriq.com/blog/agent-protocol-stack-2026)
- [How to sandbox AI agents in 2026](https://manveerc.substack.com/p/ai-agent-sandboxing-guide)
- [How to sandbox AI agents: MicroVMs, gVisor & isolation](https://northflank.com/blog/how-to-sandbox-ai-agents)
- [AI Agent Sandboxing in 2026: Docker, E2B, Firecracker, gVisor](https://amux.io/guides/ai-agent-sandboxing/)
- [Agent sandbox management: security and lifecycle](https://blaxel.ai/blog/sandbox-management-for-ai-coding-agents)
- [Best Code Execution Sandboxes for AI Agents (2026)](https://fast.io/resources/best-code-execution-sandboxes-ai-agents/)
- [Langfuse — Open Source Agent Evals & Observability](https://langfuse.com/)
- [Best LLM observability tools in 2026: 11 compared](https://agnost.ai/blog/best-llm-observability-tools-2026/)
- [AI Agent Observability, Tracing & Evaluation with Langfuse](https://langfuse.com/blog/2024-07-ai-agent-observability-with-langfuse)
- [Evaluating Agents with Langfuse](https://developers.openai.com/cookbook/examples/agents_sdk/evaluate_agents)
- [Agent Context Compaction for Long-Running Sessions](https://zylos.ai/research/2026-04-21-agent-context-compaction-long-running-sessions/)
- [Context Engineering in 2026](https://www.louisbouchard.ai/context-engineering-2026/)
- [Context Engineering for Production AI Agents](https://www.spheron.network/blog/context-engineering-production-ai-agents-kv-cache-long-context/)
- [Context engineering 101 (part 3): compaction & prompt cache](https://regolo.ai/context-engineering-for-agents-101-part-3-compaction-prompt-cache-memory/)
- [Human in the Loop AI: Approval Gates for AI Agents](https://www.testmuai.com/learning-hub/human-in-the-loop/)
- [Human-in-the-Loop AI Agents: The 2026 Guide](https://pickaxe.co/post/human-in-the-loop-ai-agents)
- [Human-in-the-Loop AI Agents: Approval Workflows](https://promptessor.com/blog/human-in-the-loop-ai-agents)
