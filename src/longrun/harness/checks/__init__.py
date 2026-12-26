#!/usr/bin/env python3
"""Report-only checkers — one deterministic module per paper/round.

The CONTRACT every module in this package honours, asserted by
`tests/acceptance/a632572b94c1_checker_conformance.py`:

* it exposes ``FORMAT`` — the result-format string ``core/forge.py`` emits with;
* it exposes at least one PUBLIC function that takes plain data (a dict/list, usually
  read from a JSON file by the CLI) and returns a verdict;
* it imports only the standard library and ``longrun.harness`` — never ``agent/``,
  ``core/`` or ``tools/``: importing a module from here inside the running app is a
  layering error, and the live seam belongs in ``longrun.harness`` instead;
* it does not write, with TWO documented exceptions that persist a CALLER-SUPPLIED path
  and never a verdict: ``setup_blocks`` (a checkpoint store under its ``state_dir``) and
  ``intent_journal`` (an append-only journal, opened per row so a kill leaves whole
  rows).

Verb uniformity is deliberately NOT part of the contract: the modules expose 566
distinct public function names because they run genuinely different analyses; forcing
one name would be a mass rename, not a contract.

`docs/ARCHITECTURE.md` calls these "report-only": a verdict is evidence about the record
it was handed, never a claim that the live system is protected.

The CLI is the only adapter: ``python3 forge.py <group> <action> FILE.json``.

Survey, not live (ADR-0003): every checker here is CLI-only, report-only
evidence about a record it was handed — never runtime enforcement, and no
checker name (``handoff_depth``, ``outcome``, ``dreaming``) implies the live
system blocks, grades or reflects anything. Measured 2026-12-15: 153 modules,
149 imported by ``core/forge.py``, 0 imported by the runtime; re-measured
2026-12-17: 154 modules, 151 imported by ``core/forge.py``; re-measured
2026-12-25: 165 modules, 162 imported by ``core/forge.py``; re-measured
2026-12-27 (``harness_evolution`` moved up to ``harness/``): 168 modules,
161 imported by ``core/forge.py``; the modules not reached by
``core/forge.py`` are ``handoff_depth``, ``outcome`` and ``restart_verify``,
plus ``answer_grounding``, ``arch_staleness``, ``eval_failures`` and
``preship_gate``. (``dreaming`` left this list on 2026-12-17: the forge
``dreaming`` group reaches the checker and ``memory/dreaming_runner.py``
runs it on the real session store — still report-only: it writes reports
and PROPOSED memory corrections under ``<data>/dreaming/``, never the
operator memory itself.)
"""
