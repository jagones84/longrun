#!/usr/bin/env bash
# Install the Longrun self-evolution WATCHDOG for THIS clone.
#
# Requirement 3 of the RSI spec: the watchdog is the immutable safety net that lives
# OUTSIDE the repository and rolls the checkout back when a self-evolution lands and
# then fails to boot. Because this repository is cloned by anyone, the watchdog must be
# installable with ONE command from the clone — that is this script. It never assumes
# the operator's path (`~/Repositories/MyRepos/longrun`): it discovers the repo from its
# own location and records it, so the installed watchdog finds THIS clone.
#
# What it does (idempotent — safe to re-run after an update):
#   1. copies `deploy/watchdog.sh`      ->  ~/.config/longrun/watchdog.sh
#   2. records THIS repo path           ->  ~/.config/longrun/evo-repo
#   3. writes the systemd USER units    ->  ~/.config/systemd/user/longrun-watchdog.{service,timer}
#   4. systemctl --user daemon-reload && enable --now the timer
#
# Run it as the OPERATOR (never from an agent tool call — the agent's shell doors deny
# `~/.config/longrun/watchdog*`, because the net it installs is what saves a broken
# self-evolution from killing the agent).
#
#   bash deploy/install-watchdog.sh              # install / update
#   bash deploy/install-watchdog.sh --uninstall  # stop and remove the timer + units
set -euo pipefail

SELF="${BASH_SOURCE[0]}"
DEPLOY_DIR="$(cd "$(dirname "$SELF")" && pwd)"
REPO="$(cd "$DEPLOY_DIR/.." && pwd)"

CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/longrun"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SRC_SCRIPT="$DEPLOY_DIR/watchdog.sh"
DST_SCRIPT="$CONF_DIR/watchdog.sh"
UNIT="longrun-watchdog"

if [ "${1:-}" = "--uninstall" ]; then
  systemctl --user disable --now "${UNIT}.timer" 2>/dev/null || true
  rm -f "$UNIT_DIR/${UNIT}.service" "$UNIT_DIR/${UNIT}.timer"
  systemctl --user daemon-reload 2>/dev/null || true
  echo "watchdog uninstalled (script kept at $DST_SCRIPT — remove it by hand if you want)"
  exit 0
fi

[ -f "$SRC_SCRIPT" ] || { echo "ERROR: $SRC_SCRIPT not found" >&2; exit 1; }
[ -d "$REPO/.git" ] || { echo "ERROR: $REPO is not a git checkout" >&2; exit 1; }

mkdir -p "$CONF_DIR" "$UNIT_DIR"
install -m 0755 "$SRC_SCRIPT" "$DST_SCRIPT"
printf '%s\n' "$REPO" > "$CONF_DIR/evo-repo"

cat > "$UNIT_DIR/${UNIT}.service" <<EOF
[Unit]
Description=Longrun self-evolution watchdog (health check + rollback)
After=longrun.service

[Service]
Type=oneshot
Environment=LONGRUN_WD_REPO=$REPO
ExecStart=$DST_SCRIPT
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

echo "watchdog installed for repo: $REPO"
systemctl --user list-timers "${UNIT}.timer" --no-pager || true
