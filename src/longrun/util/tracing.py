"""Run tracing + token/cost accounting (RunTrace, the runs table, the token proxy).

`RunTrace` records spans and token/cost accounting for one run (chat, plan, agent).
Spans go through OpenTelemetry when the SDK is installed (see ``otel_tracing``);
otherwise a lightweight local span list is kept in the `runs` SQLite table.

Extracted from ``server.py`` (JAG-374). Stdlib + the local `otel_tracing` module.
"""
import hashlib
import json
import os
import subprocess
import time
import uuid

from longrun.model import otel_tracing
from longrun.core.events import db_lock, db
from longrun.util import paths as _paths

# Token pricing per 1M tokens (input, output) for known local model families.
# Local models are free in $, but we still account tokens; cost is 0 unless a
# price is configured via LONGRUN_PRICES (json: {"alias": [in, out]}).
try:
    MODEL_PRICES = json.loads(os.environ.get("LONGRUN_PRICES", "{}"))
except Exception:
    MODEL_PRICES = {}


def count_tokens(text):
    """Cheap proxy: ~4 chars/token (good enough for local accounting)."""
    return max(1, len(text) // 4) if text else 0


# JAG-86: the model's REAL prompt tokens per session (from the router's `usage`).
# The chars/4 proxy under-reports (Italian ≈ 3.5 chars/token) and ignores the
# chat template, so when the server reports the true count we prefer it.
_REAL_PROMPT_TOKENS = {}

# JAG-273: how many of those prompt tokens came from the provider's PREFIX (KV)
# cache — `usage.prompt_tokens_details.cached_tokens` (OpenAI-compatible) or
# `timings.cache_n` (llama.cpp native). This is the number that proves the prompt
# ordering (static-first / dynamic-last) actually pays off: cached/prompt = hit %.
_REAL_CACHED_TOKENS = {}


def set_real_tokens(sid, prompt=None, cached=None):
    """Record the router's REAL prompt/cached token counts for `sid`.

    The ONE public write path for the per-session real-token registers, so no
    other module reaches into `_REAL_PROMPT_TOKENS` / `_REAL_CACHED_TOKENS`
    directly (design decoupling: encapsulation of shared process state). Either
    argument may be omitted; a blank `sid` is ignored.
    """
    if not sid:
        return
    if prompt is not None:
        _REAL_PROMPT_TOKENS[sid] = int(prompt)
    if cached is not None:
        _REAL_CACHED_TOKENS[sid] = int(cached)


def real_prompt_tokens(sid):
    """The router's REAL prompt-token count for `sid`, or None when unknown."""
    return _REAL_PROMPT_TOKENS.get(sid) if sid else None


def real_cached_tokens(sid):
    """How many of `sid`'s prompt tokens were a provider PREFIX-cache hit (0 if none)."""
    return int(_REAL_CACHED_TOKENS.get(sid) or 0) if sid else 0


def forget_real_tokens(sid=None):
    """Drop the real-token registers: one session's, or every session's (`sid=None`)."""
    if sid is None:
        _REAL_PROMPT_TOKENS.clear()
        _REAL_CACHED_TOKENS.clear()
        return
    _REAL_PROMPT_TOKENS.pop(sid, None)
    _REAL_CACHED_TOKENS.pop(sid, None)


# ------------------------------------------------------------- manifest (R1) --
# A run is only diagnosable if a third party can rebuild the conditions it ran
# under: the code revision, every config file in force, the live policy overlay
# the Settings panel writes, and the exact system prompt that was sent. All of
# them are digests, not copies — the manifest stays small and never leaks content.
# Every helper swallows its errors: a broken manifest must never break a run.

_GIT_CACHE = {}


def file_digest(path):
    """sha256 of a file, or None when it cannot be read (never raises)."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — a missing file is data, not an error
        return None


def git_revision(repo_root=None, refresh=False):
    """Short git sha of the checkout, or None. Cached per root for the process.

    `refresh=True` re-reads and updates the cache: a long-lived process must not
    stamp a fork with the sha it saw at boot (`replay_record` calls it this way).
    """
    root = os.path.abspath(repo_root or _paths.REPO_ROOT)
    if root in _GIT_CACHE and not refresh:
        return _GIT_CACHE[root]
    rev = None
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                             capture_output=True, text=True, timeout=3)
        if out.returncode == 0:
            rev = (out.stdout or "").strip() or None
    except Exception:  # noqa: BLE001 — no git, no repo, no permission: unknown
        rev = None
    _GIT_CACHE[root] = rev
    return rev


def git_dirty(repo_root=None):
    """Count of `git status --porcelain` lines, or None outside a repo.

    Uncounted on purpose: WHAT is dirty belongs to the operator's tree, not to a
    run record; the count is what says whether a starting state can be trusted.
    """
    root = os.path.abspath(repo_root or _paths.REPO_ROOT)
    try:
        out = subprocess.run(["git", "status", "--porcelain"], cwd=root,
                             capture_output=True, text=True, timeout=5)
        if out.returncode != 0:
            return None
        return sum(1 for line in (out.stdout or "").splitlines() if line.strip())
    except Exception:  # noqa: BLE001 — no git, no repo, no permission: unknown
        return None


def _config_digests(config_dir=None):
    """{filename: sha256} for every YAML in the checkout's config dir."""
    root = config_dir or os.path.join(_paths.REPO_ROOT, "config")
    out = {}
    try:
        for name in sorted(os.listdir(root)):
            path = os.path.join(root, name)
            if os.path.isfile(path) and name.endswith((".yaml", ".yml")):
                digest = file_digest(path)
                if digest:
                    out[name] = digest
    except Exception:  # noqa: BLE001
        pass
    return out


def config_digests(config_dir=None):
    """Public alias of `_config_digests` for the harness record (H2-1).

    Same value, one implementation: the record must not re-walk `config/` with
    its own rules, or the two digests drift apart.
    """
    return _config_digests(config_dir)


def build_manifest(kind, model=None, run_id=None, config_dir=None, overlay_path=None,
                   repo_root=None):
    """The conditions of one run, as digests. See `RunTrace.__init__`."""
    overlay = (overlay_path if overlay_path is not None
               else os.path.join(_paths.DATA_DIR, "tools.overlay.yaml"))
    return {
        "run_id": run_id,
        "kind": kind,
        "model": model,
        "created": round(time.time(), 3),
        "revision": git_revision(repo_root),
        "config": _config_digests(config_dir),
        "overlay": file_digest(overlay),
        "prompt": None,
    }


def _runs_dir(runs_dir=None):
    return (runs_dir or os.environ.get("LONGRUN_RUNS_DIR")
            or os.path.join(_paths.DATA_DIR, "runs"))


def _safe_name(value):
    return "".join(c for c in str(value or "") if c.isalnum() or c in "-_.") or "run"


def manifest_path(run_id, runs_dir=None):
    return os.path.join(_runs_dir(runs_dir), _safe_name(run_id), "manifest.json")


def write_manifest(run_id, data, runs_dir=None):
    """Write one manifest atomically; returns its path, or None on failure."""
    path = manifest_path(run_id, runs_dir)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return path
    except Exception:  # noqa: BLE001
        return None


def read_manifest(run_id, runs_dir=None):
    """The stored manifest, or None when absent/corrupt."""
    try:
        with open(manifest_path(run_id, runs_dir), "r", encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _prompt_digest(messages):
    """sha256 + size of the system message actually sent (None if none)."""
    for msg in messages or []:
        if isinstance(msg, dict) and msg.get("role") == "system":
            text = msg.get("content")
            if isinstance(text, str) and text:
                return {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        "chars": len(text)}
    return None


class RunTrace:
    """Records spans + token/cost accounting for one run (chat, plan, agent).

    Spans go through OpenTelemetry when the SDK is installed (see
    otel_tracing.py); otherwise a lightweight local span list is kept.
    """

    def __init__(self, kind, goal=None, model=None, session=None):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.goal = (goal or "")[:300]
        self.model = model
        # The session whose cost ledger prices this run. When known, `finish()`
        # takes the run's USD from that ledger (`costs.for_run`) instead of
        # re-pricing a chars/4 estimate — one truth, cache-aware.
        self.session = session
        self.ts = round(time.time(), 3)
        self.tokens_in = 0
        self.tokens_out = 0
        self.spans = []
        self.status = "running"
        # R1: the conditions of this run, written before the first call.
        self.manifest = build_manifest(kind, model=model, run_id=self.id)
        write_manifest(self.id, self.manifest)
        with db_lock:
            db().execute(
                "INSERT INTO runs(id, kind, goal, model, ts) VALUES(?,?,?,?,?)",
                (self.id, kind, self.goal, model, self.ts))
            db().commit()
        # 2026-12-28: the run START is a durable timeline boundary. Published here
        # so it also lands in the session's run journal (`util/runjournal.py`) via
        # the one `events.publish` hook — an agent reading the journal sees a run
        # open before its first span. Payload key is `run_kind`: a payload `kind`
        # would override the event's own envelope kind in `publish`.
        try:
            from longrun.core import events as _events
            _events.publish("run.start", run=self.id, session=session,
                            run_kind=kind, model=model, goal=self.goal or None)
        except Exception:  # noqa: BLE001 — tracing must never break a run
            pass
        # Tier SHADOW (Jev pilot, 2026-12-21): log the difficulty tier a
        # local jevlike scorer WOULD choose for this run, next to the
        # model actually routed. Shadow only, fail-open inside observe();
        # the return value is deliberately ignored.
        try:
            from longrun.model import tier_shadow as _tier_shadow
            _tier_shadow.observe(self.goal, self.model, run_id=self.id,
                                 session=session)
        except Exception:  # noqa: BLE001 — the shadow must never break a run
            pass
        self.otel = otel_tracing.init_provider()
        self._otel_root = None
        self._otel_ctx = None
        if self.otel:
            from opentelemetry.trace import set_span_in_context
            attrs = {"longrun.run_id": self.id, "longrun.kind": kind}
            if self.goal:
                attrs["longrun.goal"] = self.goal
            if self.model:
                attrs["longrun.model"] = self.model
            # GenAI semconv wiring (2026-12-25 WT): merge the semconv attributes
            # ADDITIVELY into a COPY, so the base attrs dict is never mutated
            # destructively. otel_tracing owns the exporter; genai_semconv owns
            # the name/attribute decision. Fail-open: the base attrs stand alone.
            try:
                merged = dict(attrs)
                merged.update(self.semconv()["attributes"])
                attrs = merged
            except Exception:  # noqa: BLE001 — additive only; the run row is unaffected
                pass
            self._otel_root = otel_tracing.get_tracer().start_span("longrun.run", attributes=attrs)
            self._otel_ctx = set_span_in_context(self._otel_root)

    def semconv(self, kind=None):
        """GenAI semconv view of this run (2026-12-25 WT). Pure + fail-open.

        Maps the run to the OTel GenAI semantic conventions via the pure
        `model/genai_semconv` module. Imported lazily and fully wrapped: a
        mapping helper that is missing or raises must never break a run, so
        an unreachable mapper degrades to a generic `chat` span with no attrs.
        """
        try:
            from longrun.model import genai_semconv
            return {
                "span_name": genai_semconv.span_name(kind or self.kind),
                "attributes": genai_semconv.attributes(
                    model=self.model, input_tokens=self.tokens_in,
                    output_tokens=self.tokens_out, run_id=self.id,
                    session_id=self.session),
            }
        except Exception:  # noqa: BLE001 — additive mapping; never break a run
            return {"span_name": "chat", "attributes": {}}

    def span(self, name, **attrs):
        s = {"name": name, "ts": round(time.time(), 3), **attrs}
        self.spans.append(s)
        if self.otel and self._otel_root is not None:
            otel_attrs = {"longrun.run_id": self.id}
            otel_attrs.update({k: v for k, v in attrs.items() if v is not None})
            try:
                child = otel_tracing.get_tracer().start_span(
                    name, context=self._otel_ctx, attributes=otel_attrs)
                child.end()
            except Exception:  # noqa: BLE001 — the otel span is additive; the local span is already recorded
                pass
        return s

    def llm_call(self, messages, answer):
        # R1: the first call binds the EXACT system prompt that was sent, so the
        # run cannot be "explained" by a prompt that no longer exists on disk.
        if isinstance(self.manifest, dict) and not self.manifest.get("prompt"):
            self.manifest["prompt"] = _prompt_digest(messages)
            if self.manifest["prompt"]:
                write_manifest(self.id, self.manifest)
        tin = sum(count_tokens(m.get("content", "")) for m in messages)
        tout = count_tokens(answer)
        self.tokens_in += tin
        self.tokens_out += tout
        return tin, tout

    def finish(self, status="done"):
        self.status = status
        # One cost truth: when this run knows its session, the USD is the sum the
        # provider-priced ledger already holds for this run id (cache-aware).
        # The chars/4 estimate stays only as the fallback for run kinds that are
        # not tied to a session (plan/agent), where no ledger rows exist.
        # B-3 (765b691946f8): the TOKENS follow the same rule. `llm_call` counts chars/4 as
        # the run streams (the only number available before the provider answers),
        # but the ledger holds the provider's REAL counts for the same run id — so
        # `runs.tokens_in/out` and `GET /api/costs` can no longer disagree, and no
        # consumer sums two different totals into a double.
        # The override needs the ledger to actually CARRY tokens: `calls` counts a
        # FAILED attempt too, and a failed row is written with 0 tokens
        # (`costs.record`), so keying on `calls` alone overwrote a real estimate
        # with a zero (found in independent review 2026-11-05). A run with no
        # matching row — or only tokenless rows — keeps the estimate, never a zero.
        cost = None
        if self.session:
            try:
                from longrun.model import costs as _costs
                led = _costs.for_run(self.session, self.id)
                cost = led.get("usd")
                if led.get("calls"):
                    # Per FIELD: a provider that reported only one side must not
                    # turn the other side into a false 0 — when the ledger is
                    # silent about a counter, the chars/4 estimate is closer to the
                    # truth than zero is (mirror of the defect found in review).
                    if led.get("tokens_in"):
                        self.tokens_in = int(led["tokens_in"])
                    if led.get("tokens_out"):
                        self.tokens_out = int(led["tokens_out"])
            except Exception:  # noqa: BLE001 — accounting must never break a run
                cost = None
        if cost is None and not self.session:
            price = MODEL_PRICES.get(self.model or "", [0.0, 0.0])
            cost = (self.tokens_in / 1e6) * price[0] + (self.tokens_out / 1e6) * price[1]
        spans = self.spans
        if self.otel and self._otel_root is not None:
            try:
                self._otel_root.set_attribute("longrun.status", status)
                # GenAI semconv wiring (2026-12-25 WT): record the run's token
                # usage under the semconv attribute names before closing the root
                # span. Inside the existing try/except, so a failure here can
                # never break the run row written below.
                self._otel_root.set_attribute("gen_ai.usage.input_tokens", self.tokens_in)
                self._otel_root.set_attribute("gen_ai.usage.output_tokens", self.tokens_out)
                self._otel_root.end()
            except Exception:  # noqa: BLE001 — otel close is additive; the run row is written below
                pass
            otel_spans = otel_tracing.take_spans(self.id)
            if otel_spans:
                spans = otel_spans
        with db_lock:
            db().execute(
                "UPDATE runs SET tokens_in=?, tokens_out=?, cost_usd=?, status=?, model=?, spans=? WHERE id=?",
                # B-3: an unknown price is NULL — never a crash and never a fake 0.
                # `for_run` reports `usd: None` for a run with no priced row, and
                # `round(None)` raised TypeError, so every session run whose model
                # had no price entry lost its runs row entirely.
                (self.tokens_in, self.tokens_out,
                 (round(cost, 6) if cost is not None else None), status,
                 self.model, json.dumps(spans, ensure_ascii=False), self.id))
            db().commit()
        # 2026-12-28: the run END boundary — the journal's closing line for this
        # run, carrying the final status + token totals. A non-`done` status is an
        # `error` (a failed run) so the reader's errors-only view keeps it.
        sev = "error" if status in ("error", "failed") else "info"
        try:
            from longrun.core import events as _events
            _events.publish("run.end", run=self.id, session=self.session,
                            run_kind=self.kind, status=status, severity=sev,
                            tokens_in=self.tokens_in, tokens_out=self.tokens_out)
        except Exception:  # noqa: BLE001 — tracing must never break a run
            pass

    def summary(self):
        return {"run_id": self.id, "kind": self.kind, "goal": self.goal,
                "model": self.model, "ts": self.ts, "status": self.status,
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "spans": self.spans}


def get_run_trace(run_id):
    with db_lock:
        row = db().execute(
            "SELECT id, kind, goal, model, ts, tokens_in, tokens_out, cost_usd, status, spans, error"
            " FROM runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        return None
    spans = json.loads(row[9])
    trace_id = next((s.get("trace_id") for s in spans if s.get("trace_id")), None)
    # GenAI semconv wiring (2026-12-25 WT): an ADDITIVE GenAI semconv view of the
    # run, computed from the row. Wrapped in try/except so the served trace can
    # never fail on it; on any error the block degrades to `{}`.
    try:
        from longrun.model import genai_semconv
        genai = {
            "span_name": genai_semconv.span_name(row[1]),
            "model": row[3],
            "input_tokens": row[5],
            "output_tokens": row[6],
            "key": genai_semconv.join_key(trace_id=trace_id, run_id=row[0])["key"],
            "format": genai_semconv.FORMAT,
        }
    except Exception:  # noqa: BLE001 — the genai view is additive; never break the trace
        genai = {}
    # IR-3 (1e9a932cbfec): the run's durable failure note — a plan-graph build/persist
    # failure recorded by `events.publish` (None when the run had no such error).
    return {"run_id": row[0], "kind": row[1], "goal": row[2], "model": row[3],
            "ts": row[4], "tokens_in": row[5], "tokens_out": row[6],
            "cost_usd": row[7], "status": row[8], "spans": spans,
            "otel": bool(trace_id), "trace_id": trace_id,
            "error": row[10], "manifest": read_manifest(run_id), "genai": genai}


def runs_summary(limit=50):
    with db_lock:
        rows = db().execute(
            "SELECT id, kind, goal, model, ts, tokens_in, tokens_out, cost_usd, status, error"
            " FROM runs ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    return [{"run_id": r[0], "kind": r[1], "goal": r[2], "model": r[3], "ts": r[4],
             "tokens_in": r[5], "tokens_out": r[6], "cost_usd": r[7], "status": r[8],
             "error": r[9]}
            for r in rows]


def reconcile_orphans(before=None, status="interrupted"):
    """Close the runs a PREVIOUS process left `running` (2026-11-16).

    Every other owner already has this sweep — sessions
    (`stores.reconcile_orphan_turns`), jobs (`JOBS.reconcile`), subjobs
    (`session_jobs`) — but `runs` had none: `Run.finish()` was the only writer
    of the column, so a killed process left the row `running` FOREVER. Measured
    2026-11-16: 182 rows, the oldest from 2026-09-29, including four turns killed
    by that day's restarts; `/api/runs`, `GET /api/runs/<id>/trace` and the cost
    audit served them as if they were live.

    This does NOT end any work: the process was already gone. The TASK survives —
    `inflight.recover` delivers the `[Harness restart]` continuation and the task
    graph is a file — and `mark_resumed()` turns the rows whose session was
    actually continued into `resumed` right after this sweep.

    `before` (epoch seconds) protects a run THIS process has just started: only a
    row older than it can be an orphan. Called at boot before the server accepts
    a request, so the default (`now`) is safe. Idempotent; never raises.
    """
    cut = time.time() if before is None else float(before)
    try:
        with db_lock:
            rows = db().execute(
                "SELECT id FROM runs WHERE status='running' AND ts < ?",
                (cut,)).fetchall()
            ids = [r[0] for r in rows]
            if ids:
                db().execute(
                    "UPDATE runs SET status=? WHERE status='running' AND ts < ?",
                    (status, cut))
                db().commit()
        return {"ok": True, "closed": len(ids), "ids": ids, "status": status}
    except Exception as e:  # noqa: BLE001 — a boot sweep must never stop the boot
        return {"ok": False, "closed": 0, "ids": [], "error": str(e)}


def run_ids_for_session(session, limit=500):
    """Run ids recorded for `session` — the `chat.run` event is the join.

    `runs` has no session column (by design: it is an audit of ONE process
    instance), so the session→run link lives in the event that opened the run.
    """
    sid = str(session or "")
    if not sid:
        return []
    try:
        with db_lock:
            rows = db().execute(
                "SELECT data FROM events WHERE kind='chat.run'"
                " ORDER BY rowid DESC LIMIT ?", (int(limit),)).fetchall()
    except Exception:  # noqa: BLE001 — a lookup failure is "no link"
        return []
    out = []
    for (data,) in rows:
        try:
            d = json.loads(data) if isinstance(data, str) else dict(data or {})
        except Exception:  # noqa: BLE001
            continue
        if str((d or {}).get("session") or "") != sid:
            continue
        rid = str((d or {}).get("run_id") or "")
        if rid and rid not in out:
            out.append(rid)
    return out


def mark_resumed(sessions, status="resumed", note="continued by the [Harness restart] turn"):
    """A run interrupted by a restart SURVIVED: its session was continued.

    Called at boot AFTER `inflight.recover` reports `resumed`. Only a row this
    boot already closed as `interrupted` can become `resumed`, so a run that
    really died keeps that status. A `restart.resumed` span records when and
    what took over. Idempotent; never raises.
    """
    marked = []
    try:
        for sid in sessions or []:
            for rid in run_ids_for_session(sid):
                with db_lock:
                    row = db().execute(
                        "SELECT status, spans FROM runs WHERE id=?", (rid,)).fetchone()
                    if not row or str(row[0]) != "interrupted":
                        continue
                    try:
                        spans = json.loads(row[1] or "[]")
                        if not isinstance(spans, list):
                            spans = []
                    except Exception:  # noqa: BLE001
                        spans = []
                    spans.append({"name": "restart.resumed",
                                  "ts": round(time.time(), 3),
                                  "session": str(sid), "note": str(note)})
                    db().execute(
                        "UPDATE runs SET status=?, spans=? WHERE id=? AND status='interrupted'",
                        (status, json.dumps(spans, ensure_ascii=False), rid))
                    db().commit()
                marked.append(rid)
        return {"ok": True, "marked": len(marked), "ids": marked, "status": status}
    except Exception as e:  # noqa: BLE001 — the sweep must never stop the boot
        return {"ok": False, "marked": len(marked), "ids": marked, "error": str(e)}

