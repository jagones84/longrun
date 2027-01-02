#!/usr/bin/env bash
# Longrun guardrail — the fast deterministic check to run after every edit.
#
#   bash scripts/check.sh                  # syntax + lint (ruff) + types (mypy) + design
#   bash scripts/check.sh --fast           # syntax + lint + design (skips the slow mypy)
#   bash scripts/check.sh --require-tools  # a missing ruff/mypy is a failure (CI)
#
# It also keeps README's published test count TRUE ([9/9]): the number is DERIVED
# from the tracked suite, so a hand-typed literal drifts on every merge that adds a
# test (measured 2026-12-09: 1372 -> 1395 -> 1396 in one day). tests/badge_sync.py
# writes it; this step AUTO-REGENERATES it and re-verifies, so adding a test or a
# source file never forces a contributor to hand-edit a generated number.
#
# It is a RATCHET, not a plain lint. The tree carries a known number of findings
# (scripts/guardrail-baseline.txt), so a fatal lint would be red on day one and get
# ignored; the guardrail instead fails only when a count INCREASES. A NEW unused
# import, undefined name, type slip, eager import cycle, or private cross-module
# import/attribute reach is therefore caught in seconds, while the existing
# findings are paid down over time.
#
# The design steps map onto the design principles directly:
#   [4/9] coupling      - eager import cycles (count_import_cycles.py)
#   [5/9] encapsulation - private cross-module imports (count_private_imports.py)
#   [6/9] encapsulation - private cross-module attribute reaches (count_private_attrs.py)
#   [7/9] cohesion      - oversized modules and functions (count_god_units.py)
#   [8/9] fail-open     - silent broad excepts (count_silent_excepts.py)
#   [10]  pin gate     - a new/modified gate-lane pin in the text-freeze shape
#                         fails (scripts/pin_authoring_lint.py)
#
# This is the ONE definition of the repo's static analysis — tests/mega_test.sh calls
# it, so the two cannot drift.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1

BASELINE_FILE="scripts/guardrail-baseline.txt"
TARGET="src/longrun"
REQUIRE_TOOLS=0
FAST=0
for arg in "$@"; do
  case "$arg" in
    --require-tools) REQUIRE_TOOLS=1 ;;
    --fast) FAST=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

# Prefer a project venv, else PATH.
tool() {
  if [ -x ".venv/bin/$1" ]; then echo ".venv/bin/$1"; else command -v "$1" 2>/dev/null; fi
}
base() { grep -E "^$1=" "$BASELINE_FILE" 2>/dev/null | head -1 | cut -d= -f2; }

FAIL=0
echo "-- Longrun guardrail ------------------------------------------"

# 1) syntax — fatal, zero dependencies, and NO bytecode left next to the source
#    (the repo's rule: a stale .pyc has made a test assert on an old function body).
PYC="$(mktemp -d "${TMPDIR:-/tmp}/lr-guardrail-XXXXXX")"
if PYTHONPYCACHEPREFIX="$PYC" python3 -m compileall -q "$TARGET" >/dev/null 2>&1; then
  echo "[1/9] syntax : OK"
else
  echo "[1/9] syntax : FAIL"
  PYTHONPYCACHEPREFIX="$PYC" python3 -m compileall -q "$TARGET" 2>&1 | head -5
  FAIL=1
fi
rm -rf "$PYC"

# 2) lint (ruff), ratcheted
if [ "$FAIL" = 0 ]; then
  RUFF="$(tool ruff)"
  if [ -z "$RUFF" ]; then
    echo "[2/9] lint   : SKIP (ruff not installed - pip install -r requirements-dev.txt)"
    [ "$REQUIRE_TOOLS" = 1 ] && FAIL=1
  else
    n="$("$RUFF" check "$TARGET" --output-format=json 2>/dev/null \
         | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))' 2>/dev/null)"
    b="$(base ruff)"
    case "$n" in
      ""|*[!0-9]*)
        echo "[2/9] lint   : FAIL (ruff output not parseable)"
        "$RUFF" check "$TARGET" 2>&1 | tail -5
        FAIL=1 ;;
      *)
        if [ -n "$b" ] && [ "$n" -gt "$b" ]; then
          echo "[2/9] lint   : FAIL ($n findings > baseline $b)"
          "$RUFF" check "$TARGET" 2>&1 | head -15
          FAIL=1
        else
          echo "[2/9] lint   : OK ($n findings, baseline ${b:-none})"
        fi ;;
    esac
  fi
fi

# 3) types (mypy), ratcheted
if [ "$FAIL" = 0 ] && [ "$FAST" = 0 ]; then
  MYPY="$(tool mypy)"
  if [ -z "$MYPY" ]; then
    echo "[3/9] types  : SKIP (mypy not installed)"
    [ "$REQUIRE_TOOLS" = 1 ] && FAIL=1
  else
    n="$("$MYPY" "$TARGET" --ignore-missing-imports --follow-imports=silent --no-error-summary 2>&1 \
         | grep -c 'error:')"
    b="$(base mypy)"
    if [ -n "$b" ] && [ "$n" -gt "$b" ]; then
      echo "[3/9] types  : FAIL ($n errors > baseline $b)"
      "$MYPY" "$TARGET" --ignore-missing-imports --follow-imports=silent --no-error-summary 2>&1 \
        | grep 'error:' | head -15
      FAIL=1
    else
      echo "[3/9] types  : OK ($n errors, baseline ${b:-none})"
    fi
  fi
elif [ "$FAST" = 1 ] && [ "$FAIL" = 0 ]; then
  echo "[3/9] types  : skipped (--fast)"
fi

# 4-8) design + fail-open — the mechanical metrics, each ratcheted the same way:
#    coupling        eager import cycles            (count_import_cycles.py)
#    design          private cross-module imports   (count_private_imports.py)
#    encaps          private cross-module attrs     (count_private_attrs.py)
#    cohesion        oversized modules + functions  (count_god_units.py)
#    fail-open       silent broad except-pass        (count_silent_excepts.py)
# A new cycle, a new `from mod import _x`, a new `mod._x`, or a module/function that
# has grown a second concern is caught in seconds while the existing findings are
# paid down over time.
ratchet() {
  local prefix="$1" script="$2" key="$3" noun="$4" n b
  n="$(python3 "$script" "$ROOT" 2>/dev/null)"
  b="$(base "$key")"
  case "$n" in
    ""|*[!0-9]*)
      echo "$prefix: FAIL ($noun counter not parseable)"
      FAIL=1 ;;
    *)
      if [ -n "$b" ] && [ "$n" -gt "$b" ]; then
        echo "$prefix: FAIL ($n $noun > baseline $b)"
        FAIL=1
      else
        echo "$prefix: OK ($n $noun, baseline ${b:-none})"
      fi ;;
  esac
}

if [ "$FAIL" = 0 ]; then
  ratchet "[4/9] coupling" scripts/count_import_cycles.py cycles "eager import cycles"
  ratchet "[5/9] design  " scripts/count_private_imports.py private_imports "private cross-module imports"
  ratchet "[6/9] encaps  " scripts/count_private_attrs.py private_attrs "private cross-module attribute reaches"
  ratchet "[7/9] cohesion" scripts/count_god_units.py god_units "oversized modules+functions"
  ratchet "[8/9] fail-open" scripts/count_silent_excepts.py silent_excepts "silent broad excepts"
fi

# 9) the DERIVED artefacts — README's published test count and the architecture
#    inventory. Both are WRITTEN, never typed: this step AUTO-REGENERATES each one
#    when it is stale and then RE-VERIFIES, so adding one acceptance/source file
#    never forces a contributor to hand-edit a generated number (measured
#    2026-12-31: a fresh acceptance file reddened THIS step and the 5-minute
#    battery until someone regenerated by hand — pure churn). It stays a GATE: a
#    generator that cannot make the docs consistent is still a FAIL. The
#    committed-match invariant keeps its own owners — the battery pins
#    (d7138ea39e81, 85d1f310d7b0) and the merge's own sync.
if [ "$FAIL" = 0 ]; then
  if python3 tests/badge_sync.py --check >/dev/null 2>&1; then
    echo "[9/9] badge    : OK ($(python3 tests/badge_sync.py --check 2>/dev/null | head -1))"
  elif python3 tests/badge_sync.py >/dev/null 2>&1 \
       && python3 tests/badge_sync.py --check >/dev/null 2>&1; then
    echo "[9/9] badge    : OK (README count was stale — auto-regenerated)"
  else
    echo "[9/9] badge    : FAIL (README count is stale — badge_sync could not fix it)"
    FAIL=1
  fi
  # 2026-12-31: the arch inventory is the OTHER derived artefact a new file moves.
  # Adding one acceptance file used to break d7138ea39e81 only inside the 5-minute
  # battery (measured: a full battery cycle waited on the host lock to learn a
  # 2-second fact). `--check` is stamp-agnostic (it compares the file/symbol maps,
  # not the arch-stamp), so regenerating only when the inventory is REALLY
  # inconsistent never churns the stamp line on an otherwise clean tree.
  if python3 scripts/arch_inventory.py --check >/dev/null 2>&1; then
    echo "[9/9] arch     : OK (inventory matches the tree)"
  elif python3 scripts/arch_inventory.py >/dev/null 2>&1 \
       && python3 scripts/arch_inventory.py --check >/dev/null 2>&1; then
    # Restore ONLY paths that were clean before regeneration (never clobber
    # pre-existing local edits); warn about any pre-dirty derived doc.
    for _f in docs/ARCHITECTURE.md docs/diagrams/architecture.svg docs/diagrams/longrun-architecture.html docs/diagrams/longrun-architecture-detail.html docs/diagrams/longrun-turn-workflow.html docs/diagrams/longrun-architecture-inventory.html; do
      if git diff --quiet -- "$_f" 2>/dev/null && git diff --cached --quiet -- "$_f" 2>/dev/null; then
        git checkout -- "$_f" 2>/dev/null || true
      else
        echo "[9/9] arch     : WARN pre-existing local edits in $_f left untouched"
      fi
    done
    echo "[9/9] arch     : OK (inventory was out of date — regenerated for the check, clean paths restored)"
  else
    echo "[9/9] arch     : FAIL (docs out of date — arch_inventory could not fix it)"
    FAIL=1
  fi
fi

# 10) pin gate (2027-01-02, root-cause pin programme) — the authoring lint
#     is a GATE, not a warning: a NEW or MODIFIED pin in the gate lane with
#     the text-freeze shape FAILS the guardrail (a declared
#     `# PIN-LANE: quarantine (...)` pin is the sanctioned exception). The
#     unrecorded re-pin audit stays a warning: drift adjudication is a
#     batch act (forge.py pins repin).
echo "-- pin gate --------------------------------------------------"
python3 scripts/pin_lanes.py --worktree-flags 2>/dev/null || true
if ! python3 scripts/pin_authoring_lint.py; then
  FAIL=1
fi

echo "---------------------------------------------------------------"
if [ "$FAIL" = 0 ]; then echo "guardrail: PASS"; else echo "guardrail: FAIL"; fi
exit "$FAIL"
