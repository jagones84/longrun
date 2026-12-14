#!/usr/bin/env bash
# The watchdog's health probe, installed as LONGRUN_WD_HEALTH_CMD by
# deploy/install-watchdog.sh (deploy/ is the seam the acceptance pins bless:
# src/longrun/watchdog.py is hard-locked, so the INSTALLED unit carries the fix).
#
# WHY (2026-12-13 23:07-23:17): a bulk stop took longrun down CLEANLY; the
# watchdog's only health signal is the :8790 port probe, so a merge that landed
# while the unit was down looked exactly like a failed boot and e65c1c76 was
# rolled back for nothing (the tree was byte-identical to the running HEAD).
# A cleanly STOPPED unit is not a failed boot: `systemctl is-failed` is the
# signal the port probe lacks.
#
# Healthy when the unit is UP and serving, or when it was STOPPED CLEANLY
# (inactive, no failure): a stopped unit cannot fail a boot, and the watchdog's
# own started>=commit guard then keeps last_good unchanged — no rollback, no
# false blessing. `failed` (a real boot failure) and `active`-but-not-serving
# (a hung process) stay UNHEALTHY so the net still catches them.
set -euo pipefail

UNIT="${LONGRUN_WD_UNIT:-longrun}"
URL="${LONGRUN_WD_HEALTH_URL:-http://127.0.0.1:8790/}"

if curl -fsS --max-time 5 -o /dev/null "$URL" 2>/dev/null; then
  exit 0
fi

# The port probe failed: the unit is either stopped, failed or hung.
STATE="$("${LONGRUN_WD_SYSTEMCTL:-systemctl}" --user show "$UNIT" -p ActiveState --value 2>/dev/null || echo unknown)"
# The unit's state is read with `--value` (a bare word: inactive/failed/...).
# A stub that only answers the -p ActiveState --value form must NOT be fed the
# `status` shape first, so the probe asks ONLY the state question.
case "$STATE" in
  inactive) exit 0 ;;   # cleanly stopped — not a boot failure
  *)        exit 1 ;;   # failed / active-but-hung / unknown — stay unhealthy
esac
