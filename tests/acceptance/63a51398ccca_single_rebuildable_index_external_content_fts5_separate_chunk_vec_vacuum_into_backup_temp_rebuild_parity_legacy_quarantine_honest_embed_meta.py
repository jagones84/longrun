#!/usr/bin/env python3
"""63a51398ccca — one rebuildable index: external-content FTS5 + separate chunk_vec.

J168.2.4 / P3 (A26 T6 proposal, criteria 8-10; J167 research §4). The two index
stores (per-workspace codebase, global knowledge) each keep their `vec` blob
INLINE in `chunks` and a contentless FTS5 shadow. The proposal is ONE derived
index DB with:

  * FTS5 **external-content** (`content='chunks', content_rowid='id'`) so the
    index text lives ONCE (in `chunks`), never duplicated into the FTS shadow;
  * a SEPARATE `chunk_vec(chunk_id, vec, dim)` table, so vectors are droppable /
    rebuildable without rewriting the chunk rows;
  * an HONEST embed meta (`embed_error` reflects real embedded/total/excluded
    counts, never the stale `0 of N` string) plus a named `embed_excluded` list;
  * a REBUILD-IN-TEMP path and a `VACUUM INTO` backup proof, so a switch is
    proven before it happens and legacy DBs are QUARANTINED (renamed), never
    deleted.

Deterministic: temp data dir + temp workspace, no model, server or network.
Run: python3 tests/acceptance/63a51398ccca_single_rebuildable_index_....py
"""
import json
import os
import sqlite3
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-j16824-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_CODEBASE_DIR"] = os.path.join(TMP, "codebase")
os.environ["LONGRUN_KNOWLEDGE_DIR"] = os.path.join(TMP, "knowledge")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import codeindex as ci   # noqa: E402
from longrun.memory import indexcfg          # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# A small fake workspace: two python files + one markdown, enough for parity.
WS = os.path.join(TMP, "ws")
os.makedirs(os.path.join(WS, "pkg"), exist_ok=True)
open(os.path.join(WS, "pkg", "alpha.py"), "w").write(
    "def alpha_fn(x):\n    \"\"\"alpha docstring sentinel ALPHAQWX\"\"\"\n    return x + 1\n")
open(os.path.join(WS, "pkg", "beta.py"), "w").write(
    "class BetaThing:\n    \"\"\"beta sentinel BETAZQX\"\"\"\n    pass\n")
open(os.path.join(WS, "README.md"), "w").write(
    "# Readme\n\nmarkdown sentinel GAMMAQWX body text.\n")

# --- config: the single-index keys exist and are opt-in ----------------------
cfg = indexcfg.load_config()
check("config exposes `single_index` (opt-in flag)", "single_index" in cfg, sorted(cfg)[:5])
check("single_index defaults to OFF (no live behaviour change)",
      cfg.get("single_index") in (False, "false", 0, "0", None))
check("config exposes `index_db` (the one derived index path)", "index_db" in cfg)
check("config exposes `legacy_quarantine`", "legacy_quarantine" in cfg)

# --- the single-index API exists ---------------------------------------------
for fn in ("single_index_enabled", "single_index_path", "init_single_index",
           "rebuild_in_temp", "backup_vacuum_into", "quarantine_legacy", "embed_meta"):
    check("codeindex exposes %s()" % fn, callable(getattr(ci, fn, None)))

if not callable(getattr(ci, "rebuild_in_temp", None)):
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

# --- rebuild in a TEMP dir (never the live data home) ------------------------
reb = ci.rebuild_in_temp(WS)
# The rebuilt DB must NOT be the live data home — a temp dir (system or the test
# TMP) is the proof the switch is judged before it happens.
_db = os.path.realpath(reb.get("db") or "")
check("rebuild_in_temp writes to a TEMP dir, never the live data home",
      bool(_db) and not _db.startswith(os.path.realpath(os.path.join(TMP, "codebase")))
      and (_db.startswith(os.path.realpath(tempfile.gettempdir()))
           or _db.startswith(os.path.realpath(TMP))),
      reb.get("db"))
check("rebuild_in_temp indexed the workspace files", int(reb.get("files") or 0) >= 3, reb)
check("rebuild_in_temp produced chunks", int(reb.get("chunks") or 0) >= 3, reb)
check("rebuild_in_temp reports the measured db size", "size_kb" in reb, reb)

# --- schema: external-content FTS5 + separate chunk_vec ----------------------
db = sqlite3.connect(reb["db"])
db.row_factory = sqlite3.Row
master = {r["name"]: (r["sql"] or "") for r in db.execute(
    "SELECT name, sql FROM sqlite_master")}
fts_sql = master.get("chunks_fts", "")
check("chunks_fts is FTS5 EXTERNAL-CONTENT (content='chunks')",
      "fts5" in fts_sql.lower() and "content='chunks'" in fts_sql.replace('"', "'"), fts_sql)
check("chunks_fts declares content_rowid='id'",
      "content_rowid='id'" in fts_sql.replace('"', "'"), fts_sql)
check("a SEPARATE chunk_vec table exists", "chunk_vec" in master, sorted(master))
cols = [r["name"] for r in db.execute("PRAGMA table_info(chunks)")]
check("chunks no longer carries the inline `vec` column", "vec" not in cols, cols)
vcols = [r["name"] for r in db.execute("PRAGMA table_info(chunk_vec)")]
check("chunk_vec carries (chunk_id, vec, dim)",
      {"chunk_id", "vec", "dim"} <= set(vcols), vcols)

# FTS sync triggers keep the external-content index in step with `chunks`.
trig = [n for n in master if n.startswith("chunks_a")]
check("external-content FTS is kept in sync by triggers", len(trig) >= 3, trig)

# --- FTS actually searches the external content ------------------------------
hit = db.execute(
    "SELECT count(*) c FROM chunks_fts WHERE chunks_fts MATCH ?", ("ALPHAQWX",)).fetchone()["c"]
check("external-content FTS5 MATCH finds an indexed chunk", int(hit) >= 1, hit)

# --- separate chunk_vec round-trips ------------------------------------------
cid = db.execute("SELECT id FROM chunks LIMIT 1").fetchone()["id"]
db.execute("INSERT OR REPLACE INTO chunk_vec(chunk_id, vec, dim) VALUES(?,?,?)",
           (cid, b"\x00\x00\x80?", 1))
db.commit()
check("chunk_vec stores a vector for a chunk id",
      db.execute("SELECT count(*) c FROM chunk_vec WHERE chunk_id=?", (cid,)).fetchone()["c"] == 1)

# --- honest embed meta --------------------------------------------------------
ci.embed_meta(db, embedded=1, total=3,
              excluded=[{"chunk_id": cid, "cause": "over 8192 tokens", "tokens": 9000}])
db.commit()
meta = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM meta")}
err = json.loads(meta.get("embed_error", '""'))
check("embed_error is NOT a stale bare count string",
      isinstance(err, dict) and err.get("embedded") == 1 and err.get("total") == 3, err)
check("embed_error carries the real excluded count",
      isinstance(err, dict) and err.get("excluded") == 1, err)
excl = json.loads(meta.get("embed_excluded", "[]"))
check("embed_excluded names the excluded chunk with its cause",
      isinstance(excl, list) and excl and excl[0].get("chunk_id") == cid
      and "8192" in str(excl[0].get("cause")), excl)
db.close()

# --- VACUUM INTO backup proof -------------------------------------------------
backup = os.path.join(TMP, "backup.db")
bk = ci.backup_vacuum_into(reb["db"], backup)
check("backup_vacuum_into reports ok", bool(bk.get("ok")), bk)
check("backup file exists and is non-empty",
      os.path.isfile(backup) and os.path.getsize(backup) > 0, bk)
bdb = sqlite3.connect(backup)
bdb.row_factory = sqlite3.Row
n_src = sqlite3.connect(reb["db"]).execute("SELECT count(*) c FROM chunks").fetchone()[0]
n_bk = bdb.execute("SELECT count(*) c FROM chunks").fetchone()[0]
check("backup carries the SAME chunk count as the source", n_bk == n_src, (n_bk, n_src))
bdb.close()

# --- legacy quarantine (rename, never delete) --------------------------------
legacy = os.path.join(TMP, "legacy-events.db")
sqlite3.connect(legacy).execute("CREATE TABLE t(x)")
legacy = os.path.realpath(legacy)
q = ci.quarantine_legacy([legacy])
check("quarantine_legacy reports the moved path", bool(q.get("quarantined")), q)
check("the legacy file is GONE from its old path", not os.path.exists(legacy))
moved = (q.get("quarantined") or [{}])[0].get("to")
check("the quarantined copy EXISTS (renamed, not deleted)",
      bool(moved) and os.path.isfile(moved), moved)
check("quarantine_legacy is a no-op for a missing path",
      ci.quarantine_legacy([os.path.join(TMP, "nope.db")]).get("quarantined") == [])

# --- parity: a second rebuild of the SAME tree is deterministic ---------------
reb2 = ci.rebuild_in_temp(WS)
check("rebuild parity: files match across rebuilds", reb2["files"] == reb["files"], (reb2, reb))
check("rebuild parity: chunks match across rebuilds", reb2["chunks"] == reb["chunks"], (reb2, reb))
check("rebuild parity: chunk count >= the file count (never below baseline)",
      int(reb["chunks"]) >= int(reb["files"]), reb)

# --- the knowledge store contributes its rows to the ONE index --------------
from longrun.memory import knowledge as kb   # noqa: E402
check("knowledge exposes single_index_rows() (its chunks feed the one index)",
      callable(getattr(kb, "single_index_rows", None)))
if callable(getattr(kb, "single_index_rows", None)):
    rows = kb.single_index_rows()
    check("knowledge.single_index_rows() returns a list of chunk tuples",
          isinstance(rows, list) and all(len(r) == 7 for r in rows), rows[:1])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
