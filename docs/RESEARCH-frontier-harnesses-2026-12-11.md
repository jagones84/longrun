# Frontier AI Harness Capabilities — Fresh Survey 2026-12-11

> Research round: 2026-12-11 (scheduled automatic session).
> Worktree: `../longrun-wt-auto-scheduled-20261212`, branch
> `auto/scheduled-2026-12-12-harness-update`.
> **WT from an automatic time-scheduled session — NO MERGE; operator merges.**
> Supersedes nothing; complements `RESEARCH-frontier-harnesses-2026.md`
> (2026-09-28 design base) and `docs/ORCHESTRATION-PARITY-2026-12-05.md`.

Web search performed 2026-12-11 across orchestration, sandboxing,
observability/evals, protocols (MCP/ACP/A2A), permission models, and context
engineering. All claims below carry dated sources in §8.

## 1. Multi-agent orchestration is now the default shape

- Enterprise framing (Dec 2, 2026 refresh): single agents draft; multi-agent
  crews move work across approvals/teams. Leaders named: Ema, Microsoft Copilot
  Studio, Google Vertex AI Agent Builder, AWS Bedrock AgentCore, Salesforce
  Agentforce, IBM watsonx, UiPath, Kore.ai.
- Developer frameworks: LangGraph (stateful cyclic graphs, checkpointing,
  human-in-loop), CrewAI (role crews), OpenAI Agents SDK, Microsoft Agent
  Framework (AutoGen + Semantic Kernel successor, Oct 2025; GitHub repo private
  since Nov 18, 2026 during a PyPI supply-chain investigation).
- Production split: frameworks vs cloud runtimes vs VPC-native/on-prem/air-gap
  for regulated data. Framework-agnostic governance layers sit above the
  chosen orchestrator.

**Longrun gap → fix in this WT:** no Agent-to-Agent (A2A) task-handoff surface.
`interop/acp.py` pilots agents but has no delegated-task mission object.
Added: `interop/a2a.py` (task/send, task/status, task/cancel mapped onto
Longrun jobs/runs) + ACP `initialize` advertises `a2a/1`.

## 2. Harness SDK + harness-evals pattern (AgentTrace)

- Harness AgentTrace (Jul 2026, updated Nov 2026): one pipeline
  collect → filter → evaluate → act. Production failure → eval case → suite
  gates CI → next release observed → next failure feeds the suite. Two layers
  open-sourced Apache-2.0: harness-sdk, harness-evals.
- Strands (AWS): harness vs SDK distinction, custom tool vs MCP tool,
  Strands Evals repeatable cases with behavior scoring.
- best-of-Agent-Harnesses (186 harnesses, 12 categories): evals
  SWE-bench vs inspect_ai vs Terminal-Bench; observability Langfuse vs
  LangSmith vs Braintrust vs Phoenix.

**Longrun status:** `harness/checks/evals_baseline.py` already implements the
failure→eval export (`export_failure_case`, `score.trace_id` join). No new
work needed beyond wiring the A2A task id through the same join key (done in
`interop/a2a.py`).

## 3. Protocols: MCP (tools) + ACP (editor) + A2A (agent-to-agent)

- ACP registry live inside JetBrains + Zed since Jan 2026; Codex CLI listed
  alongside Claude Code, Gemini CLI, Copilot CLI. Install via registry → same
  harness behind GUI or terminal.
- Practical guidance (Codex CLI interop survey, May 2026): invest in MCP now,
  adopt ACP when IDE workflow demands it, prepare for A2A by structuring
  around `mcp-server` so the swap is a protocol change, not an architecture
  change.
- MemU (2026): memory stays with each agent; session spec sets NO history
  format. Switching agents in the same editor loses earlier session — only the
  MCP server list carries over (editor sends it in `session/new`).
- Cloud-Harness issue #693 (2026): pilot ACP for interactive sessions + A2A
  for delegated missions; map identities onto mission/session/run/attempt +
  portable execution evidence bundles.

**Longrun gap → fix in this WT:** ACP `PROTOCOL_VERSION 2026-09-01` predates
the Dec-2026 fleet (Codex 0.177.1 Dec 11, Claude Code 2.1.345 Dec 10, Goose
1.63.0, Gemini 0.73.0, Cline 4.1.28). Missing: `session/new` with MCP-server
forwarding, `session/history` export (fixes the MemU history-loss gap),
cancellation/artifacts. Added additively; old version still accepted.

## 4. Permission models hardened (Nov–Dec 2026 CLIs)

- Claude Code v2.1.321: four permission/sandbox gaps fixed. v2.1.323: Code Mode
  change. Gemini CLI: `permissions.denyInsteadOfPrompt` new. Auto mode no
  longer falls back to built-in classifier behind an LLM gateway — asks or
  denies instead.
- Codex Dec 9: `-c/--config` restricted to legacy keys; `trust` decision
  reworked. Release cadence is weekly (12–18 releases/30d per agent).

**Longrun gap → fix in this WT:** `config/tools.yaml` has
auto/required/denied per kind but no global `denyInsteadOfPrompt` and no
strict auto-mode (classifier fallback). Added pure helper
`tools/permission_mode.py`: `resolve(mode, deny_instead_of_prompt,
classifier_verdict)` → allow/ask/deny; gateway-strict mode never
classifier-approves.

## 5. Sandboxing: microVM vs container is a different boundary

- E2B: Firecracker microVM per sandbox, own guest kernel, 5–30 ms snapshot
  cold starts; command-scoped env vars NOT private in-OS; hostname allowlists
  are routing, not a strict boundary; controlled proxy + app checks required.
- Daytona: container default, VM option, gVisor layer blocks GPU; opaque
  placeholder + outbound proxy substitutes real secret into HTTPS headers.
- 2026 shift: labs place tripwires around escape attempts; buyers instrument
  for escape as a first-class signal. Secrets at egress (vault, proxy
  injection, brokered credentials) is the converged control.

**Longrun status:** `tools/sandbox.py` (docker/bwrap/nsjail, no silent
host fallback, trust profiles locked/standard/open) + egress `allow_hosts` +
taint block already cover the converged shape. Deliberately NOT adding a cloud
sandbox vendor here; instead the A2A evidence bundle records
`sandboxed: true/false + backend` so a receiving harness can re-verify.

## 6. Observability: OTel is the portable layer

- Langfuse: 50k+ companies, billions of events/mo, 65M+ SDK installs/mo,
  ClickHouse backend, typed observations, agent-graph view (Jul 2026, two
  modes), Gateway keys + cost per user, MCP for IDE agents to run evals/query
  traces.
- Guide consensus (Dec 2026): instrument OTel genAI semantic conventions once,
  ship to LangSmith/Braintrust/Langfuse/self-hosted with config only. Three
  eval layers: step, trace/thread, production drift. Trace sampling + cost
  attribution per tenant.

**Longrun status:** `model/otel_tracing.py` already exports true OTel spans to
the local SQLite store with graceful fallback. No vendor lock-in added; the
A2A bundle reuses `trace_id` as the join key (AgentTrace convention).

## 7. Context engineering: compaction must invalidate caches + clear tool results

- Anthropic cookbook (2026): three first-party primitives — server-side
  compaction, context editing (tool-result clearing), memory tool. Subagents
  isolate context. Codex memory surfaces cross-session preferences at start.
- Zylos (Apr 2026): Claude Code v2.1.62 raised KV-cache hits WITHOUT a
  compaction-event invalidation → stale pre-compaction prefixes served
  post-compaction. Compaction↔caching needs explicit engineering.
- Google ADK: sliding-window `compaction_interval` + `overlap_size`, custom
  summarizer models. ACON (2026): failure-driven guideline optimization,
  −26–54% memory at ≥95% accuracy.
- Longrun-relevant failure data: CompAct-Bench (arXiv:2611.25673):
  post-compaction accuracy 56.7% avg / 68.5% best; omissions → rework,
  distortions → premature stop.

**Longrun gap → fix in this WT:** `harness/compaction_brief.py` keeps anchors
but emits no cache-invalidation record and no tool-result clearing. Added pure
helper `harness/compaction_cache.py`: `invalidation_record()` (compaction
event → drop pre-boundary KV prefixes) + `clear_tool_results()` (context
editing: keep tool-name/status, drop bulky payloads over a byte budget).

## 8. Sources (searched 2026-12-11)

- [Top AI Agent Harness Tools and Frameworks 2026](https://atlan.com/know/best-ai-agent-harness-tools-2026/)
- [8 Best Multi-Agent Orchestration Platforms in 2026 Compared](https://www.ema.ai/additional-blogs/addition-blogs/multi-agent-orchestration-platforms-guide)
- [Agent Harnesses for Production Orchestration](https://agent-engine-optimization.com/docs/agent-harnesses-orchestration/)
- [Which are the Best Multi-Agent Orchestration Tools in 2026?](https://www.truefoundry.com/blog/multi-agent-orchestration-tools)
- [The best AI agent frameworks in 2026](https://www.langchain.com/resources/ai-agent-frameworks)
- [Strands Agents — production AI agents toolkit](https://strandsagents.com/)
- [Best of Agent Harnesses — 186 ranked](https://ryanalberts.github.io/best-of-Agent-Harnesses/)
- [awesome-agent-harness](https://github.com/Picrew/awesome-agent-harness)
- [Harness AgentTrace: observability and guardrail framework](https://www.harness.io/blog/introducing-agent-trace)
- [Coding agent changelog (Dec 11, 2026: Codex 0.177.1, Claude Code 2.1.345)](https://agentvera.dev/en/agent-changelog/)
- [ACP/A2A interop pilot (Cloud Harness #693)](https://github.com/bestagentkits/cloud-harness-mcp/issues/693)
- [Agent Harness vs MCP: protocol meets runtime](https://futureagi.com/blog/agent-harness-vs-mcp/)
- [Agent Interop Protocols: MCP, ACP, A2A and Codex CLI](https://codex.danielvaughan.com/2026/05/01/codex-cli-agent-interoperability-protocols-mcp-acp-a2a/)
- [ACP: How It Works in 2026 (MemU)](https://memu.pro/blog/agent-client-protocol-cross-platform-memory)
- [A Secure Sandbox Can Still Run an Insecure Agent](https://www.llmrumors.com/news/agent-sandboxes-e2b-daytona-modal-security)
- [E2B vs Daytona vs Modal vs Docker sandbox differences](https://pub.towardsai.com/e2b-vs-daytona-vs-modal-vs-docker-how-ai-agent-sandboxes-actually-differ-bd1ea9bb3333?gi=fb165771ddbf)
- [Langfuse: open-source agent evals & observability](https://langfuse.com/)
- [Agent Context Compaction for Long-Running Sessions](https://zylos.ai/research/2026-04-21-agent-context-compaction-long-running-sessions/)
- [Context engineering: memory, compaction, tool clearing (Claude cookbook)](https://platform.claude.com/cookbook/tool-use-context-engineering-context-engineering-tools)
- [Context engineering for AI agents: complete 2026 guide](https://sourcegraph.com/blog/context-engineering)
