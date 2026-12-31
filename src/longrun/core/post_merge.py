"""Post-merge restart+diagnose obligation (2026-12-27, operator 20:50).

WHY: the gitevolve skill already said merge -> restart -> diagnostics 0, yet
nothing mechanically forced it — a SELF merge could land, the running build
stay old, and only the mtime-based `service.stale` stood in the way (a
same-build restart or a fresh checkout can miss it). This module is the
durable record `evolution.merge` writes on success: until a process started
at/after the merge reads diagnostics, the obligation is pending and
`diagnostics.service_freshness_issues` surfaces it as `service.stale` — the
code the self-remediation watcher (`core/diagnostics_remediation`) already
remediates through the ONE restart owner. No second restart path exists here.

State: `<data>/post_merge_pending.json` (runtime state, never source).
"""
import json
import os
import time

from longrun.util import fswrite
from longrun.util.paths import DATA_DIR

STATE_NAME = "post_merge_pending.json"


def _state_path(data_dir=None):
    base = str(data_dir) if data_dir else DATA_DIR
    return os.path.join(base, STATE_NAME)


def record_pending(name, merge_commit="", now=None, data_dir=None):
    """Persist the obligation a successful SELF merge just created."""
    pend = {"name": str(name or ""), "merge_commit": str(merge_commit or ""),
            "at": float(now if now is not None else time.time())}
    try:
        path = _state_path(data_dir)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fswrite.write_json(path, pend)
    except Exception:  # noqa: BLE001 — bookkeeping must never fail a merge
        pass
    return pend


def pending(data_dir=None):
    """The pending obligation, or None when no post-merge restart is owed."""
    try:
        with open(_state_path(data_dir), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) and data.get("at") else None
    except Exception:  # noqa: BLE001 — a missing/corrupt state is no obligation
        return None


def clear_pending(data_dir=None):
    """Drop the obligation (a restart onto the merged build verified it)."""
    try:
        os.remove(_state_path(data_dir))
        return True
    except Exception:  # noqa: BLE001 — already absent is already clear
        return False


def is_satisfied(started, data_dir=None):
    """True when no obligation is pending or `started` reaches the merge."""
    pend = pending(data_dir)
    if pend is None:
        return True
    try:
        return float(started) >= float(pend["at"])
    except (TypeError, ValueError):
        return False
