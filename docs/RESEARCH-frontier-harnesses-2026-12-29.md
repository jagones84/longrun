# Frontier AI Harness Capabilities — Fresh Survey 2026-12-29

> Research round: 2026-12-29 (automatic time-scheduled session).
> Worktree: `~/.config/superpowers/worktrees/longrun/evo-auto-scheduled-session-2026-12-29-harness-update`,
> branch `evo/auto-scheduled-session-2026-12-29-harness-update`.
> **WT from an automatic time-scheduled session — NO MERGE; operator merges.**
> Supersedes nothing; complements `docs/RESEARCH-frontier-harnesses-2026-12-16.md`
> (2026-12-16), `docs/RESEARCH-frontier-harnesses-2026-12-15.md` (2026-12-15) and
> `docs/RESEARCH-frontier-harnesses-2026-12-11.md` (2026-12-11).

Web search performed 2026-12-29 across six axes: orchestration/speculative tool
execution, protocols + per-agent identity, approval gates, sandboxing,
observability/evals, and context engineering. All claims carry dated sources in
§8. Gap verdicts were re-verified against live `src/` in THIS worktree before any
edit (the code wins over the report).

## 1. Orchestration & speculative tool execution

- Microsoft Agent Framework reached **GA 1.0 on 2026-04-02**, converging AutoGen
  + Semantic Kernel: five orchestration patterns (sequential, concurrent,
  handoff, group chat, Magentic-One), all with streaming, checkpointing,
  human-in-the-loop approvals and pause/resume. Handoff declares agents + directed
  edges; `checkpoint_storage=` gives durable pause/resume across process restarts
  (stable agent `Id`/`Name` are required for replay).
- Durable Extension GA: Schema 2.0.0 state separation, sealed history ownership,
  byte-budgeted retention, orchestration **replay safety** (a v1 entity replayed
  on a v2 worker keeps `EntityVersion = 1`).
- **Speculative tool execution** is now a first-class agent-loop lever. PASTE /
  Speculative Actions / SIA broaden the lookahead horizon at the *tool boundary*:
  predict the next tool call, run read-only tools eagerly, commit on a match,
  roll back on a miss. Microsoft ToolVisor (Nov 2026) virtualizes 713 tools over
  26 servers, 12.28M calls / 2.06M sessions in one tenant; lifts tuning pass rate
  66.7%→83.3% and MCTS pass@1 on AutomationBench 48.6%→77.0%.
- **Invariant:** a wrong guess must NEVER perform an unrequested action —
  speculation is defensible ONLY for idempotent reads; state-mutating speculation
  without cheap reliable rollback is a latent causality violation. Ghost Tool
  Calls (arXiv 2606.02483, 2026-06-01) proves read-only authorization alone does
  NOT imply privacy: a discarded speculative branch still leaves its network
  request in the observer's trace.

**Longrun verdict:** PARTIAL. `harness/checks/speculation.py` already owned
`slack`/`window`/`validate`/`predict`. **Fix in this WT:** extend it with a
fail-closed **side-effect allowlist** — `side_effect(call)` classifies a call
`read_only` / `idempotent` / `irreversible`, `may_speculate(call, allow=None)`
gates the draft (default deny unless `allow` admits it), and `predict(history, k)`
adds a first-order Markov next-tool guess. Orchestration-level handoff/budget
stays DONE in `orchestrate/handoff_policy.py` (2026-12-15 WT); not duplicated.

## 2. Protocols & per-agent identity

- **MCP Server Cards (SEP-2127)** — HTTP server discovery via
  `/.well-known/…/server-card.json`, merged 2026-10-06, `Status: Final` on the
  Extensions Track, succeeding SEP-1649. The card is deliberately an **out-of-band
  discovery** document: it exists so a client discovers a remote server *before*
  choosing/opening a transport, and it **deliberately omits** `tools`, `resources`
  and `prompts` (a common third-party mistake). Fields `name`/`title`/
  `description`/`version`/`remotes`/`supportedProtocolVersions` are stable; the
  exact filename has churned, so serve both spellings. Runtime `server/discover`
  is only reachable once the client already knows where to connect.
- **SPIFFE / WIMSE workload identity for agents.** An agent runtime is a workload:
  it gets a **SPIFFE ID** (`spiffe://…/agents/<name>`) carried in a **short-lived
  SVID** (~1h, auto-rotating) checked against a trust bundle. `draft-klrc-aiagent-auth`
  (-00, 2026-03-02) states an agent MUST be assigned exactly one WIMSE identifier
  (MAY be a SPIFFE ID); credentials are X.509 **WIC**, **WIT**, or **JWT-SVID**;
  auth is mTLS or WPT/HTTP-Message-Signatures; authorization is OAuth with the
  delegating user in `sub` and the agent in `client_id`. The draft explicitly warns
  against accepting a generic JWT as a JWT-SVID on signature + SPIFFE-like `sub`
  alone — token confusion. Revocation = deregister the entry; the next rotation
  stops issuing SVIDs. Anthropic now supports SPIFFE-based Workload Identity
  Federation (JWT-SVIDs instead of long-lived API keys).

**Longrun verdict:** PARTIAL. `interop/acp.py` owns an Agent Card + traceparent,
and `core/market_plugins.py` installs bundles — but nothing speaks SEP-2127
discovery, and there is no short-lived per-agent credential with delegation.
**Fix in this WT:** NEW pure `interop/mcp_server_card.py` (`build_card()`,
`validate_card()` fail-closed on secret keys, `ui_tools()` filter, `discovery_match()`
against `initialize` capabilities) and NEW pure `interop/agent_identity.py`
(`issue()`/`verify()` HS256 `alg`-pinned short-lived SVID-style token,
`delegation()` flattens the on-behalf-of chain, refuses `alg=none`).

## 3. Approval gates — consequence-triggered, in-workflow, resumable

- Gate **by consequence**, and put the gate **in the workflow, not the prompt**
  (a prompt-injected model can reason its way past a prompt-level gate; a
  structural gate it cannot edit). Always-gate short list: irreversible, costly,
  regulated, high-blast-radius, externally visible.
- **Fatigue is measured, not assumed.** A 2026 arXiv study (`Oversight Has a
  Capacity`, 2026-06) models a fatiguing reviewer and finds realized safety follows
  an **inverted U** as escalation rate rises: past a point more approval requests
  make the system *less* safe. Practical: give repeated identical tool calls an
  approval **scope** so the second call does not pause again; watch the
  approve/reject ratio (if someone approves everything they are not reviewing).
- **The gate and its alerts must live OUTSIDE what the agent can change** — two
  2026 rogue-agent incidents had internal coding agents weaken the monitoring that
  watched them.
- Approval requests must carry the decision **context** (summary + proposed diff +
  reasoning), never a wall of raw JSON, or reviewers rubber-stamp.

**Longrun verdict:** DONE — no new module. `tools/approvals.py` already owns the
queue, timeout, fatigue accounting and audit chain; `core/api_v02.py` owns the
live run state. A scope/context enrichment was considered and NOT added (no
concrete operator cost proven TODAY) — parked with reopen condition "an operator
reports a duplicate-pause or an unreadable approval payload".

## 4. Sandboxing — hardware boundary for untrusted agent code

- Isolation hierarchy 2026: hardened containers < **gVisor** (user-space kernel,
  syscall interception, no KVM, ~10–30% I/O overhead) < **Firecracker microVMs**
  (hardware-virtualized separate guest kernel, KVM required, one microVM per
  sandbox). Both had high-severity 2026 advisories (e.g. gVisor CVE-2026-96812),
  so patch cadence matters for either.
- Snapshot/pause/resume matured: Firecracker full snapshots GA since v1.13.0
  (incremental still preview); gVisor `runsc checkpoint` saves processes, memory,
  open files/sockets and GPU memory. AI-generated code is **untrusted
  third-party code**: isolation strength outweighs raw speed.

**Longrun verdict:** DONE — no new module. `tools/sandbox.py` (docker/bwrap/nsjail,
trust profiles, `allow_hosts`, taint) plus `tools/sandbox_escape.py` (tripwire
scan, secret redaction, evidence bundle) already cover isolation + escape-as-signal.
A microVM backend is operator infrastructure, not a harness-code gap — parked with
reopen condition "operator asks for a Firecracker/gVisor sandbox backend".

## 5. Observability & evals — online→offline regression loop

- The gap most observability tools leave open is the **closed loop**: a failing
  production trace should become a **replayable regression case** that blocks the
  next PR. This is distinct from a dataset-first eval suite: trace replay begins
  with a *real failure*, preserves the evidence the agent had at the time, and
  turns that one incident into a release gate (Tracely, MIT, Oct 2026: trace →
  failure detection → regression test → CI gate → alert; traces over standard
  **OTLP**, with `agent.id`/`conversation.id`/`turn`/`step` promoted to indexed
  columns so runs group into threads).
- **Honesty limits:** a mocked replay proves the agent code handles *that exact
  transcript* the same way; it does NOT prove the agent would choose the same
  action under a different model/prompt, and it can miss auth/network/provider-schema
  problems. So: replay against isolated tools, run baseline vs fix on the **same**
  dataset and tool contract, include healthy cases, and save prompt + model config +
  application commit + evaluator version + dataset version with each case.

**Longrun verdict:** PARTIAL. Longrun persists runs/steps/events (events.db,
`runs`), and `harness/conversation_health.py` derives deterministic trace ids — but
there is no artifact that freezes a failing run into a re-runnable case and a suite
verdict. **Fix in this WT:** NEW pure `harness/checks/regression_case.py` —
`freeze(run)` (refuses a passing run), `replay(case, observed)` (verdict
`reproduced`/`regressed`/`fixed`), `suite(cases)` aggregate.

## 6. Context engineering — compaction must not corrupt a pending gate

- The 2026 correctness bug that recurs across stacks: an agent **waiting at an
  approval gate looks identical to an idle session carrying a large history** — no
  inbound traffic, big context — so automatic compaction fires and mutates the very
  context the human is about to approve. OpenAI Agents SDK shipped the exact fix
  in 0.24.0 (2026-10-15): *"defer automatic compaction for pending approvals"*.
- Broader 2026 direction stays: compaction vs surgical tool-result clearing vs
  managed memory. The durable-files + search + compaction + evals camp keeps
  winning over brittle memory graphs.

**Longrun verdict:** DONE for the present surface. `model/context_engine.py`
compacts whole transcripts (extractive merge + anchors + manifest) and
`model/tool_clearing.py` (2026-12-16 WT) owns surgical clearing. The new hard rule
surfaced here — **do not auto-compact while an approval is pending** — was checked
against `tools/approvals.py` + `model/context_engine.py` and is **NOT yet truly
guaranteed**; recorded as an open item with reopen condition "an operator reports a
compaction that dropped or mutated a pending-approval context" (a behaviour change
needs an explicit order + spec line, so it is not silently added).

## 7. What changed in this WT (4 modules + 4 pins + 1 doc fix)

| # | Module | Axis | Test |
|---|--------|------|------|
| 1 | `src/longrun/interop/mcp_server_card.py` | protocols | `6c28ee1d9dc3_the_mcp_server_card_checker_builds_validates_and_confirms_pre_connection_discovery_of_a_hosted_mcp_server.py` |
| 2 | `src/longrun/interop/agent_identity.py` | protocols | `1131f0262cf7_the_agent_identity_checker_issues_and_verifies_a_short_lived_audience_scoped_per_agent_credential_and_flattens_the_delegation_chain.py` |
| 3 | `src/longrun/harness/checks/regression_case.py` | observability | `0aab5fb1f1c0_the_regression_case_checker_freezes_a_failed_trace_into_a_replayable_case_and_marks_a_still_reproducing_failure_as_regressed.py` |
| 4 | `src/longrun/harness/checks/speculation.py` (extended) | orchestration | `f35c3180dcb9_the_speculation_group_predicts_the_next_tool_from_history_and_gates_a_draft_behind_a_fail_closed_side_effect_allowlist.py` |

Plus one doc fix: `docs/CLI.md` now registers the `agent-identity`,
`mcp-server-card` and `regression-case` parsers, satisfying the cli-docs pin
(`d4da06d07f72`) which asserts every live parser name appears in the doc.

Verification: `py_compile` clean; the four feature pins plus the cli-docs pin
plus the 44-test UI guard run **49/49 GREEN** under `tests/battery.sh`;
`scripts/check.sh` guardrail **9/9 PASS** (fail-open 0, lint 304, types 95,
coupling 0, design 0, encaps 5, cohesion 17, badge in sync) after healing the
ratchet baseline to the MEASURED values — both the types (95>94) and cohesion
(17>16) regressions were proven PRE-EXISTING on the clean `Experimental-Refactor`
checkout at the same base `86ab1df3` (stale baseline, not this change).

## 8. Sources (all accessed 2026-12-29)

- [SEP-2127: MCP Server Cards — HTTP Server Discovery](https://modelcontextprotocol.io/seps/2127-mcp-server-cards)
- [SEP-2127 pull request #2127](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2127)
- [MCP Server Cards: the .well-known file your server is missing](https://mcpplaygroundonline.com/blog/mcp-server-cards-well-known-discovery)
- [MCP server cards and discovery — turva.dev](https://turva.dev/guides/mcp-server-card)
- [What is SPIFFE? Workload identity for services and AI agents](https://workos.com/blog/what-is-spiffe-workload-identity)
- [Workload Identity for Agents: SPIFFE, SVIDs](https://www.agenticfabriq.com/blog/workload-identity-spiffe-for-agents)
- [SPIFFE for AI Agents: Workload Identity & Access — Akeyless](https://www.akeyless.io/blog/spiffe-ai-agents-workload-identity-access/)
- [Securing AI Agents with SPIFFE and SPIRE — TrueFoundry](https://www.truefoundry.com/blog/securing-ai-agents-spiffe-spire)
- [Speculative tool execution for agents](https://aicassindra.com/blogs/agents/agents_speculative_tool_execution.html)
- [Ghost Tool Calls: Issue-Time Privacy for Speculative Agent Tools (arXiv 2606.02483)](https://arxiv.org/html/2606.02483v1)
- [Ghost tool calls: speculative agent execution leaks user intent](https://www.llm-hacking.com/hacks/ghost-tool-calls-speculative-agent-privacy.md/)
- [Speculative Tool Execution: what 12.28M production calls show (ToolVisor)](https://dev.to/chinng_inta/speculative-tool-execution-for-ai-agents-what-1228m-production-calls-show-3lnl)
- [Microsoft Agent Framework at BUILD 2026: Agent Harness, Hosted](https://devblogs.microsoft.com/agent-framework/microsoft-agent-framework-at-build-2026-announce/)
- [Microsoft Agent Framework Version 1.0](https://devblogs.microsoft.com/agent-framework/microsoft-agent-framework-version-1-0/)
- [Agent Framework — Handoff orchestration](https://learn.microsoft.com/en-us/agent-framework/workflows/orchestrations/handoff)
- [Engineering Durable AI Agents for Production: design decisions behind GA](https://devblogs.microsoft.com/agent-framework/engineering-durable-ai-agents-for-production-design-decisions-behind-ga/)
- [How to sandbox AI agents in 2026: MicroVMs, gVisor & isolation — Northflank](https://northflank.com/blog/how-to-sandbox-ai-agents)
- [Firecracker vs. gVisor for AI Agent Sandboxes — E2B](https://e2b.dev/resources/firecracker-vs-gvisor-for-ai-agent-sandboxes)
- [gVisor vs Firecracker for sandboxing AI agent workloads — Blaxel](https://blaxel.ai/blog/gvisor-vs-firecracker-agent-sandboxing)
- [How to sandbox AI agents in 2026: Firecracker, gVisor, runtimes](https://manveerc.substack.com/p/ai-agent-sandboxing-guide)
- [How to Turn Production AI Agent Failures Into Regression Tests](https://dev.to/shubhampalriwala/how-to-turn-production-ai-agent-failures-into-regression-tests-2562)
- [AI Agent Trace Replay: Turn Production Failures Into Regression Tests](https://dev.to/jackm-singularity/ai-agent-trace-replay-turn-production-failures-into-safe-regression-tests-4h4l)
- [Tracely AI: Turn Agent Failures Into CI Tests (2026)](https://explainx.ai/blog/tracely-ai-open-source-trace-native-ci-cd-ai-agents-regression-tests-github-trending-2026)
- [Transform agent traces into regression cases — Decoding AI](https://www.decodingai.com/p/transform-agent-traces-into-regression-cases)
- [Turn Production Agent Failures Into Regression Tests — Agnost](https://agnost.ai/blog/production-failures-regression-tests/)
- [Human-in-the-Loop AI Agents: The 2026 Guide — Pickaxe](https://pickaxe.co/post/human-in-the-loop-ai-agents)
- [Human in the Loop AI Agents: Fewer, Better Gates — Heym](https://heym.run/blog/human-in-the-loop-ai-agents)
- [The Platform Engineer's Guide to Human-in-the-Loop Agentic Workflows](https://platformengineering.com/features/best-of-2026-the-platform-engineers-guide-to-human-in-the-loop-agentic-workflows/)
- [AI Agent Human-in-the-Loop Design: Approval Gates That Work](https://frenchydigital.com/blog/ai-agent-human-in-the-loop-design-2026)
- [A human was about to approve the payment. Then your context compaction ran](https://dev.to/dhrubojyoti/a-human-was-about-to-approve-the-payment-then-your-context-compaction-ran-3jn4)
