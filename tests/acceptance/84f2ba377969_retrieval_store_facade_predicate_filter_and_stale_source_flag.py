#!/usr/bin/env python3
"""84f2ba377969 — retrieval store facade, predicate filter, stale-source flag.

WHY (Context Assembly one-home cluster, 2026-12-21): retrieval had no named
store owner (`context_engine.retrieve` reached straight into `memory.search`),
no metadata filter other than the hard-coded workspace scope, and no way to
tell that a memory's SOURCE file had moved on after the record was written.

  A) `context_engine.MemoryStore` is the thin facade (search + upsert ONLY);
     a round-trip through it finds what it wrote, and `retrieve` uses it.
  B) `predicate=` on `memory.search` AND `retrieve` filters records BEFORE
     ranking/limit/rerank: a filtered-out record with the TOP lexical score
     must not appear, not even when limit=1.
  C) a record whose `source` names an existing file gains `mtime`;
     `retrieve` flags the hit `stale=True` iff source mtime > record ts
     (codeindex freshness semantics: raw mtime vs stored ts), `stale=False`
     when the file is older, and NO mtime/stale keys when there is no file.
  D) default behaviour unchanged: no predicate -> same hits as before, and a
     default-args `retrieve` still returns the full hit shape.
  E) httpapi equivalence verdict — NOT equivalent, proven from the code:
     `preview(session)` reloads the session, builds the prompt with
     `chat_system_prompt(sess)` (no caller sections), applies the skill
     slash, sends wire_content history with DEFAULT budget/keep_recent and
     the manifest, and pays a real `retrieve()`; `context_usage` instead
     uses the caller's loaded session, `chat_system_prompt(sess,
     sections=sections)`, a `user_turn_context`-augmented message, the
     caller's budget and the RAW stored messages, reading only
     `final_tokens`/`final_messages`. Different inputs can give different
     meter numbers, so `context_usage` KEEPS its `build(...,
     retrieve_memory=False)` call, commented as the deliberate meter path.

Deterministic, temp dirs, no network, no live model.
Run: python3 tests/acceptance/84f2ba377969_retrieval_store_facade_predicate_filter_and_stale_source_flag.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-hp-retrieval-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_MESSAGES_DIR"] = os.path.join(TMP, "messages")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import memory               # noqa: E402
from longrun.model import context_engine        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A. facade round-trip ---------------------------------------------------
facade = getattr(context_engine, "MemoryStore", None)
check("A1 facade exists in context_engine", facade is not None)
public = {n for n in vars(facade) if not n.startswith("_")} if facade else set()
check("A2 facade exposes ONLY search + upsert", public == {"search", "upsert"}, public)
if facade:
    facade.upsert("agent.note", "FACADE_ROUNDTRIP walnut zephyr lesson",
                  origin="agent")
    got = facade.search("walnut zephyr", semantic=False)
    check("A3 upsert -> search round-trip finds the record",
          any("FACADE_ROUNDTRIP" in (r.get("content") or "") for _s, r in got), got)
import inspect  # noqa: E402
check("A4 retrieve goes through the facade",
      "MemoryStore.search" in inspect.getsource(context_engine.retrieve))

# ---- B. predicate filters BEFORE rank/limit/rerank ---------------------------
memory.store("agent.note", "TOPMARK zebra quokka zebra quokka", origin="agent")
memory.store("agent.note", "KEEPMARK quokka alone in the margin", origin="agent")
plain = memory.search("zebra quokka", semantic=False, limit=1)
check("B1 without predicate the top lexical hit is TOPMARK",
      plain and "TOPMARK" in plain[0][1].get("content", ""), plain)
no_top = lambda r: "TOPMARK" not in (r.get("content") or "")  # noqa: E731
filtered = memory.search("zebra quokka", semantic=False, limit=1, predicate=no_top)
check("B2 predicate applied before limit: limit=1 returns KEEPMARK, not TOPMARK",
      filtered and "KEEPMARK" in filtered[0][1].get("content", ""), filtered)
rhits = context_engine.retrieve("zebra quokka", semantic=False, top_k=5,
                                predicate=no_top)
check("B3 retrieve(predicate=) never surfaces the filtered top hit",
      rhits and all("TOPMARK" not in h.get("content", "") for h in rhits), rhits)
check("B4 retrieve(predicate=) still returns the kept hit",
      any("KEEPMARK" in h.get("content", "") for h in rhits), rhits)

# ---- B+. semantic FALLBACK: predicate must apply BEFORE the limit ------------
# Review finding 2026-12-21: semantic_query's fallback branches applied the
# predicate AFTER query() had already truncated to `limit`, so an old record
# that is the ONLY predicate match was silently lost when newer non-matching
# records filled the limit window. Reproducer: SEMFBKEEP is the OLDEST of the
# `commonmark` records; two newer fillers occupy limit=2.
memory.store("agent.note", "SEMFBKEEP commonmark oldest kept lesson", origin="agent")
time.sleep(0.02)   # ts is rounded to ms: space the stores so recency order is real
memory.store("agent.note", "SEMFBFILL commonmark newer filler one", origin="agent")
time.sleep(0.02)
memory.store("agent.note", "SEMFBFILL commonmark newer filler two", origin="agent")
keep_only = lambda r: "SEMFBKEEP" in (r.get("content") or "")  # noqa: E731
_saved_db = memory._vector_db
memory._vector_db = {}   # empty index -> semantic_query takes the fallback branch
try:
    fb = memory.semantic_query("commonmark", kind="agent.note", limit=2,
                               predicate=keep_only)
finally:
    memory._vector_db = _saved_db
check("B5 semantic fallback applies predicate before limit: oldest kept record returned",
      len(fb) == 1 and "SEMFBKEEP" in fb[0][1].get("content", ""), fb)
check("B6 semantic fallback returns no non-matching filler",
      all("SEMFBFILL" not in r.get("content", "") for _s, r in fb), fb)

# ---- C. stale-source flag -----------------------------------------------------
now = time.time()
fresh_src = os.path.join(TMP, "fresh_source.txt")
stale_src = os.path.join(TMP, "stale_source.txt")
for p in (fresh_src, stale_src):
    with open(p, "w", encoding="utf-8") as f:
        f.write("source body")
os.utime(fresh_src, (now - 10000, now - 10000))   # older than the record -> fresh
os.utime(stale_src, (now + 10000, now + 10000))   # newer than the record -> stale
memory.store("agent.note", "FRESHMARK walnut sourcefile lesson", origin="agent",
             source=fresh_src)
memory.store("agent.note", "STALEMARK walnut sourcefile lesson", origin="agent",
             source=stale_src)
srecs = {r.get("content", "")[:9]: r
         for _s, r in memory.search("walnut sourcefile", semantic=False, limit=10)}
check("C1 search records gain mtime when the source file exists",
      srecs.get("FRESHMARK", {}).get("mtime") is not None
      and srecs.get("STALEMARK", {}).get("mtime") is not None,
      {k: v.get("mtime") for k, v in srecs.items()})
hits = context_engine.retrieve("walnut sourcefile", semantic=False, top_k=10)
by_mark = {h["content"][:9]: h for h in hits}
check("C2 hit from an older source file is stale=False with mtime",
      by_mark.get("FRESHMARK", {}).get("stale") is False
      and by_mark.get("FRESHMARK", {}).get("mtime") is not None, by_mark)
check("C3 hit from a newer source file is stale=True",
      by_mark.get("STALEMARK", {}).get("stale") is True, by_mark)
check("C4 hit with no source file carries no mtime/stale keys",
      "mtime" not in by_mark.get("FACADE_RO", {}) and "stale" not in by_mark.get("FACADE_RO", {}),
      by_mark.get("FACADE_RO"))

# Review finding 2026-12-21: a non-numeric stored `mtime` (freeform meta is
# stringified by store()) made _hit raise TypeError (`str > float`), and
# retrieve()'s blanket except turned that into a silent [] for the whole query.
memory.store("agent.note", "STRMTIME walnut stringmtime lesson", origin="agent",
             mtime="not-a-number")
shits = context_engine.retrieve("stringmtime", semantic=False, top_k=10)
s_by_mark = {h["content"][:8]: h for h in shits}
check("C5 string-mtime record (missing source) is returned by retrieve, no exception",
      "STRMTIME" in s_by_mark, shits)
check("C6 string-mtime hit carries stale=False",
      s_by_mark.get("STRMTIME", {}).get("stale") is False, s_by_mark.get("STRMTIME"))

# ---- D. default behaviour unchanged -------------------------------------------
dhits = context_engine.retrieve("zebra quokka")
check("D1 default-args retrieve still finds the top hit",
      any("TOPMARK" in h.get("content", "") for h in dhits), dhits)
check("D2 default hit shape keeps score/kind/mid/ts/content",
      dhits and all({"score", "kind", "mid", "ts", "content"} <= set(h) for h in dhits),
      dhits[:1])

# ---- E. httpapi deliberate meter path ------------------------------------------
with open(os.path.join(REPO, "src/longrun/core/httpapi.py"), encoding="utf-8") as f:
    api_src = f.read()
seg = api_src.split("def context_usage", 1)[1].split("\ndef ", 1)[0]
check("E1 context_usage keeps build(retrieve_memory=False) as the meter path",
      "retrieve_memory=False" in seg and "preview(session" not in seg
      and "= context_engine.preview" not in seg)
check("E2 the meter path is commented as deliberate (non-equivalence proof)",
      "deliberate meter path" in seg.lower())

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
