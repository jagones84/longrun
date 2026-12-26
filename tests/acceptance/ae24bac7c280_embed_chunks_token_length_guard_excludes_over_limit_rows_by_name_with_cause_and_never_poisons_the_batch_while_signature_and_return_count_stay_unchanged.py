#!/usr/bin/env python3
"""ae24bac7c280 — embed_chunks token-length guard (J168.2.2 / J167 P3, criterion 7).

WHY: measured live (A31/A24, J167): codebase index 1376/8778 chunks carry
vectors while `meta.embed_error` still read "0 of 7402" with an 8192-token
`input[5]` failure. One over-limit chunk poisoned its whole embedding batch
(`vectors.embed_chunks` returns early on the first failed batch), so every
row after it silently stayed unembedded and the recorded error described a
state that was no longer true.

CONTRACT pinned here (the P3 guard must satisfy ALL of it, RED before):
  1. `embed_chunks` signature and return-count semantics are UNCHANGED
     (rows in, embedded-count out) — callers codeindex.py:193 and
     knowledge.py:629/703/792/1000 depend on it, and both stores share this
     ONE function (single-index behaviour: no per-store fork of the guard).
  2. An over-limit row is excluded BY NAME with a cause recorded in the
     DB `meta` table (a key mentioning the exclusion, naming the chunk id
     and a token/length cause) — never silently failed, never aborting
     the rows around it.
  3. No exception escapes `embed_chunks`; good rows in the same and later
     batches still get vectors; the return count is exactly the good rows.
  4. `meta.embed_error`, when written, must not keep the stale
     "0 of <total>" string once some rows embedded.

Deterministic: fake embedder (rejects any batch holding a >8192-word text,
as the real provider rejects an over-limit input), temp sqlite DB, offline.
Run: python3 tests/acceptance/ae24bac7c280_*.py
"""
import inspect
import json
import os
import sqlite3
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-embed-guard-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ.setdefault("LONGRUN_OFFLINE", "1")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import vectors as V  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# --- 1. signature / shared single implementation -----------------------------
params = list(inspect.signature(V.embed_chunks).parameters)
check("embed_chunks signature unchanged",
      params == ["db", "rows", "ref", "batch", "scope", "scope_id", "op", "progress"],
      str(params))

src_root = os.path.join(REPO, "src", "longrun", "memory")
with open(os.path.join(src_root, "codeindex.py"), encoding="utf-8") as f:
    codeindex_src = f.read()
with open(os.path.join(src_root, "knowledge.py"), encoding="utf-8") as f:
    knowledge_src = f.read()
check("codeindex aliases the ONE vectors.embed_chunks",
      "_embed_chunks = _vec.embed_chunks" in codeindex_src)
check("knowledge calls the ONE vectors.embed_chunks",
      "_vec.embed_chunks(db, rows, em" in knowledge_src)

# --- fake embedder: provider-like, rejects a batch with an over-limit text ---
LIMIT_WORDS = 8192


def fake_embed_texts(texts, model=None, timeout=None):
    for t in texts:
        if len(str(t).split()) > LIMIT_WORDS:
            return None, {"tokens": 0, "cost_usd": None,
                          "error": "input exceeds the 8192-token limit"}
    return [[0.1, 0.2, 0.3] for _ in texts], {"tokens": 0, "cost_usd": None}


V.embed.embed_texts = fake_embed_texts

# --- DB fixture (meta + chunks, the shared schema of both stores) ----------
db = sqlite3.connect(os.path.join(TMP, "idx.db"))
db.row_factory = sqlite3.Row
db.executescript(
    "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);"
    "CREATE TABLE chunks(id INTEGER PRIMARY KEY, text TEXT, vec BLOB);"
)
GOOD1, BAD, GOOD2, GOOD3 = 1, 2, 3, 4
rows_text = {
    GOOD1: "alpha beta gamma",
    BAD: "word " * 20000,          # ~20000 tokens >> any embedder limit
    GOOD2: "delta epsilon zeta",
    GOOD3: "eta theta iota",
}
for cid, text in rows_text.items():
    db.execute("INSERT INTO chunks(id, text) VALUES(?,?)", (cid, text))
db.commit()

# --- 2/3. guard behaviour -----------------------------------------------------
raised = None
n = None
try:
    n = V.embed_chunks(db, [(cid, rows_text[cid]) for cid in (GOOD1, BAD, GOOD2, GOOD3)],
                       "fake:embedder", 2, scope="codebase", scope_id="t", op="build")
except Exception as e:  # noqa: BLE001 — the contract says nothing escapes
    raised = e
check("no exception escapes embed_chunks on an over-limit row", raised is None, repr(raised))
check("return count = embedded good rows only (signature contract)",
      n == 3, "returned %r" % (n,))

vecs = {r["id"]: r["vec"] for r in db.execute("SELECT id, vec FROM chunks")}
check("good rows around the bad one still embedded (batch not poisoned)",
      all(vecs.get(c) for c in (GOOD1, GOOD2, GOOD3)),
      str({c: bool(vecs.get(c)) for c in vecs}))
check("over-limit row left without a vector (excluded, not embedded)",
      not vecs.get(BAD))

# --- named exclusion recorded in meta -----------------------------------------
meta = {}
try:
    for r in db.execute("SELECT key, value FROM meta"):
        meta[r["key"]] = r["value"]
except sqlite3.OperationalError:
    meta = {}
blob = " ".join("%s=%s" % (k, v) for k, v in meta.items())
excl_keys = [k for k in meta if "exclud" in k.lower()]
check("exclusion recorded in meta (key mentions exclusion)",
      bool(excl_keys), "meta keys=%s" % (sorted(meta),))
named = False
cause_named = False
for k in excl_keys:
    try:
        parsed = json.loads(meta[k])
    except Exception:  # noqa: BLE001 — a plain-text record is also acceptable
        parsed = meta[k]
    text = json.dumps(parsed, default=str)
    if str(BAD) in text:
        named = True
    if any(w in text.lower() for w in ("token", "length", "over", "exceed", "8192", "limit")):
        cause_named = True
check("excluded chunk is NAMED (its id in the exclusion record)", named, blob[:300])
check("exclusion carries a cause (token/length/limit)", cause_named, blob[:300])
check("meta.embed_error is not the stale '0 of 4' once rows embedded",
      "0 of 4" not in str(meta.get("embed_error", "")), str(meta.get("embed_error")))

# --- edge contracts that must keep holding ------------------------------------
check("no ref -> 0 (lexical-only degradation unchanged)",
      V.embed_chunks(db, [(GOOD1, "x")], "", 2) == 0)
check("empty rows -> 0", V.embed_chunks(db, [], "fake:embedder", 2) == 0)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
