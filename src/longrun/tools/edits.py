#!/usr/bin/env python3
"""Longrun file-edit journal — per-run change tracking, diff and undo (JAG-127).

Every harness `fs.write` / `fs.edit` records the file's PRE-IMAGE (content before
the change) here, keyed by the run/session id the tools already receive. From
that journal the UI can show an IDE-style change summary:

    created 2 (+200) · edited 3 (+40 −26)

open a real side-by-side (before → after) diff for one file, and UNDO it
(restore the pre-image; a file the agent CREATED is removed).

Storage: data/edits/<key>.json  (append-only list, capped). Override with
LONGRUN_EDITS_DIR (tests).
"""

import difflib
import json
import os
import posixpath
import re
import threading
import time
from typing import Any

from longrun.util import paths
from longrun.util.fswrite import write_json, write_text
from longrun.util.paths import REPO_ROOT as REPO
MAX_ENTRIES = 500
MAX_TEXT = 200_000     # cap the pre/post image kept per edit
MAX_ROWS = 6000        # cap diff rows returned

_lock = threading.RLock()


def _dir():
    return os.environ.get("LONGRUN_EDITS_DIR") or os.path.join(paths.DATA_DIR, "edits")


def key_file(key):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(key or "default"))[:120] or "default"
    return os.path.join(_dir(), safe + ".json")


def _load(key):
    try:
        with open(key_file(key), "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001 — a bad journal must not break a write
        return []


def _save(key, entries):
    write_json(key_file(key), entries, indent=None)


def _counts(before, after):
    diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm=""))
    add = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
    dele = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
    return add, dele


def record(key, path, before, after, action="modified"):
    """Append one edit. `before`/`after` are the text content around the change."""
    if before == after:
        # The refusal stays: journaling a fake edit would poison the diff card and
        # the undo pre-image. But a bare refusal left the caller with nothing to
        # paint, so the WebUI showed "edited" with no diff and no +A/-D stat.
        # Return the zero counts plus the would-be timestamp so a caller can still
        # render a zero-diff row that says WHY nothing changed.
        return {"ok": False, "reason": "no change", "add": 0, "del": 0,
                "ts": round(time.time(), 3), "action": action}
    before = "" if before is None else str(before)
    after = "" if after is None else str(after)
    add, dele = _counts(before, after)
    entry = {
        "ts": round(time.time(), 3),
        "path": path,
        "action": "created" if action == "created" else "modified",
        "add": add,
        "del": dele,
        "before": before[:MAX_TEXT],
        "after": after[:MAX_TEXT],
        "truncated": len(before) > MAX_TEXT or len(after) > MAX_TEXT,
    }
    # The post-write stat is the cheap fingerprint of "the disk still holds what
    # the journal says": summary() compares it before reading a single byte.
    try:
        st = os.stat(path)
        entry["after_stat"] = [int(st.st_mtime_ns), int(st.st_size)]
    except OSError:
        entry["after_stat"] = None
    with _lock:
        entries = _load(key)
        entries.append(entry)
        _save(key, entries[-MAX_ENTRIES:])
    try:
        from longrun.core import server
        server.publish("edits.recorded", key=key, path=path, action=entry["action"],
                       add=add, deleted=dele)
    except Exception:  # noqa: BLE001 — the feed must never break a write
        pass
    return {"ok": True, "add": add, "del": dele, "action": entry["action"],
            "ts": entry["ts"]}


def entries(key):
    """JAG-426: the raw journal entries for a key (oldest first), read-only."""
    return _load(key)


def drop_after(key, upto_ts):
    """JAG-426: drop the entries a rewind just unwound (ts > upto_ts).

    The journal is append-only, so a time-bounded cut is the correct way to keep
    the pre-rewind history while clearing what the rewind invalidated. Returns the
    number of entries kept.
    """
    with _lock:
        rows = _load(key)
        keep = [e for e in rows if float(e.get("ts") or 0) <= float(upto_ts or 0)]
        _save(key, keep)
        return len(keep)


def _disk_state(path, entry):
    """Does the file on disk still match what the journal last recorded?

    Returns `(state, text)` with state `clean` | `changed` | `missing`. `text` is
    the file as it is now, and is only returned when it differs AND can be
    compared (a truncated journal image cannot be diffed honestly, so the caller
    keeps the recorded counts instead of inventing new ones). The stat stored by
    `record()` makes the common case one `stat()` call and no read.
    """
    try:
        st = os.stat(path)
    except OSError:
        return "missing", None
    ref = (entry or {}).get("after_stat")
    if isinstance(ref, (list, tuple)) and len(ref) == 2:
        try:
            if [int(st.st_mtime_ns), int(st.st_size)] == [int(ref[0]), int(ref[1])]:
                return "clean", None
        except (TypeError, ValueError):
            pass
    if (entry or {}).get("truncated"):
        return "changed", None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(MAX_TEXT + 1)
    except OSError:
        return "missing", None
    return ("clean", None) if text == entry.get("after", "") else ("changed", text)


def summary(key):
    """Per-file aggregate + totals for an IDE-style change summary.

    JAG-127: each file's `add`/`del` is the NET of its first pre-image vs its
    last post-image (the same numbers the diff modal shows), not the sum of every
    intermediate edit — so the chip, the Changes list and the diff always agree.

    The list is reconciled with the DISK on every read: a file edited outside the
    harness (the editor dock, another agent, an external editor) reports
    `disk: "changed"` and its counts describe the file as it is NOW; a deleted
    file reports `disk: "missing"`. The journal is still the source of each
    file's pre-image (that is what makes reject possible), but it never claims a
    state the workspace no longer has.
    """
    with _lock:
        entries = _load(key)
    per, order = {}, []
    for x in entries:
        p = x["path"]
        if p not in per:
            per[p] = {"path": p, "action": x["action"], "add": 0, "del": 0,
                      "edits": 0, "first_ts": x["ts"], "last_ts": x["ts"],
                      "_before": x["before"], "_after": x["after"], "_last": x,
                      "_sum_add": 0, "_sum_del": 0}
            order.append(p)
        per[p]["edits"] += 1
        per[p]["last_ts"] = x["ts"]
        per[p]["_after"] = x["after"]
        per[p]["_last"] = x
        per[p]["_sum_add"] += int(x.get("add") or 0)
        per[p]["_sum_del"] += int(x.get("del") or 0)
        if x["action"] == "created":
            per[p]["action"] = "created"
    files = []
    for p in order:
        f = per[p]
        before, after = f.pop("_before"), f.pop("_after")
        add, dele = _counts(before, after)
        disk, disk_text = _disk_state(p, f.pop("_last"))
        if disk_text is not None:
            add, dele = _counts(before, disk_text)
        if not add and not dele:
            # The stored images are capped past the change (`record()` counts the
            # FULL text but STORES at most `MAX_TEXT` per image), so the net reads
            # 0 for a real change — the file must not read `+0 −0`. The same
            # fallback the diff makes, so the list and the panel agree.
            add, dele = f["_sum_add"], f["_sum_del"]
        f.pop("_sum_add"), f.pop("_sum_del")
        f["add"], f["del"] = add, dele
        f["disk"] = disk
        files.append(f)
    files.sort(key=lambda f: f["last_ts"], reverse=True)
    totals = {
        "files": len(files),
        "created": sum(1 for f in files if f["action"] == "created"),
        "modified": sum(1 for f in files if f["action"] == "modified"),
        "add": sum(f["add"] for f in files),
        "del": sum(f["del"] for f in files),
    }
    return {"key": key, "files": files, "totals": totals, "count": len(entries)}


def _lines(text):
    """Split on `\\n` ONLY, and show a carriage return as `␍`.

    `str.splitlines()` also eats `\\r`, so a CRLF→LF change diffed as identical —
    the operator clicked nine files and saw the same unchanged line. Keeping the
    `\\r` (and making it visible) is what turns that change into a real `chg` row.
    """
    parts = text.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    return [ln[:-1] + "\u240d" if ln.endswith("\r") else ln for ln in parts]


def rows(a, b, cap=MAX_ROWS):
    """Aligned left/right rows from two texts (difflib opcodes).

    Public because the Source Control panel (`core/repogit.py`) renders git diffs
    with the SAME row contract: one aligner and renderer, with side-presence flags
    on changed rows so blank source lines remain distinguishable from absent cells.

    `cap` bounds the RENDERED rows (default `MAX_ROWS`). A caller that must COUNT
    the whole file passes `cap=None`: the truncation below breaks out of the loop,
    so a change past the cap would otherwise vanish from the counts — a 550 KB
    module reported `+0 -0` in the commit panel (operator, 2026-12-05: *"nei Commit
    il deep Panel sbaglia"*).
    """
    a_lines, b_lines = _lines(a), _lines(b)
    sm = difflib.SequenceMatcher(None, a_lines, b_lines)
    rows = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                rows.append({"l": a_lines[i1 + k], "r": b_lines[j1 + k], "t": "ctx"})
        elif tag == "replace":
            n = max(i2 - i1, j2 - j1)
            for k in range(n):
                has_l, has_r = i1 + k < i2, j1 + k < j2
                rows.append({"l": a_lines[i1 + k] if has_l else "",
                             "r": b_lines[j1 + k] if has_r else "", "t": "chg",
                             "has_l": has_l, "has_r": has_r})
        elif tag == "delete":
            for k in range(i1, i2):
                rows.append({"l": a_lines[k], "r": "", "t": "del"})
        elif tag == "insert":
            for k in range(j1, j2):
                rows.append({"l": "", "r": b_lines[k], "t": "add"})
        if cap is not None and len(rows) > cap:
            rows = rows[:cap]
            rows.append({"l": "…", "r": "…", "t": "ctx"})
            break
    return rows


def _canonical_path(path: str) -> str:
    """Normalize a journal path's separators and dot segments."""
    return posixpath.normpath(str(path or "").replace("\\", "/"))


def _is_absolute_path(path: str) -> bool:
    """Recognize POSIX and Windows absolute paths after separator normalization."""
    return path.startswith("/") or bool(re.match(r"^[A-Za-z]:/", path))


def _fold(rows_out):
    """Collapse long unchanged runs — the SAME fold the Source Control panel uses."""
    from longrun.core.repogit import collapse_rows
    return collapse_rows(rows_out)


def _recorded_totals(entries):
    """The journal's own `+`/`−` for a file whose stored images are capped.

    `record()` counts on the FULL text; the pre/post images it STORES are capped
    at `MAX_TEXT`, so a change past the cap recomputes to `+0 −0`. Summing the
    entries' recorded counts is the honest reading of a capped file — a file that
    CHANGED must never read zero (the same class `49680d7ca06c` fixed for git
    blobs, where the count moved to the full alignment).
    """
    return (sum(int(e.get("add") or 0) for e in entries),
            sum(int(e.get("del") or 0) for e in entries))


def _render_rows(before, after, add, dele):
    """(folded rows, note) for one stored before/after pair.

    The FULL alignment is folded FIRST (`_fold` = `repogit.collapse_rows`) and
    capped only after: folding the capped rows instead let a change past
    `MAX_ROWS` vanish behind the cap (all-context, `+0 −0`). `note` is set only
    when a recorded change cannot be rebuilt from the stored images.
    """
    folded = _fold(rows(before, after, cap=None))
    if len(folded) > MAX_ROWS:
        folded = folded[:MAX_ROWS] + [{"l": "…", "r": "…", "t": "ctx"}]
    note = None
    if (add or dele) and not any(r.get("t") != "ctx" for r in folded):
        note = ("the change is outside the stored image window (file larger than "
                "%d chars): the counts are the journal's, the rows show the "
                "recorded context only" % MAX_TEXT)
    return folded, note


def diff(key: str, path: str, at=None) -> dict[str, Any]:
    """The before→after view for one file.

    Without `at`: the first pre-image vs the last post-image — the file's whole
    change in this session (the Changes list's reading). With `at` (a journal
    `ts`, carried by the tool result): THAT one edit only. Operator rule — a
    transcript card opens the change its own tool call made, while the whole-file
    diff belongs to the Source Control panel.
    """
    requested_path = str(path or "")
    canonical_request = _canonical_path(requested_path)
    with _lock:
        journal = _load(key)
        # (a) EXACT path match FIRST: the recorded path is what keys the entry.
        # A worktree edit records an ABSOLUTE path, which a short display path can
        # never equal — so a card that passed `args.path` fell through to (b) and
        # rebuilt the diff of whatever entry matched the suffix.
        entries = [
            item for item in journal
            if _canonical_path(item.get("path", "")) == canonical_request
        ]
        # (b) else a tail/endswith match, ONLY when it is UNIQUE. Ambiguity is an
        # error, never a guess: two journal paths sharing a suffix must not pick
        # one silently.
        if not entries and not _is_absolute_path(canonical_request):
            relative_path = canonical_request
            parts = relative_path.split("/")
            if "/" in relative_path and ".." not in parts:
                suffix = "/" + relative_path
                matches = [
                    item for item in journal
                    if _canonical_path(item.get("path", "")).endswith(suffix)
                ]
                matched_paths = {
                    _canonical_path(item.get("path", "")) for item in matches
                }
                if len(matched_paths) > 1:
                    return {
                        "error": "ambiguous edit path %s (%d journal paths)"
                        % (requested_path, len(matched_paths))
                    }
                entries = matches
    # (c) nothing matched: name the path, NEVER a fabricated zero-change diff.
    if not entries:
        return {"error": "no edits recorded for %s" % requested_path}
    try:
        want = None if at is None else float(at)
    except (TypeError, ValueError):
        want = None
    if want is not None:
        pick = min(entries, key=lambda e: abs(float(e.get("ts") or 0) - want))
        # The entry's OWN counts are authoritative: they were computed from the
        # FULL text at write time, while the stored before/after images are capped
        # (`MAX_TEXT`), so recomputing them can read `+0 −0` for a real change.
        add = int(pick.get("add") or 0)
        dele = int(pick.get("del") or 0)
        rows_out, note = _render_rows(pick["before"], pick["after"], add, dele)
        out = {"key": key, "path": requested_path, "action": pick["action"],
               "add": add, "del": dele, "edits": 1, "scope": "edit",
               "ts": pick["ts"], "disk": "clean",
               "truncated": bool(pick.get("truncated")),
               "rows": rows_out}
        if note:
            out["note"] = note
        return out
    before, after = entries[0]["before"], entries[-1]["after"]
    # Same disk reconciliation as summary(): the diff's RIGHT column is the file
    # as it is now, so an edit made outside the harness cannot be hidden behind a
    # stale recorded image. A file that no longer exists keeps the recorded image
    # — the same choice summary() makes — and is labelled `missing` instead, so
    # the list and the diff can never report different counts for one file.
    disk, disk_text = _disk_state(entries[-1]["path"], entries[-1])
    if disk_text is not None:
        after = disk_text
    add, dele = _counts(before, after)
    if not add and not dele:
        # The stored images are capped past the change: fall back to the journal's
        # own recorded counts, so a file that DID change never reads `+0 −0`.
        add, dele = _recorded_totals(entries)
    rows_out, note = _render_rows(before, after, add, dele)
    out = {"key": key, "path": requested_path, "action": entries[0]["action"],
           "add": add, "del": dele, "edits": len(entries), "disk": disk,
           "truncated": any(e.get("truncated") for e in entries),
           "rows": rows_out}
    if note:
        out["note"] = note
    return out


def undo(key, path=None):
    """Restore files to their FIRST pre-image (a created file is removed)."""
    with _lock:
        entries = _load(key)
        if not entries:
            return {"ok": False, "error": "nothing to undo"}
        targets = [path] if path else sorted({e["path"] for e in entries})
        restored, errors = [], []
        for p in targets:
            pe = [e for e in entries if e["path"] == p]
            if not pe:
                continue
            first = pe[0]
            try:
                if first["action"] == "created":
                    if os.path.isfile(p):
                        os.remove(p)
                    restored.append({"path": p, "action": "removed"})
                else:
                    # 383b95642f8b: restore the pre-image ATOMICALLY (temp + os.replace).
                    write_text(p, first["before"])
                    restored.append({"path": p, "action": "restored"})
            except OSError as e:
                errors.append({"path": p, "error": str(e)})
        keep = [e for e in entries if e["path"] not in set(targets)]
        _save(key, keep)
    try:
        from longrun.core import server
        server.publish("edits.undone", key=key, restored=len(restored))
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "restored": restored, "errors": errors}


def approve(key, path=None):
    """ACCEPT changes: drop the pending entries WITHOUT touching the files (JAG-275).

    The review flow: a change stays PENDING in the journal until the operator
    either APPROVES it (keep the file as written, forget the entry) or REJECTS it
    (`undo` -> restore the pre-image / remove a created file). Approving never
    modifies the file; it only consumes the pending diff so the list does not
    grow forever. `path=None` approves every pending file at once.
    """
    with _lock:
        entries = _load(key)
        if not entries:
            return {"ok": False, "error": "nothing to approve"}
        targets = [path] if path else sorted({e["path"] for e in entries})
        keep = [e for e in entries if e["path"] not in set(targets)]
        _save(key, keep)
    try:
        from longrun.core import server
        server.publish("edits.approved", key=key, approved=len(targets))
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "approved": targets}


def clear(key):
    with _lock:
        _save(key, [])
    return {"ok": True}


# ---------------------------------------------------------------------------
# MyArtifacts — the same journal, read as one cross-session index of what the
# harness produced. No second store: a file is an artifact because a journal
# recorded it, so the page and the Workspace change list can never disagree.
# ---------------------------------------------------------------------------

#: Suffix → the group the page shows it under. The first six follow the operator's
#: reference page (All · HTML · PPT · Document · Sheet · Video · Image); audio,
#: code and data are the formats a harness also produces. `plan.artifacts.
#: DELIVERABLE_EXTS` is NOT reused: that list exists to GRADE a turn and
#: deliberately excludes code and images, which a "my artifacts" page must show.
ARTIFACT_KINDS = (
    ("document", (".md", ".markdown", ".mdx", ".txt", ".rst", ".pdf", ".doc",
                  ".docx", ".odt", ".rtf", ".epub", ".pages", ".tex")),
    ("sheet", (".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".ods", ".numbers")),
    ("slides", (".pptx", ".ppt", ".odp", ".key")),
    ("html", (".html", ".htm", ".xhtml", ".mhtml")),
    ("image", (".png", ".jpg", ".jpeg", ".jfif", ".gif", ".webp", ".bmp", ".svg",
               ".avif", ".ico", ".tiff", ".tif", ".heic", ".heif", ".psd")),
    ("video", (".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi", ".wmv")),
    ("audio", (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus")),
    ("code", (".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".sh", ".bash",
              ".ps1", ".sql", ".go", ".rs", ".java", ".rb", ".php", ".css", ".scss",
              ".c", ".h", ".cpp", ".hpp", ".swift", ".kt", ".ipynb")),
    ("data", (".json", ".jsonl", ".ndjson", ".xml", ".yaml", ".yml", ".toml",
              ".db", ".sqlite", ".parquet", ".arrow", ".geojson")),
)
MAX_ARTIFACT_JOURNALS = 400


def _artifact_limit(limit=None):
    """Rows an artifacts view may list: the caller's request, capped by config.

    The cap is `limits.artifacts_list_limit` (`model/context_limits.py` is its ONE
    reader; the row AND the env override live in `config/tools.yaml`). This
    replaced a hardcoded 500 in the WebUI and a fixed 2000-row ceiling here
    (operator, 2026-12-07: *"perche la pagina mostra solo 500 … niente hardcoding,
    settabile dalla webui"*): no number on this path is a literal, and raising it
    in Settings ▸ Harness (or the config file) lists a whole large workspace.
    `None` / a non-positive value -> the cap; a larger request -> the cap.
    """
    from longrun.model import context_limits as _cl
    cap = _cl.limit("artifacts_list_limit")
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = cap
    if n < 1:
        n = cap
    return min(n, cap)


def kind_of(path):
    """The artifact group a produced file belongs to (`other` when unknown)."""
    suffix = os.path.splitext(str(path or ""))[1].lower()
    for kind, exts in ARTIFACT_KINDS:
        if suffix in exts:
            return kind
    return "other"


def _journal_keys():
    """Every journal key present on disk, the most recently written first."""
    try:
        names = [n for n in os.listdir(_dir()) if n.endswith(".json")]
    except OSError:
        return []
    rows = []
    for name in names:
        p = os.path.join(_dir(), name)
        try:
            rows.append((os.path.getmtime(p), name[:-5]))
        except OSError:
            continue
    rows.sort(reverse=True)
    return [key for _mtime, key in rows]


def artifacts(limit=None, session=None, kind=None, query=None):
    """One row per (session, path) the harness produced, newest first.

    Fields: `session`, `path`, `name`, `kind`, `action` (created|modified),
    `edits` (how many journal entries name it), `ts` (last write), `size` and
    `exists` (read from the disk NOW — a card never claims a file that is gone).
    """
    limit = _artifact_limit(limit)
    keys = [str(session)] if session else _journal_keys()[:MAX_ARTIFACT_JOURNALS]
    needle = str(query or "").strip().lower()
    rows = {}
    for key in keys:
        for e in _load(key):
            path = str(e.get("path") or "")
            if not path:
                continue
            k = kind_of(path)
            if kind and kind != "all" and k != kind:
                continue
            if needle and needle not in path.lower():
                continue
            rec = rows.get((key, path))
            if rec is None:
                rec = {"session": key, "path": path, "name": os.path.basename(path),
                       "kind": k, "action": e.get("action") or "modified",
                       "edits": 0, "ts": 0.0}
                rows[(key, path)] = rec
            rec["edits"] += 1
            rec["ts"] = max(rec["ts"], float(e.get("ts") or 0.0))
            if e.get("action") == "created":
                rec["action"] = "created"
    out = list(rows.values())
    for rec in out:
        try:
            rec["size"], rec["exists"] = int(os.path.getsize(rec["path"])), True
        except OSError:
            rec["size"], rec["exists"] = 0, False
    out.sort(key=lambda r: r["ts"], reverse=True)
    out = out[:limit]
    # The chips count what the page can actually SHOW, never the unlisted tail: a
    # "Code 1099" chip that filters down to 120 rows would be a second truth.
    kinds = {}
    for rec in out:
        kinds[rec["kind"]] = kinds.get(rec["kind"], 0) + 1
    return {"artifacts": out, "count": len(rows), "kinds": kinds, "scope": "journal",
            "limit": limit}


#: Folders a WORKSPACE scan never enters: VCS, dependency trees, build output and
#: caches. Everything else is walked, hidden folders included — a proposal HTML
#: lives under `.agent/docs/proposals/`, and skipping dot-folders hid it.
WORKSPACE_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv",
                       ".pytest_cache", ".mypy_cache", "build", "dist", "target",
                       ".next", ".cache", ".idea", ".vscode", ".DS_Store"}
#: Workspace-relative paths that are harness CHURN, not artifacts: logs, scratch,
#: benchmark clones and the data home. They would bury every real deliverable.
WORKSPACE_SKIP_PATHS = {".agent/trash", ".agent/logs", ".agent/BENCHMARKS/runs",
                        ".agent/docs/research/runs", "data", "runs", "trash"}
#: A skipped folder may EXPOSE one subfolder: `trash/artifacts-demo` holds the
#: operator's dummy artifacts, which must show in My Artifacts while the 1 500+
#: scratch files around them stay out. Paths here (and everything under them)
#: are walked even though an ancestor is in WORKSPACE_SKIP_PATHS.
WORKSPACE_KEEP_PATHS = {"trash/artifacts-demo"}
MAX_WORKSPACE_FILES = 20000
_ARTIFACT_EXTS = frozenset(ext for _kind, exts in ARTIFACT_KINDS for ext in exts)


def _under(path, root):
    return path == root or path.startswith(root + "/")


def _dir_walkable(rel):
    """May the scan enter this workspace-relative directory?"""
    if any(_under(rel, k) for k in WORKSPACE_KEEP_PATHS):
        return True
    if any(_under(rel, p) for p in WORKSPACE_SKIP_PATHS):
        # inside a churn folder: descend only toward an explicitly kept subtree
        return any(k.startswith(rel + "/") for k in WORKSPACE_KEEP_PATHS)
    return True


def _files_walkable(rel):
    """May files DIRECTLY in this directory become artifact rows?"""
    if any(_under(rel, k) for k in WORKSPACE_KEEP_PATHS):
        return True
    return not any(_under(rel, p) for p in WORKSPACE_SKIP_PATHS)


def _provenance():
    """abs path → {session, action, edits, ts} for everything the journals recorded.

    One pass, so a workspace card that WAS produced by a session still says which
    one and whether it was created or edited. A path found on disk with no entry
    here is simply a file in the folder — the page never invents a session for it.
    """
    own = {}
    for key in _journal_keys()[:MAX_ARTIFACT_JOURNALS]:
        for e in _load(key):
            path = str(e.get("path") or "")
            if not path:
                continue
            rec = own.get(path)
            if rec is None:
                rec = {"session": key, "action": e.get("action") or "modified",
                       "edits": 0, "ts": 0.0}
                own[path] = rec
            rec["edits"] += 1
            rec["ts"] = max(rec["ts"], float(e.get("ts") or 0.0))
            if e.get("action") == "created":
                rec["action"] = "created"
    return own


def _scan_root(root, kind=None, needle="", own=None, cap=MAX_WORKSPACE_FILES):
    """One bounded walk of `root`; returns `(rows, scanned, capped)`.

    Every row carries `workspace` — the root it was found UNDER — so a union of
    folders can say which work a file belongs to. `cap` is how many entries this
    walk may look at, so several roots can share one budget.
    """
    own = own if own is not None else {}
    rows, scanned = [], 0
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/")
        rel = "" if rel == "." else rel
        dirnames[:] = [d for d in dirnames
                       if d not in WORKSPACE_SKIP_DIRS
                       and _dir_walkable((rel + "/" + d).lstrip("/"))]
        if not _files_walkable(rel):
            continue                    # a churn folder itself holds no artifacts
        for name in filenames:
            scanned += 1
            if scanned > cap:
                return rows, scanned, True
            if os.path.splitext(name)[1].lower() not in _ARTIFACT_EXTS:
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            k = kind_of(full)
            if kind and kind != "all" and k != kind:
                continue
            if needle and needle not in full.lower():
                continue
            p = own.get(full)
            rows.append({"session": (p or {}).get("session"),
                         "path": full, "name": name, "kind": k,
                         "action": (p or {}).get("action"),
                         "edits": (p or {}).get("edits", 0),
                         "ts": st.st_mtime, "size": int(st.st_size),
                         "exists": True, "workspace": root,
                         "source": "journal" if p else "workspace"})
    return rows, scanned, False


def _count_kinds(rows):
    kinds = {}
    for rec in rows:
        kinds[rec["kind"]] = kinds.get(rec["kind"], 0) + 1
    return kinds


def workspace_artifacts(workspace, limit=None, kind=None, query=None):
    """Every artifact-typed FILE under `workspace`, newest first.

    The journal only knows paths a harness write named, so a report generated by a
    script, a proposal HTML built by a tool, or anything that predates the session
    was invisible (operator: *"why i cant se teh html from prolosra? My artifacts
    see all files in the workspace"*). This scans the folder itself, bounded and
    filtered to the kinds the page understands, and attaches journal provenance
    where it exists — one row per file, `source` says which half it came from.
    """
    limit = _artifact_limit(limit)
    root = os.path.abspath(os.path.expanduser(str(workspace or "")))
    if not root or not os.path.isdir(root):
        return {"artifacts": [], "count": 0, "kinds": {}, "scope": "workspace",
                "workspace": root, "error": "not a directory: %s" % (workspace or "")}
    rows, scanned, capped = _scan_root(root, kind, str(query or "").strip().lower(),
                                       _provenance(), MAX_WORKSPACE_FILES)
    rows.sort(key=lambda r: r["ts"], reverse=True)
    shown = rows[:limit]
    return {"artifacts": shown, "count": len(rows), "kinds": _count_kinds(shown),
            "scope": "workspace", "workspace": root, "limit": limit,
            "scanned": scanned, "capped": capped}


def workspaces_artifacts(roots, limit=None, kind=None, query=None):
    """The UNION of several workspaces — "all sessions" — one row per file.

    The operator's two questions are two folders: the folder of the session the
    rail has open, and every session's folder at once (*"session show files in the
    workspace of the session selected in session panel. all consider all session
    workspaces files"*). This walks each distinct root once:

      * nested roots are dropped (a workspace inside another workspace would list
        the same file twice);
      * EVERY root gets its own `MAX_WORKSPACE_FILES` entry budget, the same one
        the single-folder page has, and a root that hits it does not stop the
        others. One SHARED budget looked cheaper and was a defect: the first big
        project ate it and every later folder was skipped, so "all sessions" came
        back missing the HTML that "this session" showed — an answer that is not
        a superset of its own parts (operator, 2026-11-14: *"all sessions doesnt
        have the html instead the current session has that impossible since all
        session contains the specific session"*);
      * each row says which root it was found under (`workspace`), so a card from
        another project is never mistaken for this one's.
    """
    limit = _artifact_limit(limit)
    clean = []
    for r in (roots or []):
        try:
            p = os.path.abspath(os.path.expanduser(str(r or "")))
        except (TypeError, ValueError):
            continue
        if p and os.path.isdir(p):
            p = os.path.realpath(p)
            if p not in clean:
                clean.append(p)
    # Outermost first, so a nested workspace is recognised as already covered.
    kept = []
    for p in sorted(clean, key=len):
        if not any(p == k or p.startswith(k.rstrip(os.sep) + os.sep) for k in kept):
            kept.append(p)
    needle = str(query or "").strip().lower()
    own = _provenance()
    rows, scanned, capped = [], 0, False
    for root in kept:
        got, seen, cut = _scan_root(root, kind, needle, own, MAX_WORKSPACE_FILES)
        rows.extend(got)
        scanned += seen
        capped = capped or cut
    rows.sort(key=lambda r: r["ts"], reverse=True)
    shown = rows[:limit]
    return {"artifacts": shown, "count": len(rows), "kinds": _count_kinds(shown),
            "scope": "sessions", "workspaces": kept, "limit": limit,
            "scanned": scanned, "capped": capped}
