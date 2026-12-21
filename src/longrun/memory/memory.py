#!/usr/bin/env python3
"""Longrun persistent memory store — v0.3

Write-rules: append-only markdown documents with an optional vector-similarity
index (via numpy cosine-sim). Records are written on semantically significant
harness events (plan update, task complete, tool result, chat summary) and can
be retrieved by keyword or semantic similarity.

Two backends:
- **flat** — markdown files in `data/memory/` (always on; no deps)
- **vector** — numpy-based cosine similarity on sentence embeddings
  (requires `numpy` and optionally `sentence-transformers` or a local embedding
  endpoint; uses a bag-of-words fallback if neither is available)

Rules:
- Every write has a timestamp, kind, session/run id, and freeform content.
- Old entries are never mutated (append-only).
- The vector index is rebuilt on server start and after every N writes.

Scoping (2026-11-15): the store is OPERATOR-WIDE, not per-agent. An agent IS a
session (EV-30), so an agent-scoped store would be a session-scoped one, and a
lesson learned at 10:00 would be invisible at 10:05 in the next session — the
fragmentation this module exists to avoid. The one scope that matters is the
PROJECT: a record written with `workspace=<path>` is visible only there, and a
record without one is GLOBAL (see `_visible`). `session`/`origin`/`source` keep
the provenance, so recall can still say which agent wrote what.
"""

import json
import os
import re
import threading
import time
import uuid

from longrun.tools import registry
from longrun.util import paths
from longrun.model import context_limits as ctx_limits

REPO = registry.REPO
# JAG-533: persistent memory is user state -> the data home, never the checkout.
# CO-2 (2026-11-14): `paths.MEMORY_DIR` is the ONE owner of the folder, so
# `LONGRUN_MEMORY_DIR` can empty it for an ablation arm (see benchmarks/ablation).
DATA_DIR = paths.MEMORY_DIR

_lock = threading.RLock()
_writes_since_index = 0
_REBUILD_INTERVAL = 20  # rebuild vector index every N writes

# ---------------------------------------------------------------- markdown ----

MEMORY_FIELDS = {
    "tool.result": "tool_result.md",
    "plan.update": "plan_updates.md",
    "task.done": "task_done.md",
    "chat.summary": "chat_summaries.md",
    "agent.note": "agent_notes.md",
    "memory.store": "user_memories.md",
    # JAG-204: append-only tombstones that invalidate a stored memory (BAVAR:
    # verification must also cover persistent, reusable artifacts).
    # P2 (N8): `memory.restore` shares the SAME file — invalidation lifecycle
    # (invalidate/supersede/restore) lives in one append-only ledger, with
    # LAST-ENTRY-WINS per target in `invalid_targets()`.
    "memory.invalidate": "memory_invalidations.md",
    "memory.restore": "memory_invalidations.md",
    # V-1 (c809faed0d77): two kinds the Oracle memory talk names explicitly — a durable
    # USER PREFERENCE (how this operator wants the work done) and an OPEN QUESTION
    # (something the user asked that nobody has answered yet). Both are surfaced in
    # every prompt, unlike the telemetry kinds above; an open question is closed by
    # the ordinary lifecycle (`memory.invalidate`).
    "user.preference": "user_preferences.md",
    "question.open": "open_questions.md",
    # CO-3 (ee0747aee75a, CoReMem arXiv 2611.17316): WHERE + VERIFY anchors extracted
    # mechanically from a finished turn's tool cards (`memory/anchors.py`). It is
    # a harness-written kind, so the ordinary dedupe/budget governance applies.
    "repo.anchor": "repo_anchors.md",
}


def _path(kind):
    fn = MEMORY_FIELDS.get(kind, "other.md")
    p = os.path.join(DATA_DIR, fn)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def path_for(kind):
    """The file `kind` is stored in — the ONE owner of the filename mapping.

    CO-2 (2026-11-14): a caller that has to NAME the file (the improvement
    ledger records the path it wrote) must ask here; joining `data/memory` by
    hand would point at a file that an ablation arm never wrote.
    """
    return _path(kind)


def _ws_key(workspace):
    """Normalise a workspace path for comparison ("" = no filter).

    `realpath` so a symlinked or `/ws/a/` spelling of the same folder matches,
    and a trailing separator never makes two spellings of one workspace differ.
    Never raises: a bad value degrades to "no filter", i.e. it can only ever show
    MORE, never hide a lesson.
    """
    if not workspace:
        return ""
    try:
        return os.path.normpath(os.path.realpath(str(workspace))).rstrip(os.sep)
    except Exception:  # noqa: BLE001
        return ""


def _visible(rec, ws):
    """M1 (2026-11-04): is this record visible in workspace `ws`?

    No filter (`ws == ""`) -> everything, so every existing call path keeps its
    behaviour. A record with NO `workspace` is GLOBAL — written before scoping
    existed, or deliberately by the operator — and therefore stays visible
    EVERYWHERE: this change can hide nothing that was already there.
    """
    if not ws:
        return True
    rws = _ws_key(rec.get("workspace"))
    return (not rws) or rws == ws


def source_mtime(rec):
    """mtime of the file a record's `source` names, or None.

    Freshness semantics borrowed from `codeindex.freshness`: compare the RAW
    float mtime against the record's `ts` — the source moved on after the
    record was written iff mtime > ts. `source` is freeform provenance (a
    label like "anchor" is common), so anything that is not an existing file
    yields None and the record simply carries no mtime. Never raises.
    """
    src = (rec or {}).get("source")
    if not isinstance(src, str) or not src:
        return None
    try:
        return os.path.getmtime(src) if os.path.isfile(src) else None
    except OSError:
        return None


# ------------------------------------------------------------- core block ----
# JAG-127f: an always-visible, agent-editable "core memory" block (the Letta /
# MemGPT pattern): durable facts the model rewrites itself, injected into every
# system prompt. Unlike the similarity-retrieved notes above, this is stable and
# the agent owns it (memory{action:'core'|'set_core'}).
CORE_PATH = os.path.join(DATA_DIR, "core.md")
CORE_MAX = ctx_limits.limit("memory_core_max")


def core_read():
    """The CORE memory block (empty string when never written)."""
    try:
        with open(CORE_PATH, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def core_write(content):
    """Replace the CORE memory block (capped at CORE_MAX chars). Returns {ok, chars}."""
    from longrun.util.fswrite import write_text
    text = str(content or "")[:CORE_MAX]
    write_text(CORE_PATH, text)
    out = {"ok": True, "chars": len(text)}
    # V-S1 (arXiv:2606.04329, 837327dcba46): the CORE block is injected into EVERY prompt
    # — the strongest standing-instruction channel (the paper's "MEMORY.md"). The
    # write still happens; the finding kinds are returned so the caller sees them.
    warn = _content_warn("core", text)
    if warn:
        out["warn"] = warn
    return out


def _content_warn(kind, content):
    """Strong-signal injection/danger signatures in a record's OWN text.

    Source: arXiv:2606.04329 (memory poisoning) — its structural vulnerability
    V-S1 "no write-path validation" reaches the instruction/policy/compaction
    channels. The provenance/channel/authority half is already bound on the write
    path (`tools._memory`); this is the CONTENT half — the write-path twin of the
    skill content screen (`skills.content_screen`, 30a47eb50a04). Report-only: the record
    is still written, and the finding KINDS land in `warn` so a later read (and
    the memory browser) can name a suspicious record. Bounded, never raises.
    """
    try:
        from longrun.memory import skills as _skills
        hits = _skills.content_screen({str(kind): str(content or "")})
        if hits:
            return ",".join(sorted({str(h.get("kind")) for h in hits}))[:200]
    except Exception:  # noqa: BLE001 — a screen must never block a write
        pass
    return ""


def store(kind, content, **meta):
    """Write one append-only record.

    Args:
        kind: one of the MEMORY_FIELDS keys (or any string; unknown kinds
              go to other.md)
        content: the main text payload
        meta: key=value pairs stored as YAML front-matter (id, session,
              run_id, tags, etc.)

    Returns the record dict.
    """
    global _writes_since_index
    score = float(meta.pop("score", 1.0))
    # Round 158: every record carries the provenance the authority/channel
    # checkers read. A caller may pass a more specific label (`user` from the
    # operator API, `reflect`/`mining` from the harness writers); the defaults
    # keep an older caller from writing an untyped record.
    origin = str(meta.pop("origin", None) or "agent")
    trigger = str(meta.pop("trigger", None) or "policy")
    # V-S1 (arXiv:2606.04329): screen the record's OWN text — report-only, so the
    # record is still written; the finding kinds land in `warn` (rendered).
    warn = _content_warn(kind, content)
    with _lock:
        rec = {
            "mid": uuid.uuid4().hex[:8],
            "ts": round(time.time(), 3),
            "kind": kind,
            "content": str(content)[:8000],
            "score": score,
            "origin": origin,
            "trigger": trigger,
            **{k: str(v)[:500] for k, v in meta.items()},
        }
        if warn:
            rec["warn"] = warn
        md = _render_md(rec)
        p = _path(kind)
        with open(p, "a", encoding="utf-8") as f:
            f.write(md + "\n")
        _writes_since_index += 1
        if _writes_since_index >= _REBUILD_INTERVAL:
            _rebuild_index()
    # 44cd44516e67 (admission has a retirement): a kind the HARNESS writes bounds itself.
    # A near-duplicate supersedes the copy already stored, and the excess above
    # `memory_max_records` is superseded, lowest value first. Append-only: the
    # history stays on disk, only recall changes. Outside the lock, because the
    # pass re-reads the file and writes its own tombstones.
    # 725f250ea9e0: the near-duplicate half applies to EVERY kind the operator does not
    # own, including an undeclared one (which lands in `other.md`). Measured: the
    # real `other.md` held 180 identical `kind: test` records, one per battery run,
    # because the fallback store had no dedupe at all. Collapsing a duplicate loses
    # nothing — the newer record supersedes the older WITH a pointer. The BUDGET
    # half still applies only where a budget is declared (`AUTO_KINDS`), so an
    # unknown kind is never silently retired.
    if kind not in USER_KINDS:
        _bound_auto(kind, rec)
    return rec


def _render_md(rec):
    """Render a record as a multi-line markdown block."""
    lines = ["---"]
    # JAG-447: `origin` is the provenance/segregation key (user | agent |
    # reflect | mining | harness); rendered so recall and the WebUI can tell
    # auto-generated knowledge from what the user actually said.
    # M1 (2026-11-04): `workspace` scopes a lesson to the project it was learned
    # in. Rendered here or it would not survive the round-trip: `store()` keeps
    # free `**meta`, but only the keys in this tuple are written to the file.
    for key in ("mid", "ts", "kind", "session", "run_id", "source", "origin",
                "trigger", "channel", "act", "origin_claim", "workspace",
                "expires_ts", "target", "tags", "model", "tool", "score",
                "superseded_by"):
        val = rec.get(key)
        if val is not None:
            lines.append("%s: %s" % (key, val))
    # JAG-449 (a7caaeb3647a): any meta key not in the whitelist above must still
    # reach disk — e.g. memory_supersede() stores `superseded_by` as meta
    # and health.active() relies on reading it back. Render unknown keys
    # deterministically (sorted) instead of silently dropping them.
    for key in sorted(k for k in rec
                      if k not in ("content", "mid", "ts", "kind", "session",
                                   "run_id", "source", "origin", "trigger",
                                   "channel", "act", "origin_claim",
                                   "expires_ts", "target", "tags", "model",
                                   "tool", "score", "superseded_by")):
        val = rec.get(key)
        if val is not None:
            lines.append("%s: %s" % (key, val))
    lines.append("---")
    # JAG-212 (08e5e904e41d): a content line equal to "---" would look like a record
    # delimiter and tear THIS record in two (its id would survive only on the
    # truncated first half). Guard it with a leading backslash; the parser strips
    # it back on read, so the stored content is preserved byte-for-byte.
    body = []
    for cl in str(rec.get("content", "")).strip().split("\n"):
        if cl.strip() == "---":
            cl = "\\" + cl
        body.append(cl)
    lines.append("\n".join(body))
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------ query ----

def query(term=None, kind=None, limit=20, workspace=None, predicate=None):
    """Search memory by keyword (substring/regex) and/or kind.

    Returns up to `limit` records sorted by recency (newest first).
    M1: `workspace` keeps a lesson written for one project out of another. It is
    the ONE place the filter is implemented — `search_keyword` reaches it, so the
    whole keyword family inherits it.
    `predicate` (callable on the record dict) filters in the same loop, BEFORE
    the recency sort and the `limit` truncation — a rejected record can never
    occupy a limit slot (review finding 2026-12-21: the semantic fallback used
    to post-filter after `query()` had already truncated, losing old matches).
    """
    out = []
    kinds = [kind] if kind else list(MEMORY_FIELDS.keys()) + ["other"]
    ws = _ws_key(workspace)
    # 2026-11-15: `memory.invalidate` and `memory.restore` share ONE append-only
    # file (the lifecycle ledger), so walking `kinds` read it TWICE and every
    # tombstone was returned twice — which is also why `health().total` counted
    # ledger entries double. The FILE is the unit of reading; a kind only selects
    # which file.
    seen_paths = set()
    for k in kinds:
        p = _path(k)
        if p in seen_paths:
            continue
        seen_paths.add(p)
        if not os.path.isfile(p):
            continue
        for rec in _parse_md_file(p):
            if not _visible(rec, ws):
                continue
            if predicate is not None and not predicate(rec):
                continue
            if term and not _match(rec.get("content", ""), term):
                continue
            out.append(rec)
    out.sort(key=lambda r: r.get("ts", 0), reverse=True)
    return out[:limit]


def _match(text, term):
    """Case-insensitive LITERAL match, with an AND-of-words fallback.

    JAG-207 (43e00a5b6626): the previous version ran `re.search(term, text)` on
    caller-supplied text, so a pathological pattern like `(a+)+$` caused
    catastrophic backtracking — a DoS on recall/health. No `re` on user input.
    """
    if not term:
        return False
    low = str(text).lower()
    term_l = str(term).lower()
    if term_l in low:
        return True
    # fall back to AND-of-words: every meaningful word must appear
    words = [w for w in re.split(r"\W+", term_l) if len(w) > 2]
    return bool(words) and all(w in low for w in words)


def _parse_md_file(path):
    """Parse records from an append-only markdown file.

    Each record is written as::

        ---
        <front-matter key: value lines>
        ---
        <content>

    JAG-204 fix: the previous implementation split on every `\\n---\\n`, which
    tore the front-matter away from its own content (so `ts`, `kind`, `source`
    were lost on read and every store surfaced as two records). Parse with a
    line state machine instead so a record keeps its metadata AND content.
    """
    records = []
    # JAG-207 (43e00a5b6626): a corrupt / non-UTF8 byte in an append-only file must not
    # crash recall/health — decode leniently instead.
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    rec = None
    in_front = False
    buf = []

    def flush():
        nonlocal rec, buf
        if rec is None:
            return
        rec["content"] = "\n".join(l for l in buf if l.strip()).strip()
        if rec.get("content") or rec.get("kind"):
            records.append(rec)
        rec = None
        buf = []

    for line in raw.split("\n"):
        if line.strip() == "---":
            if rec is None or not in_front:
                # opening delimiter of a new record (start, or after content)
                flush()
                rec = {"content": ""}
                in_front = True
            else:
                # closing delimiter of the front-matter → content follows
                in_front = False
            continue
        if rec is None:
            # legacy content-only block before any front-matter
            rec = {"content": ""}
            in_front = False
        if in_front:
            if ":" in line:
                key, _, val = line.partition(":")
                key = key.strip()
                if key:
                    rec[key] = _cast_field(key, val.strip())
                continue
            in_front = False  # front-matter ended without a closing delimiter
        if line.startswith("\\") and line[1:].strip() == "---":
            line = line[1:]  # JAG-212: unescape a guarded '---' content line
        buf.append(line)
    flush()
    return records


# JAG-210 (d43aee059cbc regression): front-matter fields that are GENUINELY numeric.
# Everything else must stay a STRING. A hex `mid` can be all digits (e.g.
# "33263015"); the old code ran int() on every value, so such an id came back as
# an int and an identity check by string silently missed the record — a ~16%
# flake in the memory suite (A2/B1/A5/C2). Only these fields are cast.
_NUMERIC_FIELDS = frozenset(("ts", "expires_ts", "score"))


def _cast_field(key, val):
    if key in _NUMERIC_FIELDS:
        return _cast(val)
    return val


def _cast(val):
    for fn in (int, float):
        try:
            return fn(val)
        except (ValueError, TypeError):
            continue
    if val.lower() in ("true", "yes"): return True
    if val.lower() in ("false", "no"): return False
    if val.strip().startswith("[") or val.strip().startswith("{"):
        try:
            return json.loads(val)
        except (json.JSONDecodeError, ValueError):
            pass
    return val


# ---------------------------------------------------------- vector index ----

_vector_db = None  # {kind: {vectors: [[…]], records: [{…}], dim: int}}


def _rebuild_index():
    """Rebuild the in-memory vector index from all markdown files."""
    global _vector_db, _writes_since_index
    try:
        import numpy as np  # noqa: F401
    except ImportError:
        _vector_db = {}
        _writes_since_index = 0
        return
    db = {}
    for kind, fn in MEMORY_FIELDS.items():
        p = os.path.join(DATA_DIR, fn)
        if not os.path.isfile(p):
            continue
        records = _parse_md_file(p)
        if not records:
            continue
        texts = [r.get("content", "")[:2000] for r in records]
        vocab = _build_vocab(texts)
        vecs = embed_batch(texts, vocab)
        if vecs is not None and len(vecs) == len(records):
            db[kind] = {"vectors": vecs, "records": records,
                        "dim": len(vecs[0]), "vocab": vocab}
    _vector_db = db
    _writes_since_index = 0


def _build_vocab(texts):
    """Sorted vocabulary shared by index and query bag-of-words vectors."""
    vocab = set()
    for t in texts:
        vocab.update(t.lower().split())
    return sorted(vocab)


_EMBEDDER = None
_EMBEDDER_READY = False
_EMBEDDER_LOCK = threading.Lock()
_ENDPOINT_DISABLED = False


def _get_embedder():
    """Load the sentence-transformer backend ONCE and reuse it (JAG-72).

    The old code constructed `SentenceTransformer(...)` on EVERY search — seconds
    of work (and, on a cold cache, a possible multi-minute model download) per
    turn. That is the main reason the agent looked "inactive". Now it is loaded a
    single time; if it is unavailable we remember that and never retry.

    2026-11-08: `local_files_only=True` — a turn must never FETCH model weights.
    Measured on this host: a cold HF cache made `08e5e904e41d_abuse_hard2.py` (one
    `_rebuild_index()` over 500 records) download from the Hub with
    "unauthenticated requests" warnings and run >90 s (warm cache: 159 s); the
    FAST battery's duration and result therefore depended on the NETWORK, not on
    the code. With the flag, a cached model is used and a missing one falls back
    to the local endpoint / bag-of-words exactly as before.
    """
    global _EMBEDDER, _EMBEDDER_READY
    if _EMBEDDER_READY:
        return _EMBEDDER
    with _EMBEDDER_LOCK:
        if not _EMBEDDER_READY:
            try:
                from sentence_transformers import SentenceTransformer
                _EMBEDDER = SentenceTransformer("all-MiniLM-L6-v2", device="cpu",
                                                local_files_only=True)
            except Exception:
                _EMBEDDER = None
            _EMBEDDER_READY = True
    return _EMBEDDER


def embed_batch(texts, vocab=None):
    """Return a list of numpy vectors, or None if no embedding backend works.

    `vocab` pins the bag-of-words dimensionality: the query vector must use
    the exact vocab the index was built with or the cosine product misaligns.
    """
    # Priority: sentence-transformers (GPU-friendly) > local endpoint > bag-of-words
    global _ENDPOINT_DISABLED
    model = _get_embedder()
    if model is not None:
        try:
            return model.encode(texts, show_progress_bar=False, normalize_embeddings=True)
        except Exception:  # noqa: BLE001 — embedder failure falls through to the endpoint/BoW fallbacks below
            pass
    if not _ENDPOINT_DISABLED:
        try:
            import urllib.request
            import json as j
            # d76702ab754e: the router address has ONE reader — `rllm.ROUTER_BASE`, which
            # honours `LONGRUN_ROUTER`. The literal here ignored a custom router and
            # sent every memory embedding to 127.0.0.1:8080 regardless.
            from longrun.model import rllm as _rllm
            _base = (getattr(_rllm, "ROUTER_BASE", "") or "").rstrip("/")
            if not _base:
                raise RuntimeError("no router base configured")
            body = j.dumps({"model": "default", "input": texts}).encode()
            req = urllib.request.Request(
                _base + "/v1/embeddings", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = j.loads(resp.read().decode())
            emb = [d["embedding"] for d in data.get("data", [])]
            import numpy as np
            return np.array(emb) / np.linalg.norm(emb, axis=1, keepdims=True)
        except Exception:
            # JAG-72: one failed probe disables it for the session so we never
            # pay this timeout again (it used to be 30s per kind, per call).
            _ENDPOINT_DISABLED = True
    try:
        import numpy as np
        # bag-of-words fallback over the shared vocab
        if vocab is None:
            vocab = _build_vocab(texts)
        w2i = {w: i for i, w in enumerate(vocab)}
        vecs = np.zeros((len(texts), len(vocab)), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in t.lower().split():
                if w in w2i:
                    vecs[i, w2i[w]] += 1
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1
        return vecs / norms
    except Exception:
        return None


def semantic_query(query_text, kind=None, limit=10, min_score=0.15, workspace=None,
                   predicate=None):
    """Semantic similarity search over the vector index.

    Returns [(score, record)] sorted by descending score.
    `predicate` (callable on the record dict) composes with the workspace
    visibility check: a record it rejects never enters the result, exactly
    like a record from another workspace.
    """
    if _vector_db is None:
        _rebuild_index()
    if not _vector_db:
        # fallback to keyword query (predicate applied inside query(), before limit)
        return [(1.0, r) for r in query(query_text, kind, limit, workspace,
                                        predicate=predicate)]
    try:
        import numpy as np
    except ImportError:
        return [(1.0, r) for r in query(query_text, kind, limit, workspace,
                                        predicate=predicate)]
    ws = _ws_key(workspace)
    results = []
    for k, db in _vector_db.items():
        if kind and k != kind:
            continue
        # embed the query with this kind's own vocab (bag-of-words dims must
        # match the index exactly); sentence-transformer embeddings are
        # backend-wide so this is a no-op there
        vec = embed_batch([query_text], db.get("vocab"))
        if vec is None or db["vectors"].shape[1] != vec.shape[1]:
            continue
        scores = np.dot(db["vectors"], vec[0])
        for i, score in enumerate(scores):
            # M1: the index holds the parsed records, so the scope filter works
            # on the vector path exactly as it does on the keyword path.
            if score >= min_score and _visible(db["records"][i], ws) \
                    and (predicate is None or predicate(db["records"][i])):
                results.append((float(score), db["records"][i]))
    results.sort(key=lambda x: x[0], reverse=True)
    return results[:limit]


# ----------------------------------------------------------- public API ----

def write(kind, content, **meta):
    """Store a memory record and return it."""
    return store(kind, content, **meta)


def search(query_text, kind=None, limit=10, semantic=False, workspace=None,
           predicate=None):
    """Search memory: keyword ranking, or semantic.

    `predicate` (callable on the record dict, or None) is applied by the
    ranking paths BEFORE any limit/rerank, alongside the workspace filter.
    A record whose `source` names an existing file gains its `mtime`
    (see `source_mtime`); other records are returned untouched.
    """
    if semantic:
        hits = semantic_query(query_text, kind, limit, workspace=workspace,
                              predicate=predicate)
    else:
        hits = search_keyword(query_text, kind, limit, workspace,
                              predicate=predicate)
    out = []
    for score, rec in hits:
        mtime = source_mtime(rec)
        if mtime is not None:
            rec = {**rec, "mtime": mtime}
        out.append((score, rec))
    return out


def _tokens(text):
    """Query words worth scoring: lowercased, >2 chars, order kept, de-duped."""
    return list(dict.fromkeys(
        [w for w in re.split(r"\W+", str(text or "").lower()) if len(w) > 2]))


def search_keyword(query_text, kind=None, limit=10, workspace=None, predicate=None):
    """Rank records by how many query words they contain — recall is never blind.

    cf2025b11c29: the keyword path reused `query()`, which is an AND-of-words filter: a
    multi-word recall ("trust profiles syntax gate plan mode") matched NOTHING
    unless ONE record held every word, so a working store answered
    "(no memories)" and the agent concluded it had no past lessons. Here every
    record scores on the distinct query words it contains (plus a bonus for the
    exact phrase) and the best N come back; zero matched words is still a miss.

    Destructive callers (forget/invalidate) keep the strict literal filter on
    purpose — a delete must never act on a partial match.
    """
    words = _tokens(query_text)
    phrase = str(query_text or "").strip().lower()
    scored = []
    for rec in query("", kind, 100000, workspace):
        if predicate is not None and not predicate(rec):
            continue  # filtered BEFORE scoring/limit, like the workspace scope
        low = str(rec.get("content") or "").lower()
        hits = sum(1 for w in words if w in low)
        if not hits:
            continue
        score = hits / max(1, len(words))
        if phrase and phrase in low:
            score = min(1.0, score + 0.25)
        scored.append((round(score, 3), rec))
    scored.sort(key=lambda sr: (sr[0], sr[1].get("ts", 0)), reverse=True)
    return scored[:limit]


# JAG-95: governed recall — score + time-decay + dedupe. The score is harness-
# set (the agent never rates its own memory), which guards against "memory
# reward inflation" (arXiv 2608.00017); decay keeps stale lessons from crowding
# fresh ones; dedupe prevents context collapse from repeated near-identical
# lessons (arXiv 2609.33013).
HALFLIFE_SECS = 7 * 86400.0


def effective_score(rec, now=None, halflife=None):
    """Time-decayed score: score * 0.5 ** (age / halflife)."""
    now = now if now is not None else time.time()
    hl = halflife if halflife is not None else HALFLIFE_SECS
    try:
        s = float(rec.get("score") or 1.0)
    except (TypeError, ValueError):
        s = 1.0
    try:
        age = max(0.0, now - float(rec.get("ts") or now))
    except (TypeError, ValueError):
        age = 0.0
    return s * (0.5 ** (age / max(hl, 1.0)))


def _norm(content):
    return re.sub(r"\W+", " ", str(content).lower()).strip()


#: 44cd44516e67: the near-duplicate bar, ONE value for every consumer (the write-time
#: supersede and `dedupe`'s default). It was already the recall default; naming it
#: keeps a second copy of the number out of the store's write path.
SIMILARITY_THRESHOLD = 0.85


def _overlap(a_tokens, b_tokens):
    """Containment overlap of two token sets (0.0 when either is empty)."""
    if not a_tokens or not b_tokens:
        return 0.0
    return len(a_tokens & b_tokens) / max(1, min(len(a_tokens), len(b_tokens)))


def dedupe(records, threshold=SIMILARITY_THRESHOLD, limit=None):
    """Drop near-duplicate records by token-overlap (Jaccard-like).

    `limit` bounds the walk: the scan stops as soon as `limit` survivors are
    accepted. Because a record is only ever dropped against the survivors
    already ACCEPTED (never against the ones dropped), stopping early cannot
    change which records are the first `limit` survivors — so
    `dedupe(records, limit=k) == dedupe(records)[:k]`. A caller that only needs
    the top few rows (the prompt's memory section, `governed_query(limit=4)`)
    therefore never pays the quadratic cost over the whole store, which is what
    froze the WebUI once `agent_notes.md` grew past a few hundred records.

    Each survivor's token set is computed once and reused; the previous version
    re-tokenised every survivor on every comparison, an extra factor of N.
    """
    seen = []
    seen_tokens = []
    for r in records:
        if limit is not None and len(seen) >= limit:
            break
        rt = set(filter(None, _norm(r.get("content", "")).split()))
        if not rt:
            seen.append(r)
            seen_tokens.append(rt)
            continue
        dup = False
        for st in seen_tokens:
            if not st:
                continue
            if _overlap(rt, st) >= threshold:
                dup = True
                break
        if not dup:
            seen.append(r)
            seen_tokens.append(rt)
    return seen


def rank(records, now=None, halflife=None):
    """Sort records by effective (decayed + scored) relevance, best first."""
    return sorted(records,
                  key=lambda r: effective_score(r, now=now, halflife=halflife),
                  reverse=True)


def invalid_targets():
    """Set of memory ids (mid) currently invalidated by a tombstone (JAG-204).

    P2 (N8) lifecycle: the tombstone file also carries `memory.restore`
    entries and applies LAST-ENTRY-WINS per target — a restore (the newest
    entry for a target) re-admits the record without deleting the history.
    Records are parsed in file order, which is also chronological order
    (append-only), so the last entry per target decides validity.
    """
    p = _path("memory.invalidate")
    if not os.path.isfile(p):
        return set()
    state = {}   # target -> "invalidated" | "restored" (last entry wins)
    for r in _parse_md_file(p):
        t = str(r.get("target") or "").strip()
        if not t:
            continue
        state[t] = ("invalidated" if r.get("kind") == "memory.invalidate"
                    else "restored")
    return {t for t, k in state.items() if k == "invalidated"}


def is_expired(rec, now=None):
    """True when a record carries an expires_ts in the past (JAG-204)."""
    exp = rec.get("expires_ts")
    if exp in (None, ""):
        return False
    try:
        return float(exp) <= (now if now is not None else time.time())
    except (TypeError, ValueError):
        return False


def is_valid(rec, now=None, invalid=None):
    """A record is VALID unless expired or explicitly invalidated."""
    if is_expired(rec, now=now):
        return False
    bad = invalid if invalid is not None else invalid_targets()
    return str(rec.get("mid") or "") not in bad


def invalidate(target, reason=""):
    """Append a tombstone invalidating a stored memory (mid, or free text).

    Append-only: the original record is never mutated; recall just stops
    surfacing it. Returns the tombstone record.
    """
    return store("memory.invalidate", reason or "invalidated",
                 target=str(target or "").strip())


def supersede(target, by=None, reason=""):
    """P2 (N8): invalidate a record WITH a pointer to the replacing record.

    Same append-only tombstone as `invalidate`, plus the `superseded_by`
    front-matter field so "record A was replaced by record B" is
    representable — a wrong memory can now be linked to its correction
    instead of only hidden or deleted. The superseded record is excluded
    from `governed_query` exactly like an invalidated one.
    """
    meta = {"target": str(target or "").strip()}
    if by:
        meta["superseded_by"] = str(by)
    return store("memory.invalidate", reason or "superseded", **meta)


def restore(target, reason=""):
    """P2 (N8): re-admit a previously invalidated/superseded memory.

    Append-only: writes a `memory.restore` tombstone for the SAME target.
    `invalid_targets()` applies LAST-ENTRY-WINS per target, so the restore
    (the newest entry) re-admits the record while keeping the full
    invalidate/restore history in the file. A later invalidate wins again.
    """
    return store("memory.restore", reason or "restored",
                 target=str(target or "").strip())


def _rewrite_records(path, recs):
    """Atomically replace an append-only file with `recs` (used by forget)."""
    from longrun.util.fswrite import write_text
    write_text(path, "".join(_render_md(r) + "\n" for r in recs))


def forget(target):
    """Physically DELETE a stored memory by `mid` (true delete, JAG-317).

    `invalidate` is a soft, append-only tombstone: the record stays on disk and is
    merely hidden from recall. `forget` is the real thing — it rewrites the owning
    markdown file without the record and drops any tombstone that targeted it.
    Returns ``{ok, removed, files}``.
    """
    target = str(target or "").strip()
    if not target:
        return {"ok": False, "error": "target required"}
    removed, files = 0, []
    with _lock:
        for kind in list(MEMORY_FIELDS.keys()) + ["other"]:
            p = _path(kind)
            if not os.path.isfile(p):
                continue
            recs = _parse_md_file(p)
            keep = [r for r in recs if str(r.get("mid") or "") != target]
            if len(keep) != len(recs):
                removed += len(recs) - len(keep)
                _rewrite_records(p, keep)
                files.append(os.path.basename(p))
        # a tombstone that points at a now-deleted record is meaningless
        p = _path("memory.invalidate")
        if os.path.isfile(p):
            recs = _parse_md_file(p)
            keep = [r for r in recs if str(r.get("target") or "") != target]
            if len(keep) != len(recs):
                _rewrite_records(p, keep)
        _rebuild_index()
    return {"ok": True, "removed": removed, "files": files}


def purge_invalidated():
    """Physically remove every record that is invalidated or expired (JAG-317).

    The bulk form of `forget`: compacts the append-only files by dropping all
    tombstones and the records they (or an expiry) cover. Returns {ok, removed}.
    """
    bad = invalid_targets()
    now = time.time()
    removed = 0
    with _lock:
        for kind in list(MEMORY_FIELDS.keys()) + ["other"]:
            if kind in ("memory.invalidate", "memory.restore"):
                continue
            p = _path(kind)
            if not os.path.isfile(p):
                continue
            recs = _parse_md_file(p)
            keep = [r for r in recs
                    if str(r.get("mid") or "") not in bad
                    and not is_expired(r, now=now)]
            if len(keep) != len(recs):
                removed += len(recs) - len(keep)
                _rewrite_records(p, keep)
        # drop the tombstones too (they have been applied)
        p = _path("memory.invalidate")
        if os.path.isfile(p):
            _rewrite_records(p, [])
        _rebuild_index()
    return {"ok": True, "removed": removed}


def backfill_mids():
    """Give every stored record a `mid`, so the lifecycle can address it.

    2026-11-15: `invalidate`, `supersede`, `restore` and `forget` are ALL keyed
    by `mid`. A record without one can be recalled and counted but nothing can
    ever retire it — the one failure mode an append-only store cannot repair
    from inside. Measured live: `user_memories.md` held 13 records written by the
    pre-`mid` (v0.3) writer, twelve of them battery markers, sitting in the store
    that is never auto-retired and therefore permanent.

    Append-only in spirit: the file is rewritten with the same content and
    front-matter, only the missing `mid` is added. Idempotent, and a record that
    already has an id is left untouched. Returns the number repaired.
    """
    n = 0
    with _lock:
        for kind in list(MEMORY_FIELDS.keys()) + ["other"]:
            p = _path(kind)
            if not os.path.isfile(p):
                continue
            recs = _parse_md_file(p)
            used = {str(r.get("mid") or "") for r in recs if r.get("mid")}
            dirty = False
            for r in recs:
                if str(r.get("mid") or "").strip():
                    continue
                mid = uuid.uuid4().hex[:8]
                while mid in used:
                    mid = uuid.uuid4().hex[:8]
                used.add(mid)
                r["mid"] = mid
                dirty = True
                n += 1
            if dirty:
                _rewrite_records(p, recs)
        if n:
            _rebuild_index()
    return n


def _augment(kind, results, limit):
    """The `augment_recall` Matrix seam, fail-open, called from ONE place (43d9654c1039).

    Every governed recall goes through here, so an extension cannot be live on
    the prompt's memory section and dead on the `memory.recall` tool.
    """
    try:
        from longrun.core import matrix as _mtx
        aug = _mtx.call_hook("memory", "augment_recall", kind, results, limit,
                             default=results)
        if isinstance(aug, list):
            return aug
    except Exception:  # noqa: BLE001
        pass
    return results


def governed_query(kind=None, limit=6, halflife=None, threshold=0.85,
                   include_invalid=False, workspace=None):
    """Retrieve deduped, score+decay-ranked records (governed recall).

    JAG-204: invalidated (tombstoned) and expired records are dropped unless
    `include_invalid`.

    CO-1 (2026-11-14, CoReMem arXiv 2611.17316): `workspace` scopes the recall
    to the project a session works in, exactly like `query()`/`recall_governed`.
    The prompt's always-injected index is the ONE consumer, and it was the one
    place a lesson learned in project A reached project B: a memory of the wrong
    repository costs steps (the paper's misplaced-memory arm), so a record with
    no workspace stays GLOBAL (`_visible`) and only explicitly scoped records
    are filtered — this can never hide a lesson that was already global.
    """
    recs = query(None, kind, limit=500, workspace=workspace)
    if not include_invalid:
        bad = invalid_targets()
        now = time.time()
        recs = [r for r in recs if is_valid(r, now=now, invalid=bad)]
    base = dedupe(rank(recs, halflife=halflife), threshold, limit=limit)
    return _augment(kind, base, limit)


def recall_governed(text, kind=None, limit=6, semantic=False, include_invalid=False,
                    workspace=None):
    """A TEXT recall with the SAME governance as `governed_query` (43d9654c1039).

    Returns `[(score, record), ...]`. The `memory.recall` tool used `search()`
    directly, so the `augment_recall` hook was never reached on the one path an
    agent actually uses (the prompt's memory section did reach it). One entry
    point now owns "recall for a query": search -> validity -> hook.

    A record the hook ADDED has no search score; it comes back as `None` so the
    caller states that instead of inventing a number.
    """
    hits = search(text, kind, limit, semantic, workspace)
    if not include_invalid:
        bad = invalid_targets()
        now = time.time()
        hits = [(s, r) for s, r in hits if is_valid(r, now=now, invalid=bad)]
    recs = [r for _s, r in hits]
    aug = _augment(kind, recs, limit)
    if aug == recs:
        return hits
    scores = {str(r.get("mid")): s for s, r in hits}
    return [(scores.get(str(r.get("mid"))), r) for r in aug]


def health():
    """Read-only memory health: expired / invalidated / no-source counts.

    `total` counts every record on disk, tombstoned or not — this report is what
    the repair actions (`purge`, `forget`) act on, so hiding the dead ones would
    hide the work. `live` is what recall can actually return; the two differ by
    exactly the retired records. 2026-11-15: `live`, `stores_live`,
    `unaddressable` and `core_chars` were added because the previous report made
    a store at budget look over budget (see `stats`) and had no way to say that
    a record can never be retired (no `mid`).
    """
    recs = query(None, None, limit=100000)
    bad = invalid_targets()
    now = time.time()
    expired = sum(1 for r in recs if is_expired(r, now=now))
    invalidated = sum(1 for r in recs if str(r.get("mid") or "") in bad)
    stores = [r for r in recs if r.get("kind") == "memory.store"]
    no_source = sum(1 for r in stores if not r.get("source"))
    # P2 (N8): tombstones that carry a superseded_by pointer — the records
    # that were LINKED to a replacement rather than just hidden.
    superseded = 0
    _ip = _path("memory.invalidate")
    if os.path.isfile(_ip):
        superseded = sum(1 for r in _parse_md_file(_ip) if r.get("superseded_by"))
    # V-S1 (arXiv:2606.04329, 7e5a1af497e3): records whose OWN text carried a strong-signal
    # injection/danger marker at the write. The reflect path writes without a human
    # reading the return, so this is where that marker becomes visible (405651f1cff4).
    warned = [r for r in recs if str(r.get("warn") or "").strip()]
    return {"total": len(recs), "stores": len(stores), "expired": expired,
            "invalidated": invalidated, "superseded": superseded,
            "no_source": no_source,
            "live": sum(1 for r in recs if is_valid(r, now=now, invalid=bad)),
            "stores_live": sum(1 for r in stores
                               if is_valid(r, now=now, invalid=bad)),
            # A record with no `mid` is outside the whole lifecycle: invalidate,
            # supersede, restore and forget are all keyed by id (2026-11-15).
            "unaddressable": sum(1 for r in recs
                                 if not str(r.get("mid") or "").strip()),
            "core_chars": len(core_read().strip()),
            "bounded": bounded_usage(),
            "warned": len(warned),
            "warned_sample": [{"mid": r.get("mid"), "kind": r.get("kind"),
                               "warn": r.get("warn")} for r in warned[:10]],
            "invalid_targets": sorted(bad)[:20]}


# JAG-447: kinds the HARNESS writes on its own (telemetry + distilled lessons),
# as opposed to `memory.store` which is deliberate provenance-tagged knowledge.
AUTO_KINDS = frozenset(("agent.note", "tool.result", "plan.update",
                        "task.done", "chat.summary", "repo.anchor"))


#: 725f250ea9e0: kinds the OPERATOR owns. These are never auto-retired AND never
#: auto-superseded: collapsing `user.preference` or an explicit `memory.store`
#: would silently drop something a human wrote on purpose.
USER_KINDS = frozenset(("memory.store", "user.preference", "question.open",
                        "memory.invalidate", "memory.restore"))

#: 2026-11-15: the invalidation ledger is BOOKKEEPING, not knowledge. The
#: `recent` listing walked every kind, so the newest rows an agent saw were 15
#: `(memory.invalidate) hygiene: over budget 300` tombstones and it reported them
#: as its latest memories. Any default listing skips these unless asked for one.
LEDGER_KINDS = frozenset(("memory.invalidate", "memory.restore"))


# ---------------------------------------------------- 44cd44516e67: bounded admission --
# Measured 2026-11-14: `agent_notes.md` held 684 records / 213 KB and NOTHING in
# the tree ever retired one — the loop admitted and never retired, and the recall
# cost of that file is what once froze the WebUI (`dedupe`'s own docstring). Every
# primitive already existed (`supersede`, `effective_score`, the 0.85 overlap test,
# `AUTO_KINDS`) with no caller and no budget; this block is that caller and that
# budget, and nothing else. The rule it enforces is the project's own: supersede,
# never duplicate — and never delete.

def hygiene_budget(kind):
    """The record budget for `kind`, or None when the kind is not bounded.

    Only `AUTO_KINDS` are bounded: the HARNESS wrote them, so the harness may
    retire the excess. `memory.store`, `user.preference` and `question.open` are
    the operator's own and are never auto-retired. The number comes from the
    config owner (`limits:` -> `memory_max_records`), never from a literal here.
    """
    if kind not in AUTO_KINDS:
        return None
    try:
        return int(ctx_limits.limit("memory_max_records"))
    except Exception:  # noqa: BLE001 — an unreadable budget means "not bounded"
        return None


def superseded_count(kind):
    """How many records of `kind` are currently tombstoned (hidden from recall)."""
    try:
        bad = invalid_targets()
        return sum(1 for r in _parse_md_file(_path(kind))
                   if str(r.get("mid") or "") in bad)
    except OSError:
        return 0


def bounded_usage():
    """`{kind: {records, budget, excess}}` for every bounded kind (the health report)."""
    out = {}
    for kind in sorted(AUTO_KINDS):
        b = hygiene_budget(kind)
        if b is None:
            continue
        try:
            bad = invalid_targets()
            recs = [r for r in _parse_md_file(_path(kind))
                    if is_valid(r, invalid=bad)]
        except OSError:
            recs = []
        out[kind] = {"records": len(recs), "budget": int(b),
                     "excess": max(0, len(recs) - int(b))}
    return out


def hygiene(kind, budget=None, dry_run=True, now=None):
    """Retire the lowest-value excess of ONE machine-written kind (44cd44516e67).

    Superseded, never deleted: the excess becomes tombstoned records in
    `memory_invalidations.md` with reason `hygiene: over budget N`, so the history
    is kept and only recall changes. The order is `effective_score` (the existing
    score x time-decay), oldest first as the tie-break — so a high-scoring old
    lesson outlives a low-scoring new one. A kind with no budget is not touched
    and says so; nothing here raises into its caller.
    """
    b = budget if budget is not None else hygiene_budget(kind)
    if b is None:
        return {"ok": False, "kind": kind, "dry_run": bool(dry_run),
                "error": "no budget declared for this kind"}
    try:
        bad = invalid_targets()
        p = _path(kind)
        # A kind never written yet is NORMAL (a fresh install), not an error.
        recs = ([r for r in _parse_md_file(p) if is_valid(r, invalid=bad)]
                if os.path.isfile(p) else [])
        excess = max(0, len(recs) - int(b))
        row = {"ok": True, "kind": kind, "budget": int(b), "records": len(recs),
               "excess": excess, "retired": [], "dry_run": bool(dry_run)}
        if excess and not dry_run:
            # ONE clock for the whole comparison: `effective_score` defaults to
            # `time.time()` per call, and a per-element clock made the order (and
            # so WHICH record is retired) depend on microsecond noise.
            clock = now if now is not None else time.time()
            worst = sorted(recs, key=lambda r: (effective_score(r, now=clock),
                                                float(r.get("ts") or 0)))[:excess]
            for r in worst:
                mid = str(r.get("mid") or "")
                if mid:
                    supersede(mid, reason="hygiene: over budget %d" % int(b))
                    row["retired"].append(mid)
        return row
    except Exception as exc:  # noqa: BLE001 — housekeeping must never break a write
        return {"ok": False, "kind": kind, "dry_run": bool(dry_run),
                "error": str(exc)}


def _bound_auto(kind, rec):
    """Post-append housekeeping for one AUTO kind: dedupe the write, hold the budget.

    Returns the hygiene row (empty dict when it failed). Never raises into
    `store()`: a housekeeping failure must not lose the record that was written.
    """
    try:
        bad = invalid_targets()
        new = set(filter(None, _norm(rec.get("content", "")).split()))
        if new:
            for other in _parse_md_file(_path(kind)):
                if str(other.get("mid") or "") == str(rec.get("mid") or ""):
                    continue
                if not is_valid(other, invalid=bad):
                    continue
                old = set(filter(None, _norm(other.get("content", "")).split()))
                if _overlap(new, old) >= SIMILARITY_THRESHOLD:
                    # The rule, not an optimisation: one fact, one live record.
                    supersede(other.get("mid"), by=rec.get("mid"),
                              reason="dedupe: superseded by %s" % rec.get("mid"))
        if hygiene_budget(kind) is None:
            return {"ok": True, "kind": kind, "deduped_only": True}
        return hygiene(kind, dry_run=False)
    except Exception:  # noqa: BLE001 — see the docstring
        return {}


def provenance(limit=3000):
    """Segregation report: how much memory is machine-generated vs user-authored.

    Groups every record by `kind` and by `source`/`origin`, and summarises the
    split (auto-written telemetry/lessons vs. deliberate `memory.store`). This is
    what the WebUI "Improvement" panel shows to answer "what did the harness
    write on its own?". Never raises.
    """
    try:
        recs = query(None, None, limit=limit)
    except Exception:  # noqa: BLE001 — a report must never raise
        recs = []
    by_kind, by_source = {}, {}
    for r in recs:
        k = str(r.get("kind") or "other")
        by_kind[k] = by_kind.get(k, 0) + 1
        s = str(r.get("source") or r.get("origin") or "unattributed")
        by_source[s] = by_source.get(s, 0) + 1
    auto = sum(v for k, v in by_kind.items() if k in AUTO_KINDS)
    # V-1 (c809faed0d77): a PREFERENCE is deliberately authored knowledge like a fact, so it
    # counts as USER; an OPEN QUESTION is neither telemetry nor a stated fact, so it
    # lands in `other`. Before this, a preference counted in NEITHER bucket and the
    # report silently under-reported (found in independent review 2026-11-05).
    user = by_kind.get("memory.store", 0) + by_kind.get("user.preference", 0)
    return {"by_kind": by_kind, "by_source": by_source,
            "auto": auto, "user": user, "other": max(0, len(recs) - auto - user),
            "total": len(recs)}


def stats():
    """Inventory: LIVE records per kind, with the stored history beside them.

    2026-11-15 (session `fd98ee64e89f`): this reported RAW record counts — every
    tombstoned lesson and every retired artifact included. `agent_notes.md`
    therefore read 313 against a budget of 300 while the store held exactly 300
    recallable records (hygiene had retired 13, with a tombstone for each). An
    agent reading that number concluded the budget was broken and that lessons
    were being silently dropped — a false alarm created by the report itself.
    `kinds`/`total` now count what recall can return; `stored`/`stored_total`
    keep the append-only history visible, and `bounded` carries the budget so
    "over" is a computed fact rather than a comparison the caller must make.
    """
    try:
        bad = invalid_targets()
    except Exception:  # noqa: BLE001 — an inventory must never raise
        bad = set()
    kinds, stored, bounded = {}, {}, {}
    per_live, per_stored = {}, {}
    unaddressable = 0
    seen_paths = set()
    for k in MEMORY_FIELDS:
        p = _path(k)
        if p in seen_paths:
            continue
        seen_paths.add(p)
        for r in (_parse_md_file(p) if os.path.isfile(p) else []):
            # Count by the record's OWN kind: the invalidate/restore ledger is one
            # file holding two kinds, and attributing its whole content to both
            # inflated `total` (2026-11-15).
            rk = str(r.get("kind") or k)
            per_stored[rk] = per_stored.get(rk, 0) + 1
            if is_valid(r, invalid=bad):
                per_live[rk] = per_live.get(rk, 0) + 1
            if not str(r.get("mid") or "").strip():
                unaddressable += 1
    for k in MEMORY_FIELDS:
        stored[k] = per_stored.get(k, 0)
        kinds[k] = per_live.get(k, 0)
        b = hygiene_budget(k)
        if b is not None:
            bounded[k] = {"budget": int(b), "live": kinds[k],
                          "over": max(0, kinds[k] - int(b))}
    has_numpy = False
    try:
        import numpy  # noqa: F401
        has_numpy = True
    except ImportError:
        pass
    return {"kinds": kinds, "total": sum(kinds.values()),
            "stored": stored, "stored_total": sum(stored.values()),
            "tombstoned": sum(stored.values()) - sum(kinds.values()),
            "unaddressable": unaddressable,
            "bounded": bounded,
            "core_chars": len(core_read().strip()),
            "vector_index": _vector_db is not None,
            "numpy_available": has_numpy}


def init():
    """Load the vector index now (synchronous, for a caller that wants it)."""
    _rebuild_index()


def warm_async():
    """Build the vector index in the BACKGROUND, off the boot path.

    2026-12-08 (boot-failure repair): this module used to call `init()` at IMPORT
    time. The server imports it before it binds :8790, so every boot paid the whole
    embedding-model load — measured on this host at 12.9 s in
    `sentence_transformers` (the `Loading weights` line in the unit journal) — and
    `GET /` answered only after ~14 s. The watchdog's health grace is 15 s, so a
    HEALTHY commit (`206d1027`) was rolled back as a boot failure. Nothing at import
    time needs the index: `semantic_query` treats `None` as "not built yet" and
    rebuilds on demand, and `stats()` reports `vector_index: false` meanwhile — so the
    warm-up moves to a daemon thread started AFTER the port is bound.
    """
    def _work():
        try:
            _rebuild_index()
        except Exception:  # noqa: BLE001 — a warm-up must never kill the process
            pass

    t = threading.Thread(target=_work, name="memory.warm", daemon=True)
    t.start()
    return t
