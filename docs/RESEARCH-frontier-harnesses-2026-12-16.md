# Frontier AI Harness Capabilities — Fresh Survey 2026-12-16

> Research round: 2026-12-16 (automatic time-scheduled session).
> Worktree: `~/.config/superpowers/worktrees/longrun/auto-scheduled-2026-12-16-harness-update`,
> branch `auto/scheduled-2026-12-16-harness-update`.
> **WT from an automatic time-scheduled session — NO MERGE; operator merges.**
> Supersedes nothing; complements `docs/RESEARCH-frontier-harnesses-2026-12-15.md`
> (2026-12-15) and `docs/RESEARCH-frontier-harnesses-2026-12-11.md` (2026-12-11).

Web search performed 2026-12-16 across orchestration, protocols (MCP/A2A/Agent
Skills/Plugins), context engineering, observability/evals, sandboxing, and
approval gates. All claims below carry dated sources in §8. Gap verdicts were
re-verified against live `src/` in THIS worktree before any edit (code wins
over proposals).

## 1. Orchestration: declared topology + hard budgets + typed conversational state

- Microsoft Agent Framework (BUILD 2026, GA 1.0 2026-04-02): `AsHarnessAgent()`,
  handoff (`HandoffBuilder`, directed edges), 5 patterns (Sequential, Concurrent,
  Handoff, Group Chat, Magentic); Dec deltas: `RedisContextProvider` scoped
  identity, `SecureAgentConfig.message_labeler`, Pydantic `response_format`,
  task-scoped authority middleware, Schema 2.0 durable state.
- LangGraph 0.6.x/1.x: Network vs Supervisor (`create_supervisor`) vs Hierarchical;
  typed `State(TypedDict/MessagesState)`, `output_mode="last_message"` (prod) vs
  `"full_history"` (debug), `Send` fan-out, `recursion_limit=25`; +18pp success
  at ~3x tokens (11.4k vs 4.2k).
- CrewAI Dec 2026 (v1.15.48–52): conversational agents with typed state, persisted
  flow states (read-only SQLite history), `decision predicate guardrail`,
  `Pause conversation for approval before listed tools`, `Count each ReAct tool
  call once toward max_usage_count`.
- FutureAGI Omega (Dec 13–14, 2026): Tool Isolation, Speculative CoW Sandboxes,
  Zero-Vector-DB Living Memory, Task Trees + Durable Ledgers + A2A + Operator Gates.

**Longrun verdict:** DONE — no new module. `orchestrate/handoff_policy.py`
(2026-12-15 WT) already owns directed-edge checks, hop budgets, typed I/O and
scoped forwarding; `orchestrate/jobs.py` owns persistence. Not duplicated.

## 2. Protocols: MCP stateless + progressive discovery + Agent Plugins 1.0

- MCP current 2026-07-28 (stateless core, no `initialize`/`Mcp-Session-Id`);
  next 2027-03-30 (6-month cycle): Agentic Messaging Primitives, HTTP-native
  transport, Agent Identity (DPoF/WIF/ID-JAG), `tools/call` result-shape redesign,
  progressive discovery, File Uploads WG.
- A2A v1.0 (2026-03-12) / v1.0.1 (2026-05-28), Linux Foundation; Agent Cards,
  3 bindings, extensions mechanism; joint AAIF stewardship since Aug 2026.
- Agent Skills (AAIF Oct 22, 2026): `SKILL.md` + progressive disclosure;
  adopted by Claude/Codex/Cursor/Copilot/Gemini CLI/Windsurf.
- Agent Plugins 1.0.0 (Amazon/Cursor/Microsoft/OpenAI/Vercel; Google maintainer
  Aug 6, 2026): `plugin.json` (just `name`) + `skills/` + `mcp.json` (typed
  stdio/Streamable-HTTP/legacy-SSE); package-only V1.
- Provider harness Nov–Dec 2026: Gemini `defer_loading`, cache-preserving system
  instructions, 12h implicit caching; Anthropic Programmatic Tool Calling +
  Tool Search.

**Longrun verdict:** PARTIAL. `interop/acp.py` has Agent Card + `a2a/cancel` +
traceparent, and `core/market_plugins.py` installs trae/claude/openclaw bundles —
but nothing speaks Agent Plugins 1.0 layout nor progressive disclosure.
**Fix in this WT:** NEW pure `interop/agent_plugins.py` — `validate_plugin()`,
`validate_mcp_entry()` (typed transports), `discovery_plan()` (metadata-first,
`defer` on-demand schemas, `ttlMs`/`cacheScope`).

## 3. Context engineering: compaction vs surgical clearing vs memory

- Claude Cookbook (current): Compaction `compact_20260112` vs Clearing
  `clear_tool_uses_20250919` (keep `tool_use` record, drop outputs/inputs/
  thinking; trigger 100K, keep 3, `clear_at_least`, `exclude_tools`,
  `clear_tool_inputs` + `clear_thinking_20251015`) vs Memory `memory_20250818`.
- Managed memory Dec 2026: past.dev, Mem0/DolphinBench, Zep/Graphiti temporal
  graphs; counter-trend: durable files + search + compaction + evals over
  brittle graphs.

**Longrun verdict:** PARTIAL. `model/context_engine.py` compacts whole
transcripts (extractive merge + anchors + manifest) but has NO surgical pass.
**Fix in this WT:** NEW pure `model/tool_clearing.py` — `plan_clear()`
(trigger/keep/exclude/clear_at_least) + `apply_clear()` (marker replaces
output/input/thinking, id/tool/ts kept).

## 4. Observability: OTel GenAI semconv + Harbor evals

- OTel GenAI semconv 2026: spans `invoke_agent -> chat + execute_tool`,
  attrs `gen_ai.request.model`, `gen_ai.usage.input/output_tokens`,
  `gen_ai.response.finish_reasons`, `gen_ai.system_instructions`,
  `gen_ai.input/output.messages`; metrics `gen_ai.client.operation.duration`,
  `gen_ai.client.token.usage`; exporters: Copilot/Codex/Claude Code; viewer:
  Aspire OTLP + GenAI visualizer.
- Harbor / Terminal-Bench (Dec 15, 2026): open framework (tasks + sandboxes +
  verifiers + `harbor run`); Harbor-Index 1.0 (82 tasks); BenchLM Dec 2026:
  134 evals, weighted Terminal-Bench 2.0 (40%) + OSWorld-Verified (35%) +
  BrowseComp (25%); Artificial Analysis: same models across 13 harnesses move
  cost/task up to 5.6x.

**Longrun verdict:** PARTIAL. `model/otel_tracing.py` exports true OTel spans
locally and `harness/conversation_health.py` derives deterministic trace ids —
but names/attrs are Longrun-local, not semconv.
**Fix in this WT:** NEW pure `model/genai_semconv.py` — `span_name()`,
`attributes()` (allowlisted `gen_ai.*`), `metric_records()`, `join_key()`.

## 5. Approval gates: consequence-triggered, in-workflow, resumable

- Dec-2026 HITL: gate BY CONSEQUENCE, IN THE WORKFLOW, 3 layers
  (trigger → review package → resume policy with policy_version +
  external_state_version + required_role), safe timeout + backup reviewer,
  MEASURE (acceptance/reversal/time). Decisions: Approve/Modify/Reject/
  Escalate/Request-info. Always-gate 5: deploy, external comms, money >~$100,
  delete data, permission changes. Fatigue: 1-in-3 malicious commands missed
  at volume.
- OWASP ASI09: missing final verification is a top risk; EU AI Act Art. 14
  human oversight stands.

**Longrun verdict:** PARTIAL. `tools/approvals.py` owns queue + timeout +
fatigue + audit chain, and `core/api_v02.py` owns live `RunState` — but no
portable review package and no serializable interrupt/resume envelope.
**Fix in this WT:** NEW pure `tools/approval_review.py` — `build_package()`
(action+reason+evidence+effect+reversibility+policy), `validate_decision()`,
`checkpoint()`/`restore()` (fail-closed on version drift), `needs_gate()`.

## 6. Sandboxing: per-agent microVMs + warm pools + escape as signal

- Northflank Dec 10, 2026: Firecracker/gVisor per-agent microVMs, pause/resume
  (files+memory), sub-second boot, volumes, BYOC; Vercel $1M escape bounty
  (microVM, not container, is the boundary).
- GKE Agent Sandbox (Dec 3, 2026): `SandboxTemplate`, `SandboxWarmPool`
  (<1s), `SandboxClaim`, `SandboxRouter`, `gVisor` + `runAsNonRoot` + dropped
  caps + ValidatingAdmissionPolicy, default-deny egress.
- Converged control: secrets never enter sandbox OS (opaque placeholder +
  egress-proxy substitution); agent loop outside sandbox.

**Longrun verdict:** DONE — no new module. `tools/sandbox.py` (docker/bwrap/
nsjail, trust profiles, `allow_hosts`, taint) + `tools/sandbox_escape.py`
(2026-12-15 WT: tripwire scan, secret redaction, evidence bundle) already cover
isolation + escape-as-signal. Warm-pool orchestration is operator infrastructure,
not a harness-code gap; parked with reopen condition.

## 7. What changed in this WT (4 pure modules + 4 pins)

| # | Module | Test |
|---|--------|------|
| 1 | `src/longrun/model/genai_semconv.py` | `affe6d9ee3a6_genai_semconv_span_mapping_and_metric_records.py` |
| 2 | `src/longrun/model/tool_clearing.py` | `81e550f7f458_surgical_tool_output_clearing_keeps_tool_use_record.py` |
| 3 | `src/longrun/tools/approval_review.py` | `a51ddfe61297_approval_review_package_and_resumable_checkpoint.py` |
| 4 | `src/longrun/interop/agent_plugins.py` | `0526ca07ed50_agent_plugins_packaging_and_progressive_discovery.py` |

Verification: `py_compile` clean; 9/9 new tests pass; `scripts/check.sh`
guardrail PASS (fail-open 0, lint/types/coupling/design/encaps/cohesion at
baseline, badge in sync).

## 8. Sources (all accessed 2026-12-16)

- [Microsoft Agent Framework at BUILD 2026](https://devblogs.microsoft.com/agent-framework/microsoft-agent-framework-at-build-2026-announce/)
- [microsoft/agent-framework Releases](https://github.com/microsoft/agent-framework/releases)
- [Best Multi-Agent Frameworks in 2026](https://resources.rework.com/blog/best-multi-agent-frameworks-2026)
- [LangGraph Supervisor Pattern](https://callsphere.ai/blog/langgraph-supervisor-multi-agent-orchestration-2026)
- [LangChain vs LangGraph Which Fits 2026](https://kanerika.com/blogs/langchain-vs-langgraph/)
- [Workflows and agents — LangChain Docs](https://docs.langchain.com/oss/python/langgraph/workflows-agents)
- [CrewAI Release Notes Dec 2026](https://releasebot.io/updates/crewai)
- [FutureAGI Multi-Agent Harness Context](https://futureagi.com/blog/organizing-context-in-a-multi-agent-harness/)
- [Agent Harness Survey Preprints 2026](https://www.preprints.org/manuscript/202604.0428)
- [MCP Roadmap (updated 2026-11-16, next release 2027-03-30)](https://modelcontextprotocol.io/development/roadmap)
- [AI agent standards in December 2026](https://dev.to/kanukkr/ai-agent-standards-in-december-2026-mcp-agent-skills-a2a-and-the-new-interoperable-context-3d2b)
- [Agent skills: open standard (updated 2026-12-09)](https://inference.sh/blog/skills/agent-skills-overview)
- [Agent Plugins package your skills, tools, and more (2026-08-06)](https://developers.googleblog.com/agent-plugins-package-your-skills-tools-and-more/)
- [Context engineering: memory, compaction, and tool clearing — Claude Cookbook](https://platform.claude.com/cookbook/tool-use-context-engineering-context-engineering-tools)
- [The real map of MCP extensions (2026-12-04)](https://dev.to/agentiknet/the-real-map-of-mcp-extensions-4-december-2026-5agd)
- [LLM Agent Benchmarks (December 2026)](https://benchlm.ai/llm-agent-benchmarks)
- [Best code execution sandbox for AI agents in 2026](https://northflank.com/blog/best-code-execution-sandbox-for-ai-agents)
- [Isolate AI code execution with Agent Sandbox on GKE](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/agent-sandbox)
- [Inside the LLM Call: GenAI Observability with OpenTelemetry](https://opentelemetry.io/blog/2026/genai-observability/)
- [Best AI Agent Harnesses: December 2026 Rankings](https://cellcog.ai/blog/best-ai-agent-harnesses/)
- [Human approval for AI agents: what to gate and why — Dec 12, 2026](https://wpnews.pro/news/human-approval-for-ai-agents-what-to-gate-and-why)
- [Human-in-the-Loop AI Agents: Approval Workflows & Best Practices](https://promptessor.com/blog/human-in-the-loop-ai-agents)
