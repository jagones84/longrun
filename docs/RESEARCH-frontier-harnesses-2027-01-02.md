# Research — frontier agent-harness capabilities vs Longrun (2027-01-02)

**Worktree:** `evo/auto-scheduled-session-2027-01-02-harness-update`
**Base:** `Experimental-Refactor` @ `613b804b`
**WT from an automatic time-scheduled session — NO MERGE by the session unless
authorised; the operator may merge.**

This report owns the **Longrun verdicts** and the change log of this worktree.
The **source synthesis and retrieval trail** live in the research archive, one
copy only: the Research archive's cycle folder
`.agent/cycles/2027-01-02_longrun-harness-frontier/` (its root is the archive
repo, sources registered there as `S-2027-01-02-001..006` in `SOURCES.md`).

## 0. Purpose test

*"Brought to the frontier"* here means Longrun gains a **decision gate** for a
capability the late-2026/early-2027 field treats as table stakes and Longrun
today holds only partially: a tool definition approved once must not be trusted
forever — a silent change to its description, schema or annotations (a **rug
pull**) must be caught before the agent calls it. Evidence that the mandate is
met: the gate is a pure CLI check with an acceptance pin, proven on the real
surface, with the live code gap cited.

The other candidate axes of this window (MCP01 secret exposure, MCP02 scope
creep, IETF execution finality, OpenAI sandbox-aware orchestration/code mode,
schema signing) were screened out: either already covered by an existing checker
or a protocol-level feature, and are recorded as parked findings in §2 — not
re-implemented.

## 1. Class baseline (B0) — what the field says a harness must do in 2027

Three independent source families converge on the same sentences.

1. **A tool definition is a contract, not a string.** Its declared *name*,
   *description* and *parameter schema/annotations* are the surface the model
   treats as authoritative; an adversary who changes the contract makes a
   benign-sounding operation map to a destructive one *while passing superficial
   validation*. The MCP specification has **no built-in mechanism for tracking
   tool-definition changes**, so a client that verifies once at install time
   keeps calling a tool whose meaning shifted underneath it. Named mitigation:
   tool-description **trust-on-first-use pinning**.
2. **Poisoning is triageable before connect.** Model-directed imperatives,
   sensitive-path references, exfiltration patterns, hidden/zero-width unicode
   and comment-smuggled instructions are static, pre-connection indicators.
3. **Authorise the effect, not the request.** Being authenticated and permitted
   is not being authorised for *this exact action at the point it takes effect*
   — the December-2026 IETF drafts formalise execution-boundary authorisation /
   execution finality.

## 2. Longrun verdict per axis

Verified against the worktree source, not from memory.

| # | Axis | Longrun before | Status after this worktree |
|---|---|---|---|
| 1 | Tool-definition drift / rug pull (OWASP MCP03) | **MISSING**: `tools/registry.py:3938` fetches external MCP tools lazily and resolves their schema on demand, but nothing fingerprints a definition at approval time or diffs a later inventory against it — a changed description/schema/annotation is invisible. | **CLOSED (report-only gate)** — `harness/checks/tool_definition_drift.py`, pin `b41777232220`, route `forge tool-definition-drift`. The gate detects and reports; it does not yet pin at approval or quarantine drift in the live registry path (open item, §5). |
| 2 | OWASP MCP01 secret exposure | **DONE** — `harness/checks/transcript_privacy.py`, `privacy_audit.py`, `privacy_memory.py`, `exfil_defense.py` already occupy the secret-exposure surface. | **DONE** — no change (a fourth checker would be a second truth). |
| 3 | OWASP MCP02 scope creep | **PARTIAL** — system-level privilege escalation is formalised (`harness/checks/principals.py`, Conflux, arXiv:2611.08768); MCP-scope-specific creep has no local data model. | **PARK** — reopen with a scope-grant ledger. |
| 4 | IETF execution finality | **PARTIAL** — effect classification and approval/reversibility gates exist (`harness/effect_state.py`, `effect_types.py`, `effect_recovery.py`; `harness/checks/approval_audit.py`, `autonomy.py`, `reversibility.py`); the drafts' single-use authority bound to one exact action is protocol-level. | **PARK** — operator call. |
| 5 | Sandbox-aware orchestration / code mode (OpenAI Agents SDK 2026) | **PARTIAL** — subagent orchestration (`orchestrate/`), sandboxed runs (`tools/sandbox.py`) and code-mode gateway analysis (`harness/checks/gateway_shape.py`) already exist. | **PARK**. |
| 6 | Schema signing / provenance binding | **PARTIAL** — attestation-trust modelling exists (`harness/checks/attestation_trust.py`); schema signing needs an operating signing stack. | **PARK** — operator call. |

## 3. What changed in this worktree

| Item | Module | Route | Pin |
|---|---|---|---|
| 1. Tool-definition drift / rug-pull gate | `harness/checks/tool_definition_drift.py` | `forge tool-definition-drift` | `tests/acceptance/b41777232220_tool_definition_drift_fingerprint_pin_approved_never_trusted_forever.py` |

The checker fingerprints the **FULL** tool definition (canonical JSON of the
whole row, so an annotation-only change is caught — key *order* is not drift,
any *value* change is), diffs a baseline inventory against a current one
(`drift-detected`, `unpinned-tools`, `inventory-shrunk`, `poisoning-suspected`,
`insufficient-data`, `missing-protections`), and scans text a tool author
controls for the OWASP-listed poisoning signals. It is pure, report-only and
harmonised with the neighbours (`tool_extension.py` is extension *learning*, a
different concept).

## 4. Sources

- [OWASP MCP Top 10 — MCP03:2025 Tool Poisoning](https://owasp.github.io/www-project-mcp-top-10/2025/MCP03-2025%E2%80%93Tool-Poisoning) — schema poisoning: an adversary tampers the contract/schema the agent calls so a benign operation maps to a destructive one while passing superficial validation; static pre-connection indicators (model-directed imperatives, sensitive-path references, exfiltration patterns, hidden/zero-width unicode U+200B-200F/U+202A-202E/U+2060/U+FEFF, comment-smuggled instructions); mitigation = tool-description trust-on-first-use pinning.
- [OWASP MCP Top 10 index](https://owasp.org/projects/mcp-top-10) — MCP01 Token Mismanagement & Secret Exposure; MCP02 Privilege Escalation via Scope Creep; MCP03 Tool Poisoning.
- [IETF draft-das-ai-agent-cybersecurity-critical-systems-00](https://datatracker.ietf.org/doc/html/draft-das-ai-agent-cybersecurity-critical-systems-00) — submitted 26 Dec 2026: authenticated/permitted is not authorised; the approved action can be changed, outdated, repeated or sent by another path before it takes effect; guardrails/identity/sandboxes/attestation/logs each decide at a different point about a different object.
- [IETF draft-das-agent-security-finality-00](https://datatracker.ietf.org/doc/draft-das-agent-security-finality/) — Execution Finality Architecture: "Beyond AI Guardrails and Zero Trust".
- [The next evolution of the Agents SDK — OpenAI](https://openai.com/index/the-next-evolution-of-the-agents-sdk/) — configurable memory, sandbox-aware orchestration, Codex-like filesystem tools, route subagents to isolated environments, parallelise across containers, code mode and subagents.
- [awesome-agent-harness — Picrew](https://github.com/Picrew/awesome-agent-harness) — the harness landscape used as the B0 checklist.

## 5. Follow-up — evolve.review fixes (2027-01-02)

The merged diff was reviewed (`evolve.review`, scope `613b804..e2b1baa`): 0
critical, 3 warnings, 6 suggestions. Applied in worktree
`evo/autosession-reviewfixes-2027-01-02`:

- the fingerprint is deterministic for non-JSON shapes — set iteration order
  and an object's memory address no longer read as false drift (proven: a
  string-set value hashed differently per `PYTHONHASHSEED`);
- the recursive text scan is cycle- and depth-safe — a self-referential or very
  deep row no longer raises, honouring the never-raises contract;
- a type-only change (`1` vs `True`, `1` vs `1.0`) is named in the facet list
  instead of drifting with an empty one;
- the archive path is no longer host-absolute, and axis 1 is stated honestly as
  a report-only gate.

Open item kept deliberately, not fixed: wiring the gate into the live MCP
fetch/approval path (pin at approval, quarantine on drift). That needs an
app-side consumer and is out of scope for a pure `harness/checks/` module
(ADR-0003), so it stays a finding rather than a silent behaviour change.

