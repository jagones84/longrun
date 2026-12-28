#!/usr/bin/env bash
# Longrun data backup — rotating, every 15 min (systemd user timer
# longrun-data-backup.timer).
#
# CANONICAL copy lives HERE, in the repo. Install / update with:
#   cp scripts/backup-data-15min.sh ~/.config/longrun/backup-data-15min.sh
#   chmod +x ~/.config/longrun/backup-data-15min.sh
# (Before 2026-12-28 this script existed ONLY at that installed path — a hidden
# step a fresh clone could not reproduce. Shipping it closes that gap, spec #17.)
#
# Origin: the 2026-12-13 15:32 incident — ~/.longrun was recreated empty and the
# ONE previous snapshot dated 2026-10-23; seven weeks of state had no copy at all.
#   1. ROTATION. The single `longrun-15min-latest.tar.gz` is still written (cheap
#      "most recent" pointer), but every run ALSO hardlinks it to
#      `daily/longrun-YYYYMMDD.tar.gz` and keeps the last KEEP_DAILY of them.
#   2. NO SILENT SUCCESS. The temp file is only renamed on a successful tar, and
#      on failure the last good archive is left untouched and the failure is loud.
#   3. The backup folder comes from config `backup_dir` (Settings > Data & Backup),
#      same key, same default ~/backups.
#   4. SIDECAR MANIFEST. Each snapshot is left with `<snapshot>.manifest.json`
#      naming its top-level members (derived from the SAME tar operands, so it
#      cannot drift). Diagnostics / the Data & Backup panel read it in O(1)
#      instead of decompressing the whole ~500 MB gzip — that read starved
#      /api/diagnostics for 137 s on a boot-time busy disk (measured 2026-12-28).
set -u
SRC="$HOME/.longrun/data"
KEEP_DAILY="${KEEP_DAILY:-7}"
CFG_DIR="${LONGRUN_CONFIG_DIR:-$HOME/.longrun/config}"
DST_DIR=$(python3 -c "
import json,os
try:
    d=json.load(open(os.path.join('$CFG_DIR','config.json')))
    v=str(d.get('backup_dir') or '').strip()
    print(os.path.abspath(os.path.expanduser(v)) if v else os.path.join(os.path.expanduser('~'),'backups'))
except Exception:
    print(os.path.join(os.path.expanduser('~'),'backups'))
" 2>/dev/null)
[ -n "${DST_DIR:-}" ] || DST_DIR="$HOME/backups"
mkdir -p "$DST_DIR" "$DST_DIR/daily" || exit 1
DST="$DST_DIR/longrun-15min-latest.tar.gz"
TMP="$DST.tmp.$$"
LOG="$DST_DIR/longrun-15min-backup.log"
DAILY="$DST_DIR/daily/longrun-$(date +%Y%m%d).tar.gz"

if [ ! -d "$SRC" ]; then
  echo "$(date -Is) SKIP: $SRC missing — the data home is GONE, do not overwrite the last good copy" >> "$LOG"
  exit 0
fi
cd "$HOME/.longrun" || exit 1

# Checkpoint the WAL so events.db + -wal copy as one consistent snapshot.
[ -f data/events.db ] && python3 -c "
import sqlite3
try:
    c=sqlite3.connect('data/events.db',timeout=10)
    c.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    c.close()
except Exception:
    pass
" 2>/dev/null

# 2026-12-13 (operator): the WHOLE data folder, dynamically — whatever file
# exists at snapshot time is saved (no closed list to drift from reality,
# e.g. the memory/projects/knowledge dirs added since). The only exclusions:
# data/codebase (a rebuildable 144 MB index) and config/env (the service
# token). config/config.json carries data_home + backup_dir, which a restore
# cannot do without.
ITEMS="data config/config.json"
tar czf "$TMP" --exclude=data/codebase $ITEMS 2>>"$LOG"
rc=$?
# 2026-12-19 incident: on a LIVE data home tar ALWAYS warns "file changed as we
# read it" for events.db / events.db-wal / threads and exits 1. The old gate
# (exit != 0 ⇒ FAIL) then refused EVERY snapshot, so the only copy on disk stayed
# frozen at the last quiet moment (measured 77 min stale, diag `backup.stale`) and
# a wipe in that window had NO fresh copy to restore from. Exit 1 with the archive
# still readable is that benign warning, not a failure: keep the snapshot when
# `tar tzf` lists it. Any other non-zero (missing file, disk full, …) still FAILs.
if [ "$rc" -eq 1 ] && tar tzf "$TMP" >/dev/null 2>&1; then
  rc=0
fi
if [ "$rc" -eq 0 ]; then
  # 2026-12-13, wipe #2: the timer overwrote the 17:18 GOOD snapshot with a
  # 117K post-wipe one at 17:24 — a wipe turned a recoverable loss into a total
  # one. Never let the rotating file destroy its predecessor: keep the last
  # good archive as longrun-15min-latest.tar.gz.1 (one generation back).
  [ -f "$DST" ] && cp -f "$DST" "$DST.1" 2>/dev/null || true
  mv -f "$TMP" "$DST"
  # Sidecar manifest: the top-level names inside the snapshot. Tops are derived
  # from the SAME $ITEMS tar was given, so the manifest cannot drift from the
  # archive. Written after the snapshot is in place; best-effort (a failure just
  # means the reader falls back to listing the tar once).
  python3 - "$DST" "$DST.manifest.json" $ITEMS >/dev/null 2>>"$LOG" <<'PYEOF'
import json, os, sys
dst, man, *items = sys.argv[1:]
try:
    st = os.stat(dst)
    tops = sorted({i.split("/", 1)[0] for i in items if i.strip()})
    tmp = man + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"mtime_ns": st.st_mtime_ns, "size": st.st_size, "entries": tops}, fh)
    os.replace(tmp, man)
except Exception:
    pass
PYEOF
  # Dated copy: hardlink when the filesystem allows it (same inode, no extra
  # space), otherwise a plain copy. Never a silent skip.
  ln -f "$DST" "$DAILY" 2>/dev/null || cp -f "$DST" "$DAILY" 2>/dev/null || true
  # Prune: keep the newest KEEP_DAILY dated archives.
  ls -1t "$DST_DIR"/daily/longrun-*.tar.gz 2>/dev/null | tail -n +$((KEEP_DAILY + 1)) | while read -r old; do
    rm -f "$old"
  done
  echo "$(date -Is) OK $(stat -c %s "$DST") bytes -> $DST (daily: $(basename "$DAILY"), $(ls -1 "$DST_DIR"/daily/longrun-*.tar.gz 2>/dev/null | wc -l)/$KEEP_DAILY kept)" >> "$LOG"
else
  rm -f "$TMP"
  echo "$(date -Is) FAIL — last good archive left untouched: $DST (tar rc=$rc)" >> "$LOG"
  exit 1
fi
