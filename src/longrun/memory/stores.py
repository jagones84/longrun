"""Session / plan / task persistence + the per-session runtime clean-up.

Owns the on-disk session transcripts (data/sessions/*.json), the plan + task
stores, the job / workspace bookkeeping and the append/persist helpers the chat
loop calls. Extracted from ``server.py`` (JAG-376). Stdlib + sibling modules only.
"""
import atexit
import hashlib
import json
import os
import re
import threading
import time
import uuid

from longrun.memory import threads as threads_mod
from longrun.memory.trash import prune_trash, trash_move
from longrun.plan import taskgraph
from longrun.core.events import (active_sessions, forget_session_runtime,
                                 owns_turn, publish, session_active, turn_lock)
from longrun.util.fswrite import read_json, write_json, write_text
from longrun.util.paths import (DATA_DIR, SESSIONS_DIR, THREADS_DIR,
                                GOALS_DIR, ROLES_DIR, REMAINS_DIR,
                                REPO_ROOT as REPO, JOBSEQ_FILE)
from longrun.util.steering import (clear_abort, forget_steers, live_steers,
                                   push_abort)
from longrun.util.tracing import (forget_real_tokens, git_revision, git_dirty,
                                  real_prompt_tokens)
from longrun.model import context_limits as ctx_limits
from longrun.harness import recall_log as _rlog


# ---------------------------------------------------------------- stores ----


def ensure_dirs():
    os.makedirs(SESSIONS_DIR, exist_ok=True)


def store_path(name):
    return os.path.join(DATA_DIR, name)


def load_plan():
    return read_json(store_path("plan.json"), {"goal": "", "steps": [], "updated": None})


def save_plan(plan):
    plan["updated"] = round(time.time(), 3)
    write_json(store_path("plan.json"), plan)
    publish("plan.update", goal=plan.get("goal", ""), steps=plan.get("steps", []))


def load_tasks():
    return read_json(store_path("tasks.json"), {"tasks": [], "updated": None})


def save_tasks(store):
    store["updated"] = round(time.time(), 3)
    write_json(store_path("tasks.json"), store)
    publish("tasks.update", tasks=store.get("tasks", []))


_SID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")

# replay_record: the tools whose card proves the prefix changed the workspace,
# and the ones that may have (a shell command or a script can run anything).
_EFFECT_TOOLS = frozenset(("fs.write", "fs.edit"))
_MAYBE_EFFECT_TOOLS = frozenset(("shell", "shell.exec", "python", "python.run",
                                 "git", "git.run"))


def valid_sid(sid):
    """A session id becomes a FILE name, so it must be a plain token (JAG-230).

    Ids arrive straight from the client (query string / JSON body). Anything
    with a path separator, a `..` segment or a non-string type is a traversal /
    type-confusion attempt and must never reach the filesystem.
    """
    return (isinstance(sid, str) and ".." not in sid
            and _SID_RE.match(sid) is not None)


def load_session(sid):
    if not valid_sid(sid):
        return None
    doc = read_json(os.path.join(SESSIONS_DIR, sid + ".json"), None)
    if isinstance(doc, dict):
        # 86a5c67b3845: stamp the SNAPSHOT (never written to disk) so `save_session` can
        # tell a copy read BEFORE a deliberate clear from one read after it — the
        # running turn holds the transcript in memory and saves it later.
        doc["_loaded_at"] = time.time()
    return doc


# JAG-222: a session deleted WHILE its turn is running used to be RESURRECTED —
# the (not-aborted) worker persisted the final reply and recreated the file. A
# tombstone makes the write a no-op until the id is deliberately re-created.
# JAG-315: the tombstone is now PERSISTED (`.deleted`, deliberately not `*.json`
# so `list_sessions` never reads it as a session) and survives a restart; and
# `get_or_create_session` no longer silently resurrects a deleted id — a chat or
# attach that still references it gets a FRESH session instead.
DELETED_SESSIONS = set()
deleted_lock = threading.Lock()
_TOMBSTONE_FILE = os.path.join(SESSIONS_DIR, ".deleted")
# 86a5c67b3845: `clear_session` ran while a turn was still holding its own transcript
# snapshot. The turn keeps the messages in memory and saves them at the end (and
# on every tool card), so the wipe was written back over — measured 2026-11-15
# 18:28:50: `session.cleared` fired, then the aborted turn re-saved 130 messages.
# This records WHEN each session was cleared in this process, so a snapshot read
# before that instant can never write its transcript again.
_CLEARED_AT = {}
# 09ca5f8f0c75: one write lock per session id — see `_save_lock`/`save_session`.
_SAVE_LOCKS = {}
_SAVE_GUARD = threading.Lock()


def _load_tombstones():
    """Reload the durable deleted-session ids (a missing file is fine)."""
    try:
        with open(_TOMBSTONE_FILE, encoding="utf-8") as f:
            for line in f:
                sid = line.strip()
                if sid and valid_sid(sid):
                    DELETED_SESSIONS.add(sid)
    except (FileNotFoundError, OSError):
        pass


def persist_tombstones():
    """Write the deleted-session ids atomically so a restart cannot forget them."""
    try:
        write_text(_TOMBSTONE_FILE, "".join(sid + "\n" for sid in sorted(DELETED_SESSIONS)))
    except OSError:
        pass


_load_tombstones()


# ------------------------------------------------------------ 725f250ea9e0: offload ---
# `data/offload/<session>/NNN_<tool>.txt` holds every oversized tool observation
# verbatim, so the model can read it back instead of losing the tail to a
# truncation. Nothing ever removed one: measured 2026-11-14 — 158 session
# folders, 32 MB, the oldest 13 days old. The bound is the same shape as
# `prune_trash` above, and the safety argument is the same: the file is a
# preview the model already consumed, and the observation itself still travels in
# the session transcript and the run record.
OFFLOAD_DIR = os.path.join(DATA_DIR, "offload")


def _offload_keep_files():
    try:
        from longrun.model import context_limits
        return max(0, int(context_limits.limit("offload_keep_files")))
    except Exception:  # noqa: BLE001 — an unreadable budget means "no cap"
        return None


def _offload_keep_secs():
    try:
        from longrun.model import context_limits
        return max(0.0, float(context_limits.limitf("offload_keep_days")) * 86400.0)
    except Exception:  # noqa: BLE001
        return None


def prune_offload(session_id=None, keep_files=None, keep_days=None):
    """Bound data/offload/: newest `offload_keep_files` per session, and nothing
    older than `offload_keep_days` (725f250ea9e0). Returns `{ok, removed, bytes, kept}`.

    `session_id` limits the walk to one session (the writer's cheap, exact call);
    with no argument it sweeps every session (the delete-time and manual call).
    """
    kf = keep_files if keep_files is not None else _offload_keep_files()
    kd = (keep_days * 86400.0) if keep_days is not None else _offload_keep_secs()
    roots = ([os.path.join(OFFLOAD_DIR, session_id)] if session_id
             else [os.path.join(OFFLOAD_DIR, d)
                   for d in (os.listdir(OFFLOAD_DIR)
                             if os.path.isdir(OFFLOAD_DIR) else [])])
    now = time.time()
    removed = 0
    freed = 0
    for root in roots:
        try:
            names = [n for n in os.listdir(root)
                     if os.path.isfile(os.path.join(root, n))]
        except OSError:
            continue
        rows = []
        for n in names:
            p = os.path.join(root, n)
            try:
                rows.append((os.path.getmtime(p), p))
            except OSError:
                continue
        rows.sort(reverse=True)                     # newest first
        for i, (mt, p) in enumerate(rows):
            over = (kf is not None and i >= kf)
            stale = (kd is not None and (now - mt) > kd)
            if not (over or stale):
                continue
            try:
                size = os.path.getsize(p)
                os.unlink(p)
                removed += 1
                freed += size
            except OSError:
                pass
        # A session folder that no longer holds a file is not kept as an empty shell.
        try:
            if not os.listdir(root):
                os.rmdir(root)
        except OSError:
            pass
    return {"ok": True, "removed": removed, "bytes": freed,
            "kept_files": kf, "kept_days": kd}


#: The per-session FOLDER stores: each is keyed by a session id, each is written
#: on demand, and before 725f250ea9e0 NONE was swept when its session went away.
#: 95321bd2a517: the stores whose owner (a live `sessions/<sid>.json`) can go away.
#: `offload/` was MISSED — `offload_observation` writes
#: `offload/<sid>/`, the same shape as `sandbox`/`attachments` (measured
#: 2026-12-01: **49 of 88 `offload/<sid>/` had no live session**). A session that
#: disappears WITHOUT the delete path (`purge_offload`) left the folder forever.
SESSION_FOLDER_STORES = ("attachments", "sandbox", "offload")


def sweep_session_folders(days=None, dry_run=False):
    """Move a GONE session's `attachments`/`sandbox`/`offload` folder to trash (725f250ea9e0).

    The same rule as `taskgraph.sweep_orphans` (84e12b42c9ee): an artifact whose owner no
    longer exists is unreachable and must not pile up in the data home. Measured
    2026-11-14 — **151 of 160 `sandbox` folders and 5 of 13 `attachments` folders
    belonged to sessions that no longer existed**. 95321bd2a517 (2026-12-01): `offload/`
    was MISSED from this list — **49 of 88 `offload/<sid>/` had no live session**.

    The grace window is the SAME `graph_orphan_days` the graph sweep uses: one
    number for one rule (an owner-less artifact), so a session that is momentarily
    missing is never swept. Recovery is the ordinary one — the folder moves into
    `data/trash/`, it is not unlinked.
    """
    try:
        from longrun.model import context_limits
        grace = float(days if days is not None
                      else context_limits.limit("graph_orphan_days")) * 86400.0
    except Exception:  # noqa: BLE001 — no readable grace means "do not sweep"
        return {"ok": False, "error": "no grace window"}
    try:
        live = {n[:-5] for n in os.listdir(SESSIONS_DIR) if n.endswith(".json")}
    except OSError:
        return {"ok": False, "error": "no sessions dir"}
    now = time.time()
    removed = []
    for sub in SESSION_FOLDER_STORES:
        root = os.path.join(DATA_DIR, sub)
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for n in names:
            if n in live:
                continue                     # the owner is still here — keep it
            d = os.path.join(root, n)
            try:
                if not os.path.isdir(d) or (now - os.path.getmtime(d)) <= grace:
                    continue
                if dry_run:
                    removed.append(os.path.join(sub, n))
                elif trash_move(d):
                    removed.append(os.path.join(sub, n))
            except OSError:
                pass
    return {"ok": True, "removed": removed, "dry_run": bool(dry_run)}


#: 24c0503f2a78: the per-session FILE stores keyed by a session id, whose owner can go
#: away. NOT the transcript (`sessions/<sid>.json` — the OWNER marker itself) and
#: NOT the run/graph stores (`data/runs`/`data/graphs` are keyed by a RUN id too
#: and are swept by `taskgraph.sweep_orphans`). Each entry is (directory, suffix):
#: the OWNER of a file is its basename minus the suffix.
SESSION_FILE_STORES = (
    (THREADS_DIR, ".json"),                 # threads/<sid>.json — the custom ledger
    (SESSIONS_DIR, ".log"),                 # the lossless history log (round 163)
    (SESSIONS_DIR, ".compactions.jsonl"),   # the compaction-audit ledger (round 165)
    (SESSIONS_DIR, ".reports.jsonl"),       # the work-report ledger (round 164)
    (GOALS_DIR, ".json"),                   # goals/<sid>.json — the goal record (2d08bad6d39f)
    (ROLES_DIR, ".md"),                     # roles/<sid>.md — the per-session ROLE.md (2d08bad6d39f)
    (REMAINS_DIR, ".json"),                 # remains/<sid>.json — the REMAINS-loop round counter (2026-12-29)
)
# NOT swept, deliberately: `costs/<sid>.json` is a HISTORICAL ledger aggregated
# across the whole directory (`tools/promoted/cost.py`), so an old session's row
# still contributes to the total; and `edits/<key>.json` is MIXED-key (a session id
# OR a run id, `tools/tools.py`), so a session-only owner test would wrongly sweep a
# RUN's journal.


def sweep_session_files(days=None, dry_run=False):
    """Move a GONE session's derived per-session FILES to trash (24c0503f2a78).

    The same unreachable-artifact rule as `sweep_session_folders` (725f250ea9e0) and
    `taskgraph.sweep_orphans` (84e12b42c9ee), applied to the per-session FILE stores that
    had NO sweep — the harness swept the per-session FOLDERS and the graphs but
    left these files to accumulate. Measured 2026-12-01: **127 `threads/<sid>.json`
    had no live session** and a probe log sat beside them; each is unreachable (the
    thread ledger is only ever read by `threads.outline(<sid>)` for a LIVE session),
    so it violates this module's own rule that an owner-less artifact "must not pile
    up in the data home". The transcript (`sessions/<sid>.json`) is the OWNER and is
    NEVER swept; a file whose owner is still live is kept. Same grace window
    (`graph_orphan_days`) and same recoverable trash as the folder sweep, so a
    session momentarily missing on disk is never lost.
    """
    try:
        from longrun.model import context_limits
        grace = float(days if days is not None
                      else context_limits.limit("graph_orphan_days")) * 86400.0
    except Exception:  # noqa: BLE001 — no readable grace means "do not sweep"
        return {"ok": False, "error": "no grace window"}
    try:
        live = {n[:-5] for n in os.listdir(SESSIONS_DIR) if n.endswith(".json")}
    except OSError:
        return {"ok": False, "error": "no sessions dir"}
    now = time.time()
    removed = []
    for root, suffix in SESSION_FILE_STORES:
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for n in names:
            if not n.endswith(suffix):
                continue
            owner = n[:-len(suffix)]
            if not owner or owner in live:
                continue                     # the owner is still here — keep it
            f = os.path.join(root, n)
            try:
                if not os.path.isfile(f) or (now - os.path.getmtime(f)) <= grace:
                    continue
                if dry_run:
                    removed.append(os.path.join(os.path.basename(root.rstrip("/")), n))
                elif trash_move(f):
                    removed.append(os.path.join(os.path.basename(root.rstrip("/")), n))
            except OSError:
                pass
    return {"ok": True, "removed": removed, "dry_run": bool(dry_run)}


def purge_offload(session_id):
    """Remove one session's offloaded observations entirely (725f250ea9e0).

    Same rule as `checkpoints.purge_session`: deleting a session must not leave
    its offload folder behind for a later read to find.
    """
    if not session_id:
        return 0
    root = os.path.join(OFFLOAD_DIR, session_id)
    removed = 0
    try:
        for n in os.listdir(root):
            p = os.path.join(root, n)
            try:
                if os.path.isfile(p):
                    os.remove(p)
                    removed += 1
            except OSError:
                pass
        os.rmdir(root)
    except OSError:
        pass
    return removed


def _save_lock(sid):
    """The per-session write lock (09ca5f8f0c75).

    A turn saves its own dict at the end; a handoff/escalation saves an inject
    from a dict it read earlier. Two writers interleaving their read-merge-write
    lost whichever list the other had (a deliverable disappeared from the
    transcript). One short-held lock per session serialises the write; it is an
    RLock because `persist_inject` → `save_session` nests inside a turn's save.
    """
    with _SAVE_GUARD:
        lock = _SAVE_LOCKS.get(sid)
        if lock is None:
            lock = _SAVE_LOCKS[sid] = threading.RLock()
        return lock


def _owns_turn(sid):
    """True when the CALLING thread is this session's turn worker (09ca5f8f0c75).

    The turn holds `core.events.turn_lock(sid)` for its whole life; every other
    writer (a job handoff, an escalation, a REST call) does not. The distinction is
    what makes the merge safe: the turn's list is the authority and may legitimately
    SHRINK (a rewrite, a trim), while a side writer's list is an older copy that
    must never rewind it. The lock's owner answers the question (`events.owns_turn`).
    """
    return owns_turn(sid)


def _adopt_disk_tail(sess, field):
    """Carry the records another writer appended that this copy never saw (09ca5f8f0c75).

    Only the PROVABLE case is merged: the in-memory `field` is a prefix of the
    one on disk, i.e. this writer read an older copy and only ADDED to it, so
    taking the disk list loses nothing. Anything else — a rewritten head, a
    deletion — keeps the in-memory list: there the writer is the authority, and a
    merge would resurrect records removed on purpose.
    """
    try:
        sid = (sess or {}).get("id")
        if not sid:
            return
        mine = sess.get(field) or []
        theirs = (load_session(sid) or {}).get(field) or []
        if len(theirs) <= len(mine):
            return
        if list(mine) != theirs[:len(mine)]:
            return
        sess[field] = list(theirs)
    except Exception:  # noqa: BLE001 — a failed merge must never block a save
        return


def _drop_ctx_older_than_transcript(sess):
    """Drop a `ctx` snapshot that PREDATES the transcript it is being saved with.

    2027-01-01 (arm 3, measured): a turn that RESUMED ACROSS a restart holds its
    session dict in memory, and that dict still carries the snapshot of a transcript
    a wipe already deleted (`at` 18:34 while messages[0].ts is 21:03). Every save of
    that turn wrote the dead number back over a repaired file, so the meter kept
    serving 111840 tokens for a transcript that no longer existed. A snapshot older
    than the newest message of the document being saved is by definition not a
    measurement of it: it dies here, in the ONE write path.
    """
    try:
        ctx = sess.get("ctx")
        if not isinstance(ctx, dict):
            return
        at = float(ctx.get("at") or 0.0)
        if not at:
            return
        newest = 0.0
        seen = 0
        for m in (sess.get("messages") or []):
            if not isinstance(m, dict):
                continue          # a malformed record must not abort the scan
            seen += 1
            try:
                ts = float(m.get("ts") or 0.0)
            except (TypeError, ValueError):
                ts = 0.0
            if ts > newest:
                newest = ts
        # No transcript at all (or one with no timestamp): a snapshot cannot describe
        # what is not there — this is the "empty chat reading >100k" shape itself.
        if not seen:
            sess.pop("ctx", None)
            return
        if newest and at < newest:
            sess.pop("ctx", None)
    except Exception:  # noqa: BLE001 — a meter guard must never block a save
        pass


def save_session(sess, truncate=False):
    """Persist one session, merging records another writer appended (09ca5f8f0c75).

    `truncate=True` is for a DELIBERATE wipe (`clear_session`,
    `reset_stateless_session`): an empty list is indistinguishable from "a side
    writer that never held these records", so the tail adoption must be skipped
    or the wipe is undone on the next save (the 4d496cc30e26 A2 pin was red because of
    exactly that). Every other writer keeps the merge.
    """
    sid = sess.get("id")
    if not valid_sid(sid):
        return  # JAG-230: never write a transcript to a path from an unsafe id
    with deleted_lock:
        if sid in DELETED_SESSIONS:
            return  # JAG-222: the session was deleted — never resurrect it
    # 09ca5f8f0c75: read-merge-write under ONE lock per session. A turn and a handoff hold
    # different snapshots of the same session; with the two interleaved, the last
    # writer won the whole document and the other's list vanished (a coordinator's
    # deliverable disappeared from the transcript while `runs[coord].result` still
    # held it). The merge is a strict-prefix adoption: only records this copy
    # never saw are taken.
    with _save_lock(sid):
        # 86a5c67b3845: a clear during the turn outranks this snapshot. The loop holds the
        # transcript in memory and saves it at the end (and on every tool card), so
        # a snapshot read BEFORE the clear must never write messages/cards/injects
        # again — that is how 130 pre-clear messages came back over a `session.cleared`.
        stamp = float(sess.get("_loaded_at") or 0.0)
        cleared = float(_CLEARED_AT.get(sid) or 0.0)
        stale = bool(sess.get("_stale_after_clear")) or bool(
            stamp and cleared and stamp < cleared)
        if stale:
            # Sticky: every later save from this same in-memory turn is discarded
            # too (the interrupt note, the last cards), until a NEW turn reloads.
            sess["_stale_after_clear"] = True
        # A field the operator changed WHILE this dict was being written (the turn's
        # stale copy) must not come back: re-apply the live value the owner endpoint
        # recorded. No-op for a session nobody changed live.
        adopt_live_choices(sess)
        # 2027-01-01 (arm 3): the in-memory snapshot of a long-lived turn must not be
        # able to write a pre-wipe context number over the transcript it is saving.
        _drop_ctx_older_than_transcript(sess)
        if not truncate:
            if stale:
                sess["messages"] = []
                sess["tool_cards"] = []
                sess["injects"] = []
                # 2027-01-01 (second arm of the stateless-wipe defect, measured in
                # events.db): the aborted turn's snapshot was read BEFORE the clear,
                # so emptying the transcript here is not enough — its `ctx` snapshot
                # and real-token register describe the transcript this save is
                # discarding, and writing them back resurrected 111840 tokens over a
                # session cleared at 21:02:04. The meter dies with the transcript on
                # THIS path too, exactly like the wipe itself.
                forget_meter_state(sid, sess)
            else:
                if not _owns_turn(sid):
                    # A side writer (handoff/escalation) must not rewind the turn's
                    # messages. The turn itself is the authority on its own transcript.
                    _adopt_disk_tail(sess, "messages")
                # These two are append-only by design: even the turn must not drop a
                # record another thread wrote while it was running.
                _adopt_disk_tail(sess, "injects")
                _adopt_disk_tail(sess, "tool_cards")
            # JAG-796: a mid-run steer is a REAL user message; whichever writer saves
            # first must carry it, or the operator's own words vanish from the chat.
            # It is keyed by its own id, so a steer typed AFTER the clear still lands.
            adopt_live_steers(sess)
        # J16.1: the session's LIVE lifecycle parameters ride the document itself, so
        # an interview (sessions.lifecycle / sessions.peek) answers from the session
        # object without reading the transcript. Best-effort: a probe must never
        # block a save.
        try:
            from longrun.memory import lifecycle as _life
            sess["lifecycle"] = _life.snapshot(sid, sess)
        except Exception:  # noqa: BLE001 — a snapshot must never block a save
            pass
        # JAG-431p: carry each TITLED turn group's title/summary onto the message that
        # STARTS it, so the WebUI labels groups by data that rides the transcript (and
        # therefore survives compaction) instead of by an ordinal. Best-effort.
        try:
            threads_mod.sync_chapters(sess)
        except Exception:  # noqa: BLE001
            pass
        p = os.path.join(SESSIONS_DIR, sid + ".json")
        # The snapshot stamp and the stale flag are in-process bookkeeping, never
        # part of the document a reader (or another process) sees.
        write_json(p, {k: v for k, v in sess.items()
                       if k not in ("_loaded_at", "_stale_after_clear")})
    try:
        st = os.stat(p)
        with _SESSION_SUMMARY_LOCK:
            _SESSION_SUMMARY_CACHE[p] = ((st.st_mtime_ns, st.st_size), _session_summary_row(sess))
    except OSError:
        pass


def purge_session_artifacts(sid):
    """JAG-179: delete EVERY per-session artifact, not just the transcript.

    A session owns four files, all keyed by the session id: the transcript
    (`data/sessions/<sid>.json`), its task graph (`data/graphs/<sid>.json`), its
    run metrics (`data/runs/<sid>.json`) and its edit journal
    (`data/edits/<sid>.json`). The delete button only removed the transcript, so
    graphs/runs/edits piled up as orphans (586 graph files for 76 sessions was
    exactly this leak). This also sweeps the `.bak-*` / `.reset-*` backups.
    """
    import glob
    if not valid_sid(sid):
        return []  # JAG-230: a traversal-shaped id must never drive unlink()
    with _LIVE_LOCK:            # a deleted id must not leave live fields behind
        _LIVE.pop(sid, None)
    bases = [os.path.join(SESSIONS_DIR, sid + ".json")]
    # Round 163: the lossless history log is a per-session artifact too, and the
    # glob below only matches `<sid>.json*` — without this row a deleted chat left
    # its `.log` behind.
    _log = history_log_path(sid)
    if _log:
        bases.append(_log)
    # Round 164: the report-audit ledger is a per-session artifact too.
    _rep = report_audit_path(sid)
    if _rep:
        bases.append(_rep)
    # Round 165: so is the compaction-brief ledger.
    _cmp = compaction_audit_path(sid)
    if _cmp:
        bases.append(_cmp)
    # af04ecd940d5: drop the audit-chain head memo for the ledgers just purged, so a
    # recreated ledger starts a FRESH chain (prev "") instead of chaining onto a
    # stale head and failing its own verification with a bogus `link` break.
    # 9369c83dc1dd: the completeness anchor beside each ledger is a per-session artifact
    # too — sweep it, and drop the count memo, so a recreated ledger is complete
    # against its OWN anchor (a stale anchor would read as a false `head-mismatch`).
    for _lp in (_rep, _cmp):
        if _lp:
            _AUDIT_HEAD.pop(_lp, None)
            _AUDIT_COUNT.pop(_lp, None)
            _anch = _audit_head_path(_lp)
            if _anch not in bases:
                bases.append(_anch)
    try:
        bases.append(taskgraph.path(sid))
        # 84e12b42c9ee: a RUN keys its graph by the run id (and records the session inside),
        # so `<sid>.json` is not the only file this session owns. Without this the
        # run graphs outlived their chat: 198 of 248 graph files had no session and
        # 589 nodes lived only there.
        for _p in taskgraph.files_for_session(sid):
            if _p not in bases:
                bases.append(_p)
    except Exception:  # noqa: BLE001
        pass
    try:
        bases.append(threads_mod.path_for(sid))   # JAG-431j: the thread ledger
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.model import runmetrics
        bases.append(runmetrics.path(sid))
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.tools import edits
        bases.append(edits.key_file(sid))
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.orchestrate import roles as roles_mod
        bases.append(roles_mod.path_for(sid))   # JAG-314: the per-session ROLE.md
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.util import session_inbox
        bases.append(session_inbox.path_for(sid))   # orchestrator W0: the typed inbox ledger
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.memory import checkpoints
        checkpoints.purge_session(sid)          # JAG-413: drop session checkpoints
    except Exception:  # noqa: BLE001
        pass
    try:
        purge_offload(sid)                      # 725f250ea9e0: and its offloaded observations
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.model import costs
        bases.append(costs.path(sid))          # JAG-462: the per-session cost ledger
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.agent import session_jobs
        bases.append(session_jobs.path_for(sid))  # JAG-533/SJ: the Session Job ledger
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.agent import subagent as subagent_mod
        # JAG-533/SJ: the durable subagent records of this session (every SJ subjob
        # wrote one). Without this a session's children outlive the chat.
        subagent_mod.purge_parent(sid)
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.plan import goal as goal_mod
        # G-1: the durable goal record (`data/goals/<sid>.json`). Added after this
        # cascade was written, so it was the one per-session file a delete left
        # behind: the file stayed on disk AND `GET /api/goal?session=<sid>` kept
        # answering for a session that no longer existed.
        bases.append(goal_mod.path(sid))
    except Exception:  # noqa: BLE001
        pass
    removed = []
    for base in bases:
        for f in glob.glob(glob.escape(base) + "*"):
            if f.endswith(".tmp"):
                continue
            if trash_move(f):          # JAG-455: recoverable, not unlinked
                removed.append(os.path.basename(f))
    # 725f250ea9e0: the two per-session FOLDERS the cascade never touched. Measured
    # 2026-11-14: `data/attachments` 67 MB and `data/sandbox` 69 MB, both keyed by
    # session id and neither removed by a delete — the same leak JAG-179 closed for
    # the per-session FILES. Moved to trash (recoverable), exact path only: no glob,
    # so two sessions sharing a prefix can never take each other's folder.
    for _sub in ("attachments", "sandbox"):
        _d = os.path.join(DATA_DIR, _sub, sid)
        try:
            if os.path.isdir(_d) and trash_move(_d):
                removed.append(os.path.join(_sub, sid))
        except Exception:  # noqa: BLE001
            pass
    prune_trash()
    return removed


def forget_session_state(sid):
    """JAG-302: drop the IN-MEMORY per-session entries on delete.

    JAG-179 purged the per-session FILES; the runtime maps keyed by session id
    (ctx-cache, turn lock, steer inbox) were never pruned, so they grew without
    bound across create/chat/delete cycles. The abort flag is only cleared when
    no turn is live — a running turn must still see it to stop.
    """
    forget_real_tokens(sid)
    # 2026-11-16: a deleted/cleared session must not keep the saturation computed for
    # the transcript that no longer exists (it can be recomputed on demand).
    with _CTX_BACKFILL_LOCK:
        _CTX_BACKFILL.pop(sid, None)
        _CTX_BACKFILL_TRIED.pop(sid, None)
    # JAG-796/JAG-302: steering owns both of its stores; one call drops the
    # in-memory inbox AND the durable log (no cross-module lock held here).
    forget_steers(sid)
    # JAG-431r4: ALWAYS drop the in-memory registration. The DELETE path pushes an
    # abort FIRST (JAG-222), so a live worker still stops — but leaving the
    # registration behind when it was `active` leaked the entry (the exact JAG-302
    # runtime leak this function exists to prevent). The abort flag is the ONLY thing
    # kept while a turn is live. `events` owns `_ACTIVE_CHAT` / `_TURN_LOCKS`, so it
    # performs the mutation under its own locks (S1: no cross-module private write).
    active = forget_session_runtime(sid)
    if not active:
        clear_abort(sid)
    # JAG-431r4: also prune the agent module's per-session maps (JAG-302 missed them),
    # best-effort via a lazy import to avoid a circular import at module load.
    try:
        from longrun.agent import agent as _agent_mod
        for _m in ("_OFFLOAD_SEQ", "_REFLECT_LATEST"):
            _d = getattr(_agent_mod, _m, None)
            if isinstance(_d, dict):
                _d.pop(sid, None)
    except Exception:  # noqa: BLE001
        pass


def clear_session(sid, from_turn=False):
    """JAG-321: TRULY wipe a session's transcript — messages AND the side stores.

    The transcript the WebUI rebuilds on reload (`loadHistory`) is the merge of
    `messages` + `tool_cards` + `injects`. The `/clear` endpoint used to reset
    only `messages`, so the persisted tool cards and the harness entries
    (nudge / pivot / final / retry) came straight back — a "reset" left the chat
    visibly un-cleared. Wipe all three. Returns the session dict, or None when
    the id does not exist.

    `from_turn=True` is the session's OWN running turn asking to be cleared
    (`sessions.reset` with the caller as target, d0362808ddb2): that turn is blocked
    waiting for this very call, and a batch item runs on a pool worker, so a
    blocking `_turn_lock` acquire deadlocks it (measured 2026-11-15 18:38: the
    turn never got its `tool.result`). The tombstone armed below plus the
    per-session save lock keep the write safe without the turn lock.
    """
    if not valid_sid(sid):
        return None
    push_abort(sid, "session_clear")
    if from_turn:
        return _clear_now(sid)
    with turn_lock(sid):
        return _clear_now(sid)


def forget_meter_state(sid, sess=None):
    """Drop every context-meter reading that describes a transcript being replaced.

    ONE owner for the meter half of a transcript wipe (2027-01-01, operator: "more
    than 100k context" on an EMPTY chat): the persisted turn-end snapshot
    `sess["ctx"]`, the in-memory rail snapshot (`_CTX_BACKFILL*`) and the router's
    real-token register. `/api/context` falls back to `sess["ctx"]` whenever the
    real register is empty (a fresh process), so a snapshot that outlives the
    transcript it describes becomes the numerator of the one that replaced it.
    """
    # 2026-12-19 (operator): a cleared session must show an EMPTY context ring, not the
    # last turn's snapshot — the rail kept 24%/40%/46% for transcripts that no longer
    # exist until the operator opened each chat. The snapshot describes a transcript
    # the wipe just deleted, so it goes WITH the transcript; the rail's backfill
    # re-measures the empty transcript and the row honestly carries None until it lands.
    if isinstance(sess, dict):
        sess.pop("ctx", None)
    if not sid:
        return sess
    # the in-memory backfill for this sid measured the PRE-wipe transcript: without
    # this a queued backfill could resurrect the old number.
    forget_ctx(sid)
    forget_real_tokens(sid)
    return sess


def wipe_transcript(sid, sess=None):
    """THE wipe body: empty a session's transcript and everything derived from it.

    `_clear_now` (clear_session) and the architect's stateless reset both route
    through this ONE body. The stateless reset used to hand-roll its own field
    list, so every field added here afterwards was silently forgotten there — the
    context meter state survived a stateless wipe and served the deleted
    transcript's 111840 tokens as the numerator of an empty chat (2027-01-01).
    """
    if not isinstance(sess, dict):
        sess = load_session(sid)
    if not isinstance(sess, dict):
        return None
    # the document being wiped owns the meter key: a caller that handed a
    # different session's dict must not clear the OTHER session's snapshot.
    sid = str(sess.get("id") or sid or "")
    sess["messages"] = []
    sess["tool_cards"] = []
    sess["injects"] = []
    # 2026-12-21 (autodebug 20261219-1545, the clear-side half): a wiped session
    # carries NO liveness into the next boot. The `interrupted` stamp described
    # the transcript this wipe just deleted; left in the document it re-enters
    # restart-recovery's orphan scan as if a turn had died mid-flight.
    sess.pop("interrupted", None)
    # 2027-01-02 (measured live, session architect): the DISPLAY cutoff is
    # transcript-derived state too. `ui_from` (2027-01-01, the graphical
    # thread hide) survived this wipe at 546 while the new transcript had
    # 112 messages, so /api/history rendered NOTHING of the new thread —
    # the operator watched a chat that "reset itself", showing only the
    # live tail of the running turn. The cutoff dies with its transcript,
    # like the meter below: a field that describes the transcript is
    # enrolled in the wipe the day it is born, or it lies about the next
    # one (pin edf05cde9c8d).
    sess.pop("ui_from", None)
    forget_meter_state(sid, sess)
    return sess


def _clear_now(sid):
    """The wipe itself; the caller owns the serialisation (see `clear_session`)."""
    sess = wipe_transcript(sid)
    if not sess:
        return None
    # 86a5c67b3845: arm the tombstone BEFORE writing, so every snapshot this process
    # already handed out (the running turn's copy) is stale from here on.
    _CLEARED_AT[sid] = time.time()
    save_session(sess, truncate=True)
    try:
        taskgraph.reset(sid)
    except Exception:  # noqa: BLE001 — a missing graph must not block the clear
        pass
    threads_mod.clear(sid)   # JAG-431j: the thread ledger describes this session
    # 2026-11-20: a clear is a NEW cognition, so the in-chat subagent work dies
    # with the transcript it belonged to — the same rule DELETE applies. Without
    # this the model kept reading an SJ ledger from before the reset and the next
    # batch minted SJ2 above stale results (bbb60525ec48 D).
    try:
        from longrun.agent import session_jobs as _sj_mod
        _sj_mod.delete(sid)
    except Exception:  # noqa: BLE001 — a missing ledger must not block a clear
        pass
    try:
        from longrun.agent import subagent as _subagent_mod
        _subagent_mod.purge_parent(sid)
    except Exception:  # noqa: BLE001 — durable children must not outlive the chat
        pass
    # 2026-12-21 (autodebug 20261219-1545, the clear-side half): drop the
    # session's liveness registrations — the inflight record and the durable
    # turn checkpoint — the same pair orchestrate/jobs.py drops when a job's
    # session ends. The 2026-12-19 incident was a liveness mark that survived
    # `session.cleared`: restart-recovery resumed an idle, cleared session and
    # injected a phantom interruption notice. Best-effort, like every wipe
    # above: a missing registry must not block the clear.
    try:
        from longrun.core import inflight as _inflight_mod
        _inflight_mod.end(sid)
    except Exception:  # noqa: BLE001 — bookkeeping must not block the clear
        pass
    try:
        from longrun.core import turnstate as _turnstate_mod
        _turnstate_mod.drop(sid)
    except Exception:  # noqa: BLE001 — bookkeeping must not block the clear
        pass
    forget_session_state(sid)
    publish("session.cleared", session=sid)
    return sess


def _rel_time(ts):
    """JAG-113: short relative label ('now', '3 min', '15 h', '2 d') for a timestamp.

    English-only (repo rule): this string rides the session-list badge, so 'ora'/'g'
    (Italian) were user-visible artifact strings.
    """
    try:
        d = max(0.0, time.time() - float(ts))
    except (TypeError, ValueError):
        return ""
    if d < 60:
        return "now"
    if d < 3600:
        return "%d min" % int(d // 60)
    if d < 86400:
        return "%d h" % int(d // 3600)
    return "%d d" % int(d // 86400)


_SESSION_SUMMARY_CACHE = {}   # path -> ((mtime_ns, size), summary_dict)
_SESSION_SUMMARY_LOCK = threading.Lock()
# 2026-12-26 (scale mandate): the cache above is per-process, so a restart
# re-parsed EVERY transcript. Now PERSISTED as a metadata index (path ->
# {stamp, row}): unchanged files serve from it, changed ones re-parse once.
_SESSION_INDEX_PATH = os.path.join(DATA_DIR, "sessions_index.json")
_SESSION_INDEX = None          # path -> {"stamp": [ns, size], "row": dict|None}
_SESSION_INDEX_LOCK = threading.Lock()
_SESSION_INDEX_DIRTY = 0
_SESSION_INDEX_PERSISTED_AT = 0.0
_SESSION_INDEX_PERSIST_MIN_GAP = 10.0
_SESSION_INDEX_PERSIST_BATCH = 256


def _session_index_load():
    global _SESSION_INDEX
    with _SESSION_INDEX_LOCK:
        if _SESSION_INDEX is not None:
            return _SESSION_INDEX
        data = read_json(_SESSION_INDEX_PATH, None)
        _SESSION_INDEX = data if isinstance(data, dict) else {}
        return _SESSION_INDEX


def _session_index_get(path, stamp):  # (hit, row) for THIS file version only
    ent = _session_index_load().get(path)
    if not isinstance(ent, dict):
        return False, None
    st = ent.get("stamp") or []
    if len(st) == 2 and (st[0], st[1]) == stamp:
        return True, ent.get("row")
    return False, None


def _session_index_put(path, stamp, row):
    global _SESSION_INDEX_DIRTY
    idx = _session_index_load()
    with _SESSION_INDEX_LOCK:
        idx[path] = {"stamp": [stamp[0], stamp[1]], "row": row}
        _SESSION_INDEX_DIRTY += 1
    # NO persist here: per-batch persists rewrote the whole index hundreds
    # of times in a bulk build (195 s at 100k). Written once per list (prune).


def _session_index_persist_maybe(force=False):
    """Write the index out, debounced (batch or time gap, whichever first)."""
    global _SESSION_INDEX_DIRTY, _SESSION_INDEX_PERSISTED_AT
    now = time.time()
    with _SESSION_INDEX_LOCK:
        if not _SESSION_INDEX_DIRTY:
            return
        if (not force and _SESSION_INDEX_DIRTY < _SESSION_INDEX_PERSIST_BATCH
                and now - _SESSION_INDEX_PERSISTED_AT
                < _SESSION_INDEX_PERSIST_MIN_GAP):
            return
        snapshot = dict(_SESSION_INDEX or {})
        _SESSION_INDEX_DIRTY = 0
        _SESSION_INDEX_PERSISTED_AT = now
    try:
        write_json(_SESSION_INDEX_PATH, snapshot)
    except Exception:  # noqa: BLE001 — the index is a cache; a lost write is fine
        pass

def _session_index_prune(seen_paths):  # drop entries whose file is gone
    global _SESSION_INDEX_DIRTY
    idx = _session_index_load()
    with _SESSION_INDEX_LOCK:
        for k in list(idx):
            if k not in seen_paths:
                idx.pop(k, None)
                _SESSION_INDEX_DIRTY += 1
    _session_index_persist_maybe()

# 2026-11-16 (operator): a session that ran BEFORE the turn started recording
# `sess["ctx"]` has no saturation. One background pass fills it from the same
# assembler the Context panel uses (`context_usage`), cached IN MEMORY only — never
# written to the session document (that would be a second truth) and never on the
# request path (the first build costs seconds: it warms the model weights).
_CTX_BACKFILL = {}            # sid -> {"pct","tokens_used","budget_tokens","stamp"}
_CTX_BACKFILL_TRIED = {}      # sid -> the file stamp requested last
_CTX_BACKFILL_LOCK = threading.Lock()
_CTX_BACKFILL_Q = None        # queue.Queue, created with the single worker
_CTX_BACKFILL_WORKER = None   # the thread handle, joined at interpreter exit
# 2026-12-26 (scale mandate): a list used to enqueue a context assembly for
# EVERY stale session at once (the whole store behind one worker after a
# restart). Now at most this many per list; later polls take the next slice.
_CTX_BACKFILL_PER_LIST = 8
_CTX_BACKFILL_STOP = None     # threading.Event set by that hook


def _ctx_backfill_loop(stop):
    """ONE daemon worker: the queue keeps the cost off every request thread."""
    from longrun.core import httpapi   # lazy: memory must not import core at load
    import queue
    while not stop.is_set():
        try:
            sid, stamp = _CTX_BACKFILL_Q.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            u = httpapi.context_usage(sid)
            if u.get("available"):
                with _CTX_BACKFILL_LOCK:
                    _CTX_BACKFILL[sid] = {"pct": u.get("pct"),
                                          "tokens_used": u.get("tokens_used"),
                                          "budget_tokens": u.get("budget_tokens"),
                                          "stamp": stamp}
        except Exception:  # noqa: BLE001 — a meter must never kill the worker
            pass


def _ctx_backfill_shutdown():
    """Stop and JOIN the worker before the interpreter finalises (2026-11-18).

    A daemon thread still alive at finalisation takes the process down with
    SIGSEGV (measured: b542b6dd429c/66fe636d3976/444bb7a6adec/7d8fbb21d497/7a8c59b492a1/6cd274236971/dd480e9b20bb, 7 of the 843 tests of
    the 15:13 full run, each passing alone). This is the same failure class the
    providers warm-up fixed for its own threads; the join runs BEFORE the .so
    files are unloaded, and `daemon=True` keeps a hung worker from blocking exit.
    """
    with _CTX_BACKFILL_LOCK:
        worker, stop = _CTX_BACKFILL_WORKER, _CTX_BACKFILL_STOP
    if stop is not None:
        stop.set()
    if worker is not None:
        try:
            worker.join(timeout=5.0)
        except Exception:  # noqa: BLE001 — shutdown must never raise
            pass


atexit.register(_ctx_backfill_shutdown)


def _ctx_backfill_request(sid, stamp=None):
    """Ask for one session's saturations, once per file version.

    The value is recomputed whenever the transcript changes (a turn, a
    compaction, a model change all rewrite the file), so the rail and the
    selected chat read the SAME snapshot instead of a persisted turn-end number
    that a later compaction made stale.
    """
    global _CTX_BACKFILL_Q, _CTX_BACKFILL_WORKER, _CTX_BACKFILL_STOP
    with _CTX_BACKFILL_LOCK:
        if _CTX_BACKFILL_TRIED.get(sid) == stamp:
            return
        _CTX_BACKFILL_TRIED[sid] = stamp
        if _CTX_BACKFILL_Q is None:
            import queue
            _CTX_BACKFILL_Q = queue.Queue()
            _CTX_BACKFILL_STOP = threading.Event()
            _CTX_BACKFILL_WORKER = threading.Thread(
                target=_ctx_backfill_loop, args=(_CTX_BACKFILL_STOP,),
                daemon=True, name="ctx-backfill")
            _CTX_BACKFILL_WORKER.start()
        _CTX_BACKFILL_Q.put((sid, stamp))


def session_stamp(sid):
    """The (mtime_ns, size) version of a session transcript, or None.

    The SAME tuple `list_sessions` compares a cached saturation against. Read it BEFORE
    a measurement is computed: a transcript write that lands while we measure must
    INVALIDATE the reading (stored stamp older than the file ⇒ the row recomputes)
    instead of letting an old number wear a new file version.
    """
    if not sid or not valid_sid(sid):
        return None
    try:
        st = os.stat(os.path.join(SESSIONS_DIR, str(sid) + ".json"))
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def remember_ctx(sid, reading, stamp=None):
    """Record a live `/api/context` reading as this session's rail snapshot.

    2026-12-08 (operator: *"leaving the session changes the value, why?"*): the composer
    ring read `/api/context` LIVE while the rail row re-used its last BACKFILL — the same
    function computed at two different times, so the left panel changed number the moment
    focus left the chat. A live read is now the row's snapshot for THAT file version, so
    the rail row and the composer ring agree; a later transcript write invalidates it and
    the backfill recomputes (the stamp check in `list_sessions` still owns freshness).
    """
    if not sid or not isinstance(reading, dict) or not reading.get("available"):
        return
    if stamp is None:
        stamp = session_stamp(sid)
    if not stamp:
        return
    with _CTX_BACKFILL_LOCK:
        _CTX_BACKFILL[sid] = {"pct": reading.get("pct"),
                              "tokens_used": reading.get("tokens_used"),
                              "budget_tokens": reading.get("budget_tokens"),
                              "stamp": stamp}
        _CTX_BACKFILL_TRIED[sid] = stamp


def forget_ctx(sid):
    """Drop a session's rail snapshot so the next list recomputes it.

    2026-12-10 (operator: a compacted session kept showing its pre-compaction
    saturation — e.g. 66% for a transcript compacted to ~2% — until the session
    was clicked): `compact_session` shrinks the transcript but left both the
    persisted `sess["ctx"]` and this in-memory snapshot at the old number, so
    every rail row served the lie — worst after a restart, when this dict is
    empty and the row falls back to the stale file value. Forgetting forces the
    honest path: no number until the backfill measures the new transcript.
    """
    if not sid:
        return
    with _CTX_BACKFILL_LOCK:
        _CTX_BACKFILL.pop(sid, None)
        _CTX_BACKFILL_TRIED.pop(sid, None)



def _LIVE_ROW(sid):
    """The row's live {status, end} (see lifecycle.live_row); None when unavailable."""
    try:
        from longrun.memory import lifecycle as _life
        return _life.live_row(sid)
    except Exception:  # noqa: BLE001 — a list row must never break on a probe
        return None


def awaiting_decision_of(messages):
    """The pending `human.ask` a session is parked on, or None.

    A turn that ends on `human.ask` persists its final assistant message with
    the HITL payload flattened onto it (`hitl`, `question`, `options`, `ts`).
    While that message is the LAST one, the session is waiting on the
    operator's decision — a state that used to be invisible: the turn is
    closed, `/api/chat/live` is empty and the session list said only "idle",
    so a parked session read as switched off (live 2026-12-19:
    muse-mcp-marketplace-test sat on an operator grant request nobody saw).
    Any later message — the operator's answer first — un-parks it.
    """
    if not messages:
        return None
    last = messages[-1]
    if (not isinstance(last, dict) or last.get("role") != "assistant"
            or not last.get("hitl")):
        return None
    return {"question": str(last.get("question") or ""),
            "options": list(last.get("options") or []),
            "since": last.get("ts") or 0}


def _session_model(s, ctx):
    """The model this session answers on, from the session record itself.

    ONE derivation for every surface that names a session's model (the
    `/api/sessions` row, the rail, the composer dropdown): an explicit
    session pin (`s["model"]`, written by the single writer
    `set_session_model`) wins; else the runtime snapshot the last completed
    turn recorded in `ctx` — that snapshot is the ONLY record of the model a
    CLI/API caller supplied per-turn, because an explicit chat model is not
    a pin (measured live 2026-12-21: the `muse-ab-nano-*` sessions answered
    on Mistral 5 Nano with no top-level `model`, and the list served None,
    so the dropdown fell through to the browser-saved model). A dynamic
    pin (`@chat`) names no model, so it falls through to the runtime
    snapshot. A per-call fallback is NOT a session model: it lives in the
    run events (`model.fallback`) and never lands here.
    """
    pin = str(s.get("model") or "").strip()
    if pin and pin != "@chat":
        return pin
    runtime = str((ctx or {}).get("model") or "").strip()
    return runtime or pin or None


def _session_harness(s, ctx):
    """The external-harness provider name serving this session, else "".

    Derived from the session's answering model (`_session_model`): picking a
    `kind: harness` provider (Claude Code, Codex) IS the wiring now, so there is
    no second stored field to drift. The name is what the rail chips as
    `HARNESS:<name>`.
    """
    ref = _session_model(s, ctx)
    if not ref:
        return ""
    try:
        from longrun.model import providers as providers_mod
        p = providers_mod.harness_provider(ref)
        return (p.get("name") or p.get("id")) if p else ""
    except Exception:  # noqa: BLE001 — a rail label must never fail a list
        return ""


def _session_summary_row(s):
    if not isinstance(s, dict) or not s.get("id"):
        return None
    msgs = s.get("messages", [])
    stamps = [s.get("created") or 0]
    if msgs:
        stamps.append(msgs[-1].get("ts") or 0)
    cards = s.get("tool_cards") or []
    if cards:
        stamps.append(cards[-1].get("ts") or 0)
    upd = max(stamps)
    # 2026-11-16 (operator): "each chat context status shall be visible in the sessions
    # webui even if not the active one". The turn records what the router really sent on
    # its last request (`sess["ctx"]`), so every row carries its own saturation; None —
    # never a fabricated 0 — when the session has not run yet.
    # 2026-12-10 (operator: a compacted session showed 66% for a transcript that
    # measured 2% until clicked): a turn-end snapshot written BEFORE a later
    # compaction describes a transcript that no longer exists. The compaction
    # record carries its own `ts`, so a snapshot older than it is dropped HERE —
    # the single choke point every row passes through — and the row honestly
    # carries None (the rail's hidden placeholder) until the backfill measures
    # the new transcript. This also heals files compacted by older code, whose
    # stale `ctx` was never cleared at compaction time.
    ctx = s.get("ctx") if isinstance(s.get("ctx"), dict) else {}
    try:
        _cmp = s.get("compaction") if isinstance(s.get("compaction"), dict) else {}
        _cmp_ts = float(_cmp.get("ts") or 0)
        _ctx_at = float((ctx or {}).get("at") or 0)
        if ctx and _cmp_ts and (not _ctx_at or _cmp_ts > _ctx_at):
            ctx = {}
    except (TypeError, ValueError):
        pass
    return {
        "id": s["id"],
        "title": s.get("title", ""),
        "created": s.get("created"),
        "updated": upd,
        "messages": len(msgs),
        "workspace": s.get("workspace"),
        # The session's ANSWERING model (pin, else the runtime snapshot in
        # `ctx`) — never the pin alone: a CLI/API session launched with an
        # explicit per-turn model has no pin, and serving None here made the
        # WebUI dropdown invent a model from the browser's saved choice.
        "model": _session_model(s, ctx),
        # Metaharness paperclip: the external-harness provider NAME when the
        # session's model IS a `kind: harness` provider (Claude Code, Codex),
        # derived from the model so there is no second stored truth. "" = an
        # ordinary LLM session.
        "harness": _session_harness(s, ctx),
        "ctx_pct": ctx.get("pct"),
        "ctx_tokens": ctx.get("tokens_used"),
        "ctx_budget": ctx.get("budget_tokens"),
        "system": bool(s.get("system")),
        "undeletable": bool(s.get("undeletable")),
        "stateless": bool(s.get("stateless")),
        # 2026-11-16: TRI-state. True/False = the operator's explicit grant/revoke;
        # None = "no decision" — the effective value (a top org leader is granted by
        # default) is resolved once per list in `list_sessions`.
        "allow_architect": (s.get("allow_architect")
                            if isinstance(s.get("allow_architect"), bool) else None),
        # 2026-12-19: a session parked on a `human.ask` must SAY so in the
        # list — derived from the transcript tail by `awaiting_decision_of`,
        # None when the last message is anything else.
        "awaiting_decision": awaiting_decision_of(msgs),
        # J16.1: the lifecycle snapshot STAMPED on the document (status + how the
        # last turn ended). `list_sessions` overrides it with the live value, which
        # is why this cached row may only carry the stamped copy.
        "lifecycle": ({"status": (s.get("lifecycle") or {}).get("status"),
                       "end": (s.get("lifecycle") or {}).get("end")}
                      if isinstance(s.get("lifecycle"), dict) else None),
    }


def list_sessions():
    """JAG-113: sessions ordered by LAST USE (not creation), with an age label.

    JAG-323: each row carries a live ``running`` flag (from `_ACTIVE_CHAT`, the
    registry of turns in flight). Before, the main app's session list had NO such
    field, so a turn started HEADLESS — a job/routine turn on a session this
    browser did not open — was invisible: the session looked idle while a model
    burned GPU/tokens ("phantom run"). The flag is authoritative: every turn,
    whoever started it, registers in `_ACTIVE_CHAT` for its whole duration.
    """
    _active = active_sessions()
    out = []
    seen_paths = set()
    _bf_budget = _CTX_BACKFILL_PER_LIST
    try:
        for entry in sorted(os.scandir(SESSIONS_DIR), key=lambda e: e.name):
            if not entry.name.endswith(".json"):
                continue
            p = entry.path
            seen_paths.add(p)
            try:
                st = entry.stat()
                stamp = (st.st_mtime_ns, st.st_size)
            except OSError:
                continue
            with _SESSION_SUMMARY_LOCK:
                cached = _SESSION_SUMMARY_CACHE.get(p)
            if cached and cached[0] == stamp:
                row = cached[1]
            else:
                _idx_hit, row = _session_index_get(p, stamp)
                if not _idx_hit:
                    s = read_json(p, None)
                    # JAG-533/SJ: a JSON in this directory that is NOT a session (a
                    # stray per-session ledger, a partial write, a hand-placed file)
                    # must never take the endpoint down. ONE file without "id" here
                    # raised KeyError and /api/sessions answered an EMPTY response,
                    # so the WebUI showed "Sessions unavailable" (live, 2026-10-22).
                    row = _session_summary_row(s)
                    _session_index_put(p, stamp, row)
                with _SESSION_SUMMARY_LOCK:
                    _SESSION_SUMMARY_CACHE[p] = (stamp, row)
            if not row:
                continue
            # A RUNNING turn's router number is fresher than the one it persisted at its
            # last end, so the rail follows the live request WHILE the turn works. Once
            # the turn ends the persisted snapshot is the truth again: `_REAL_PROMPT_TOKENS`
            # survives the turn, and using it forever mixed the live token count with an
            # older budget (rail % disagreed with the selected chat's meter).
            _live = real_prompt_tokens(row["id"])
            if _live and row.get("ctx_budget") and row["id"] in _active:
                try:
                    _lp = round(int(_live) / int(row["ctx_budget"]) * 100, 1)
                    row = {**row, "ctx_tokens": int(_live), "ctx_pct": _lp}
                except (TypeError, ValueError, ZeroDivisionError):
                    pass
            elif row["id"] not in _active:
                # ONE snapshot per session: the same `context_usage` the selected chat
                # reads, recomputed when the transcript's file version changes. The
                # row's persisted turn-end number rides along until that refresh
                # lands — EXCEPT when a compaction ran after it was written (the
                # row builder already dropped that stale snapshot, see
                # `_session_summary_row`): then the row carries NO number and the
                # rail renders its hidden placeholder instead of the lie.
                with _CTX_BACKFILL_LOCK:
                    _bf = _CTX_BACKFILL.get(row["id"])
                if _bf and (not _bf.get("stamp") or _bf.get("stamp") == stamp):
                    row = {**row, "ctx_pct": _bf.get("pct"),
                           "ctx_tokens": _bf.get("tokens_used"),
                           "ctx_budget": _bf.get("budget_tokens")}
                elif _bf_budget > 0:
                    _bf_budget -= 1
                    _ctx_backfill_request(row["id"], stamp)
            upd = row["updated"]
            out.append({
                **row,
                # JAG-933: the ABSOLUTE path of the transcript this row stands for.
                # The operator hands it to another agent ("read the chat in this
                # file") or pastes it into an editor/shell, so it must be the real
                # file on this host — never a path the browser rebuilt from a
                # guessed data home. It rides the ROW, not the document: `path`
                # added to the session dict itself would be persisted by
                # `save_session` and leak into every transcript on disk.
                "path": os.path.abspath(p),
                "age": _rel_time(upd),
                "running": row["id"] in _active,
                # J16.1: the LIVE status + end identifier, computed per listing.
                # The row above is CACHED by file mtime, and a turn records its
                # ledger row AFTER the last save — so a value baked into the cache
                # reported the PREVIOUS turn (measured: a `budget` end read `idle`).
                "lifecycle": (_LIVE_ROW(row["id"]) or row.get("lifecycle")),
            })
        with _SESSION_SUMMARY_LOCK:
            for k in list(_SESSION_SUMMARY_CACHE):
                if k not in seen_paths:
                    _SESSION_SUMMARY_CACHE.pop(k, None)
        _session_index_prune(seen_paths)
    except FileNotFoundError:
        pass
    # 2026-11-16 (operator): Teamorg/Architect is granted by DEFAULT to a team's top
    # leader and can be revoked. The explicit bool on the record wins; only the rows
    # with no decision consult the org chart, and that is read ONCE for the list.
    try:
        from longrun.agent.architect import effective_access_map
        eff = effective_access_map(out)
        for r in out:
            if r.get("id") in eff:
                r["allow_architect"] = bool(eff[r["id"]])
    except Exception:  # noqa: BLE001 — the rail must render even if the org is unreadable
        for r in out:
            r["allow_architect"] = bool(r.get("allow_architect"))
    return sorted(out, key=lambda s: s.get("updated") or 0, reverse=True)


def ensure_agent(sess):
    """EV-30: a session IS an agent, so it is born with an `A<n>` id.

    The old contract handed a session a `J<n>` sequence from a MONOTONIC counter
    (`ensure_job` + `.jobseq`) and only *designated* it as an agent later; the rail
    then showed `J219` for a chat and `A8` for a team member. That contradicted
    both the object model ("Agent = a session, id AX") and the operator rule
    "IDs reset after resets/deletes — agent numbers, todos, jobs, every object".

    The registry owns the number now, so it retracts on delete like every other id
    (`fswrite.retract`). `kind="session"` keeps the record out of the org chart
    while leaving it in `REGISTRY.list()`, which is what the WebUI reads to badge
    the session. Returns True when the record was created.
    """
    sid = str((sess or {}).get("id") or "")
    if not sid:
        return False
    try:
        from longrun.agent import agents as agents_mod
    except Exception:  # noqa: BLE001 — a session must exist even if the registry is broken
        return False
    reg = agents_mod.REGISTRY
    if reg.get(sid):
        return False
    title = str(sess.get("title") or "").strip()[:80]
    res = reg.designate(sid, name=title or None, kind="session")
    if not res.get("ok"):
        # A title that collides with another agent's name must not block the id.
        res = reg.designate(sid, kind="session")
    return bool(res.get("ok"))


def ensure_session_workspace(sess, workspace=None):
    """JAG-117: every session is linked to a folder.

    Precedence: the explicit `workspace` argument, else the session's existing
    folder, else the global default. Returns True when it changed `sess`.
    """
    try:
        from longrun.memory import rules as rules_mod
        want = rules_mod.check_dir(workspace) or sess.get("workspace") or rules_mod.get_workspace()
    except Exception:  # noqa: BLE001 — never break session loading
        want = workspace or sess.get("workspace") or REPO
    if want and sess.get("workspace") != want:
        sess["workspace"] = want
        return True
    return False


def backfill_session_workspaces():
    """JAG-117: pin a folder on any stored session that has none yet."""
    n = 0
    try:
        for fn in sorted(os.listdir(SESSIONS_DIR)):
            if not fn.endswith(".json"):
                continue
            s = read_json(os.path.join(SESSIONS_DIR, fn), None)
            if s and ensure_session_workspace(s):
                save_session(s)
                n += 1
    except FileNotFoundError:
        pass
    return n


def backfill_agents():
    """EV-30: give every stored session its `A<n>`, in creation order.

    One-shot migration for sessions created under the old `J<n>` contract. Also
    retires the monotonic counter file: nothing reads it any more, and leaving it
    behind would keep a number the registry can now reuse.
    """
    n = 0
    try:
        names = [f for f in sorted(os.listdir(SESSIONS_DIR)) if f.endswith(".json")]
    except FileNotFoundError:
        return 0
    rows = [s for s in (read_json(os.path.join(SESSIONS_DIR, f), None) for f in names) if s]

    def _age(x):
        try:
            return float(x.get("created") or 0)
        except (TypeError, ValueError):
            return 0.0

    for s in sorted(rows, key=_age):
        if ensure_agent(s):
            n += 1
        if "job" in s:
            # EV-30: the old J<n> is not migrated as a second label — the agent id
            # is the session's identity now, and a stale `job` would be a second truth.
            s.pop("job", None)
            save_session(s)
    try:
        if os.path.isfile(JOBSEQ_FILE):
            os.remove(JOBSEQ_FILE)   # EV-30: the monotonic session counter is gone
    except OSError:
        pass
    return n


def set_session_model(sid, model):
    """JAG-309: the single writer for a session's model AND its agent's model.

    An agent IS a session (agents.py: agent["session"] == sid), yet two
    independent writers let the two diverge: Orbit set only `agent["model"]`
    (which jobs read) while the composer set only `session["model"]` (which
    interactive chat reads). A3 showed a local model in Orbit but
    `deepseek-reasoner` in the composer. Unify them here: one model per entity,
    served by BOTH surfaces. `""` clears the choice; `None` leaves it untouched
    is NOT the contract here — this is an explicit write, so `""` clears.
    """
    sid = str(sid or "").strip()
    if not sid:
        return None
    ref = str(model or "")[:120]
    sess = load_session(sid)
    _prev = (sess or {}).get("model") if sess is not None else None
    if sess is not None:
        sess["model"] = ref
    live_fields_changed(sid, model=ref)
    if sess is not None:
        save_session(sess)
    try:
        from longrun.agent import agents as agents_mod
        if agents_mod.REGISTRY.is_agent(sid):
            agents_mod.REGISTRY.designate(sid, model=ref)
    except Exception:  # noqa: BLE001 — the agent layer is optional for a session
        pass
    # JAG-532: this is the single writer for the session model, so it is also the
    # single place that must TELL the UI — a model set by Orbit, the composer or the
    # CLI used to leave the other surface showing the previous one until F5. Only a
    # REAL change is announced, so the startup reconcile stays silent.
    # …and the single place that must DEFEND the choice against a longer-lived turn
    # that would write its stale copy over it (live fields already carry the new
    # value, set above before save_session so adopt_live_choices keeps it).
    if str(_prev or "") != ref:
        publish("session.updated", session=sid, model=ref)
    return ref


def set_session_harness_session(sid, value):
    """Metaharness paperclip: the single writer for a session's `harness_session`.

    `harness_session` is the id of the external harness's OWN conversation
    (Claude Code `--resume <id>`, Codex `exec resume <id>`). It is engine-written
    by the delegated turn's seam (`agent.chat_once` → `external.delegate_turn`),
    not by an endpoint, but it takes the SAME stale-write defence as
    `set_session_model`: a turn loads the session at its START, so the seam
    records this value as a live field BEFORE the turn's final save, which would
    otherwise write its older copy back and lose the resume id. "" clears it.
    """
    sid = str(sid or "").strip()
    if not sid:
        return None
    ref = str(value or "")[:120]
    sess = load_session(sid)
    _prev = (sess or {}).get("harness_session") if sess is not None else None
    if sess is not None:
        sess["harness_session"] = ref
    live_fields_changed(sid, harness_session=ref)
    if sess is not None:
        save_session(sess)
    # Same announce contract as the model writer: only a REAL change is
    # published, so a resumed id becomes visible to every surface.
    if str(_prev or "") != ref:
        publish("session.updated", session=sid, harness_session=ref)
    return ref


# Fields an OPERATOR can change from the WebUI WHILE a turn is running, and the
# value its OWN endpoint last wrote in this process. A turn loads the session at its
# START and writes the WHOLE dict at its end (and again on every tool card), so a
# stale in-memory copy reverted a live choice — live 2026-11-02: the model picked
# mid-run came back as the previous one because the tool-card write of the running
# turn won. `_LIVE` is the tombstone-style defence (see `DELETED_SESSIONS`): the
# owners record the value here, and `save_session` re-applies it, so no writer can
# resurrect an older one. Process-local, dropped on restart.
# 2026-12-07 (measured on `architect`): a session renamed from the WebUI reverted to
# its old title at the end of the turn that was already running. The rename endpoint
# wrote the new title, then the turn's own final `save_session` (it loaded the
# session at turn START) wrote the stale one back — the same race `model` had on
# 2026-11-02. `title` is an operator field by the same test: it has an OWN endpoint
# and it must survive any writer holding an older copy. `harness_session` (the
# external harness's own resume id) is ENGINE-written by the delegated turn's own
# seam, which saves the id mid-turn; the turn's final save would then write its
# older copy back — the same race, so it joins this set for the same reason.
LIVE_OPERATOR_FIELDS = ("model", "workspace", "title", "harness_session", "ui_from")
# The DOCUMENT state has the same race as the operator fields: the `docs` tool can
# write `plan`/`plan_mode` from INSIDE a running turn, whose final save would
# otherwise drop the record (or an old copy would resurrect a cleared one). The
# owners (`propose_plan`, `approve_plan`, `reject_plan`, `set_plan_mode` and
# `plan.docs.unlock`) record the FINAL value here before their own save, so every
# later writer re-applies it — the same defence model/workspace already use.
LIVE_DOC_FIELDS = ("plan", "plan_mode")
_LIVE_FIELDS = LIVE_OPERATOR_FIELDS + LIVE_DOC_FIELDS

_LIVE = {}                  # sid -> {field: value}
_LIVE_LOCK = threading.Lock()


def live_fields_changed(sid, **fields):
    """Record the value an OWNER endpoint just wrote for a live field."""
    if not valid_sid(sid):
        return
    with _LIVE_LOCK:
        slot = _LIVE.setdefault(sid, {})
        for k, v in fields.items():
            if k in _LIVE_FIELDS:
                slot[k] = v


def adopt_live_choices(sess):
    """Re-apply the operator's live choices to `sess` before it is written.

    Never raises and never invents a field: a session with no live change is
    returned untouched.
    """
    sid = (sess or {}).get("id")
    if not valid_sid(sid):
        return sess
    with _LIVE_LOCK:
        live = dict(_LIVE.get(sid) or {})
    for k, v in live.items():
        sess[k] = v
    return sess


def adopt_live_steers(sess):
    """Fold any mid-run steer into `sess` before it is written (JAG-796).

    A steer typed while a turn was running lived ONLY in the in-memory inbox and
    in that turn's own context, so it reached the transcript — marked `internal`,
    which the WebUI never renders — only when the turn ended. A turn blocked
    inside a dispatch (or interrupted) meant the operator's own message was
    invisible in the chat and gone on a reload.

    Same contract as `adopt_live_choices`: the recorded steers are re-applied on
    EVERY write, keyed by their own id, so whichever writer saves first carries
    them as REAL user messages and a stale in-memory copy of the session cannot
    drop them afterwards.
    """
    sid = (sess or {}).get("id")
    if not valid_sid(sid):
        return sess
    recs = live_steers(sid)
    if not recs:
        return sess
    have = {str(m.get("steer_id") or "") for m in (sess.get("messages") or [])
            if isinstance(m, dict) and m.get("steer")}
    for it in recs:
        text = str(it.get("text") or "").strip()
        if not text or str(it.get("id") or "") in have:
            continue
        try:
            threads_mod.record(sess, node=None, role="user", text=text,
                               idx=len(sess.get("messages", [])), steer=True)
        except Exception:  # noqa: BLE001 — a ledger hiccup must never block the write
            pass
        _rec = {"role": "user", "content": text,
                "ts": it.get("ts") or round(time.time(), 3),
                "steer": True, "steer_id": it.get("id")}
        try:
            from longrun.util import provenance as _prov
            _rec.update(_prov.sender_meta(it.get("sender")))
        except Exception:  # noqa: BLE001 — keep the codec path if provenance is unreadable
            _rec.update(_rlog.sender_fields(it.get("sender")))
        sess.setdefault("messages", []).append(_rec)
        have.add(str(it.get("id")))
    return sess


def reconcile_agent_models():
    """JAG-309: make every agent's model agree with its session's (agent wins).

    The agent model is the explicit per-agent choice made in Orbit and is what
    its jobs actually ran on, so it is authoritative; the session model is
    back-filled from it. When only the session has one, the agent inherits it.
    Idempotent; runs once at startup so pre-JAG-309 divergence heals.
    """
    try:
        from longrun.agent import agents as agents_mod
        rows = agents_mod.REGISTRY.list().get("agents", [])
    except Exception:  # noqa: BLE001 — agents are optional
        return 0
    fixed = 0
    for a in rows:
        sid = a.get("session")
        if not sid:
            continue
        sess = load_session(sid)
        if sess is None:
            continue
        am = a.get("model") or ""
        sm = sess.get("model") or ""
        if am == sm:
            continue
        rt = (sess.get("ctx") or {}).get("model") or ""
        if am and not sm and rt and am != rt:
            # 2026-12-21 (dropdown truth): the session was never pinned, so a
            # registry model that is not an operator choice (a backfill
            # default) must NOT be stamped over it below: that fabricates a
            # pin contradicting the runtime record of who actually answered
            # (ctx.model). The runtime record wins — heal the AGENT from it
            # and leave the session unpinned, so the served model stays the
            # runtime one.
            try:
                agents_mod.REGISTRY.designate(sid, model=rt)
                fixed += 1
            except Exception:  # noqa: BLE001
                pass
            continue
        if am:
            sess["model"] = str(am)[:120]
            save_session(sess)
            fixed += 1
        else:
            try:
                agents_mod.REGISTRY.designate(sid, model=sm)
                fixed += 1
            except Exception:  # noqa: BLE001
                pass
    return fixed


def _remember_workspace(path):
    """JAG-126: remember the folder of the session being used, so the NEXT new
    session defaults to it. Never breaks the session if the write fails."""
    try:
        from longrun.memory import rules as rules_mod
        rules_mod.remember_workspace(path)
    except Exception:  # noqa: BLE001
        pass


def chat_workspace(sess):
    """JAG-127: the folder of the chatting session, for the tool approval gate
    (a file op outside it must be confirmed). Never raises."""
    try:
        from longrun.memory import rules as rules_mod
        return rules_mod.resolve_workspace(sess)
    except Exception:  # noqa: BLE001
        return None


def set_session_trust(sid, trust):
    """Persist a session trust profile (`locked`/`standard`/`open`/`full`).

    Validated through `sandbox.trust_profile` (unknown names raise, JAG-2.7);
    the rejection leaves the old trust untouched. `full` (2026-12-31) is the
    per-session FULL APPROVAL bundle read by `registry.approvals_full`, and this
    writer drops the registry's trust cache so the change is seen at once.
    Returns True on success.
    """
    from longrun.tools import sandbox as _sb
    _sb.trust_profile(trust)  # raises ValueError on unknown names
    s = load_session(sid)
    if not s:
        raise ValueError("unknown session %r" % (sid,))
    s["trust"] = str(trust).strip().lower()
    save_session(s)
    # 2026-12-31: the fs hot path caches a session's trust to avoid a per-call
    # session read; drop the cached value so the new trust is seen at once.
    try:
        from longrun.tools import registry as _reg
        _reg.invalidate_session_trust(sid)
    except Exception:  # noqa: BLE001 — the write already landed; a cache drop
        pass           # must never fail it
    return True


def set_session_worktree(sid, path):
    """Record the ACTIVE worktree of a session (2026-12-31, tool-efficiency).

    When a session creates a linked git worktree, that tree is where its work
    happens; recording it lets `registry.resolve_path` and `api_v02._inject_workspace`
    use it as the base for RELATIVE paths, so an agent no longer has to prefix every
    command with `cd <worktree> &&`. An empty `path` clears the field (back to the
    session workspace). `registry.invalidate_session_worktree` drops the fs hot-path
    cache so the change is seen at once. Never raises; returns True on success.
    """
    s = load_session(sid)
    if not s:
        return False
    p = str(path or "").strip()
    if p:
        s["worktree"] = os.path.realpath(os.path.expanduser(p))
    else:
        s.pop("worktree", None)
    save_session(s)
    try:
        from longrun.tools import registry as _reg
        _reg.invalidate_session_worktree(sid)
    except Exception:  # noqa: BLE001 — the write already landed; a cache drop
        pass           # must never fail it
    return True


def set_plan_mode(sid, on):
    """Lock/unlock a session into Cline-style plan mode.

    While `plan_mode` is on (and no plan was approved), `registry.classify`
    denies mutating tools — the agent may only explore until the operator
    approves the proposed plan. Returns True on success.
    """
    s = load_session(sid)
    if not s:
        raise ValueError("unknown session %r" % (sid,))
    s["plan_mode"] = bool(on)
    live_fields_changed(sid, plan_mode=bool(on))
    save_session(s)
    return True


def propose_plan(sid, steps, doc=None, lock=False, origin=None, intent=None):
    """Record the agent's proposed plan for a session (status `proposed`).

    a81b48468504: `doc` optionally carries the plan/spec document metadata
    (`{kind, title, path, documents, ...}`) on the SAME `plan` object — one state
    machine, one writer. `lock=True` sets `plan_mode` in the SAME write, so a
    document and its gate can never land separately. Empty step lists raise (a
    plan with no steps approves nothing). Returns True on success.

    2026-11-17: `origin` (`composer|tool|cli|auto`) and `intent`
    (`document|implement`) are recorded on the plan so the SECOND decision —
    "may the agent implement it?" — never has to be guessed from prose. A fresh
    proposal is never implemented: `implement` starts False.
    """
    s = load_session(sid)
    if not s:
        raise ValueError("unknown session %r" % (sid,))
    clean = [str(x).strip() for x in (steps or []) if str(x).strip()]
    if not clean:
        raise ValueError("propose_plan: steps must be a non-empty list of strings")
    plan = {"steps": clean, "status": "proposed", "implement": False}
    if isinstance(doc, dict):
        plan["doc"] = dict(doc)
    if origin:
        plan["origin"] = str(origin)
    if intent:
        plan["intent"] = str(intent)
    s["plan"] = plan
    if lock:
        s["plan_mode"] = True
    live_fields_changed(sid, plan=plan, **({"plan_mode": True} if lock else {}))
    save_session(s)
    return True


def approve_plan(sid, implement=False, by="operator"):
    """Approve the pending plan's CONTENT; optionally authorise implementation.

    2026-11-17 (operator: "one can be approved to do spec but not authorized to
    auto approve and implement them"): approving the document and opening the
    write gate are two decisions. `implement=False` records `approved` and
    LEAVES the session locked (the gate is released by `grant_implement` or by
    the auto-policy path); `implement=True` also releases the gate in the same
    write. Requires a `proposed` plan — an approval always refers to a concrete
    proposal. Returns True on success.
    """
    s = load_session(sid)
    if not s:
        raise ValueError("unknown session %r" % (sid,))
    plan = s.get("plan") or {}
    if plan.get("status") != "proposed":
        raise ValueError("approve_plan: no proposed plan for session %r" % (sid,))
    plan["status"] = "approved"
    plan["decided_by"] = plan.get("decided_by") or by
    plan["decided_ts"] = time.time()
    if isinstance(plan.get("doc"), dict):
        plan["doc"] = dict(plan["doc"], status="approved")
    if implement:
        plan["implement"] = True
        s["plan_mode"] = False
    s["plan"] = plan
    live_fields_changed(sid, plan=plan, **({"plan_mode": False} if implement else {}))
    save_session(s)
    return True


def grant_implement(sid):
    """Authorise the implementation of an ALREADY approved document.

    The second decision: `plan["implement"]=True` and the gate opens. Refuses
    unless the content was approved first, so "authorise to implement" can never
    stand in for "approve the plan". Idempotent. Returns True on success.
    """
    s = load_session(sid)
    if not s:
        raise ValueError("unknown session %r" % (sid,))
    plan = s.get("plan") or {}
    if plan.get("status") != "approved":
        raise ValueError("grant_implement: the document is not approved yet")
    plan["implement"] = True
    plan.setdefault("implemented_ts", round(time.time(), 3))
    s["plan"] = plan
    s["plan_mode"] = False
    live_fields_changed(sid, plan=plan, plan_mode=False)
    save_session(s)
    return True


def reject_plan(sid):
    """Reject the document: a `proposed` one OR an approved one never implemented.

    2026-11-17 (operator): *"rejecting spec or plan into the approvals RH panel
    doesn't make the approval entity to disappear"*. The inbox shows a second row
    once the CONTENT is approved (it awaits ▶), and `reject` accepted only
    `proposed`: the click answered 400 ("no proposed plan") and the row stayed in
    the panel for ever, with an approve button that was disabled too — the entity
    had no exit. Withdrawing an approved plan whose implementation was NEVER
    authorised is still the operator's decision; once it IS authorised the
    document is in force and there is nothing left to reject.

    The lock is untouched here (the caller — `docs.reject` — unlocks); 7267cbdf6921 A10
    pins that. Returns True on success.
    """
    s = load_session(sid)
    if not s:
        raise ValueError("unknown session %r" % (sid,))
    plan = s.get("plan") or {}
    if plan.get("status") not in ("proposed", "approved"):
        raise ValueError("reject_plan: no plan to reject for session %r" % (sid,))
    if plan.get("status") == "approved" and plan.get("implement"):
        raise ValueError("reject_plan: the implementation is already authorised "
                         "for session %r — nothing left to reject" % (sid,))
    plan["status"] = "rejected"
    plan["implement"] = False
    plan["decided_by"] = plan.get("decided_by") or "operator"
    plan["decided_ts"] = time.time()
    if isinstance(plan.get("doc"), dict):
        plan["doc"] = dict(plan["doc"], status="rejected")
    s["plan"] = plan
    live_fields_changed(sid, plan=plan)
    save_session(s)
    return True


def get_or_create_session(sid, title=None, workspace=None, trust=None):
    if sid and not valid_sid(sid):
        sid = None  # JAG-230: refuse a traversal-shaped id, allocate a safe one
    if sid:
        with deleted_lock:
            _gone = sid in DELETED_SESSIONS
        if _gone:
            # JAG-315: a deleted session must never come back. A caller that still
            # holds the old id (a chat / attach from a stale tab) gets a FRESH one
            # rather than silently resurrecting the deleted transcript.
            sid = None
        else:
            s = load_session(sid)
            if s:
                changed = ensure_session_workspace(s, workspace)
                ensure_agent(s)   # EV-30: registry write — not a session-file change
                if changed:
                    save_session(s)
                _remember_workspace(s.get("workspace"))
                return s
    sid = sid or uuid.uuid4().hex[:12]
    s = {"id": sid, "title": title or "session " + sid[:6],
         "created": round(time.time(), 3), "messages": []}
    if trust is not None:
        from longrun.tools import sandbox as _sb
        _sb.trust_profile(trust)  # raises ValueError on unknown names
        s["trust"] = str(trust).strip().lower()
    ensure_session_workspace(s, workspace)
    save_session(s)
    ensure_agent(s)                              # EV-30: allocate A<n> on creation
    # 2026-12-11 (measured live, sessions bab3c5fbff73 / 8b60cd26e5dc): a chat
    # created by an AGENT/job/CLI path never announced itself, so an already-open
    # WebUI rail showed nothing until a manual reload ("I saw no session"). ONE
    # place creates every session, so announce it here; an event must never fail
    # a creation.
    try:
        publish("session.created", session=sid, title=s.get("title") or "",
                workspace=s.get("workspace") or "")
    except Exception:  # noqa: BLE001 — a store write must never fail on an event
        pass
    _remember_workspace(s.get("workspace"))
    return s


def _card_rows(sess):
    return [c for c in ((sess or {}).get("tool_cards") or []) if isinstance(c, dict)]


def _card_index(cards, handle):
    """The position of the card named by a manifest handle, or None."""
    h = str(handle or "").strip().lstrip("#")
    if not h:
        return None
    from longrun.model.context_engine import card_handle
    for i, c in enumerate(cards):
        if str(c.get("id") or "") == h:
            return i
    for i, c in enumerate(cards):
        if card_handle(c) == h:
            return i
    return None


def card_by_handle(sess, handle):
    """The tool card named by a manifest handle, or None.

    Accepts what `context_engine.card_handle` prints — a card `id`, or `t<ms>`
    for a card persisted before ids existed — with or without the leading `#`.
    One resolver for the CLI, the HTTP filter and the `sessions` tool.
    """
    cards = _card_rows(sess)
    i = _card_index(cards, handle)
    return None if i is None else cards[i]


def card_index_by_handle(sess, handle):
    """The POSITION of the tool card named by a manifest handle, or None.

    A caller that must point at the card (e.g. `harness.backtrace.explain`)
    uses this instead of `is`-comparing the object `card_by_handle` returns.
    The position indexes the session's dict cards — the same filtered list
    `explain` indexes — so it cannot drift if the resolver ever hands back a
    copy or a normalised dict.
    """
    return _card_index(_card_rows(sess), handle)


def replay_record(cards, workspace="", upto_ts=None):
    """What a fork can and cannot replay of the prefix it inherited.

    S1 (arXiv:2611.11216) measures the same gap on an agent benchmark: the
    declared settings reconstruct 42/71 executions, an RNG reset lifts that to
    68/71, and hidden state still diverges in 4. Longrun owns neither a model
    seed nor a frozen workspace, so a fork must SAY which class of replay it is
    instead of implying one. Pure over the cards the fork already copies; the
    git read fails open to None and never breaks a fork.

    Classes: `transcript-only` (the prefix changed nothing outside the
    transcript — a re-run is as faithful as the model allows),
    `effects-not-restored` (a definite writer ran: the fork starts from the
    current tree, not from the tree of that moment), `unverified-effects` (only
    tools that MAY write ran; their card cannot say).
    """
    rows = []
    for c in cards or []:
        if not isinstance(c, dict):
            continue
        if upto_ts is not None:
            try:
                if float(c.get("ts") or 0) > upto_ts:
                    continue
            except (TypeError, ValueError):
                continue
        rows.append(c)
    counts = {}
    for c in rows:
        tool = str(c.get("tool") or "")
        counts[tool] = counts.get(tool, 0) + 1
    writes = sum(n for t, n in counts.items() if t in _EFFECT_TOOLS)
    possible = sum(n for t, n in counts.items() if t in _MAYBE_EFFECT_TOOLS)
    if writes:
        fidelity = "effects-not-restored"
    elif possible:
        fidelity = "unverified-effects"
    else:
        fidelity = "transcript-only"
    ws = str(workspace or "")
    return {"fidelity": fidelity, "cards": len(rows),
            "writes": writes, "possible": possible,
            "write_tools": {t: counts[t] for t in sorted(counts)
                            if t in _EFFECT_TOOLS or t in _MAYBE_EFFECT_TOOLS},
            "workspace": ws,
            "head": (git_revision(ws, refresh=True) if ws else None),
            "dirty": (git_dirty(ws) if ws else None)}


def fork_session(sid, at=None, title=None, model=None, workspace=None):
    """Branch a session at message `at` into a NEW session (DeepSeek resume/fork).

    The source transcript is the PREFIX `messages[:at]` (0-based, exclusive);
    `at=None` copies the whole transcript. The source is never mutated: the fork
    gets its own id, its own agent number, `forked_from`/`fork_at`/`fork_ts`
    provenance, and the tool cards that precede the cutoff (a card after the cut
    belongs to work the fork did not inherit). `workspace`/`model` default to the
    source and can be overridden, which is what makes a fork an A/B arm: the same
    prefix, a different model.

    `replay` (round 9) is the fork's own fidelity record: `transcript-only`,
    `effects-not-restored` or `unverified-effects`, plus the workspace HEAD and
    dirty count — a fork copies words, never state, and must not imply otherwise.

    Returns {"ok": True, "session": <new>, "source", "fork_at", "messages"} or
    {"ok": False, "error"} — an out-of-range `at` is refused, never clamped.
    """
    src = load_session(sid)
    if not src:
        return {"ok": False, "error": "session not found"}
    msgs = list(src.get("messages") or [])
    if at is None:
        n = len(msgs)
    else:
        if isinstance(at, bool):
            return {"ok": False, "error": "at must be an integer"}
        try:
            n = int(at)
        except (TypeError, ValueError):
            return {"ok": False, "error": "at must be an integer"}
        if n < 0 or n > len(msgs):
            return {"ok": False,
                    "error": "at out of range (0..%d)" % len(msgs)}
    try:
        prefix = json.loads(json.dumps(msgs[:n]))
        cutoff = float(msgs[n - 1].get("ts") or 0) if n else float("-inf")
        cards = [c for c in (src.get("tool_cards") or [])
                 if n >= len(msgs) or float(c.get("ts") or 0) <= cutoff]
        cards = json.loads(json.dumps(cards))
    except (TypeError, ValueError):
        return {"ok": False, "error": "session transcript is not JSON-safe"}
    new_id = uuid.uuid4().hex[:12]
    new = {"id": new_id,
           "title": str(title or ((src.get("title") or "session") + " (fork)"))[:120],
           "created": round(time.time(), 3), "messages": prefix,
           "workspace": str(workspace or src.get("workspace") or ""),
           "forked_from": sid, "fork_at": n, "fork_ts": round(time.time(), 3)}
    if model or src.get("model"):
        new["model"] = str(model or src.get("model"))
    if src.get("trust"):
        new["trust"] = src.get("trust")
    if cards:
        new["tool_cards"] = cards
    new["replay"] = replay_record(cards, new.get("workspace") or "")
    save_session(new)
    ensure_agent(new)                       # a fork IS a new agent (its own A<n>)
    _remember_workspace(new.get("workspace"))
    return {"ok": True, "session": new, "source": sid, "fork_at": n,
            "messages": len(prefix)}


def history_log_path(sid):
    """The append-only plain-text history log for one session (round 163).

    Source: arXiv:2611.25123 (GrepMem) — a lossless, index-free log of the whole
    interaction that a regex can search after compaction has replaced the working
    context. It sits BESIDE the transcript JSON, never inside it: the transcript
    is rewritten on every save, the log is only ever appended to.
    """
    if not valid_sid(sid):
        return ""
    return os.path.join(SESSIONS_DIR, "%s.log" % sid)


#: Per-entry cap for the lossless history log. The log is the lossless copy of a
#: big tool output the model may still need to SEARCH later (`context action=grep`);
#: above this cap the entry is cut and the `data/offload/<sid>/` file is the only
#: complete copy. `agent.offload_observation` reads THIS constant to decide whether
#: to offer the grep recovery path. It is a CONFIG value (`context.history_log_max`,
#: no literal here) — `context_limits.refresh()` re-binds it after a Settings save,
#: so a change applies to the next turn with no restart.
HISTORY_LOG_ENTRY_MAX = ctx_limits.get("history_log_max")


def append_history_log(sess, role, text, kind="message", sender=None):
    """Append one interaction to the session's lossless history log.

    Called from the three persistence points (message, tool card, harness
    inject), so every interaction the model saw is recoverable. `sender` (a
    dict or id; None for the operator) rides the header, so a grep answers WHO
    sent a line. Bounded per `HISTORY_LOG_ENTRY_MAX`, fail-open; returns the path.
    """
    try:
        sid = str((sess or {}).get("id") or "")
        path = history_log_path(sid)
        if not path:
            return ""
        body = str(text or "")
        if len(body) > HISTORY_LOG_ENTRY_MAX:
            body = (body[:HISTORY_LOG_ENTRY_MAX]
                    + "\n… [log entry truncated at %d chars]" % HISTORY_LOG_ENTRY_MAX)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        ensure_dirs()
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s\n%s\n\n" % (_rlog.header_line(stamp, role, kind, sid, sender), body))
        return path
    except Exception:  # noqa: BLE001 — the log must never break a turn
        return ""


def compaction_audit_path(sid):
    """The per-session compaction-brief ledger (round 165).

    Source: arXiv:2611.25673 — compaction is measured by what the continuation can
    still do, so each boundary's retained/missing anchors are kept beside the
    transcript. Append-only; never rewritten.
    """
    if not valid_sid(sid):
        return ""
    return os.path.join(SESSIONS_DIR, "%s.compactions.jsonl" % sid)


def _shrink_json(value, cap):
    """Copy `value` with every string cut to `cap` chars (shape and types kept)."""
    if isinstance(value, str):
        return value[:cap]
    if isinstance(value, list):
        return [_shrink_json(v, cap) for v in value]
    if isinstance(value, dict):
        return {k: _shrink_json(v, cap) for k, v in value.items()}
    return value


def bounded_json(row, limit=8000):
    """Serialise ONE valid JSON object no longer than `limit` characters.

    Never slices the serialised text: a byte cut can split a string and leave a
    line `json.loads` rejects, which breaks the append-only contract for every
    later reader. Instead the string leaves are shortened and, only if that is
    still too large, the record falls back to its identifying fields — so each
    line stays parseable.
    """
    try:
        body = json.dumps(row, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001 — a value that cannot be serialised
        body = ""
    if 0 < len(body) <= limit:
        return body
    row = dict(row or {})
    row["truncated"] = True
    for cap in (512, 256, 128, 64, 32, 16, 8, 4, 2, 1, 0):
        body = json.dumps(_shrink_json(row, cap), ensure_ascii=False, default=str)
        if len(body) <= limit:
            return body
    minimal = {k: row.get(k) for k in ("ts", "turn", "session", "verdict", "truncated")
               if k in row}
    return json.dumps(minimal, ensure_ascii=False, default=str)


# ----------------------------------------------- audit-ledger hash chain ----
# arXiv:2611.23346 (2026-11-17): a state-transfer record must be tamper-EVIDENT.
# The per-session audit ledgers (`<sid>.compactions.jsonl`, `<sid>.reports.jsonl`)
# are append-only, but append-only is a promise, not a property: an edit, a
# reorder or a delete left no trace, so a silent rewrite of a lossy-rewrite record
# could hide it. Each new row therefore carries the previous row's digest (`prev`)
# and its own (`h = sha256(prev + "\n" + payload)`), chaining the ledger. A
# tampered row breaks the chain at the first bad link; a legacy row (written before
# this) carries no `h` and forms an unchained prefix, reported as such — never
# mistaken for tampering. Honest limit: a linear chain cannot see a TAIL truncation
# (nothing follows the removed rows); it catches edits, reorders and mid-file
# deletes.
#
# This is a SECOND hash chain beside the improvement ledger's (`util/improve.py`
# `verify_ledger`/`repair_ledger`, `ledger.head.json`, arXiv:2606.24322). The two
# differ BY DESIGN: the improvement chain is bounded/evicting and needs a `seq` +
# a HEAD file to tell EVICTION from DELETION, and a cross-process `flock` because
# the service and a CLI both write it; these audit ledgers are unbounded and
# single-writer (the turn that owns the compaction). They are not one object, so
# they are not force-merged; the reopen condition is a THIRD chain or a shared
# verifier — the natural home then being a `util/hashchain.py` both delegate to.
_AUDIT_LOCKS: dict[str, object] = {}
_AUDIT_LOCKS_GUARD = threading.Lock()
_AUDIT_HEAD: dict[str, str] = {}
# 9369c83dc1dd (arXiv:2611.40782, "No Decision Without a Record"): tamper-evidence is not
# COMPLETENESS — a linear chain that lost its NEWEST rows still verifies (nothing
# follows them). The chained-row COUNT is mirrored beside each ledger as a HEAD
# anchor (`<path>.head.json`), so `verify_chain` can name a lost tail. The memo
# keeps the count without re-walking the file on every append.
_AUDIT_COUNT: dict[str, int] = {}


def _audit_head_path(path):
    """The HEAD anchor that makes a lost TAIL visible (completeness record)."""
    return str(path) + ".head.json"


def _audit_lock(path):
    with _AUDIT_LOCKS_GUARD:
        lk: "threading.Lock" = _AUDIT_LOCKS.get(path) or (_AUDIT_LOCKS.setdefault(
            path, threading.Lock()))
        return lk


def _row_hash(prev, payload):
    return hashlib.sha256(("%s\n%s" % (prev, payload)).encode("utf-8")).hexdigest()


def _chain_tail(path):
    """`(last chained digest, chained-row count)` for `path` — `("", 0)` when none.

    Read once per path per process: the ledger is append-only, so the head only
    ever moves forward, and `_append_chained` keeps the memo current. The COUNT is
    the completeness signal: a linear chain cannot see a deletion of its NEWEST
    rows, so the count is mirrored into the HEAD anchor and re-checked by
    `verify_chain` (9369c83dc1dd).
    """
    if path in _AUDIT_HEAD:
        return _AUDIT_HEAD[path], _AUDIT_COUNT.get(path, 0)
    head, count = "", 0
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("h"):
                    head = str(row["h"])
                    count += 1
    except OSError:
        pass
    _AUDIT_HEAD[path] = head
    _AUDIT_COUNT[path] = count
    return head, count


def _chain_head(path):
    """The last CHAINED row's digest in `path`, or "" when none (memoised)."""
    return _chain_tail(path)[0]


def _append_chained(path, row):
    """Append one JSON `row` carrying `prev`+`h`, under a per-path lock.

    The digest is computed over the SAME bounded payload that is stored, so a
    verifier can recompute it without re-guessing the truncation. The digest is
    spliced in AFTER bounding (never re-bounded) so the stored line stays valid
    JSON and the hashed payload is exactly reproducible.
    """
    with _audit_lock(path):
        prev, count = _chain_tail(path)
        row = dict(row)
        row["prev"] = prev
        payload = bounded_json(row)
        h = _row_hash(prev, payload)
        if payload.endswith("}"):
            line = payload[:-1] + ("," if len(payload) > 2 else "") + '"h":"%s"}' % h
        else:  # unreachable for a JSON object, but never write a broken line
            line = json.dumps({"prev": prev, "h": h})
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        _AUDIT_HEAD[path] = h
        count += 1
        _AUDIT_COUNT[path] = count
        # 9369c83dc1dd: commit the completeness anchor AFTER the row. A failure here only
        # leaves the anchor STALE (an older count), which `verify_chain` treats as
        # not-a-loss — the fail-safe direction — and must never break an append.
        try:
            write_json(_audit_head_path(path), {"head": h, "count": count})
        except Exception:  # noqa: BLE001 — the anchor is additive, never fatal
            pass
    return path


def _read_anchor(path):
    """The HEAD anchor `{head, count}` beside a ledger, or `None` when absent."""
    try:
        doc = read_json(_audit_head_path(path))
    except Exception:  # noqa: BLE001 — a broken anchor is simply "unknown"
        return None
    return doc if isinstance(doc, dict) and "count" in doc else None


def verify_chain(path):
    """Walk the hash chain in `path`; name the first broken link OR a lost tail.

    Returns `{ok, records, chained, unchained_prefix, broken_at, reason, path,
    anchor, complete}`. `ok` is True when every CHAINED row links to its
    predecessor and hashes correctly; an all-legacy or empty ledger is `ok` with
    `chained == 0`. A legacy row appearing AFTER a chained one is a splice
    (`reason: "order"`).

    9369c83dc1dd (arXiv:2611.40782): a linear chain CANNOT see a deletion of its newest
    rows — nothing follows them, so it still verifies. When the HEAD anchor beside
    the ledger records MORE chained rows than the file holds, that is a lost tail
    (`reason: "truncated"`, `ok` False). `complete` is True (no tail loss), False
    (a break, or a tail loss), or None (no anchor: completeness unknown — a legacy
    ledger is reported, never failed).
    """
    anchor = _read_anchor(path)
    base = {"ok": True, "records": 0, "chained": 0, "unchained_prefix": 0,
            "broken_at": None, "reason": "", "path": path,
            "anchor": anchor is not None, "complete": None}

    def _broken(i, reason):
        return {"ok": False, "records": records, "chained": chained,
                "unchained_prefix": unchained, "broken_at": i, "reason": reason,
                "path": path, "anchor": anchor is not None, "complete": False}

    records = chained = unchained = 0
    expected = ""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        lines = []          # absent ledger: still checked against its anchor below
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            return _broken(records, "unparseable")
        if not isinstance(row, dict):
            return _broken(records, "unparseable")
        records += 1
        h = row.pop("h", None)
        if not h:
            if chained:  # a legacy row after a chained row = the chain was spliced
                return _broken(records - 1, "order")
            unchained += 1
            continue
        prev = str(row.get("prev", ""))
        if prev != expected:
            return _broken(records - 1, "link")
        if _row_hash(prev, bounded_json(row)) != str(h):
            return _broken(records - 1, "hash")
        chained += 1
        expected = str(h)
    if anchor is None:
        return base
    try:
        a_count = int(anchor.get("count") or 0)
    except (TypeError, ValueError):
        a_count = 0
    if chained < a_count:
        # the anchor saw more chained rows than the file now has: a LOST TAIL.
        return _broken(records, "truncated")
    if chained == a_count and a_count > 0 and expected != str(anchor.get("head") or ""):
        # same count, different last digest: the newest row was REPLACED.
        return _broken(records, "head-mismatch")
    return {"ok": True, "records": records, "chained": chained,
            "unchained_prefix": unchained, "broken_at": None, "reason": "",
            "path": path, "anchor": True, "complete": True}


def audit_ledgers(sid):
    """Verify BOTH per-session audit ledgers (compaction + report).

    The reader for the durable records the transfer-audit paper asks for: one
    call reports, per ledger, whether the chain is intact and where it first
    breaks, so a silent rewrite of a lossy-rewrite record is detectable.
    """
    out = {"session": sid, "ok": True, "compactions": None, "reports": None}
    for key, pathfn in (("compactions", compaction_audit_path),
                        ("reports", report_audit_path)):
        try:
            p = pathfn(sid)
        except Exception:  # noqa: BLE001 — a reader must never raise
            p = ""
        v = verify_chain(p) if p else {"ok": True, "records": 0, "chained": 0,
                                       "unchained_prefix": 0, "broken_at": None,
                                       "reason": "", "path": "", "anchor": False,
                                       "complete": None}
        out[key] = v
        if not v.get("ok"):
            out["ok"] = False
    # 9369c83dc1dd: aggregate completeness — True when no ledger reports a lost tail,
    # False when one does, None when neither carries an anchor (unknown).
    _comps = [(out.get(k) or {}).get("complete") for k in ("compactions", "reports")]
    out["complete"] = (False if any(c is False for c in _comps)
                       else True if any(c is True for c in _comps) else None)
    return out


def append_compaction_audit(sid, record):
    """Append one `compaction_brief.audit` record; fail-open, bounded, chained."""
    try:
        path = compaction_audit_path(sid)
        if not path or not isinstance(record, dict):
            return ""
        row = dict(record)
        row.setdefault("ts", round(time.time(), 3))
        ensure_dirs()
        return _append_chained(path, row)
    except Exception:  # noqa: BLE001 — the ledger must never break a compaction
        return ""


def report_audit_path(sid):
    """The per-session work-report audit ledger (round 164).

    Source: arXiv:2611.25760 — the report becomes the record a later agent resumes
    from, so the audit of its claims is kept beside the transcript as JSON lines,
    one record per turn that made a checkable claim. Append-only; never rewritten.
    """
    if not valid_sid(sid):
        return ""
    return os.path.join(SESSIONS_DIR, "%s.reports.jsonl" % sid)


def append_report_audit(sid, record):
    """Append one `work_report.audit` record; fail-open, bounded, chained."""
    try:
        path = report_audit_path(sid)
        if not path or not isinstance(record, dict):
            return ""
        row = dict(record)
        row.setdefault("ts", round(time.time(), 3))
        row.setdefault("turn", os.path.basename(str(sid)))
        ensure_dirs()
        # `_append_chained` bounds the detail (never slices the line) AND links the
        # row into the ledger's hash chain, so the row stays valid JSON for every
        # later reader and a silent rewrite is detectable.
        return _append_chained(path, row)
    except Exception:  # noqa: BLE001 — the ledger must never break a turn
        return ""


def append_message(sess, role, content, reasoning=None, meta=None):
    # JAG-238: the transcript must only ever hold STRING content. A client could
    # POST {"message": 123}; the int was persisted and later crashed /api/context
    # (`len(int)` -> dropped connection). Coerce at this single choke point so no
    # caller can poison the stored transcript.
    if not isinstance(content, str):
        content = "" if content is None else str(content)
    msg = {"role": role, "content": content, "ts": round(time.time(), 3)}
    if reasoning:
        msg["reasoning"] = reasoning
    if meta:
        msg.update(meta)
    # eab7b685a001 (C-001): the adopt-then-append runs INSIDE the per-session
    # save lock. Ten threads holding equal-base snapshots used to append OUTSIDE
    # it and serialize only at `save_session`, where the strict-prefix merge
    # kept the last writer's list and dropped the other nine. Adopting the disk
    # tail BEFORE appending (while still holding the lock through the save)
    # turns every concurrent append into an extension of the latest disk list,
    # so no write is silently dropped. Single-writer discipline is unchanged:
    # every mutation still lands via `save_session` under the same lock.
    sid = (sess or {}).get("id")
    if valid_sid(sid):
        with _save_lock(sid):
            _adopt_disk_tail(sess, "messages")
            # JAG-431j: file this turn into the session's durable thread ledger
            # BEFORE the transcript write — compaction rewrites `messages`
            # (older turns -> one summary), so the ledger must capture the
            # content while it is still guaranteed present.
            threads_mod.record(sess, node=msg.get("node"), role=role, text=content,
                               idx=len(sess.get("messages", [])))
            sess["messages"].append(msg)
            save_session(sess)
    else:
        threads_mod.record(sess, node=msg.get("node"), role=role, text=content,
                           idx=len(sess.get("messages", [])))
        sess["messages"].append(msg)
        save_session(sess)
    # Round 163 lossless log; a peer's queued message carries its origin in meta.
    append_history_log(sess, role, content, kind="message",
                       sender=msg.get("sender") or msg.get("sender_session"))
    return msg


#: 2026-11-22 ROUND 177: the card's `args` must stay VALID JSON under the cap. The old
#: `args_str[:4000]` cut the blob mid-string, so the WebUI's `JSON.parse` threw, `_argsObj`
#: returned {} and an `fs.write` lost its path — no file name, no +A/−D, no open/diff
#: button on the row, while a short `fs.edit` kept all three (measured on a 4 KB write:
#: 14 of 24 file cards had unparseable args). Clip the big VALUES, never the blob.
_CARD_ARGS_MAX = 4000
_CARD_ARG_VALUE_MAX = 800


def _clip_arg_value(v, budget):
    """A copy of `v` whose strings are at most `budget` chars (containers walked)."""
    if isinstance(v, str):
        return v if len(v) <= budget else v[:budget] + "…"
    if isinstance(v, dict):
        return {k: _clip_arg_value(x, budget) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clip_arg_value(x, budget) for x in list(v)[:20]]
    return v


def _card_args(args):
    """`args` serialized for the tool card: valid JSON, big values clipped."""
    raw = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
    if len(raw) <= _CARD_ARGS_MAX:
        return raw
    try:
        obj = json.loads(raw)
    except Exception:  # noqa: BLE001 — a raw non-JSON string has no structure to keep
        return raw[:_CARD_ARGS_MAX]
    if not isinstance(obj, dict):
        obj = {"value": obj}
    budget = _CARD_ARG_VALUE_MAX
    while True:
        out = json.dumps({k: _clip_arg_value(v, budget) for k, v in obj.items()},
                         ensure_ascii=False)
        if len(out) <= _CARD_ARGS_MAX or budget <= 120:
            break
        budget //= 2
    if len(out) <= _CARD_ARGS_MAX:
        return out
    # Pathological object (dozens of big values): keep the scalars readable, the rest as
    # a marker. Still valid JSON — a second truncation is what this function exists to end.
    return json.dumps({k: (_clip_arg_value(v, 120) if isinstance(v, str) else "…")
                       for k, v in list(obj.items())[:20]}, ensure_ascii=False)


def persist_tool_card(sess, tool, ok, args=None, result="", error="",
                      exit_code=None, backend=None, node=None, think=None, after=None,
                      data=None, say=None):
    """JAG-96: persist an inline tool card so cold-start UIs can rebuild it.

    Stored in `sess["tool_cards"]` — NOT in `messages` — so it never reaches the
    model prompt (`context_engine.build` only reads `messages`). `after` is the
    number of already-persisted messages the card follows, letting the WebUI and
    the mobile mirror interleave cards with the transcript on history reload.
    `node` (JAG-167) is the todo node id the card belongs to, so the in-chat tree
    can nest it under the right node on reload.

    JAG-192: `after` MUST be passed explicitly from the chat loop. During a turn
    the transcript lives in the local `msgs` list and is flushed into
    `sess["messages"]` only at the end, so `len(sess["messages"])` is frozen at
    the turn-start value — every card of a multi-step turn then collapsed onto
    the same boundary and a reload stacked the whole turn at the top instead of
    interleaving it (that is the "Ctrl+Shift+R reshuffles the chat" bug).
    `node` is coerced to its id so a caller that accidentally passes the node
    dict cannot poison the JSON with "[object Object]".
    """
    try:
        if isinstance(node, dict):
            node = node.get("id")
        args_str = args if isinstance(args, str) else json.dumps(args or {},
                                                                ensure_ascii=False)
        card = {
            "id": uuid.uuid4().hex[:8],
            "tool": str(tool),
            "ok": bool(ok),
            "args": _card_args(args),
            "result": trunc(result or ""),
            "error": str(error or "")[:2000],
            "exit_code": exit_code,
            "backend": backend,
            "node": node,
            "think": (str(think)[:6000] if think else None),
            # 2026-12-13: the model's NARRATION before this call — the prose a modern
            # harness shows between tool cards (the live frame carries the same field).
            # Capped like `think`; lives INSIDE the card, never in `messages`.
            "say": (str(say).strip()[:4000] if say and str(say).strip() else None),
            "after": (len(sess.get("messages", [])) if after is None else int(after)),
            "ts": round(time.time(), 3),
        }
        # 2026-11-16: structured tool payload (web hits, engine, ids) for the UI.
        # It lives INSIDE the card, never in `messages`, so it cannot reach the
        # model prompt. Capped: `publish` stores every event payload verbatim in
        # events.db and `save_session` rewrites the whole session JSON per card.
        if isinstance(data, dict) and data:
            try:
                if len(json.dumps(data, ensure_ascii=False)) <= 6000:
                    card["data"] = data
            except Exception:  # noqa: BLE001 — an unserialisable payload is dropped
                pass
        # JAG-431j: file the tool call into the thread ledger (digest) before it is
        # stored — the ledger must not depend on the (compactable) transcript.
        threads_mod.record(sess, node=node, text="\u2699 %s %s" % (tool, args_str),
                           idx=card["after"])
        sess.setdefault("tool_cards", []).append(card)
        save_session(sess)
        # Round 163 (arXiv:2611.25123): the tool OUTPUT is the payload compaction
        # most often discards, so the log keeps it verbatim (card bodies are
        # capped by `trunc` -> `tool_event_max`, the SAME budget and marker the
        # live card uses; the log is the lossless copy).
        append_history_log(sess, "tool", "%s %s\n%s%s"
                           % (tool, args_str,
                              str(result or ""),
                              ("\nerror: %s" % error) if error else ""),
                           kind="tool")
        return card
    except Exception:  # noqa: BLE001 — persisting a card must never break a turn
        return None


def persist_inject(sess, kind, text, node=None, after=None):
    """JAG-167: persist a harness→LLM injection so the chat can rebuild it on reload.

    Mirrors `persist_tool_card`: stored in `sess["injects"]` (never re-sent as its
    own message), with `after` (message boundary) + `node` (the todo node it
    belongs to) + `ts`, so `loadHistory` re-nests it under the right node. JAG-192:
    `after` is passed explicitly by the chat loop (see persist_tool_card) and
    `node` is coerced to its id.

    2026-11-05 (operator: "what i see in UI in the chat under harness label shall
    be EXACTLY what the LLM receives not else"): NO dedup here. Every record is
    one message the model actually received, so a second identical send must be
    recorded a second time — dropping it made the reloaded chat disagree with the
    wire. `text` is the WRAPPED content (`[harness] …`), i.e. the exact bytes.
    """
    try:
        if isinstance(node, dict):
            node = node.get("id")
        # eab7b685a001 (C-001): same race as `append_message` — six threads
        # holding equal-base snapshots appended their inject OUTSIDE the lock
        # and the save-level merge kept one. Adopt BOTH tails (messages for
        # the `after` boundary, injects for the record itself) BEFORE appending,
        # inside the per-session lock through the save, so every concurrent
        # inject extends the latest disk lists instead of overwriting them.
        sid = (sess or {}).get("id")
        if valid_sid(sid):
            with _save_lock(sid):
                # 09ca5f8f0c75: the `after` boundary must count the messages
                # that are really on disk NOW. This dict may predate a turn
                # that saved in between (a handoff is written from another
                # thread), so adopt the unseen tail first.
                if after is None:
                    _adopt_disk_tail(sess, "messages")
                _adopt_disk_tail(sess, "injects")
                rec = {"kind": str(kind or "inject"), "text": str(text or ""),
                       "node": node,
                       "after": (len(sess.get("messages", [])) if after is None else int(after)),
                       "ts": round(time.time(), 3)}
                threads_mod.record(sess, node=node, text=text, idx=rec["after"])
                sess.setdefault("injects", []).append(rec)
                save_session(sess)
        else:
            if after is None:
                _adopt_disk_tail(sess, "messages")
            rec = {"kind": str(kind or "inject"), "text": str(text or ""),
                   "node": node,
                   "after": (len(sess.get("messages", [])) if after is None else int(after)),
                   "ts": round(time.time(), 3)}
            threads_mod.record(sess, node=node, text=text, idx=rec["after"])
            sess.setdefault("injects", []).append(rec)
            save_session(sess)
        append_history_log(sess, "harness", text, kind=str(kind or "inject"))
        return rec
    except Exception:  # noqa: BLE001 — persisting an inject must never break a turn
        return None


def drop_inject(sess, text):
    """Withdraw the LAST inject record whose text is `text` (2026-11-05).

    Used by the mid-turn trim: the harness dropped that message before the next
    model call, so the model never received it and the chip must not survive in
    the rebuilt chat. Returns the removed record, or None.
    """
    try:
        recs = sess.get("injects") or []
        for i in range(len(recs) - 1, -1, -1):
            if str(recs[i].get("text") or "") == str(text or ""):
                gone = recs.pop(i)
                save_session(sess)
                return gone
    except Exception:  # noqa: BLE001
        return None
    return None


# JAG-113: the live tool card must show input + output (truncated), like the
# persisted one rebuilt on reload — the live SSE event used to carry neither.
TOOL_EVENT_MAX = ctx_limits.limit("tool_event_max")


def trunc(text, n=None):
    """Truncate to <= n chars INCLUDING the '… trunc.' suffix (JAG-113).

    2026-12-07: renamed from the private `_trunc` — it is the ONE truncator that the
    live tool card (`tool_event` here) AND the reloaded card (`agent.chat_once`) share,
    so it is a cross-module contract, not a module internal. A private `_name` imported
    by another module is exactly what `scripts/count_private_imports.py` flags; making
    it public states the contract instead of reaching into internals.
    """
    s = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    n = n or TOOL_EVENT_MAX
    if len(s) <= n:
        return s
    keep = max(0, n - 48)
    return s[:keep] + "\n… [%d chars truncated]" % (len(s) - keep)


def tool_event(tool, ok, args=None, output="", **extra):
    """Payload for a live tool card (args + truncated output + meta)."""
    args_s = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
    ev = {"tool": str(tool), "ok": bool(ok), "args": trunc(args_s),
          "output": trunc(output or "")}
    ev.update(extra)
    return ev


# JAG-371: the API-key management (ENV_FILE, KNOWN_ENV_KEYS, _env_file_upsert,
# set_key, reveal_key, keys_status) moved to `keys.py` (imported above).


# --- JAG-51 session contract: no request without a persisted answer ---------
ERROR_PREFIX = "⚠️ error: "


def session_mark(sess):
    """Index (len of `messages`) to pass to `ensure_reply_persisted` as `since`.

    Call it *before* appending the request's `user` message: it captures the
    boundary of the request so the helper can tell whether that request
    produced an assistant turn.
    """
    return len(sess.get("messages", []))


def has_reply_since(sess, since):
    """True iff an `assistant` message was persisted at index >= `since`."""
    return any(m.get("role") == "assistant" for m in sess.get("messages", [])[since:])


#: The keys an explicit `{"action":"finish", ...}` carries its verdict in. The
#: canonical one is `summary`; the rest are the weak-model synonyms the turn loop
#: accepts (`agent._is_explicit_finish`), so both readers agree on ONE list.
FINISH_SUMMARY_KEYS = ("summary", "text", "content", "answer", "message", "result")


def finish_summary(content):
    """The verdict of an explicit finish envelope in `content`, or "".

    D5: the loop may run closure-gate rounds AFTER a finish was emitted, so the
    LAST assistant message of a turn is not always the reply (measured live:
    A52's dispatch returned an unrelated code snippet that followed the finish).
    A finish envelope is the model's declared end of the turn.
    """
    from longrun.util.textkit import extract_action_json
    act = extract_action_json(str(content or ""))
    if not isinstance(act, dict):
        return ""
    if str(act.get("action") or "").strip().lower() != "finish":
        return ""
    for k in FINISH_SUMMARY_KEYS:
        v = act.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _starts_work(content):
    """True when an assistant message is an ACTION (the turn kept working).

    2026-11-08: `extract_action_json` finds an action-shaped object ANYWHERE in
    the text, by design (the loop must act on `prose + {"tool": ...}`). For reply
    SELECTION that is too eager: a dense answer that EXPLAINS "the command was
    {…} — here is the result" was discarded as if the turn had resumed. The
    envelope must be the bulk of the message (>= half of it, whitespace ignored);
    a quoted example inside a long answer is prose.

    2026-11-08 (measured on job J30): a model that answers with its NATIVE
    tool-call markup (`<｜｜DSML｜｜ invoke name="fs.write">`) was counted as prose.
    The longest such message won `turn_reply`, so a job's `assignment` and
    `runs[*].result` were 2.8 KB of raw markup instead of the plan — every worker
    was handed the envelope as its brief. Markup is a CALL the loop already
    parsed and executed, never an answer.
    """
    import re as _re
    text = str(content or "").strip()
    if not text:
        return False
    from longrun.util.textkit import extract_action_json, is_tool_markup
    if is_tool_markup(text):
        return True
    act = extract_action_json(text)
    if not isinstance(act, dict) or not (act.get("action") or act.get("tool")):
        return False
    try:
        envelope = json.dumps(act, ensure_ascii=False, sort_keys=True)
    except Exception:  # noqa: BLE001 — a non-serializable object is not an envelope
        return False
    compact = len(_re.sub(r"\s+", "", envelope))
    body = len(_re.sub(r"\s+", "", text))
    return bool(compact) and compact * 2 >= body


def _is_placeholder(content):
    """True when the message IS the harness's redacted-markup token (never a reply).

    2026-12-01 (bug hunt, job J56): a teammate whose real answer was `NINE-OK` also
    carried `REDACTED_DSML` — the neutral token `redact_dsml` writes where native
    tool-call markup was stripped. The placeholder is not markup, so `_starts_work`
    counted it as PROSE and `turn_reply(longest=True)` — which `jobs._best_reply`
    uses — returned the 62-char placeholder as the job's result and delivered it
    back to the dispatcher, in place of the teammate's real one-word answer. The
    placeholder is the harness talking: exclude it exactly where markup is excluded.
    """
    from longrun.util.textkit import REDACTED_DSML
    return str(content or "").strip() == REDACTED_DSML


def turn_reply(messages, longest=False):
    """The prose reply of a TURN (`messages` already sliced to that turn).

    `longest=False` returns the LAST non-empty assistant message — the normal
    "what did the model say" read. `longest=True` returns the MOST substantial
    one (JAG-303): a turn can end with a short harness-prompted summary
    ("report the RESULT you already have") AFTER the real deliverable, so the
    last message is not always the work. `reasoning` is a separate field, so it
    never wins by accident. Empty string when the turn produced no reply.

    D5: when the turn closed on an explicit finish, the FINISH summary is the
    reply — a closure-gate round after it must not mask the result, so messages
    after the finish are dropped and the envelope itself counts as its summary.
    An ACTION after the finish means the turn kept working (e.g. goal-mode
    recovery), so that finish is no longer the end and the normal selection
    applies. `longest=True` still prefers a longer deliverable written before
    the finish.
    """
    msgs = [m for m in (messages or [])
            if isinstance(m, dict) and m.get("role") == "assistant"]
    finish_i, fin = -1, ""
    for i, m in enumerate(msgs):
        f = finish_summary(m.get("content"))
        if f:
            finish_i, fin = i, f
    declared = fin
    if finish_i >= 0 and any(_starts_work(m.get("content"))
                             for m in msgs[finish_i + 1:]):
        finish_i, fin = -1, ""
    if finish_i >= 0:
        contents = [str(m.get("content") or "").strip() for m in msgs[:finish_i]
                    if not _starts_work(m.get("content"))
                    and not _is_placeholder(m.get("content"))] + [fin]
    else:
        # 2026-11-08: the round after a finish can itself be an ACTION
        # (`todo.update` bookkeeping, a `fs.read` the closure gate asked for) —
        # that envelope is not a reply, and returning it made the banner revert
        # to raw JSON. Select PROSE only; when the turn produced none, the
        # declared finish is still the best answer it gave.
        contents = [str(m.get("content") or "").strip() for m in msgs
                    if not _starts_work(m.get("content"))
                    and not _is_placeholder(m.get("content"))]
    contents = [c for c in contents if c]
    if not contents:
        if declared:
            return declared
        # no prose and no declared summary: show SOMETHING rather than nothing
        # (b613de8fd5ff pins this for a bare `{"action":"finish"}`) — but native tool-call
        # markup is never that something: the loop already executed it, so the
        # turn has no answer and "" says so. The redacted-markup placeholder is the
        # same thing in disguise (2026-12-01), so it is dropped here too.
        from longrun.util.textkit import is_tool_markup
        raw = [str(m.get("content") or "").strip() for m in msgs]
        raw = [c for c in raw if c and not is_tool_markup(c) and not _is_placeholder(c)]
        return (raw or [""])[-1]
    return max(contents, key=len) if longest else contents[-1]


def ensure_reply_persisted(sess, since, error=None, model=None):
    """JAG-51 invariant: a request never leaves an orphan `user` message.

    Every request on a session must end with an `assistant` message — the model
    reply, an explicit error turn, or both (reply + graph error are separate).
    If nothing assistant-shaped was persisted since `since`, append the explicit
    error record and return it; otherwise return None. Idempotent: calling it
    twice (e.g. from `except` and `finally`) never doubles a message.

    2026-12-13: a PARKED turn owes no reply yet — the turn was cleanly parked
    for a service restart and continues on boot with its state intact, so
    persisting "stream ended without a reply" would be a lie in the transcript.
    (Only `parked`: a `running` checkpoint whose turn raised still gets its
    explicit error turn — JAG-51.)
    """
    if has_reply_since(sess, since):
        return None
    try:
        from longrun.core import turnstate as _turnstate
        _ts = _turnstate.load((sess or {}).get("id")) or {}
        if _ts.get("state") == "parked":
            return None   # parked for a restart — the reply lands after boot
    except Exception:  # noqa: BLE001 — a probe must never block the guarantee
        pass
    detail = str(error) if error else "empty reply from the model"
    return append_message(sess, "assistant", ERROR_PREFIX + detail,
                          meta={"model": model, "error": True, "error_detail": detail})


def classify_interruption(sess, checkpoint=None):
    """M10 slice (DeepSeek resume/fork/replay): was the killed turn replay-safe?

    A hard restart kills the in-flight turn; its transcript was never flushed,
    but its tool cards WERE persisted per call (`persist_tool_card`, each with
    `after` = the persisted message count at card time). Cards with
    `after >= len(messages)` belong to the killed turn — earlier turns' cards
    sit below the frozen boundary. Zero such cards means the model died before
    executing anything, so replaying from the PRE-turn checkpoint is safe;
    any executed card means effects are unknown and only the user can continue.
    Returns None when the transcript does not end on a user turn (no orphan).
    """
    msgs = (sess or {}).get("messages") or []
    if not msgs or msgs[-1].get("role") != "user":
        return None
    n = len(msgs)
    executed = sum(1 for c in ((sess or {}).get("tool_cards") or [])
                   if isinstance(c, dict)
                   and (c.get("after") if isinstance(c.get("after"), int)
                        else 0) >= n)
    if executed == 0 and checkpoint:
        return {"effect": "interrupted_before_effect", "executed": 0,
                "checkpoint": checkpoint}
    return {"effect": "unknown_effect", "executed": executed,
            "checkpoint": checkpoint}


def reconcile_orphan_turns(session=None):
    """JAG-262: record turns left half-done by a hard restart (never bannered).

    A systemd restart (SIGTERM) kills an in-flight chat turn; its `finally` never
    runs, so the session keeps a trailing `user` message with no reply and the
    WebUI shows it as if it were still working ("stuck"). At startup nothing can
    be in flight, so any session ending on a `user` turn is an orphan.

    2026-12-31 (operator): the sweep RECORDS the interruption (`sess["interrupted"]`,
    the stamp `inflight.recover` reads) and releases the plan — it does NOT append
    an error banner. An interrupted turn RESUMES IN PLACE (the resume is the ONE
    truthful presentation); the honest "could not resume" banner belongs to the
    resume path, which alone knows whether a resume is genuinely impossible. A
    session already stamped is skipped (the stamp is the idempotence key).
    Returns the count of sessions recorded.

    `session` (JAG-263): restrict the sweep to one session id, so the agent can
    repair a single stuck session on demand via the `reconcile` tool.
    """
    fixed = 0
    if session:
        names = ([session + ".json"]
                 if os.path.exists(os.path.join(SESSIONS_DIR, session + ".json"))
                 else [])
    else:
        try:
            names = os.listdir(SESSIONS_DIR)
        except FileNotFoundError:
            return 0
    for fn in names:
        if not fn.endswith(".json"):
            continue
        sid = fn[:-5]
        # JAG-262b: a session with a LIVE turn has a trailing `user` message too
        # (the reply is persisted only at the end), so a blind sweep would corrupt
        # a working session. NEVER touch a session that currently owns a turn.
        if session_active(sid):
            continue
        try:
            sess = load_session(sid)
        except Exception:  # noqa: BLE001
            continue
        # 2026-12-13: a durable turn checkpoint means this turn is CONTINUED on
        # boot (`core/turnstate.py`) — not orphaned. Skipping here keeps the
        # error notice and the `interrupted` stamp away: the turn comes back
        # with its counters, no fake message, nothing lost.
        try:
            from longrun.core import turnstate as _turnstate
            if _turnstate.live(sid):
                continue
        except Exception:  # noqa: BLE001 — a probe must never block the sweep
            pass
        # 2026-12-31 (operator): a session already STAMPED interrupted was
        # recorded by an earlier pass. Re-stamping it (and, before, re-bannering
        # it) every boot is what looped the notice. The stamp is the idempotence
        # key the resume path (`inflight.recover`) reads and clears.
        try:
            _stamped = (load_session(sid) or {}).get("interrupted")
        except Exception:  # noqa: BLE001
            _stamped = None
        if _stamped:
            continue
        msgs = (sess or {}).get("messages", [])
        if not msgs or msgs[-1].get("role") != "user":
            continue
        # M10 slice: look up the PRE-turn checkpoint (JAG-426 anchors it to the
        # trailing user message) and classify the kill. Local import: checkpoints
        # must never pull stores at module load.
        try:
            from longrun.memory import checkpoints as _cps
            _cp = _cps.get_by_idempotency_key(
                "turn:%s:%s" % (sid, len(msgs) - 1))
            _cpid = (_cp or {}).get("id")
        except Exception:  # noqa: BLE001
            _cpid = None
        _cls = classify_interruption(sess, _cpid) or {
            "effect": "unknown_effect", "executed": 0, "checkpoint": _cpid}
        try:
            sess["interrupted"] = {
                "effect": _cls["effect"], "executed": _cls["executed"],
                "checkpoint": _cls["checkpoint"], "at": round(time.time(), 3)}
            save_session(sess)
        except Exception:  # noqa: BLE001 — the record is best-effort
            pass
        # 2026-12-31 (operator): an interrupted turn has ONE truthful
        # presentation — it RESUMES IN PLACE (`inflight.recover`), so the sweep
        # must NOT stamp a false ERROR banner here. The old code appended an
        # error notice for EVERY user-tail orphan, whether or not the harness
        # resumed it: a successful auto-resume then coexisted with a red banner
        # and, because the resume is itself delivered as a user message, a
        # restart landing before the resumed turn replied made the sweep treat
        # the RESUME COMMAND as a fresh orphan and append a SECOND banner
        # (measured: session `architect`, 2026-12-31 — banner, [Harness restart]
        # resume, banner). The honest "could not resume" banner is owned by the
        # resume path (`inflight.recover`), which ALONE knows whether a resume is
        # genuinely impossible. This sweep only RECORDS the interruption (the
        # stamp `inflight.recover` reads) and releases the plan.
        try:
            # release progress left 'doing' by the killed turn, so the panel
            # does not show a phantom active step.
            from longrun.plan import taskgraph
            g = taskgraph.load(sid)
            if g:
                for n in list(g.get("nodes", [])):
                    if n.get("status") == "doing":
                        taskgraph.update_node(g, n["id"], status="todo")
                # 2026-11-15 (operator): "resilience on any restart … task
                # shall not be abandoned". The restart is the one case where
                # the turn never reaches its own end-of-turn bookkeeping, so
                # the record is written HERE: the next turn opens with the
                # exact steps the restart interrupted, and with the reason.
                taskgraph.note_turn_end(taskgraph.load(sid) or g,
                                        reason="restart")
        except Exception:  # noqa: BLE001
            pass
        try:
            publish("session.reconciled", session=sid, reason="orphan_user_turn")
        except Exception:  # noqa: BLE001 — recovery must never block startup
            pass
        fixed += 1
    return fixed

