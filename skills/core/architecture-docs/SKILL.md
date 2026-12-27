---
name: architecture-docs
description: "Update Longrun's architecture documentation set: docs/ARCHITECTURE.md (text, for agents — it is ALSO the technical specification; no separate TECHNICAL/SPEC document exists) and the Archify HTML/SVG diagrams in docs/diagrams/ (for humans). Covers the two scopes, when an update is due (substantial change, NOT every merge), the arch-stamp each file carries, and the arch_staleness tool that measures drift. Triggers: architecture docs, ARCHITECTURE.md, technical spec, archify diagram, docs stale, arch_staleness, update the architecture."
origin: longrun
---

# Architecture docs — one set, two scopes, one freshness mechanism

## The set (each file carries the stamp, see below)

| File | Scope | Audience |
|---|---|---|
| `docs/ARCHITECTURE.md` | the living map AND the technical specification (no separate `TECHNICAL*`/`SPEC*` doc exists — do not invent one) | agents: read as text, grep by heading |
| `docs/diagrams/longrun-architecture.html`, `longrun-architecture-detail.html`, `longrun-turn-workflow.html` | Archify visual views, derived from the text — never a second source of truth | humans: browser, zoom/focus views |
| `docs/diagrams/architecture.svg` | the README figure, exported from the high-level HTML | humans: README |
| `docs/diagrams/longrun-architecture-inventory.html` + the generated block in `ARCHITECTURE.md` §Complete module inventory | the COMPLETE inventory: every project file by macro-area, down to every function/symbol — matrioska-expandable and searchable in the HTML, greppable text in the MD (spec points 4-5, 2026-12-19). Generated ONLY by `scripts/arch_inventory.py`; pin `d7138ea39e81` fails if a file or symbol is missing | humans + agents |

The architecture text and the technical specification are the SAME file, so a
refresh updates both in ONE operation and lands them in the SAME commit — they
cannot drift apart. Text first, picture second: a structural change updates
`ARCHITECTURE.md` first and the diagrams are re-derived from it (Archify
regeneration commands: `docs/ARCHITECTURE.md` §Diagrams; generator skills
`archify` / `archify-diagrams`, external skill library — not in this repo).

Standing prompt rule (canonical home: ENGINEERING_POLICY in `src/longrun/agent/prompts.py`): whenever the diagrams are updated or regenerated, the SVG is re-exported in the SAME change and the README keeps embedding that current SVG — diagram, SVG and README never go out of sync.

## When an update is due

- After a SUBSTANTIAL change: a new/removed/renamed subpackage, module or
  tool namespace; a changed object model, lifecycle, data store, route or
  safety rule; a countable claim in the doc (checker/executor/module counts —
  pin `db8293674e3d` derives them from the tree).
- NOT at every merge, NOT for a local fix that changes no structure: the set
  tolerates drift up to the threshold in `config/docs.yaml`
  (`arch_staleness.threshold_commits`, default 20 commits).
- The same commit that makes a substantial change updates the doc's affected
  section (freshness rule in the doc header); the stamp/diagram refresh is
  the periodic half, driven by the tool below.

## The stamp (generation marker, one format everywhere)

First lines of every file in the set:

```
arch-stamp: commit=<sha the doc describes> date=<YYYY-MM-DD>
```

Markdown/HTML/SVG: inside a comment (`<!-- … -->`); the sha is the HEAD the
doc was verified against when refreshed. A file without a stamp is a defect
the tool reports as `missing-stamp`, never a silent pass.

## Measure drift — `arch_staleness`

```
python3 scripts/arch_staleness.py [--json]   # exit 0 fresh · 1 stale · 2 attention
```

Pure checker: `src/longrun/harness/checks/arch_staleness.py` (`audit(doc)`,
report-only). The script is the only adapter: it reads `config/docs.yaml`,
extracts stamps, measures `git rev-list --count <stamp>..HEAD` per file and
REPORTS the drift — how many commits the code has moved past each stamp
(`commits_since=<n>`), not just a yes/no. Verdicts per file: `fresh` /
`stale` (past threshold — "docs stale, update due") / `missing-stamp` /
`unknown-distance`.

## Refresh procedure

1. Run the tool; work on the files it flags (in an evolve worktree —
   `gitevolve` skill).
2. `docs/ARCHITECTURE.md`: update the affected sections; keep `## Contents`
   equal to the H2 list (pin `db8293674e3d`); keep the **Complete module
   inventory** complete — every `src/longrun/**/*.py` module (except
   `__init__.py`), every root launcher and every `scripts/*` file, grouped
   by macro-area (regenerate the list from the tree, never from memory).
3. Diagrams: regenerate the Archify HTML from the updated text, re-export
   the SVG (§Diagrams commands).
4. Inventory: run `python3 scripts/arch_inventory.py` — it regenerates the
   inventory HTML + the MD block, re-stamps the whole set (config/docs.yaml
   list) and `--check` proves both documents match the tree exactly. Never
   hand-edit the generated block.
5. Re-stamp every refreshed file with the new HEAD sha + today's date
   (step 4 does it for the set).
6. Re-run the tool (all `fresh`), run pins `db8293674e3d` and
   `d7138ea39e81`, commit doc + stamps together.

## Homes (where each neighbouring concept lives — point here, never copy)

- Orienting in a repo before touching it: prompt (`prompts.py`, *Orient
  first*) + skill `repo-orientation`.
- Git/evolve mechanics: skill `gitevolve`. Structural-problem register:
  skill `autodebug`. Prompt-text staleness: checker `prompt_audit`
  (`forge.py prompt-audit`). Diagram generation: external `archify` skills.
- Diagram 1:1 completeness gate: `scripts/arch_diagram_check.py` + pin
  `a0703591b92c`; the full generic method: skill `archify-1to1`.
- Threshold + file set: `config/docs.yaml` (one home; the WebUI edits the
  same path if a card ever exposes it).
