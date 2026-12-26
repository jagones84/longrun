#!/usr/bin/env bash
# Install the Longrun self-evolution WATCHDOG for THIS clone.
#
# Requirement 3 of the RSI spec: the watchdog is the deterministic safety net that
# rolls the checkout back when a self-evolution lands and then fails to boot. It
# lives INSIDE the repository (`src/longrun/watchdog.py`) so every clone SHIPS it,
# and it is HARD-CODED write-locked in the harness's own tools
# (`tools/matrix_guard.py`, every door) so no checkbox/switch/flag can rewrite it —
# not even inside an evolution worktree. This script wires the RUNNING supervisor:
# it installs a systemd USER timer that runs the shipped script for THIS clone.
#
# What it does (idempotent — safe to re-run after an update):
#   1. records THIS repo path           ->  ~/.config/longrun/evo-repo
#   2. writes the systemd USER units    ->  ~/.config/systemd/user/longrun-watchdog.{service,timer}
#   3. removes a LEGACY out-of-repo script copy (pre-2026-12-03), if present
#   4. systemctl --user daemon-reload && enable --now the timer
#
# Run it as the OPERATOR (never from an agent tool call — the agent's shell doors
# deny the watchdog path, because the net it installs is what saves a broken
# self-evolution from killing the agent).
#
#   bash deploy/install-watchdog.sh              # install / update
#   bash deploy/install-watchdog.sh --uninstall  # stop and remove the timer + units
set -euo pipefail

SELF="${BASH_SOURCE[0]}"
DEPLOY_DIR="$(cd "$(dirname "$SELF")" && pwd)"
REPO="$(cd "$DEPLOY_DIR/.." && pwd)"
WATCHDOG="$REPO/src/longrun/watchdog.py"

CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/longrun"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="longrun-watchdog"
LEGACY_SCRIPT="$CONF_DIR/watchdog.sh"

if [ "${1:-}" = "--uninstall" ]; then
  systemctl --user disable --now "${UNIT}.timer" 2>/dev/null || true
  rm -f "$UNIT_DIR/${UNIT}.service" "$UNIT_DIR/${UNIT}.timer" "$LEGACY_SCRIPT"
  systemctl --user daemon-reload 2>/dev/null || true
  echo "watchdog uninstalled"
  exit 0
fi

[ -f "$WATCHDOG" ] || { echo "ERROR: $WATCHDOG not found" >&2; exit 1; }
[ -d "$REPO/.git" ] || { echo "ERROR: $REPO is not a git checkout" >&2; exit 1; }

PY="$(command -v python3 || echo /usr/bin/python3)"
mkdir -p "$CONF_DIR" "$UNIT_DIR"
printf '%s\n' "$REPO" > "$CONF_DIR/evo-repo"
rm -f "$LEGACY_SCRIPT"   # the watchdog moved INTO the repo (src/longrun/watchdog.py)

cat > "$UNIT_DIR/${UNIT}.service" <<EOF
[Unit]
Description=Longrun self-evolution watchdog (health check + rollback)
After=longrun.service

[Service]
Type=oneshot
Environment=LONGRUN_WD_REPO=$REPO
# LONGRUN_WD_GRACE must OUTLAST the harness's own cold boot or a healthy build gets
# rolled back. Measured 2026-12-09: the boot took 21s (github MCP 16s + chrome-devtools
# spawn) while the shipped default was 15s, so a tick at 21:24:03 declared DEAD a
# service that came up at 21:24:03 and reset a commit that boots fine. 40s still
# catches a real failure inside one timer tick (60s), with margin to spare.
Environment=LONGRUN_WD_GRACE=40
# A cleanly STOPPED unit is not a failed boot (2026-12-13: a bulk stop took the
# unit down for ten minutes; the e65c1c76 merge landed while it was down and the
# port probe alone read that as a boot failure, so a healthy tree was rolled
# back). The wrapper reports inactive as healthy — the watchdog's own
# started>=commit guard then keeps last_good unchanged — while `failed` and
# active-but-hung stay unhealthy so the net still catches them.
Environment=LONGRUN_WD_HEALTH_CMD=$REPO/deploy/watchdog-health.sh
ExecStart=$PY $WATCHDOG
# The EXTERNAL half of the stale-build self-heal: the watchdog's own health probe
# reads a healthy-but-OLD build as fine, so a merge that landed without a restart
# is seen only by the in-process self-heal — which cannot bootstrap a process that
# PREDATES it. This post-step reads `restart_verify.py`'s `code_loaded` verdict
# (the ONE owner of "is the new code serving") and RESTARTS the unit when it is
# stale; a plain restart, never the watchdog's rollback. One tick, both duties.
ExecStartPost=/bin/bash $REPO/deploy/longrun-stale-restart.sh
EOF

cat > "$UNIT_DIR/${UNIT}.timer" <<EOF
[Unit]
Description=Run the Longrun self-evolution watchdog every 60s

[Timer]
OnBootSec=30
OnUnitInactiveSec=60
AccuracySec=5s
Unit=${UNIT}.service

[Install]
WantedBy=timers.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now "${UNIT}.timer"

echo "watchdog installed for repo: $REPO (runs $WATCHDOG)"
systemctl --user list-timers "${UNIT}.timer" --no-pager || true
