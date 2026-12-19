---
name: archify-1to1
description: "Make an Archify architecture diagram that is 1:1 with ANY codebase and PROVE it: derive ground truth from the code (module/import graph, subsystems, entry points), map macro/micro blocks, extract every dependency edge, generate with archify, stamp, and run an automated anti-omission completeness check that FAILS when a file/module/edge is missing. Method is generic; Longrun is the worked example. Triggers: archify diagram, architecture diagram 1:1, diagram completeness, anti-omission, missing subsystem in diagram, regenerate architecture diagram."
origin: longrun
---

# Archify diagrams 1:1 with the code — generic method

The failure this skill prevents: a diagram that LOOKS complete but silently omits
subsystems or dependency edges. The rule: **the code is the only source of truth;
the diagram must be derived from it and PROVED equal to it.** Never hand-write a
diagram from memory or from the old diagram.

## Phase 1 — ground truth from the code (never from docs)

1. Walk the source tree: every module file (skip `__init__.py`), grouped by
   subsystem (top-level package under the code root). Record counts.
2. Parse every module with `ast` and extract imports that resolve INSIDE the
   package (absolute `pkg.x` and relative `from .x import y`). Aggregate to a
   subsystem-level edge set: `(subsystem, depends_on)` pairs, self-edges dropped.
3. Entry points (launchers, servers, CLI) are separate blocks — they are real
   surfaces even when tiny.

Completion evidence: `N modules, M subsystems, K cross-subsystem edges` printed
from the scan itself, not from any doc.

## Phase 2 — macro/micro block mapping

- One block per subsystem (macro). The block's `detail` string carries the FULL
  module list (micro) — archify's schema has no size limit on `detail`.
- External interfaces (client, workspace, external stores) get their own blocks
  ONLY with a real code basis (a file that touches them).
- Keep a block↔subsystem map table in the generator script; the completeness
  check reuses it.

## Phase 3 — generation (archify)

- IR: `.agent/docs/diagrams/<name>.candidate.json` (schema: `schemas/architecture.schema.json`):
  `components[]` need `id/type/label` (+ optional `sublabel`, `detail`, `sources`
  max 3, `pos`/`size`); `connections[]` need `from`/`to`; `meta.repository` needs
  a 40-hex revision; component `type` ∈ {frontend, backend, database, security,
  messagebus, external}; views need `focus`, not `components`.
- Deliver: `node <archify>/bin/archify.mjs deliver architecture <ir.json> <out.html>
  --repo-root <repo> --quality standard --json` — `--repo-root` is REQUIRED when
  any component has `sources` (repository-evidence gate).
- Layout: for a dense graph (≥2 edges/node), explicit `pos`/`size` on a grid with
  wide corridors (GY ≥ 120) beats `mode:auto` (which stacks blocks vertically).
- Routing: long same-row edges MUST get explicit `via` through the corridor BELOW
  the row, with `fromSide:"bottom"`, `toSide:"bottom"`, `route:"orthogonal-h"`;
  stagger the corridor y by span (`+ (span-2)*14px`) so parallel edges do not
  overlap. Multi-row diagonals: corridor below the LOWER row, via x at the GAP
  between columns (never a block centre — a centre x puts the final vertical leg
  through the target's column blocks).
- Validate first (`validate`), then `deliver` — 9/9 checks green is the gate.

## Phase 4 — stamp + doc

- Stamp every generated file: `<!-- arch-stamp: commit=<40-hex sha> date=YYYY-MM-DD -->`
  (first lines, HTML comment). The stamp sha = the HEAD the diagram was verified
  against.
- Update the architecture doc's diagram section: block/edge counts, how it was
  derived, the checker command.

## Phase 5 — automated 1:1 completeness check (the anti-omission gate)

A standalone script (worked example: `scripts/arch_diagram_check.py`) that:
1. re-derives ground truth from the code (Phase 1 again, independently);
2. FAILS when any module is missing from a block's detail string;
3. FAILS when any cross-subsystem import edge is missing from the connections;
4. FAILS when a block maps to no real subsystem in the tree (stale block);
5. exits 0 only on exact 1:1, printing the counts as evidence.

Wire it as an acceptance pin (worked example:
`tests/acceptance/a0703591b92c_*.py`) so the battery re-proves it every run.

## Worked example (Longrun, 2026-12-19)

- Ground truth: 414 modules, 16 subsystems, 43 cross-subsystem edges.
- Old diagram: 37 conceptual blocks, only 79/414 modules referenced, 12/43 edges
  — the "complete" diagram omitted 81% of modules and 72% of edges.
- New diagram: 18 blocks (16 subsystems + Client + Workspace), 47 connections,
  414/414 modules in block details, 43/43 code edges — `arch_diagram_check` OK.
- Generator: `.longrun/scratch/gen_archify_detail.py` (kept as local working
  memory; the METHOD above is the durable part).

## Traps (each one cost a round)

- `sources` is capped at 3 items — carry the full module list in `detail`.
- `meta.repository.revision` must be 40-hex; `--repo-root` required with sources.
- `layout.mode` is `grid`|`auto` only; grid mode REQUIRES pos/size (or row/col).
- `validate` before `deliver`; read `diagnostics[]` — each error names subject + fix.
- A `via` polyline without `fromSide`/`toSide`/`route` fails `artifact/orthogonal-arrows`.
- `toSide` must match the geometric approach direction (corridor BELOW the row →
  `bottom`, not `top`), or `clean-flow/endpoint-side-direction` fails.
- Auto-layout (`mode:auto`) stacks blocks in a column for 18+ components — always
  pass explicit `pos`/`size` for dense graphs.
