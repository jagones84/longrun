#!/usr/bin/env bash
# Longrun self-evolution WATCHDOG — deterministic boot-failure rollback.
#
# The operator's requirement: a broken self-evolution that lands in the checkout and
# then fails on restart must not kill the agent permanently. This supervisor lives
# OUTSIDE the repository (installed at ~/.config/longrun/watchdog.sh, run by a systemd
# user timer) so the evolution process can rewrite the checkout but never this file.
#
# Each tick:
#   * HEALTHY  -> if the RUNNING process started at/after the HEAD commit (i.e. it is
#                 really running this tree, not an older one still in memory), the
#                 current HEAD becomes the LAST-KNOWN-GOOD. A merge that has NOT been
#                 restarted yet (process older than the commit) is deliberately NOT
#                 recorded as good.
#   * UNHEALTHY-> if a distinct last-known-good exists, the FAILED commit is TAGGED
#                 (`evo/watchdog-failed-<ts>`, kept forever), the checkout is reset to
#                 the good commit and the unit is restarted. Nothing is deleted: the
#                 restored harness can inspect the failed tag and fix it.
#
# Deterministic, no model, no network beyond localhost. Everything is overridable by
# env so the acceptance test drives the real script on a fixture.
set -u

# The repo to guard: env override, else the path the installer recorded for THIS clone
# (`deploy/install-watchdog.sh` writes ~/.config/longrun/evo-repo), else the default.
_repo_file="${XDG_CONFIG_HOME:-$HOME/.config}/longrun/evo-repo"
REPO="${LONGRUN_WD_REPO:-$(cat "$_repo_file" 2>/dev/null || true)}"
REPO="${REPO:-$HOME/Repositories/MyRepos/longrun}"
STATE_DIR="${LONGRUN_WD_STATE:-$HOME/.longrun/data/evo}"
UNIT="${LONGRUN_WD_UNIT:-longrun}"
GRACE_SEC="${LONGRUN_WD_GRACE:-15}"
HEALTH_URL="${LONGRUN_WD_HEALTH_URL:-http://127.0.0.1:8790/}"
LOG="${STATE_DIR}/watchdog.log"
GOOD_FILE="${STATE_DIR}/last_good"

mkdir -p "$STATE_DIR" 2>/dev/null || true
log() { printf '%s %s\n' "$(date -Is 2>/dev/null || date)" "$*" >>"$LOG" 2>/dev/null || true; }

_git() { git -C "$REPO" "$@" 2>/dev/null; }
head_sha() { _git rev-parse HEAD; }
commit_time() { _git log -1 --format=%ct HEAD; }
start_epoch() {
  # When the RUNNING unit started; 0 = unknown (treat as "not this tree").
  if [ -n "${LONGRUN_WD_STARTED_AT:-}" ]; then printf '%s' "$LONGRUN_WD_STARTED_AT"; return; fi
  local ts; ts="$(systemctl --user show "$UNIT" -p ActiveEnterTimestamp --value 2>/dev/null)"
  [ -n "$ts" ] && date -d "$ts" +%s 2>/dev/null || printf '0'
}
healthy() {
  if [ -n "${LONGRUN_WD_HEALTH_CMD:-}" ]; then eval "$LONGRUN_WD_HEALTH_CMD" >/dev/null 2>&1; return; fi
  curl -sf -m 5 -o /dev/null "$HEALTH_URL"
}

cur="$(head_sha)"
[ -n "$cur" ] || { log "no HEAD in $REPO; skip"; exit 0; }

if healthy || { sleep "$GRACE_SEC"; healthy; }; then
  started="$(start_epoch)"; ctime="$(commit_time)"; ctime="${ctime:-0}"
  if [ "${started:-0}" -ge "$ctime" ] 2>/dev/null; then
    printf '%s\n' "$cur" >"$GOOD_FILE" 2>/dev/null || true
  else
    log "healthy but process ($started) predates HEAD ($ctime); keep last-good unchanged"
  fi
  exit 0
fi

good="$(cat "$GOOD_FILE" 2>/dev/null || true)"
if [ -z "$good" ] || [ "$good" = "$cur" ]; then
  log "UNHEALTHY but no distinct last-good (good='${good}' head='${cur}'); nothing to roll back"
  exit 0
fi

tag="evo/watchdog-failed-$(date +%Y%m%d-%H%M%S)"
_git tag -f "$tag" "$cur" || true
log "UNHEALTHY: head=$cur last_good=$good -> tag $tag, reset --hard $good, restart $UNIT"
_git reset --hard "$good" >>"$LOG" 2>&1 || true
if [ -z "${LONGRUN_WD_NO_RESTART:-}" ]; then
  systemctl --user restart "$UNIT" >>"$LOG" 2>&1 || true
fi
exit 0
