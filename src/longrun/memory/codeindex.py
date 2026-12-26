"""CODEBASE index — PER WORKSPACE (JAG-400) — stdlib only.

One sqlite DB per workspace PATH (``data/codebase/<hash>.db``), kept OUTSIDE the
user's project in the app data dir. Each workspace gets a different, fully isolated
index. Retrieval is
SQLite **FTS5** (``bm25()`` + ``snippet()``); vectors are optional (``model.embed``)
and make retrieval hybrid (bm25 + cosine fused with RRF).
"""
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable

from longrun.memory import chunk as _chunk
from longrun.memory import indexcfg as _cfg
from longrun.memory import sqlkit as _sqlkit
from longrun.memory import vectors as _vec
from longrun.util import paths

LOCK = threading.RLock()
# JAG-415b: minimum age before an auto-index refresh re-walks the whole workspace.
# 2026-12-18 (operator: "no hardcode … synced in real time"): config key
# `codeindex_fresh_window_s`, read live at every check.
FRESH_WINDOW_DEFAULT_S = 15


def fresh_window_s():
    """Seconds the index counts as fresh before a re-walk (config, live)."""
    return max(0, _cfg.tuning_int("codeindex_fresh_window_s", FRESH_WINDOW_DEFAULT_S))


def _slug(ws):
    return hashlib.sha1(os.path.realpath(ws).encode("utf-8", "replace")).hexdigest()[:16]


def db_path(ws):
    """The DB for this workspace (deterministic per path, outside the project)."""
    os.makedirs(paths.CODEBASE_DIR, exist_ok=True)
    return os.path.join(paths.CODEBASE_DIR, _slug(ws) + ".db")


def _connect(ws):
    """Open this workspace's index DB with the shared opener (JAG-483)."""
    return _sqlkit.connect(db_path(ws))


def _init(db):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, hash TEXT, lang TEXT);
        CREATE TABLE IF NOT EXISTS chunks(
            id INTEGER PRIMARY KEY, path TEXT, lang TEXT, kind TEXT, name TEXT,
            start INTEGER, end INTEGER, tokens INTEGER, text TEXT, vec BLOB);
        CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
        """
    )
    try:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, name, path)")
        db.commit()
        return True
    except sqlite3.OperationalError:
        db.commit()
        return False


def _has_fts(db):
    """True when this workspace DB carries the FTS5 shadow (shared with the KB)."""
    return _sqlkit.has_fts(db)


def _set_meta(db, pairs):
    import json
    for k, v in pairs.items():
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (k, json.dumps(v)))
    db.commit()


def _get_meta(db, key, default=None):
    import json
    try:
        row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default
    except Exception:  # noqa: BLE001
        return default


def _drop_path(db, path):
    ids = [r["id"] for r in db.execute("SELECT id FROM chunks WHERE path=?", (path,))]
    if ids and _has_fts(db):
        db.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in ids])
    db.execute("DELETE FROM chunks WHERE path=?", (path,))
    db.execute("DELETE FROM files WHERE path=?", (path,))


def _insert_chunks(db, path, lang, kind, pieces, fts):
    """Insert this file's chunks; returns the new row ids (shared with the KB)."""
    return _sqlkit.insert_chunks(db, pieces, path, lang, kind, fts)


def build(ws: str, force: bool = False,
          progress: Callable[[dict], None] | None = None) -> dict:
    """(Re)index the workspace incrementally. Returns the status dict."""
    cfg = _cfg.load_config()
    globs = cfg
    maxk = cfg.get("max_file_kb") or 512
    started = time.monotonic()

    def emit(phase: str, **details: object) -> None:
        if progress:
            try:
                progress({"phase": phase, **details})
            except Exception:  # noqa: BLE001 — progress reporting must not break indexing
                pass

    with LOCK:
        db = _connect(ws)
        try:
            fts = _init(db)
            ws = os.path.realpath(ws)
            seen = set()
            scanned = 0
            newest = 0.0
            emit("scan", scanned_files=scanned)
            for rel, abspath, lang, kind in _chunk.walk(
                    ws, globs, exclude_tests=bool(cfg.get("exclude_tests", True))):
                scanned += 1
                seen.add(abspath)
                try:
                    st = os.stat(abspath)
                except OSError:
                    continue
                # Baseline for `freshness()`: the newest mtime the index has SEEN.
                if st.st_mtime > newest:
                    newest = st.st_mtime
                row = db.execute("SELECT mtime, size FROM files WHERE path=?", (abspath,)).fetchone()
                # JAG-415b: compare the RAW mtimes (float), not int()-truncated seconds,
                # or a sub-second edit is missed and stale chunks survive.
                if row and not force and abs(float(row["mtime"]) - st.st_mtime) < 1e-6 and row["size"] == st.st_size:
                    continue
                text = _chunk.read_text(abspath, maxk)
                if text is None:
                    # 58939bb796b6: a binary document (scanned PDF, image-only doc) whose
                    # extraction yields NO text produces no chunks — but it MUST
                    # still be recorded. Otherwise the mtime/size short-circuit
                    # above never matches it and the file is RE-extracted (docling
                    # layout + OCR, ~40 MB of unreleased RSS per pass) on EVERY
                    # background rebuild: measured 2026-12-02, an image-only PDF in
                    # a watched workspace drove `longrun` to 25 GB RSS (+202 MB/min).
                    _drop_path(db, abspath)
                    db.execute("INSERT OR REPLACE INTO files(path, mtime, size, hash, lang) VALUES(?,?,?,?,?)",
                               (abspath, st.st_mtime, st.st_size, "", lang))
                    continue
                _drop_path(db, abspath)
                ids = _insert_chunks(db, abspath, lang, kind, _chunk.chunk_file(text, lang, kind, cfg), fts)
                db.execute("INSERT OR REPLACE INTO files(path, mtime, size, hash, lang) VALUES(?,?,?,?,?)",
                           (abspath, st.st_mtime, st.st_size,
                            hashlib.sha1(text.encode("utf-8", "replace")).hexdigest(), lang))
                del ids
                if scanned % 25 == 0:
                    emit("scan", scanned_files=scanned)
            for r in db.execute("SELECT path FROM files").fetchall():
                if r["path"] not in seen:
                    _drop_path(db, r["path"])
            file_count = db.execute("SELECT count(*) AS n FROM files").fetchone()["n"]
            chunk_count = db.execute("SELECT count(*) AS n FROM chunks").fetchone()["n"]
            em = _cfg.embed_model()
            # 09c53a1285a2: a model switch used to ORPHAN every vector — build only
            # embeds `vec IS NULL`, so old-model vectors stayed and every
            # query compared a new-model question vector against wrong-model
            # chunk vectors (cos() dim-guards to 0: silent lexical fallback
            # after paying for the new embeddings). On a model change, drop
            # the vectors so this pass re-embeds them under the new model.
            try:
                prev = _get_meta(db, "embed_model")
                if em and prev and em != prev:
                    db.execute("UPDATE chunks SET vec=NULL WHERE vec IS NOT NULL")
            except Exception:  # noqa: BLE001 — invalidation must never break a build
                pass
            embed_err = None
            embedded_now = 0
            if em:
                # JAG-403j: a failing embedder (missing key / no local server) must
                # NEVER break the build — degrade to bm25-only.
                # JAG-403k: but the failure is RECORDED (meta) instead of silently
                # swallowed, so `status()`/the UI can show that vectors are missing.
                try:
                    rows = [(r["id"], r["text"]) for r in db.execute("SELECT id, text FROM chunks WHERE vec IS NULL")]
                    emit("embedding", files=file_count, scanned_files=scanned,
                         chunks=chunk_count, embedded=0, total_embeddings=len(rows))
                    embedded_now = _embed_chunks(
                        db, rows, em, int(cfg.get("embed_batch") or 32),
                        scope="codebase", scope_id=str(ws), op="build",
                        progress=lambda done, total: emit(
                            "embedding", files=file_count, scanned_files=scanned,
                            chunks=chunk_count, embedded=done, total_embeddings=total))
                    if embedded_now < len(rows):
                        # 2026-12-09 (operator: "the build leaves an error but the
                        # panel never says why"): the count alone hid the provider's
                        # own reason (403/key limit, timeout, bad payload). Carry it.
                        reason = ""
                        try:
                            from longrun.model import embed as _embed
                            reason = _embed.last_error()
                        except Exception:  # noqa: BLE001 — a label must not break the build
                            reason = ""
                        embed_err = "Embedding incomplete: %d of %d chunks completed" % (
                            embedded_now, len(rows))
                        if reason:
                            embed_err += " \u2014 " + reason
                except Exception as e:  # noqa: BLE001
                    embed_err = "%s: %s" % (type(e).__name__, e)
            else:
                emit("lexical", files=file_count, scanned_files=scanned,
                     chunks=chunk_count, embedded=0, total_embeddings=0)
            db.commit()
            _set_meta(db, {"built_at": time.time(), "embed_model": em, "dim": _dim(db),
                           "fts": bool(fts), "workspace": ws, "embed_error": embed_err,
                           "newest_mtime": newest})
            result = status(ws)
            emit("complete", files=result.get("files", 0),
                 chunks=result.get("chunks", 0), embedded=result.get("embedded", 0),
                 embed_error=embed_err,
                 duration_ms=int((time.monotonic() - started) * 1000))
            return result
        finally:
            db.close()


_dim = _vec.dim
_embed_chunks = _vec.embed_chunks


def ensure_fresh(ws):
    """JAG-415: incrementally refresh the workspace index, WAITING for any build
    already in flight (even one started by another agent or thread).

    Called by the agent's ``index`` tool right before a search, so a search never
    runs against a stale or half-built index: concurrent agents on the same
    workspace serialize on ``build``'s lock. A no-op when auto-index is disabled.
    A build failure must NEVER break the search — it degrades to the existing
    index (the caller searches whatever is there).
    """
    if not _cfg.auto_index():
        return None
    # JAG-415b: cheap debounce. ``build`` walks the WHOLE workspace tree, so a burst
    # of searches must not re-walk it every time; skip a rebuild that ran moments ago.
    try:
        st = status(ws)
        built = st.get("built_at")
        if built and (time.time() - float(built)) < fresh_window_s():
            return st
    except Exception:  # noqa: BLE001 — a bad status must not block the build
        pass
    try:
        return build(ws)
    except Exception:  # noqa: BLE001 — the search must still run on the old index
        return None


def search(ws, query, k=8, kind=None, embed_model=None):
    """Top-k chunks for `query` in THIS workspace. bm25, or bm25+cosine (RRF)."""
    query = str(query or "").strip()
    out = {"query": query, "results": [], "mode": "bm25"}
    if not query:
        return out
    db = _connect(ws)
    try:
        _init(db)
        if not db.execute("SELECT 1 FROM chunks LIMIT 1").fetchone():
            return out
        terms = _sqlkit.terms(query)
        rows = []
        if terms and _has_fts(db):
            fts_q = _sqlkit.fts_match(terms)
            sql = ("SELECT c.id, c.path, c.lang, c.kind, c.name, c.start, c.end, c.text, "
                   "bm25(chunks_fts, 1.0, 3.0, 2.0) AS rank, "
                   "snippet(chunks_fts, 0, '\u00ab', '\u00bb', '\u2026', 14) AS snip "
                   "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
                   "WHERE chunks_fts MATCH ?")
            args = [fts_q]
            if kind:
                sql += " AND c.kind = ?"
                args.append(kind)
            sql += " ORDER BY rank LIMIT ?"
            args.append(max(k * 5, 30))
            rows = [dict(r) for r in db.execute(sql, args)]
        elif terms:
            like = " OR ".join(["text LIKE ?"] * len(terms))
            args = ["%" + t + "%" for t in terms]
            sql = ("SELECT id, path, lang, kind, name, start, end, text, 0 AS rank, "
                   "substr(text,1,160) AS snip FROM chunks WHERE " + like)
            if kind:
                sql += " AND kind=?"
                args.append(kind)
            sql += " LIMIT ?"
            args.append(max(k * 5, 30))
            rows = [dict(r) for r in db.execute(sql, args)]
        else:
            return out
        # JAG-530: a chunk whose source file no longer exists is NOT a hit. Live
        # audit: `index.search QWXZLEMON47` kept returning `_idx_probe.md:1` after
        # that file was deleted (a rebuild pruned it, a search did not), so the
        # agent could cite a file that is not on disk. Existence is cheap to check
        # and is the ground truth the index is only a cache of.
        rows = [r for r in rows if os.path.isfile(r["path"])]
        if not rows:
            return out
        ref = embed_model if embed_model is not None else _cfg.embed_model()
        if ref and rows:
            # JAG-483: the query vector, the candidate vectors and the RRF fusion are
            # the SAME mechanic the knowledge base runs — see memory/vectors.py.
            qv = _vec.query_vector(ref, query)
            if qv and _vec.fuse_rrf(rows, _vec.vecs_for(db, [x["id"] for x in rows]), qv):
                out["mode"] = "hybrid"
        for r in rows[:k]:
            score = r.get("rrf")
            out["results"].append({
                "path": r["path"], "name": r["name"], "kind": r["kind"], "lang": r["lang"],
                "start": r["start"], "end": r["end"],
                "score": round(score, 6) if score is not None else round(-(r["rank"] or 0), 6),
                "snippet": r.get("snip") or (r["text"] or "")[:200],
            })
        return out
    finally:
        db.close()


def status(ws):
    p = db_path(ws)
    out = {"workspace": os.path.realpath(ws), "db": p, "exists": os.path.isfile(p),
           "embed_model": _cfg.embed_model(), "files": 0, "chunks": 0, "embedded": 0,
           "dim": 0, "built_at": None, "fts": False, "size_kb": 0, "embed_error": None,
           "newest_mtime": None}
    if not out["exists"]:
        return out
    try:
        out["size_kb"] = round(os.path.getsize(p) / 1024.0, 1)
    except OSError:
        pass
    db = _connect(ws)
    try:
        _init(db)
        out["files"] = db.execute("SELECT count(*) c FROM files").fetchone()["c"]
        out["chunks"] = db.execute("SELECT count(*) c FROM chunks").fetchone()["c"]
        out["embedded"] = db.execute("SELECT count(*) c FROM chunks WHERE vec IS NOT NULL").fetchone()["c"]
        out["dim"] = _dim(db)
        out["built_at"] = _get_meta(db, "built_at")
        out["fts"] = bool(_get_meta(db, "fts", _has_fts(db)))
        out["embed_error"] = _get_meta(db, "embed_error")
        out["newest_mtime"] = _get_meta(db, "newest_mtime")
        return out
    finally:
        db.close()


def freshness(ws, budget_s=0.5, max_files=20000):
    """Is the index older than the tree? Bounded, never raises.

    The background watcher answers this by construction, so the caller only asks
    when the watcher cannot (off, missing, or its last pass is old). Even then the
    scan is CAPPED: `budget_s` and `max_files` stop it early and `partial` says so,
    so a status call never turns into a full walk on a huge workspace.

    The verdict compares the newest mtime in the tree with the newest mtime the
    last build SAW (`newest_mtime`). DBs built before that key existed fall back
    to `built_at`, which is a safe superset (anything edited after the build).
    """
    out = {"checked": 0, "partial": False, "stale": False, "newer_files": 0,
           "indexed_newest": None, "indexed_at": None}
    try:
        real = os.path.realpath(ws)
    except OSError:
        return out
    if not os.path.isfile(db_path(ws)):
        out["stale"] = True
        out["reason"] = "no index yet"
        return out
    db = _connect(ws)
    try:
        _init(db)
        built = _get_meta(db, "built_at")
        newest = _get_meta(db, "newest_mtime")
    except Exception as e:  # noqa: BLE001 — a broken DB must not break status
        out["error"] = "%s: %s" % (type(e).__name__, e)
        return out
    finally:
        db.close()
    out["indexed_at"] = built
    out["indexed_newest"] = newest
    if not built:
        out["stale"] = True
        out["reason"] = "no index yet"
        return out
    ref = float(newest) if newest is not None else float(built)
    cfg = _cfg.load_config()
    t0 = time.monotonic()
    try:
        for _rel, abspath, _lang, _kind in _chunk.walk(
                real, cfg, exclude_tests=bool(cfg.get("exclude_tests", True))):
            out["checked"] += 1
            try:
                if os.stat(abspath).st_mtime > ref + 1e-6:
                    out["newer_files"] += 1
            except OSError:
                pass
            if out["checked"] >= max_files or (time.monotonic() - t0) >= budget_s:
                out["partial"] = True
                break
    except Exception as e:  # noqa: BLE001 — freshness is advisory, never fatal
        out["error"] = "%s: %s" % (type(e).__name__, e)
        return out
    out["stale"] = out["newer_files"] > 0
    return out


def list_files(ws):
    """Every indexed file: path, language, chunk count."""
    db = _connect(ws)
    try:
        _init(db)
        rows = db.execute(
            "SELECT f.path AS path, f.lang AS lang, count(c.id) AS chunks "
            "FROM files f LEFT JOIN chunks c ON c.path = f.path "
            "GROUP BY f.path ORDER BY chunks DESC, f.path").fetchall()
        return {"workspace": os.path.realpath(ws), "files": [dict(r) for r in rows]}
    finally:
        db.close()


def clear(ws):
    with LOCK:
        db = _connect(ws)
        try:
            _sqlkit.reset_tables(db, ("chunks", "chunks_fts", "files", "meta"), _init)
            return {"ok": True, "workspace": os.path.realpath(ws)}
        finally:
            db.close()


# --------------------------------------------------- ONE derived index (P3) --
# J168.2.4 / P3 (A26 T6 proposal criteria 8-10; J167 research §4). The two index
# stores keep their `vec` blob INLINE and a contentless FTS5 shadow. This section
# builds ONE derived index with FTS5 EXTERNAL-CONTENT (the text lives once, in
# `chunks`), a SEPARATE `chunk_vec` table (vectors droppable/rebuildable without
# rewriting chunk rows) and an HONEST embed meta. A rebuild runs in a TEMP dir
# first and is proven by a `VACUUM INTO` backup; legacy DBs are QUARANTINED
# (renamed), never deleted. Opt-in: nothing here runs until `single_index: true`.

_SINGLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, hash TEXT, lang TEXT);
CREATE TABLE IF NOT EXISTS chunks(
    id INTEGER PRIMARY KEY, path TEXT, lang TEXT, kind TEXT, name TEXT,
    start INTEGER, end INTEGER, tokens INTEGER, text TEXT);
CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
CREATE TABLE IF NOT EXISTS chunk_vec(chunk_id INTEGER PRIMARY KEY, vec BLOB, dim INTEGER);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, name, path, content='chunks', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text, name, path) VALUES (new.id, new.text, new.name, new.path);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, name, path)
        VALUES ('delete', old.id, old.text, old.name, old.path);
END;
CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, name, path)
        VALUES ('delete', old.id, old.text, old.name, old.path);
    INSERT INTO chunks_fts(rowid, text, name, path) VALUES (new.id, new.text, new.name, new.path);
END;
"""


def single_index_enabled():
    """True when the ONE derived index is switched on (config, live)."""
    return bool(_cfg.load_config().get("single_index"))


def single_index_path():
    """The one derived index DB path (config `index_db`, else the data home)."""
    p = str(_cfg.load_config().get("index_db") or "").strip()
    if p:
        return p
    return os.path.join(paths.DATA_DIR, "index", "longrun-index.db")


def init_single_index(db):
    """Create the single-index schema (external-content FTS5 + separate chunk_vec)."""
    db.executescript(_SINGLE_SCHEMA)
    db.commit()
    return True


def embed_meta(db, embedded, total, excluded=None):
    """Write HONEST embed meta: real counts + a named per-chunk exclusion list.

    Replaces the stale bare `\"N of M\"` string with a structured record so a
    reader can tell embedded from excluded, and WHY a chunk was excluded.
    """
    excluded = list(excluded or [])
    err = {"embedded": int(embedded), "total": int(total),
           "excluded": len(excluded)}
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)",
               ("embed_error", json.dumps(err)))
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)",
               ("embed_excluded", json.dumps(excluded)))
    db.commit()
    return err


def _insert_single_chunks(db, path, lang, kind, pieces):
    """Insert chunk pieces into the single-index `chunks` (FTS follows via triggers)."""
    ids = []
    for p in pieces or []:
        text = p.get("text") or ""
        if not text.strip():
            continue
        cur = db.execute(
            "INSERT INTO chunks(path, lang, kind, name, start, end, tokens, text) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (path, lang, kind, p.get("name") or "", int(p.get("start") or 0),
             int(p.get("end") or 0), max(1, len(text) // 4), text))
        ids.append(cur.lastrowid)
    return ids


def rebuild_in_temp(ws, dest_dir=None):
    """Rebuild the ONE derived index in a TEMP dir from sources alone.

    Never writes the live data home: `dest_dir` (or a fresh temp dir) holds the
    new DB. Returns `{db, files, chunks, size_kb}` — the parity numbers a switch
    is judged on, measured on the rebuilt DB itself.
    """
    cfg = _cfg.load_config()
    maxk = cfg.get("max_file_kb") or 512
    dest_dir = dest_dir or tempfile.mkdtemp(prefix="longrun-index-")
    os.makedirs(dest_dir, exist_ok=True)
    dbp = os.path.join(dest_dir, "longrun-index.db")
    if os.path.exists(dbp):
        os.remove(dbp)
    db = _sqlkit.connect(dbp)
    try:
        init_single_index(db)
        ws = os.path.realpath(ws)
        files = 0
        for rel, abspath, lang, kind in _chunk.walk(
                ws, cfg, exclude_tests=bool(cfg.get("exclude_tests", True))):
            try:
                st = os.stat(abspath)
            except OSError:
                continue
            text = _chunk.read_text(abspath, maxk)
            files += 1
            if text is None:
                db.execute("INSERT OR REPLACE INTO files(path, mtime, size, hash, lang) "
                           "VALUES(?,?,?,?,?)", (abspath, st.st_mtime, st.st_size, "", lang))
                continue
            _insert_single_chunks(db, abspath, lang, kind,
                                  _chunk.chunk_file(text, lang, kind, cfg))
            db.execute("INSERT OR REPLACE INTO files(path, mtime, size, hash, lang) "
                       "VALUES(?,?,?,?,?)",
                       (abspath, st.st_mtime, st.st_size,
                        hashlib.sha1(text.encode("utf-8", "replace")).hexdigest(), lang))
        db.commit()
        chunk_count = db.execute("SELECT count(*) c FROM chunks").fetchone()["c"]
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)",
                   ("built_at", json.dumps(time.time())))
        db.commit()
        return {"db": dbp, "files": files, "chunks": chunk_count,
                "size_kb": round(os.path.getsize(dbp) / 1024.0, 1)}
    finally:
        db.close()


def backup_vacuum_into(src_db, dest_db):
    """Prove a backup with `VACUUM INTO` (a consistent copy, no live lock)."""
    try:
        if os.path.exists(dest_db):
            os.remove(dest_db)
        db = _sqlkit.connect(src_db)
        try:
            db.execute("VACUUM INTO ?", (dest_db,))
        finally:
            db.close()
        return {"ok": True, "from": src_db, "to": dest_db,
                "size_kb": round(os.path.getsize(dest_db) / 1024.0, 1)}
    except Exception as e:  # noqa: BLE001 — a failed backup is reported, never hidden
        return {"ok": False, "from": src_db, "to": dest_db,
                "error": "%s: %s" % (type(e).__name__, e)}


def quarantine_legacy(paths_in):
    """Rename legacy DBs aside (never delete); a missing path is a no-op."""
    moved = []
    for p in paths_in or []:
        if not p or not os.path.isfile(p):
            continue
        dest = p + ".quarantined-%d" % int(time.time())
        try:
            os.replace(p, dest)
            moved.append({"from": p, "to": dest})
        except OSError:
            continue
    return {"quarantined": moved}
