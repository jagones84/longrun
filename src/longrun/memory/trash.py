"""Bounded trash for deleted artifacts — ``data/trash/``.

JAG-455: a deleted transcript is MOVED to trash/, never unlinked. An operator who
deletes a row by mistake (or deletes DURING a run, while the turn worker is still
writing) can recover it, and the oldest files are pruned so the trash cannot grow
without bound. Repeated DELETE is now a clean 404 (the file is already gone).

Extracted from ``memory.stores`` (2026-12-29) so that module stays under the
cohesion size cap — one concern, one file. Stdlib only.
"""
from __future__ import annotations

import os
import shutil
import time

from longrun.util.paths import DATA_DIR

#: where a deleted artifact is parked so it stays recoverable.
TRASH_DIR = os.path.join(DATA_DIR, "trash")
#: keep the newest N entries; drop the rest once older than the grace below.
TRASH_KEEP = 200
TRASH_KEEP_SECS = 30 * 86400


def trash_move(path: str) -> bool:
    """Move a deleted artifact into data/trash/ (best-effort, keeps name + ext).

    95321bd2a517: the collision fallback MUST be unique. The per-session stores
    (`attachments/<sid>`, `sandbox/<sid>`, `offload/<sid>`) SHARE a basename, and a
    sweep moves them in ONE pass, so two same-named moves can land in the same
    SECOND. The old `%d-%s % int(time.time())` then produced ONE name: `os.replace`
    onto an existing non-empty DIRECTORY raised (the artifact LEAKED, un-swept) and
    onto a FILE it OVERWROTE the earlier trashed entry (that artifact was LOST, no
    longer recoverable — the opposite of what a trash is for). A free name is now
    guaranteed by appending a counter until one is free.
    """
    try:
        if not os.path.exists(path):
            return False
        os.makedirs(TRASH_DIR, exist_ok=True)
        base = os.path.basename(path)
        dest = os.path.join(TRASH_DIR, base)
        if os.path.exists(dest):
            stamp = int(time.time())
            dest = os.path.join(TRASH_DIR, "%d-%s" % (stamp, base))
            n = 1
            while os.path.exists(dest):
                dest = os.path.join(TRASH_DIR, "%d-%d-%s" % (stamp, n, base))
                n += 1
        os.replace(path, dest)
        return True
    except OSError:
        return False


def prune_trash() -> None:
    """Cap data/trash/: keep the newest `TRASH_KEEP`, drop the rest after 30 days.

    725f250ea9e0: entries may be FILES or DIRECTORIES (a whole session sub-folder is moved
    here as one entry), so the removal has to match the kind.
    """
    try:
        paths = [os.path.join(TRASH_DIR, f) for f in os.listdir(TRASH_DIR)]
        paths.sort(key=os.path.getmtime, reverse=True)
        now = time.time()
        for p in paths[TRASH_KEEP:]:
            try:
                if now - os.path.getmtime(p) <= TRASH_KEEP_SECS:
                    continue
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.unlink(p)
            except OSError:
                pass
    except OSError:
        pass
