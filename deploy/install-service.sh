#!/usr/bin/env bash
# Install the per-user systemd unit for THIS clone, wherever it lives.
#
# The unit cannot use a relative path (systemd requires an absolute one), so the
# template carries @REPO@ and this script substitutes the real checkout path
# derived from its own location — a clone in ~/code, /opt or an external disk
# works the same. Idempotent: re-run after moving the checkout.
#
#   bash deploy/install-service.sh              # install / update + start
#   bash deploy/install-service.sh --no-start   # install only
set -euo pipefail

SELF="${BASH_SOURCE[0]}"
DEPLOY_DIR="$(cd "$(dirname "$SELF")" && pwd)"
REPO="$(cd "$DEPLOY_DIR/.." && pwd)"
SRC="$DEPLOY_DIR/longrun.service"
DST="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/longrun.service"

[ -f "$SRC" ] || { echo "ERROR: $SRC not found" >&2; exit 1; }
[ -f "$REPO/server.py" ] || { echo "ERROR: $REPO is not a Longrun checkout" >&2; exit 1; }

mkdir -p "$(dirname "$DST")"
sed "s|@REPO@|$REPO|g" "$SRC" > "$DST"
systemctl --user daemon-reload

if [ "${1:-}" != "--no-start" ]; then
  systemctl --user enable --now longrun.service
fi

echo "installed $DST (repo: $REPO)"
[ "${1:-}" = "--no-start" ] && echo "next: systemctl --user enable --now longrun.service"
