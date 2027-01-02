# Longrun — conformance with the Agentic AI implementation map

<!-- evidence-base: commit=03a93b52 date=2026-12-31 -->

*This page is the ONE home for the question "which industry agentic-AI concepts
does longrun implement, and where?". It maps the nodes of the public *Agentic AI
Implementation Quick Guide* (the operator's brief, image of 2026-12-30) onto
longrun's own mechanisms, with file evidence and a status per row. It is NOT an
adoption plan: the map's PRODUCTS (LangGraph, CrewAI, AutoGen, the OpenAI/Claude
Agents SDKs, n8n/Dify/Flowise, Pinecone/Qdrant/Weaviate, E2B/Daytona, LangSmith,
…) are out of scope by standing order — longrun is its own framework, local-only.
Only CONCEPTS and RELATIONS are in scope. Internal wiring stays in
[`ARCHITECTURE.md`](ARCHITECTURE.md); this page never restates it.*

**Method.** Every row was audited against the live tree at the evidence base
above: the owning module was read, the mechanism named, and the file(s) cited.
A row is `present` when the concept works end to end, `partial` when a real part
is missing, `absent` when a grep proves it is not there, and
`not-applicable-by-design` when the node is a vendor product or a cloud service.

## 1. Agent architectures

| Map node | Longrun mechanism | Evidence | Status |
|---|---|---|---|
| ReAct | The turn loop: model call → parsed action → tool execution → observation fed back, bounded by `max_steps` | `agent/agent.py` (`agent_run`, `apply_agent_action`) | present |
| Reflexion / reflection | Post-session proposer over the session trace; a Process-Reward-Model scorer; an independent post-turn verification | `evolve/optimizer.py`, `plan/prm.py`, `plan/turn_verify.py` | present (loop-external, by design) |
| Plan-and-execute | Durable goal + task graph + an executable finite-state procedure + a repair/replan/abandon commitment rule | `plan/goal.py`, `plan/taskgraph.py`, `plan/procedure.py`, `plan/commitment.py` | present |
| Tree-of-Thoughts | Best-of-N candidate sampling ranked by a deterministic scorer; adaptive N | `plan/bestofn.py`, `plan/prm.py` | partial — best-of-N, not a branching search; N=1 (off) by default |
| Hierarchical (team of teams) | Team model + jobs whose coordinator drives worker waves with a dependency DAG | `orchestrate/teams.py`, `orchestrate/jobs.py` | present |
| Supervisor / lead agent | Coordinator decomposition with a scope rule (ALL / SUBTREE / NOTHING) | `orchestrate/orchestration.py`, `orchestrate/jobs.py`, `agent/architect.py` | present |
| Sequential | Job dependency waves — a subjob starts only when its dependencies are done | `orchestrate/jobs.py`, `util/dag.py` | present |
| Handoffs | Directed-edge policy with a hop budget between agents | `orchestrate/handoff_policy.py`, `tools/promoted/agentcall.py` | present |
| Swarm / group chat | Versioned shared blackboard with observers that can jump in; real server-side broadcast to many agents | `agent/swarm.py`, `tools/promoted/chatroom.py` | present |

## 2. Human-in-the-loop

| Map node | Longrun mechanism | Evidence | Status |
|---|---|---|---|
| Approval gates | A durable approval queue with five states; a per-action classifier decides allow / ask / deny; PreToolUse / PostToolUse hooks | `tools/approvals.py`, `tools/registry.py`, `tools/permission_mode.py`, `tools/hooks.py`, `core/api_v02.py` | present |
| Interrupt & resume | A steering + abort inbox, a durable per-turn checkpoint, resume of interrupted turns after a restart, and an idle-safe drain | `util/steering.py`, `core/turnstate.py`, `core/inflight.py`, `core/restart.py` | present |

## 3. Tools & protocols

| Map node | Longrun mechanism | Evidence | Status |
|---|---|---|---|
| Model Context Protocol (MCP) | Both roles: a stdio MCP server exposing longrun tools, and an MCP client (stdio + HTTP/SSE) for external servers, plus a code-mode facade | `interop/mcp.py`, `interop/mcp_server.py`, `interop/mcp_client.py`, `interop/mcp_codemode.py` | present |
| Agent2Agent (A2A) | Agent Client Protocol (JSON-RPC over HTTP) live, with verifiable agent identity; the A2A bindings are declared but only the JSON-RPC binding is live | `interop/acp.py`, `interop/agent_identity.py` | partial |
| Function / tool calling | A declarative tool catalogue (schemas + allowlist + approval policy) and one dispatch entry point | `tools/registry.py`, `tools/tools.py` | present |
| Computer use / browser agents | No native screen-control tool; browser work is delegated to external MCP servers behind a safety gate that always refuses payment/checkout | `interop/browser_gate.py`, `interop/mcp_client.py` | partial |

## 4. Agent memory

The four-layer taxonomy, with each layer's modules and lifecycle, is specified
in §7 (the ONE home for it). Summary shape used by the map:

| Map node | Longrun mechanism | Evidence | Status |
|---|---|---|---|
| Short-term / context window | Context builder + compaction + anchors/checkpoints/rewind over the session transcript | `model/context_engine.py`, `harness/compaction_brief.py`, `memory/anchors.py`, `memory/checkpoints.py`, `memory/rewind.py` | present |
| Long-term vector store | Own store: float32 blobs + full-text search in SQLite, hybrid lexical+vector retrieval | `memory/vectors.py`, `memory/indexcfg.py` | present (own implementation) |
| Episodic | Append-only session transcript + thread ledger + a lossless chronological recall grep | `memory/threads.py`, `harness/recall_log.py`, `core/events.py` | present |
| Semantic | Fact ledger with supersession/temporal invariants, operator memory, a knowledge base; consolidation runs but only PROPOSES | `memory/fact_ledger.py`, `memory/operator_memory.py`, `memory/knowledge.py`, `memory/dreaming_runner.py` | present (consolidation is proposal-only) |
| Procedural | Filesystem skills + rules, retrieved by hybrid ranking | `memory/skills.py`, `memory/rules.py`, `memory/rule_surface.py` | present |

## 5. Agentic RAG

| Map node | Longrun mechanism | Evidence | Status |
|---|---|---|---|
| Query routing | Routing exists at INGESTION time (a new source is assigned to a notebook) and at QUERY time at the AGENT level: the agent holds the same backend functions as tools (`knowledge.search`, `index.search`, `memory.recall`, `skills.search`, `grep.search`, `web.search`) and the mandatory `## HOW TO SEARCH` prompt routes each query type to its store. No backend router exists in `context_engine.retrieve()` — that path is the automatic memory-injection path, single-store by design; a backend router there would duplicate the agent's own routing | `memory/knowledge.py` (`_route_notebook` — ingestion); `tools/registry.py` (tool layer); `agent/prompts.py` (`## HOW TO SEARCH`) | present (agent level) |
| Corrective RAG | Backend: post-retrieval reranking (cross-encoder + usage attribution). Agent level: `## HOW TO SEARCH` carries the corrective rule — on empty/weak/off-target results, reformulate the query ONCE and try the other relevant store before concluding not found. No backend retry loop: grading, rewriting and retrying are the agent's, with its tools | `model/rerank.py`, `model/context_engine.py` (`retrieve` + rerank); `agent/prompts.py` (`## HOW TO SEARCH`) | present (agent level) |

Measured verdict (2026-12-31, corrected 2027-01-02): the 2026-12-31 audit read
only the backend and filed routing/corrective as gaps. Both exist at the agent
level via the tool layer; the missing piece was the prompt routing (the
knowledge and index stores went unnamed in `## HOW TO SEARCH`), fixed
2027-01-02. A backend router/corrective loop in `retrieve()` is deliberately
NOT built (§9).

## 6. Build stack, LLMOps & safety

| Map node | Longrun mechanism | Evidence | Status |
|---|---|---|---|
| Foundation models (LLMs) | A multi-provider catalogue with role-based routing, fallbacks and key management; every call is OpenAI-compatible and streamed | `model/providers.py`, `model/routing.py`, `model/keys.py` | present |
| Vector databases | Home-grown store (SQLite + float32 blobs); no external vector DB | `memory/vectors.py` | present (own implementation) |
| Embeddings & rerankers | An OpenAI-compatible embedding client with a model catalogue, and a configurable cross-encoder reranker | `model/embed.py`, `model/rerank.py`, `memory/embedcfg.py` | present |
| Code sandboxes | Multi-backend isolation (docker/bwrap/nsjail/none), an escape tripwire with secret redaction, and a headless runner | `tools/sandbox.py`, `tools/sandbox_escape.py`, `harness/execution/runner.py` | present |
| Agent runtime | One process serving the WebUI, the Orbit deck, the CLI and the mobile API over HTTP/SSE | `core/server.py`, `core/httpapi.py`, `core/sse.py`, `core/forge.py` | present |
| Observability | Diagnostics, an event log, OTel tracing, a per-session run journal, derived run metrics, and the key-metrics rollup (§8) | `core/diagnostics.py`, `core/events.py`, `model/otel_tracing.py`, `util/runjournal.py`, `harness/run_metrics.py` | present |
| Evaluation | Eval utilities, a sealed held-out promotion gate, canary integrity, golden answers, a programmatic judge, rubric verification, and the acceptance pins | `util/evals.py`, `plan/heldout.py`, `plan/canary.py`, `harness/checks/` (`evals_baseline`, `golden_answers`, `program_judge`, `rubric_verification`, `longhorizon_eval`), `tests/acceptance/` | present |
| Guardrails | A write-protection guard, a tool policy classifier, a post-turn completeness verifier, a pre-ship gate | `tools/matrix_guard.py`, `harness/tool_policy.py`, `plan/turn_verify.py`, `harness/checks/preship_gate.py` | present |
| Least-privilege access | A permission-mode resolver (auto / required / denied) with deny-instead-of-prompt | `tools/permission_mode.py` | present |
| Prompt-injection defence | Pattern-based tripwire DETECTION plus memory-channel PI detectors; no mitigation layer | `tools/sandbox_escape.py`, `harness/memory_channel.py` | partial (detection only) |
| Audit logs | An append-only events table with a durable replay buffer and a single publish path | `core/events.py` | present |
| Secrets vault | An encrypted vault plus environment-variable keys, never printed | `model/vault.py`, `model/keys.py` | present |
| PI redaction | Secret redaction on sandbox egress, plus transcript-privacy and privacy-audit checks | `tools/sandbox_escape.py`, `harness/checks/transcript_privacy.py`, `harness/checks/privacy_audit.py` | present |
| Trust boundaries | Boundary classification across user/model/tool/filesystem/execution/memory/agent, and an exfiltration-chain analysis | `harness/checks/trust_boundary.py`, `harness/checks/exfil_defense.py` | present |
| Inter-agent security | Peer authentication, contract validation and a recorded approval before a transfer | `harness/checks/inter_agent_security.py` | present |

## 7. Memory taxonomy (GAP 2 — the four layers, ONE home)

The four layers the map names, mapped to longrun's modules and lifecycle. No
rename and no refactor was made: this section IS the taxonomy document.

| Layer | Modules | Write | Read | Consolidate / maintain |
|---|---|---|---|---|
| Short-term / context | `model/context_engine.py`, `harness/compaction_brief.py`, `harness/compaction_cache.py`, `memory/anchors.py` | the session transcript is appended per turn | `context_engine.retrieve()` injects into the prompt | compaction + `memory/checkpoints.py` prune + `memory/rewind.py` |
| Long-term vector | `memory/vectors.py`, `memory/indexcfg.py`, `memory/embedcfg.py` | upsert of text + float32 blob into SQLite | hybrid lexical+vector search fused by reciprocal rank | index rebuild (`memory/codeindex.py`), `memory/autoidx.py` |
| Episodic | `memory/threads.py`, `harness/recall_log.py`, `core/events.py`, `util/runjournal.py` | append-only transcript / journal / event log | lossless chronological recall grep; thread ledger reads | retention/prune in `memory/checkpoints.py` |
| Semantic | `memory/fact_ledger.py`, `memory/operator_memory.py`, `memory/knowledge.py` | fact-ledger apply (supersession/temporal invariants); operator memory appends under an anti-injection guard | temporal fact lookup; keyword/semantic search | `memory/dreaming_runner.py` (observer/reflector/consolidator) — writes PROPOSALS only, human-gated |
| Procedural | `memory/skills.py`, `memory/rules.py`, `memory/rule_surface.py`, `util/skills_miner.py` | filesystem (installed skills, operator rules) | hybrid skill ranking; rule discovery and injection | `harness/skills_maintenance.py` (stale-skill repair, explicit map) + the janitor's skill pruning |

Two consequences worth stating plainly, both measured:

1. **Consolidation is proposal-only for semantic memory.** The dreaming runner
   can propose corrections but nothing is written back automatically — the
   anti-injection guard requires a human decision. This is a deliberate safety
   choice, not a missing feature.
2. **Long-horizon and effective memory are named, not duplicated.** The
   mechanisms live in the modules above; this table is the only place that
   groups them by industry layer.

## 8. Key success metrics (GAP 1 — the gap that was CLOSED)

Before this work the map's metrics quadrant had NO surface: success rate, cost
and latency per task, human escalation rate and tool-call accuracy were recorded
across six stores (`data/runs/`, `data/goals/`, `data/jobs.json`,
the approval store, the harness step records, the priced cost ledger) but never
rolled up. This page and the rollup below close that gap:

- **Module (pure, no app imports):** `src/longrun/harness/metrics_rollup.py` —
  `rollup(...)` returns the model, `render(...)` the plain-text card.
- **CLI:** `python3 forge.py metrics [--days N] [--json]`.
- **HTTP:** `GET /api/metrics?days=N` (diagnostics-adjacent, read-only). Both
  surfaces resolve their store anchors from ONE resolver
  (`core/forge.py` `metrics_sources`), so they cannot drift.
- **Config:** `runtime.metrics_window_days` in `config/tools.yaml` (default 7).
- **Tool-call accuracy source:** the events journal (`tool.result`, read-only);
  the harness step records are the fallback. Measured 2026-12-31: the live host
  has no harness record dir, so the journal is the source that actually exists.
- **Definitions, kept ONE way:** the task unit is a RUN (goals and jobs are
  reported as their own blocks — mixing units would corrupt the denominator); a
  run is `completed` when its stored failure classification is empty, `failed`
  when classified, `abandoned` when it ended without a verdict, and `running`
  when it is still in flight (never counted as abandoned); latency aggregates
  terminal runs only; cost comes from the priced ledger alone (one money
  source); an absent store yields `null`, never a fabricated zero.

## 9. Not applicable by design, and open items

**Vendor / product rows — `not-applicable-by-design`** (own framework,
local-only by standing order): Agent Frameworks (LangGraph, LlamaIndex, CrewAI,
AutoGen / AO2, Pydantic AI), Vendor SDKs (OpenAI Agents SDK, Claude Agent SDK,
Google ADK, MS Agent Framework, AWS Strands), Low-code builders (n8n, Dify,
Flowise), hosted vector DBs (Pinecone, Qdrant, Weaviate), hosted sandboxes
(E2B, Daytona), hosted runtimes (Bedrock AgentCore, Vertex AI Agent Builder,
Pondy), hosted LLMOps (LangSmith, LanTrace, Arize Phoenix, PromptFoo, DeepEval,
Ragas, LLM-as-Judge, OpenTelemetry-as-a-service, NeMo Guards, Llama Guard,
Guardrails AI), secrets providers, and the map's provider logos (GPT, Claude,
Gemini, Llama, Qwen) — longrun reaches those models through its own provider
catalogue (§6), so the LOGO row is a provider, not an adoption target.

**Implementation Roadmap** (Discover → Build → Prototype → Tool integration →
Eval suite → Guardrails → Pilot/Shadow mode → Monitor → Scale → Iterate): the
Build / Monitor / Iterate half is covered by the evolve loop, diagnostics and §8;
Discover (use case & ROI) is an operator process, not harness code —
`not-applicable-by-design`.

**Open items (filed, not implemented):**

1. **Agentic RAG query routing (§5).** `present at the agent level` (corrected
   2027-01-02). Agents route queries themselves via the tool layer +
   `## HOW TO SEARCH`; a backend router in `context_engine.retrieve()` is
   deliberately NOT built — it would duplicate agent capability, and
   `retrieve()` stays the memory-only injection path.
2. **Corrective RAG (§5).** `present at the agent level` (corrected
   2027-01-02). The one-retry reformulate-and-switch-store rule lives in
   `## HOW TO SEARCH`; no backend retry loop, for the same reason.
3. **Prompt-injection mitigation (§6).** `partial`. Detection exists; a
   mitigation layer does not. Not in scope of the metrics gap.

## 10. What was checked, and what was not

- **Checked:** every row above against the live tree at `03a93b52` (modules
  read, mechanisms named); the metrics rollup exercised on the real data home
  and reconciled with a hand count on a slice; the pins for the rollup math.
- **Not checked:** no live end-to-end turn was run for the RAG verdicts (they are
  static-code verdicts); the vendor rows were confirmed as products by name only,
  not audited; no benchmark was run (per standing order).
- **Measured limits of the metrics surface:** the approval store is capped and
  keeps the newest rows (observed 2026-12-31: 501 rows), so a window longer than
  that cap can under-count raised escalations — the rollup reports what the store
  holds, never an estimate. The events journal read takes the newest
  `MAX_EVENT_ROWS` rows, so a very wide window with a very busy journal is
  bounded, not exhaustive.
