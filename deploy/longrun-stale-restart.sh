#!/usr/bin/env bash
# The EXTERNAL half of the stale-build self-heal.
#
# WHY (2026-12-26, measured live): `7ee5239d` merged at 15:12 while the service
# had started at 15:01, so the process kept serving the PRE-merge build
# (`dd723a9f`) for ~20 minutes until a human restarted it. The harness's own
# self-heal (`core/diagnostics_remediation.py`, started from `httpapi.main`) WOULD have
# detected `service.stale` and restarted — but it is IMPORTED AT PROCESS START, so
# a process serving a build that PREDATES the self-heal has no trigger at all:
# the fix cannot bootstrap itself. A watchdog exists, but it deliberately acts
# ONLY on an unhealthy boot (`src/longrun/watchdog.py` is write-locked), and its
# health probe only checks the :8790 port — a healthy-but-OLD build looks fine.
#
# This runs as the watchdog service's `ExecStartPost`, ON THE SAME 60 s tick, and
# closes the bootstrap gap from OUTSIDE the served code: when the RUNNING build
# is older than the checkout HEAD for RUNTIME files, it RESTARTS the unit — a
# plain restart, never the watchdog's rollback. The verdict is not re-derived:
# `restart_verify.py`'s `code_loaded` check is the ONE owner of "is the new code
# serving" (it already ignores a tests-/docs-only landing), so this script reads
# that check's output instead of inventing a second rule.
#
# A STOPPED unit is the operator's business: the restart is for a SERVING-but-old
# build only. Every side effect is env-overridable so the pin drives this script
# deterministically (LONGRUN_STALE_REPORT_CMD, LONGRUN_WD_SYSTEMCTL,
# LONGRUN_STALE_NO_RESTART).
set -euo pipefail

REPO="${LONGRUN_WD_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
UNIT="${LONGRUN_WD_UNIT:-longrun}"
SYSTEMCTL="${LONGRUN_WD_SYSTEMCTL:-systemctl}"
PY="${LONGRUN_RV_PY:-python3}"
VERIFY="${LONGRUN_RV_CHECK:-$REPO/src/longrun/harness/checks/restart_verify.py}"
REPORT_CMD="${LONGRUN_STALE_REPORT_CMD:-$PY $VERIFY}"

# Only a SERVING unit can be stale: inactive/failed is not this script's job.
STATE="$("$SYSTEMCTL" --user show "$UNIT" -p ActiveState --value 2>/dev/null || echo unknown)"
[ "$STATE" = "active" ] || exit 0

OUT="$(sh -c "$REPORT_CMD" 2>&1 || true)"
case "$OUT" in
  *"FAIL code_loaded"*) ;;
  *) exit 0 ;;   # served code == HEAD (or the check is inconclusive) → nothing
esac

LINE="$(printf '%s\n' "$OUT" | grep -m1 'FAIL code_loaded' || true)"
echo "[longrun-stale-restart] served build is older than HEAD — restarting $UNIT: ${LINE#FAIL code_loaded :: }"
[ -n "${LONGRUN_STALE_NO_RESTART:-}" ] || "$SYSTEMCTL" --user restart "$UNIT"
