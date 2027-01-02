# Longrun — Coding Standards

**Who reads this:** the **review** agent, and a human reviewer. It is the list of
*judgement calls* — the rules no tool can check for you.

**What is deliberately NOT here:**

- **Mechanical rules** — unused imports, unused variables, undefined names, syntax —
  are enforced by the guardrail: `bash scripts/check.sh`. Never restate one here; if a
  rule can be decided by a program, add it to the guardrail instead (see `CONTRIBUTING.md`).
- **Architectural decisions** live in `docs/adr/`. This file does not overrule them.
- **Process** — branching, releases, the PR loop — lives in `CONTRIBUTING.md`.
- **Vocabulary** lives in `GLOSSARY.md`.

Every rule below is a judgement call, so each one says *what it is* and *why it exists*.

## Language and naming

- **English only** — code, comments, docstrings, log messages, UI strings and commit
  messages. The repo is read by shared agents and by contributors; a second language
  taxes every read and every search.
- **One concept, one word.** Use the term `GLOSSARY.md` defines and respect its `_Avoid_`
  list. Do not introduce a synonym for a concept the project already names — synonym
  drift (`job` vs `task`, `run` vs `turn`) is the single largest navigability tax this
  codebase pays.

## Interfaces

- **Explicit type hints and structured docstrings on functions.** The reader is often an
  agent with a small context window; the annotation *is* the interface. mypy runs in a
  lenient ratchet, so this is a judgement call, not a check — treat a missing annotation
  on a public function as a review finding.
- **Prefer a deep module: a lot of behaviour behind a small interface.** If a caller must
  know several facts to use a function correctly, the interface is too wide — hide the
  complexity inside, or move the seam. (Vocabulary: `docs/adr/0004`.)
- **Accept dependencies, don't create them; return results, don't produce side effects.**
  A module that reaches for its own collaborators cannot be tested through its interface.

## Change shape

- **A module changes for one reason** (divergent change), and **one logical change does
  not force edits across many files** (shotgun surgery). If either is happening, gather
  what changes together into one module *before* making the change.
- **Make the change easy, then make the easy change.** Prefactor first; a refactor that
  lands green on its own is what lets the next change land green too.
- **Comment the why, not the what.** Record the constraint, the measurement or the
  rejected alternative — the repo's own style is a dated piece of evidence
  (*"measured 2026-11-10: the first call of each turn was 100% uncached"*), never an
  adjective.

## Strategic perspective — beyond the current change

- **Judge a change against where the codebase is going, not only against the
  prompt that asked for it.** A locally correct edit that fights the
  architecture (a second home for a concept, a dependency pointing the wrong
  way, a seam cut across a module boundary) is a defect even when its tests
  pass: name the conflict and propose the conforming shape instead.
- **Cohesion, modularity, dependencies — in that order.** What changes
  together lives together (cohesion); a module hides its complexity behind a
  small interface (modularity, §Interfaces); dependencies are accepted, not
  created, and point from the volatile toward the stable — never in a cycle,
  never reaching past a boundary for a collaborator (§Interfaces).
- **Refactors are welcome — when they conform.** A refactor that moves the
  code toward these principles and lands green on its own is a first-class
  change, not an intrusion; prefactor before a hard change (§Change shape).
  What is NOT welcome is the drive-by: an unrelated refactor smuggled into
  another change's diff, where neither change can be judged alone.

## One home — duplication is a defect

- **Never a second copy — extend the one that exists.** Before writing a function, a class,
  a route, a helper, a config default, a rule, a README section or a whole file, grep for what
  already does it and **EXTEND it in place**, naming its `file:line` in the change. A second
  copy is not a fallback: the two drift, and the next reader obeys whichever they met last.
  This holds on EVERY surface — code (function, class), prose (a **section** of a file, a whole
  **file**), rules and config (a default, an endpoint, a model list).
- **Integrate, don't append.** When new material belongs beside an existing one, fold it INTO
  that section/file instead of adding a parallel one. A new section that repeats the previous
  one is exactly the defect this rule exists to stop.
- **A pointer, never a copy.** One place carries the text; every other place leaves at most a
  pointer to it. Promoting a rule into a broader layer MOVES it — the original is deleted in the
  same change — it never clones it. Two copies of one rule are a bug.
- **Why:** two truths mean every later change must be made twice, and the copy that is missed is
  the bug. This is the single largest navigability tax the project pays.

## Acceptance pins

- **A pin is behavioural.** It runs the code and asserts outcomes (a return
  value, a state transition, an HTTP response, a rendered structure). It never
  asserts the exact text of source, prompts or labels, and never membership in
  a hand-maintained central enumeration: those pins go red on deliberate
  changes with the behaviour intact (measured 2027-01-01: 15 of 21 battery
  reds were that drift) and teach agents to chase wording instead of defects.
- **A text-freeze is a documented exception, quarantined.** When no behavioural
  pin can exist, the pin carries a `# PIN-LANE: quarantine
  (text-freeze|enumeration-ratchet) — <reason>` header: it still runs in every
  battery and its reds are reported (count + names), but it never gates.
  Classification is that header — `longrun.harness.pin_lib` is the one reader.
- **The authoring lint is a gate (2027-01-02).** A NEW or MODIFIED gate-lane
  pin in the text-freeze shape fails `scripts/check.sh` (through
  `scripts/pin_authoring_lint.py` -> `pin_lib.gate_lint_violations`); the
  quarantine header is the sanctioned exception. Every lint-flagged pin is
  triaged in `docs/pin-triage.jsonl` (class a/b/c/d + justification).
- **Enumerations live with the code.** A new config leaf, store dir, action or
  knob declares its own metadata in the module that owns it (e.g.
  `core.settings.SERVER_ONLY`, `util.paths.STORE_OPEN`); a coverage pin
  verifies the coherence of that metadata, it does not carry the list.
- **Re-pins go through the tool.** `python3 forge.py pins repin <id>` shows
  the expected-vs-actual diff; `--accept` demands a justification, refuses a
  coverage-shrinking edit, and records a `REPIN-LOG` line (diff hash +
  justification) in the pin header. Hand-editing a pin's expectations without
  the record is flagged by `forge.py pins audit` and by check.sh's pin
  warnings. A re-pin may change expectations; it may never delete checks.
- **Tree truth comes from the index.** A pin that enumerates the repo reads
  `git ls-files`, never `os.walk` on the working tree — local gitignored
  directories are not the tree.

## Behaviour at the boundary

- **Fail open at the harness boundary; fail loud in the core.** An extension point
  (Matrix, a hook, a plugin) must be wrapped so a broken extension is reported and
  skipped, never allowed to crash the harness. Code that *owns* a fact must raise rather
  than silently substitute a default.
- **Evidence over belief.** A claim in a PR or a report carries a number — a test count,
  an HTTP status, a file field, measured characters — not an assertion. "It works" is not
  evidence; `939/952` is.
- **Never discard another contributor's work.** Inspect `git status` and the diff before
  restoring a file; never use `git reset --hard`, `git checkout --` or `git clean` over a
  dirty worktree.
