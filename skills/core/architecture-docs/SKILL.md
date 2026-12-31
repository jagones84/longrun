---
name: architecture-docs
description: "Update Longrun's architecture documentation set: docs/ARCHITECTURE.md (text, for agents — it is ALSO the technical specification; no separate TECHNICAL/SPEC document exists) and the Archify HTML/SVG diagrams in docs/diagrams/ (for humans). Covers the two scopes, when an update is due (substantial change, NOT every merge), the arch-stamp each file carries and the review register (docs/reviews.jsonl) that makes that date honest, the arch_staleness tool that measures drift and the Doc Keeper round that revises the perimeter. Triggers: architecture docs, ARCHITECTURE.md, technical spec, archify diagram, docs stale, arch_staleness, doc_review, review register, arch-stamp, doc keeper, update the architecture."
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

## The stamp (a CLAIM, never a generation time)

First lines of every file in the set:

```
arch-stamp: commit=<sha the doc describes> date=<YYYY-MM-DD>
```

Markdown/HTML/SVG: inside a comment (`<!-- … -->`). It means "the content was
REVISED against the code at that commit" — so it advances ONLY against a review
entry for that file and that commit (§Review). A generator that rewrites a file
from the tree (the inventory) is exempt. A file without a stamp is a defect the
tools report as `missing-stamp`, never a silent pass; a stamp no entry covers is
`unreviewed-stamp`, the defect this mechanism exists for.

## Review — the register that makes the date honest

`docs/reviews.jsonl`, append-only, one JSON object per line:
`{ts, date, file, from_commit, to_commit, outcome, note, by}` with
`outcome ∈ updated | verified | deferred` (a `deferred` REQUIRES its reason in
`note`). Measured 2026-12-31: before this existed, `arch_inventory.py::restamp_set`
rewrote the stamp of EVERY file with HEAD and today's date on a run where the
content was neither regenerated nor re-read — the date declared a revision that
never happened.

```
python3 scripts/doc_review.py status [--json]   # 0 fresh · 1 overdue/attention · 2 a stamp with no review
python3 scripts/doc_review.py plan   [--json]   # what to READ: per due file, the commit range + changed paths
python3 scripts/doc_review.py record --file F --outcome updated|verified|deferred [--from C] [--to C] [--note …]
python3 scripts/doc_review.py stamp  [--dry-run] # advance the stamps that are BACKED; refusals printed by name
```

- Verdict logic (pure): `harness/doc_review.py` — `audit()`,
  `stamp_allowed()` (fail-closed); it sits at the harness ROOT (not `checks/`)
  because the running app reaches its verdict. Live half (the register, the
  drift, the honest restamp): `core/docreview.py`. Perimeter/threshold/cadence:
  `config/docs.yaml` `doc_review` (`files`, `generated`, `excluded` + reason,
  `threshold_commits`, `cron`) — never a literal in code.
- The recurring owner is the Doc Keeper round (`doc-keeper` routine, resident
  `Doc Keeper`, agent `DK`): `status` → read each due range → update what the code
  has outgrown → `record` every outcome → `stamp` → land via `gitevolve`. It runs
  SEPARATELY from the Janitor so neither round starves the other.
- The verdict is live: `GET /api/diagnostics` publishes `docs.stamp_unreviewed`
  (error), `docs.review_overdue` (with the commits since each file's last REAL
  review) and `docs.never_reviewed`, plus per-file rows in `metrics.doc_review`.
- Deferring is allowed and honest: `record --outcome deferred --note "<why>"`.
  The file then keeps its old date and stays flagged as due — a deferral is
  visible, a fake date is not.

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
   inventory HTML + the MD block and proves both documents match the tree with
   `--check`. Never hand-edit the generated block. It stamps ONLY its own
   output: it will refuse (and print) every other document, which is the
   review gate, not a failure.
5. Review the perimeter (`scripts/doc_review.py plan`) and record each outcome
   (§Review); then `scripts/doc_review.py stamp` advances the stamps that are
   backed. A file you did not read this way keeps its old date — correct: the
   date means "really revised then".
6. Re-run the tool (all `fresh`), run pins `db8293674e3d`, `d7138ea39e81` and
   the three doc-review pins, commit doc + stamps + `docs/reviews.jsonl` together.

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
