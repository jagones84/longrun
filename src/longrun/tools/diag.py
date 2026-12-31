#!/usr/bin/env python3
"""Native self-diagnosis helpers (JAG-426 · Domain 1).

The harness must be able to inspect ITSELF without depending on any external
process/performance manager (PMC). Everything here uses only the Python stdlib
plus core system primitives (`/proc`, `shutil`, `socket`, `subprocess`), and
every probe DEGRADES to a partial result instead of raising, so a missing tool
(no nvidia-smi, no systemd, no /proc) can never break a diagnosis.

Consumed by the `self` tool (action=diagnose|logs|context|tools). Pure module:
no dependency on the server at import time (lazy imports only).
"""

import json
import os
import re
import shutil
import socket
import sys
import time

from longrun.util.paths import REPO_ROOT as REPO
# d76702ab754e: the router address has ONE reader (`rllm.ROUTER_BASE`, which honours
# `LONGRUN_ROUTER`) — the health report used to re-type the env var and the default.
from longrun.model.rllm import ROUTER_BASE


def _safe(fn, default=None):
    """Run a probe and swallow any failure into `default` (never raise)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001 — a probe must never break the diagnosis
        return default


# ------------------------------------------------------------------ health ----

def _meminfo():
    """(total_mb, available_mb) from /proc/meminfo, or (None, None)."""
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            rows = {}
            for line in f:
                k, _, v = line.partition(":")
                rows[k.strip()] = v.strip()
        tot = int(rows["MemTotal"].split()[0]) // 1024
        avail = int(rows.get("MemAvailable", "0").split()[0]) // 1024
        return tot, avail
    except Exception:  # noqa: BLE001 — non-Linux / restricted /proc
        return None, None


def _loadavg():
    try:
        return [round(x, 2) for x in os.getloadavg()]
    except (OSError, AttributeError):
        return None


def _disk(root=REPO):
    try:
        u = shutil.disk_usage(root)
        return {"path": root, "total_gb": round(u.total / 1e9, 1),
                "free_gb": round(u.free / 1e9, 1),
                "used_pct": round(100.0 * (u.total - u.free) / u.total, 1)}
    except OSError:
        return None


def _gpu():
    """Best-effort GPU line via nvidia-smi; None when absent (graceful)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    import subprocess as sp
    try:
        out = sp.run([exe, "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
                      "--format=csv,noheader,nounits"],
                     capture_output=True, text=True, timeout=4)
        line = (out.stdout or "").strip().splitlines()
        if not line:
            return None
        parts = [p.strip() for p in line[0].split(",")]
        return {"name": parts[0], "util_pct": parts[1] if len(parts) > 1 else None,
                "temp_c": parts[2] if len(parts) > 2 else None,
                "mem_used_mb": parts[3] if len(parts) > 3 else None,
                "mem_total_mb": parts[4] if len(parts) > 4 else None}
    except Exception:  # noqa: BLE001 — no driver / timeout
        return None


def _port_open(host, port, timeout=0.3):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _service(name="longrun.service"):
    from longrun.util import osutil
    state = "n/a"
    if getattr(osutil, "IS_POSIX", False) and shutil.which("systemctl"):
        import subprocess as sp
        try:
            state = (sp.run(["systemctl", "--user", "is-active", name],
                            capture_output=True, text=True, timeout=4).stdout or "").strip() or "unknown"
        except Exception:  # noqa: BLE001
            state = "unknown"
    return {"unit": name, "active": state, "restart": osutil.service_hint()}


def health(host="127.0.0.1", port=8790) -> dict:
    """A one-shot health snapshot. Always returns a dict; probes may be None."""
    tot, avail = _meminfo()
    try:
        from longrun.core import server as _srv
        version = str(getattr(_srv, "VERSION", "unknown"))
    except Exception:  # noqa: BLE001
        version = "unknown"
    return {
        "ok": True,
        "ts": round(time.time(), 3),
        "version": version,
        "python": sys.version.split()[0],
        "host": host,
        "cpu": {"count": os.cpu_count(), "loadavg": _loadavg()},
        "memory_mb": ({"total": tot, "available": avail} if tot else None),
        "disk": _disk(),
        "gpu": _gpu(),
        "service": _service(),
        "ports": {str(port): _port_open(host, port), str(port + 1): _port_open(host, port + 1)},
        "router": ROUTER_BASE,
        "sandbox": _safe(lambda: __import__("longrun.tools.sandbox", fromlist=["probe"]).probe()),
    }


# -------------------------------------------------------------------- logs ----

def log_tail(session=None, limit=100, kind=None) -> dict:
    """The harness's own execution history, from the durable event log.

    The event store (`data/events.db`) is the STRUCTURED, pruned replay buffer
    (every turn, tool call, approval, error) — bounded by `limits.events_keep`.
    For the durable, per-session reconstruction use `timeline` (the run journal
    `data/sessions/<sid>.journal.jsonl`); for the model turns and full tool
    outputs use the lossless message log `data/sessions/<sid>.log`. Newest first.
    """
    try:
        from longrun.core import events
        rows = events.query_events(session=session, kind=kind, limit=int(limit or 100))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "event log unavailable: %s" % e, "lines": []}
    lines = []
    for r in rows:
        t = time.strftime("%H:%M:%S", time.localtime(r.get("ts") or 0))
        extra = {k: v for k, v in r.items() if k not in ("id", "ts", "kind")}
        lines.append("%s %-22s %s" % (t, r.get("kind"), extra if extra else ""))
    return {"ok": True, "source": "events.db", "count": len(lines),
            "session": session, "lines": lines}


# ---------------------------------------------------------------- timeline ----

def _journal_summary(kind, data) -> str:
    """One plain line for a journal record — what an agent reads without decoding."""
    d = data if isinstance(data, dict) else {}
    k = str(kind or "")
    if k in ("tool.call", "tool.result", "tool.blocked", "tool.output"):
        tool = str(d.get("tool") or "")
        if k == "tool.result":
            return "%s ok=%s" % (tool, d.get("ok"))
        if k == "tool.blocked":
            return "%s BLOCKED: %s" % (tool, str(d.get("reason") or "")[:100])
        if k == "tool.call":
            args = d.get("args")
            return "%s %s" % (tool, (json.dumps(args, ensure_ascii=False, default=str)[:140]
                                     if args else ""))
        return tool
    if k in ("run.start", "run.end"):
        return "%s run=%s %s" % (d.get("run_kind") or "", d.get("run") or "",
                                 d.get("status") or "")
    if k in ("subagent.spawned", "subagent.start"):
        return "child run=%s %s" % (d.get("run_id") or d.get("subagent_id") or "",
                                    str(d.get("goal") or "")[:110])
    if k in ("turn.failure", "chat.error", "harness.error", "model.error", "lane.error"):
        return "%s: %s" % (d.get("error_type") or d.get("code") or "",
                           str(d.get("error") or "")[:140])
    return json.dumps(d, ensure_ascii=False, default=str)[:140]


def timeline(session, limit=300, errors_only=False, kind=None) -> dict:
    """Reconstruct ONE session's run, instant by instant, from the run journal.

    Operator request (2026-12-28): ONE file must let any agent rebuild what
    happened — the turns, the tool calls with their inputs/outputs, the
    delegations, and every warning/error/tool failure — with no confusion.
    `data/sessions/<sid>.journal.jsonl` (`util/runjournal.py`, format
    `longrun-run-journal/1`) is that file. This reader returns its spine (oldest
    first) and NAMES the files it points at, so the full tool-output bodies and
    each run's conditions are one hop away. Reads files only: no model, no write.
    """
    if not session:
        return {"ok": False, "error": "session id required"}
    try:
        from longrun.util import runjournal as _rj
    except Exception as e:  # noqa: BLE001 — a reader must degrade, never raise
        return {"ok": False, "error": "run journal unavailable: %s" % e}
    try:
        recs = _rj.read(session, limit=limit, kind=kind, errors_only=errors_only)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "cannot read run journal: %s" % e}
    entries: list = []
    counts: dict = {}
    runs: dict = {}
    delegations: dict = {}
    for r in recs:
        d = r.get("data") if isinstance(r.get("data"), dict) else {}
        ts = float(r.get("ts") or 0.0)
        k = str(r.get("kind") or "")
        counts[k] = counts.get(k, 0) + 1
        entries.append({"ts": ts,
                        "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)),
                        "clock": time.strftime("%H:%M:%S", time.localtime(ts)),
                        "kind": k, "sev": r.get("sev") or "info",
                        "summary": _journal_summary(k, d), "data": d})
        _run = d.get("run") or (d.get("run_id") if k.startswith("subagent") else None)
        if _run and str(_run) not in runs:
            runs[str(_run)] = {"run": str(_run), "manifest_path": None, "status": None}
        if k in ("subagent.spawned", "subagent.start"):
            _rid = str(d.get("run_id") or d.get("subagent_id") or "")
            if _rid:
                delegations[_rid] = {"run_id": d.get("run_id"),
                                     "subagent_id": d.get("subagent_id"),
                                     "goal": str(d.get("goal") or "")[:200],
                                     "role": d.get("role")}
    # Reference the two files this spine points at (one hop to the full bodies).
    journal_file = _rj.journal_path(session)
    message_log_file = ""
    try:
        from longrun.memory import stores as _stores
        message_log_file = _stores.history_log_path(session)
    except Exception:  # noqa: BLE001
        message_log_file = ""
    # Each run's manifest pins its CONDITIONS (model, prompt digest, sandbox).
    try:
        from longrun.util import tracing as _tracing
        for rid, rec in runs.items():
            rec["manifest_path"] = _tracing.manifest_path(rid)
            man = _tracing.read_manifest(rid) or {}
            rec["status"] = (man.get("status") if isinstance(man, dict) else None)
    except Exception:  # noqa: BLE001
        pass
    errs = [e for e in entries if e["sev"] in ("error", "warning")]
    return {
        "ok": True, "session": session, "format": _rj.FORMAT,
        "journal_file": journal_file, "message_log_file": message_log_file,
        "count": len(entries), "by_kind": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
        "errors": len([e for e in entries if e["sev"] == "error"]),
        "warnings": len([e for e in entries if e["sev"] == "warning"]),
        "runs": list(runs.values()),
        "delegations": list(delegations.values()),
        "events": entries,
        "problems": errs,
        "reading": ("Read `events` top to bottom: it is the whole run in order. "
                    "`problems` holds every warning/error/tool failure of this session "
                    "(the debug + auto-bugfind view). Full tool-output bodies live in "
                    "`message_log_file` (grep it with the `context` grep action); each "
                    "run's conditions (model, prompt digest) live in `runs[].manifest_path`. "
                    "A delegation appears as a `subagent.spawned`/`subagent.start` row and "
                    "its child's own work carries the same `session`."),
    }


# ----------------------------------------------------------------- context ----

def context(session) -> dict:
    """How full is THIS session's context window (dry-run, no LLM call)."""
    if not session:
        return {"ok": False, "error": "session id required"}
    try:
        from longrun.model import context_engine
        st = context_engine.preview(session)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "context preview failed: %s" % e}
    if isinstance(st, dict) and st.get("error"):
        return {"ok": False, "error": st["error"]}
    return {"ok": True, "session": session, "context": st}


# ------------------------------------------------------------------- trace ----

#: The harness's own interventions, recognised by their leading words in the transcript.
#: `_inject(content, kind)` records `gate: kind` on new messages; the text table below is
#: what older sessions (written before the field existed) can still be read with.
_GATE_HINTS = (
    ("delivery_floor", "DELIVERY FLOOR"),
    ("evidence_gate", "EVIDENCE GATE"),
    ("closure_check", "CLOSING CHECK"),
    ("continue", "CONTINUE"),
    ("plan", "plan updated"),
    ("todos", "Task list saved"),
    ("observation", "Observation"),
    ("off_intent", "off-intent"),
)


def _gate_of(content):
    """The gate name behind a `[harness] …` turn: the stored `gate`, else the prose."""
    text = str(content or "")
    for name, hint in _GATE_HINTS:
        if hint.lower() in text.lower():
            return name
    return "other"


def _is_answer(body):
    """True when an assistant turn is a REPLY the operator could read.

    A turn that carries the model's native tool-call markup (DSML / Hermes /
    `arg_key` template / a JSON action) is MACHINE text, never a chat reply —
    `agent.looks_like_json_action` is the one owner of that judgement, so the
    repeat detector asks it instead of re-deriving the shapes. Measured
    2026-11-02 on session `777378644e9c`: 7 flagged "repeated answers" were really
    6 DISTINCT tool calls whose markup shared the first 160 characters — the
    detector cried wolf on the very loop it exists to catch.
    """
    try:
        from longrun.agent.agent import looks_like_json_action
        return not looks_like_json_action(body)
    except Exception:  # noqa: BLE001 — a missing predicate must not kill the trace
        return True


def harness_trace(session, limit=40) -> dict:
    """What the HARNESS did in this session — the half a transcript hides.

    The survey this comes from (Awesome-Agent-Harness, ETCSLV) rates almost every system
    `Partial` on **V (evaluation interface)** because a transcript shows the model's work
    but not the runtime's decisions. Longrun already stores both halves and nothing joined
    them: finding a wasted turn meant reading 435 messages by hand (done 2026-11-01 on
    `9b5db7c6a45f`, where three identical answers followed two `CONTINUE` injects). This
    turns that hour into one call.

    Reads the persisted transcript only: no model call, no write. The gate NAMES come
    from `sess["injects"]` (already written by `stores.persist_inject` with its `kind`),
    so nothing is re-derived when that ledger exists; the prose table is only the fallback
    for sessions written before it.
    """
    if not session:
        return {"ok": False, "error": "session id required"}
    try:
        from longrun.memory import stores
        sess = stores.load_session(session) or {}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "cannot read session: %s" % e}
    msgs = sess.get("messages") or []
    if not msgs:
        return {"ok": False, "error": "session has no messages: %s" % session}
    roles = {"user": 0, "assistant": 0, "other": 0}
    gates, events, repeats = {}, [], []
    inject_chars = 0
    chars_by_kind = {}
    prev_assistant = None
    failed_tools = 0
    for i, m in enumerate(msgs):
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "other")
        body = str(m.get("content") or "")
        roles[role if role in roles else "other"] += 1
        # Only a real REPLY can be "the same reply twice": machine tool-call
        # markup is never a chat reply, and comparing the WHOLE normalised body
        # (not a 160-char prefix) is what makes two distinct calls distinct.
        if role == "assistant" and _is_answer(body):
            cur = " ".join(body.split())
            if prev_assistant is not None and cur and cur == prev_assistant:
                repeats.append({"i": i, "text": cur[:160]})
            prev_assistant = cur
    # ONE source for the gates: the injection ledger, when it exists.
    ledger = sess.get("injects") or []
    if ledger:
        for rec in ledger:
            if not isinstance(rec, dict) or rec.get("kind") in (None, "system"):
                continue
            gate = str(rec.get("kind") or "inject")
            text = str(rec.get("text") or "")
            gates[gate] = gates.get(gate, 0) + 1
            inject_chars += len(text)
            chars_by_kind[gate] = chars_by_kind.get(gate, 0) + len(text)
            # A tool result reaches the model AS an observation inject, so a failure is
            # counted here — the assistant messages never carry it.
            if "ok=False" in text or '"ok": false' in text:
                failed_tools += 1
            if len(events) < limit:
                events.append({"after": rec.get("after"), "gate": gate,
                               "text": text[:110].replace("\n", " ")})
    else:
        for i, m in enumerate(msgs):
            if not isinstance(m, dict) or m.get("role") != "user":
                continue
            body = str(m.get("content") or "")
            if not body.startswith("[harness]"):
                continue
            gate = _gate_of(body)
            gates[gate] = gates.get(gate, 0) + 1
            inject_chars += len(body)
            chars_by_kind[gate] = chars_by_kind.get(gate, 0) + len(body)
            if "ok=False" in body or '"ok": false' in body:
                failed_tools += 1
            if len(events) < limit:
                events.append({"i": i, "gate": gate,
                               "text": body[:110].replace("\n", " ")})
    # An assistant echo that reports a failure counts once too (some tools answer inline).
    failed_tools += sum(1 for m in msgs if isinstance(m, dict)
                        and m.get("role") == "assistant"
                        and ("ok=False" in str(m.get("content") or "")
                             or '"ok": false' in str(m.get("content") or "")))
    # `observation` carries the model's OWN tool results back to it — necessary
    # context, not harness talk. Counting it inside "what the harness spent" made
    # a healthy session look like 678 kB of overhead (measured 2026-11-02: 88% of
    # the total was observations), so the harness's own words are reported apart.
    harness_chars = sum(v for k, v in chars_by_kind.items() if k != "observation")
    return {
        "ok": True, "session": session, "messages": len(msgs), "roles": roles,
        "gate_source": "injects" if ledger else "messages",
        "harness_turns": sum(gates.values()), "inject_chars": inject_chars,
        "harness_chars": harness_chars,
        "inject_chars_by_kind": dict(sorted(chars_by_kind.items(), key=lambda kv: -kv[1])),
        "gates": dict(sorted(gates.items(), key=lambda kv: -kv[1])),
        "repeated_answers": repeats, "events": events,
        "tool_calls_reported_failed": failed_tools,
        "reading": ("`repeated_answers` is the loop signature: the same reply twice means "
                    "a gate kept the turn alive after the work was done (machine "
                    "tool-call markup is never a reply, so it never counts). "
                    "`harness_chars` is what the harness spent of the context talking "
                    "about its own bookkeeping; `inject_chars_by_kind` shows the split, "
                    "and `observation` (the model's own tool results) is not harness talk."),
    }


# ------------------------------------------------------------------- tools ----

def settings_report(session=None, model=None, code=None, source=None, limit=50) -> dict:
    """The SAME diagnostics the Settings panel runs, filtered for isolation.

    No check is reimplemented here: `longrun.core.diagnostics.collect()` is the
    single source. Each finding carries `code`, `severity`, `scope`, `source`
    and, when known, `file`/`field`/`panel`/`session`/`model`, so an agent can
    isolate one failure (`code=` / `source=`) instead of guessing from a prose
    error. Local only: this never contacts a provider.
    """
    try:
        from longrun.core import diagnostics
        report = diagnostics.collect(session_id=session or None, model=model or None)
    except Exception as e:  # noqa: BLE001 — diagnosis must degrade, never raise
        return {"ok": False, "error": "diagnostics failed: %s" % e, "issues": []}
    issues = [i for i in (report.get("issues") or []) if isinstance(i, dict)]
    if code:
        want = str(code).strip().lower()
        issues = [i for i in issues if str(i.get("code") or "").lower() == want]
    if source:
        want = str(source).strip().lower()
        issues = [i for i in issues if want in str(i.get("source") or "").lower()]
    try:
        cap = max(1, min(int(limit or 50), 200))
    except (TypeError, ValueError):
        cap = 50
    filtered = bool(code or source)
    out = {
        "ok": bool(report.get("ok", True)),
        "total": len(issues),
        "summary": (diagnostics.summarize(issues) if filtered
                    else (report.get("summary") or {})),
        "issues": issues[:cap],
    }
    if code:
        out["code"] = code
    if source:
        out["source"] = source
    return out


#: A discovery answer must stay READABLE: a broad query used to return the whole
#: registry (27 kB), the harness offloaded it to a file and the model burned steps
#: shell-grepping its own discovery result (measured 2026-11-01, GAIA).
TOOL_QUERY_LIMIT = 12
#: 2026-12-07: the branch/worktree lifecycle added 8 `git.*` canonical tools, and the
#: alphabetical index cap of 60 was already at its edge — `grep.search` (a CORE tool)
#: fell OUT of discovery (position 67), so `self {action:'tools'}` could no longer name
#: it. The index is the agent's discovery surface; a core tool must not disappear
#: because a sibling namespace grew. Raised to keep the core head complete.
TOOL_INDEX_LIMIT = 80

#: How many hard-deny patterns a DISCOVERY entry lists. They are long regexes and the
#: index is a contract preview, not a policy dump: a handful names the boundary class,
#: and the single-tool reply (`self.tools {tool:'<name>'}`) carries the full list.
TOOL_DENY_INDEX_MAX = 3


def _deny_for(tool):
    """The hard-deny patterns the classifier ENFORCES for `tool` (one source of truth).

    Delegates to `registry._deny_patterns` — the same call `classify` and `deny_hit`
    make — so discovery can never advertise a policy the gate does not apply, nor miss
    one it does. Never raises: a discovery surface must survive a policy hiccup.
    """
    try:
        from longrun.tools import registry as _reg
        spec = _reg.tool_spec(str(tool)) or {}
        return [str(p) for p in (_reg._deny_patterns(str(tool), spec) or []) if p]
    except Exception:  # noqa: BLE001 — discovery must never break on a policy lookup
        return []


def _immutable_marker():
    """The IMMUTABLE-ZONE marker, taken from the guard that produces the refusal.

    `matrix_guard.NUCLEOUS_PROTECTED_REL` is the tuple the refusal reads (26 of the
    measured 423 failures were `NUCLEOUS_PROTECTED`: a write to src/**, webui/**,
    config/** or tests/** outside a worktree). Copying the paths here would make a
    second truth that drifts, so discovery exposes only the LEVELS, computed from
    that tuple in this tree.
    """
    try:
        from longrun.tools import matrix_guard as _mg
        rels = list(getattr(_mg, "NUCLEOUS_PROTECTED_REL", ()) or ())
        if not rels:
            return None
        levels = sorted({str(r).split(os.sep)[0].split("/")[0] for r in rels if str(r)})
        return {"level": "read-only in place",
                "paths": levels,
                "workaround": "edit inside an evolve worktree"}
    except Exception:  # noqa: BLE001 — a marker must never break discovery
        return None


def _tool_hint(name, deny):
    """The single-tool hint: the JSON envelope, plus the deny warning when one exists."""
    base = ('`args` is ALWAYS a JSON OBJECT: {"action":"tool","tool":"%s",'
            '"args":{...}}' % name)
    if not deny:
        return base
    return (base + " — a call matching a `deny` pattern is REFUSED before it runs, "
            "so craft the arguments to stay outside it")
TOOL_DESC_CHARS = 160

#: English function words a task phrase carries but a tool catalogue does not
#: answer to. Measured 2026-11-08: "show me the memory" scored EVERY tool whose
#: description says "the", so `memory.recall` sat at the cap edge (12 of 12);
#: "how much did this cost" spent three words on noise. Only words that are never
#: a tool verb or name are listed — `get`, `run`, `set`, `list` stay.
TOOL_QUERY_STOP = frozenset((
    "the", "and", "for", "with", "this", "that", "these", "those", "from", "into",
    "than", "then", "them", "they", "you", "your", "are", "was", "were", "has",
    "have", "had", "not", "but", "its", "our", "their", "can", "should", "would",
    "could", "will", "about", "when", "where", "which", "who", "whom", "whose",
    "how", "what", "why", "also", "just", "only", "very", "some", "any", "all",
    "each", "both", "more", "most", "other", "such", "does", "did", "doing",
))


#: The exact payload SHAPE of the plan actions, so a model that DISCOVERS before it
#: acts is told how to emit them instead of being told they do not exist. The action
#: names themselves are owned by `agent.HARNESS_ACTION_NAMES` (imported lazily).
_HARNESS_ACTION_SHAPES = {
    "todo.write": '{"action":"todo.write","todos":[{"label":"<imperative step>","deps":[],"why":"<why this step is needed, one line>"}]}',
    "todo.update": ('{"action":"todo.update","steps":[{"id":"<node id, e.g. n3>",'
                    '"status":"doing|done|superseded","evidence":"<proof; REQUIRED for done>"}]}'),
    "todo.replan": '{"action":"todo.replan","note":"<why the list changes>"}',
}

# 2026-12-13 (operator screenshot): a QUERY that MEANS a harness action answered
# "0 tools", so the model concluded the capability did not exist. These are the
# loop-applied actions offered to the QUERY search (the no-arg INDEX is untouched,
# so its cap and the core-tool guarantee are unaffected).
_HARNESS_ACTIONS_SEARCH = {
    "todo.write": ("Write the session TASK LIST (HARNESS ACTION — applied by the agent "
                   "loop, not a registry tool): todos=[{label,deps,why}] — every step "
                   "carries `why`, its one-line justification."),
    "todo.update": ("Move a task-list step to doing|done|superseded with evidence "
                    "(HARNESS ACTION — applied by the agent loop): steps=[{id|index,status,evidence}]."),
    "todo.replan": ("Replan the task list with a note (HARNESS ACTION — applied by the agent loop)."),
}


def _harness_action_answer(name):
    """The discovery answer for a HARNESS ACTION, or None when `name` is a real tool.

    A harness action is applied by the agent loop, not by the tool lane, so it is
    absent from the registry — but to the model it is a thing it may DO. Reporting
    `unknown tool` for it made agents give up on their own task list (`todo.update`
    answered this 25 times across 6 sessions, 2026-12-04). Answer the exact shape.
    """
    try:
        from longrun.agent import agent as _agent
        names = getattr(_agent, "HARNESS_ACTION_NAMES", ())
    except Exception:  # noqa: BLE001 — discovery must never fail on an import
        return None
    if name not in names:
        return None
    canon = {"write_todos": "todo.write", "update_todos": "todo.update",
             "replan_todos": "todo.replan"}.get(name, name)
    shape = _HARNESS_ACTION_SHAPES.get(canon) or ('{"action":"%s", ...}' % canon)
    return {
        "ok": True,
        "harness_action": {"name": canon, "registry_tool": False, "shape": shape},
        "hint": ("`%s` is a HARNESS ACTION, not a registry tool — it is applied by the "
                 "agent loop. Emit it as TOP-LEVEL JSON in your message (a native tool "
                 "call with this name also works), exactly like: %s" % (canon, shape)),
    }


def tools_report(tool=None, query=None, semantic=None, **extra) -> dict:
    """What the harness can do right now: native tools + their policy + MCP.

    JAG-513: this is the TOOL DISCOVERY surface the system prompt points at, so
    it answers three questions and nothing more:
      * no args          -> the compact INDEX (names + one-line descriptions);
      * `query="words"`  -> the same index, filtered by name/description;
      * `tool="fs.read"` -> that tool's FULL input schema (every property with
        its type, default and required marker), which is what the model must read
        BEFORE calling a tool it has not used in this session.

    2026-11-24 (operator): the query is HYBRID. The word tiers below are the
    KEYWORD half; `semantic=True` adds a cosine over name+description when the
    embedding backend is already warm (never loaded by a search), so a query
    phrased in the task's own words finds the tool whose name it lacks. `None`
    means auto (warm only), `False` forces keyword-only. An exact name/phrase hit
    is already the answer and skips the blend.

    A name the registry does not know is an ERROR with near-miss suggestions —
    never a silent empty answer, which is how the model used to start guessing.
    """
    # BUG-003: computed once so EVERY return path (tool branch, index, query)
    # echoes unknown args instead of dropping them silently. When `tool` is
    # named, `query` has no meaning on that branch, so it is ignored too —
    # agents used to pass query:'both' and get ok:true with no word of it.
    # BUG-037: harness-injected args (HARNESS_ARG_KEYS, e.g. `workspace` added
    # by _inject_workspace) are not caller mistakes — never echo them as ignored.
    try:
        from longrun.tools.tools import HARNESS_ARG_KEYS as _harness_keys
    except Exception:  # noqa: BLE001 — fallback mirrors the one definition
        _harness_keys = frozenset({"workspace"})
    extra = {k: v for k, v in (extra or {}).items() if str(k) not in _harness_keys}
    _ignored = sorted(extra) if extra else []
    if tool and query is not None:
        _ignored = sorted(set(_ignored) | {"query"})
    try:
        from longrun.tools import registry
        cat = registry.catalog()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "registry unavailable: %s" % e}
    native, external, enabled = [], [], []
    for t in cat:
        name = t.get("name")
        if not name:
            continue
        (external if "__" in name else native).append(name)
        if t.get("enabled", True):
            enabled.append(name)
    index = {}
    for t in cat:
        if not t.get("name"):
            continue
        entry = {"enabled": t.get("enabled", True),
                 "origin": t.get("origin"),
                 "approval": t.get("approval"),
                 "description": (t.get("description") or "").strip()}
        # The REQUIRED names on the index line: without them the only way to learn
        # that `grep.search` wants `pattern` was a second call the model skipped,
        # so it guessed a neighbour's vocabulary (live 2026-11-03).
        required = list((t.get("inputSchema") or {}).get("required") or [])
        if required:
            entry["required"] = required
        # 2026-12-08: the GUARDS, from sources that already exist — never a second copy.
        # Measured cost of their absence (182 session files, 5981 tool cards, 423
        # failures): 127 failures (30%) were POLICY BLOCKS the contract never declared
        # — 74 `matches hard-deny pattern '<regex>'` (71 on shell.exec), 27
        # permission_denied, 26 NUCLEOUS_PROTECTED — so an agent learned the boundary
        # only by spending a call that was certain to fail. `deny` is the list the
        # classifier itself enforces; it is capped because the patterns are long.
        _deny = _deny_for(t.get("name"))
        if _deny:
            entry["deny"] = _deny[:TOOL_DENY_INDEX_MAX]
        index[t["name"]] = entry
    capped = False
    sem_used = False
    total = len(index)
    if tool:
        want = str(tool).strip()
        # 2026-12-04 (operator, session 5033e643711a): the todo/plan actions are HARNESS
        # ACTIONS applied by the agent loop (`apply_chat_todos`, `normalize_action`),
        # NOT registry tools — but this surface only read the registry, so
        # `self.tools {tool:"todo.update"}` answered `unknown tool` and the model
        # concluded the todo namespace did not exist and could not close its own task
        # list (25 times across 6 sessions: Master A8, A54, A52, A11). A name the
        # harness DOES accept must never be reported as unknown: answer the real shape.
        _ha = _harness_action_answer(want)
        if _ha is not None:
            return _ha
        entry = index.get(want)
        if entry is None:
            # Accept a bare subtool name when it is UNIQUE ("read" -> fs.read) and
            # otherwise suggest the real candidates instead of failing blind.
            hits = [n for n in sorted(index)
                    if n.split(".")[-1] == want or n.split("__")[-1] == want]
            if len(hits) == 1:
                want, entry = hits[0], index[hits[0]]
            else:
                near = hits or [n for n in sorted(index) if want.lower() in n.lower()]
                return {"ok": False, "error": "unknown tool %r" % tool,
                        "suggestions": near[:20],
                        "hint": ("call self {action:'tools', query:'<words>'} to "
                                 "search the registry")}
        spec = registry.tool_spec(want) or {}
        schema = spec.get("schema") or {}
        props = schema.get("properties") or {}
        return {"ok": True, "tool": {
            "name": want,
            "enabled": entry["enabled"],
            "origin": entry["origin"],
            "approval": entry["approval"],
            "description": entry["description"],
            "required": list(schema.get("required") or []),
            "anyOf": list(schema.get("anyOf") or []),
            "properties": props,
            "example_args": _example_args(
                props, list(schema.get("required") or []),
                list(schema.get("anyOf") or [])),
            "roots": spec.get("roots"),
            "deny": _deny_for(want),
            "immutable": _immutable_marker(),
        }, "hint": _tool_hint(want, _deny_for(want)),
            **({"ignored_args": _ignored,
                "warning": ("ignored unknown argument(s): %s"
                            % ", ".join(_ignored))} if _ignored else {})}
    if query:
        # cf2025b11c29: this used to require the WHOLE query string as a literal
        # substring of a name or a description, so `query:"job dispatch"` answered
        # "0 tools" while `job.get` existed (its description says "Read ONE job in
        # full"). Every query word now scores against name + description and the
        # best matches come back first; the exact phrase still wins outright.
        import re
        # 2026-12-13: HARNESS ACTIONS are applied by the agent loop, not the registry,
        # so a query that MEANS them (`"update todos"`, `"todo"`) found nothing and the
        # model concluded the capability did not exist. Offer them to the SEARCH only —
        # the no-arg INDEX is left intact so its cap + core-tool guarantee are unchanged.
        index = dict(index)
        for _hn, _hdesc in _HARNESS_ACTIONS_SEARCH.items():
            index.setdefault(_hn, {"enabled": True, "origin": "harness",
                                   "approval": "auto", "description": _hdesc})
        words = list(dict.fromkeys(
            [w for w in re.split(r"\W+", str(query).lower())
             if len(w) > 2 and w not in TOOL_QUERY_STOP]))
        phrase = str(query).strip().lower()

        def _tier(w, tokens):
            """3 = whole token, 2 = token prefix, 1 = inside a token, 0 = absent.

            2c4f2d37f3f2: the match was a flat `w in hay`, so "now" scored a FULL point
            inside "knowledge" and "date" inside "update": `query:"time date now"`
            filled the 12-slot cap with knowledge/update tools and dropped every
            `time__*` tool (measured live 2026-11-08: 65 candidates, the time tools
            at 15-17). Presence is unchanged — a substring still counts, so no
            query loses a hit — only its WEIGHT differs: `time` (token) ranks above
            `timeout` (prefix) above `knowledge` holding "now" (mid-word).
            """
            best = 0
            for t in tokens:
                if not t:
                    continue
                if t == w:
                    return 3
                if t.startswith(w):
                    best = max(best, 2)
                elif w in t:
                    best = max(best, 1)
            return best

        hits, exact = {}, {}
        for n, e in index.items():
            hay = (n + " " + (e.get("description") or "")).lower()
            score = sum(_tier(w, set(re.split(r"\W+", hay))) for w in words)
            if not score:
                continue
            if phrase and phrase in n.lower():
                exact[n] = score
            hits[n] = score
        # cf2025b11c29: a FULL-phrase hit is the answer, not one candidate among many.
        # `query:"diff.text"` scores both words on dozens of tools ("text"),
        # so ranking alone flooded the result; when one NAME holds the whole
        # phrase, those are the only hits returned.
        # 2c4f2d37f3f2: a phrase found only in a DESCRIPTION is not that answer —
        # `query:"search the web"` matched knowledge.discover's prose ("search the
        # web for sources") and collapsed the reply to that ONE tool, dropping
        # `web.search`, whose name carries both words (measured 2026-11-08).
        if exact:
            hits = exact

        def _rank(name):
            # A NAME hit outranks a description hit: the cap below must never drop
            # `web.search` because a dozen unrelated descriptions mention "web".
            # 2c4f2d37f3f2: same three tiers as the score — a NAME that carries the word as
            # a whole token (3) beats a prefix (2) beats a mid-word accident (1).
            # The boost is SUMMED over the query words found in the name, not the
            # best one: `web.search` and `web.fetch` share one namespace
            # description, so a max() made them tie and the alphabetical order
            # answered "search the web" with `fetch` (measured live 2026-11-08).
            low = name.lower()
            if phrase and phrase in low:
                boost = 4
            else:
                ntoks = set(re.split(r"\W+", low))
                boost = sum(_tier(w, ntoks) for w in words)
            return (-(hits[name] + boost), name)

        # 2026-11-24 (operator): KEYWORD is the tiers above; `semantic` adds the
        # EMBEDDING half over the SAME text (name + description) and the two are
        # blended — a hybrid rank. The cosine is computed over the WHOLE registry,
        # so a tool with no lexical overlap can still be found. Used only when the
        # backend is already warm: a discovery call never loads the model.
        sem_used = False
        if not exact:
            from longrun.memory import semantic as _sem
            _want = _sem.ready() if semantic is None else bool(semantic)
            _cos = _sem.scores([("%s %s" % (n, (index[n].get("description") or ""))).strip()
                                for n in index], query, namespace="tools") if _want else None
            if _cos is not None:
                _mx = max(hits.values(), default=0.0) or 1.0
                _blend = {}
                for _i, _n in enumerate(index):
                    _c = max(0.0, float(_cos[_i]))
                    _lexn = hits.get(_n, 0.0) / _mx
                    if not _lexn and _c < _sem.min_cos():
                        continue
                    _blend[_n] = (0.65 * _lexn + 0.35 * _c, _c)
                index = {n: index[n] for n in sorted(
                    _blend, key=lambda n: (-_blend[n][0], -_blend[n][1], n))}
                sem_used = True
            else:
                index = {n: index[n] for n in sorted(hits, key=_rank)}
        else:
            index = {n: index[n] for n in sorted(hits, key=_rank)}
        native = [n for n in native if n in index]
        external = [n for n in external if n in index]
        enabled = [n for n in enabled if n in index]
        # 2026-11-01: a broad query ("web search fetch page") matched every tool and
        # the answer was 27 kB — the harness offloaded it to a file and the model spent
        # steps SHELL-GREPPING its own discovery result (GAIA a1e91b78/46719c30). A
        # search that returns everything is not a search: cap it and say so.
        if len(index) > TOOL_QUERY_LIMIT:
            keep = list(index)[:TOOL_QUERY_LIMIT]
            index = {n: index[n] for n in keep}
            native = [n for n in native if n in index]
            external = [n for n in external if n in index]
            enabled = [n for n in enabled if n in index]
            capped = True
    if not query and len(index) > TOOL_INDEX_LIMIT:
        # 2026-12-08: the cap used to be a plain ALPHABETICAL slice, and that hid the
        # tools the harness had just sent schemas for: measured on this tree, only 6 of
        # the 23 CORE tools (`registry._NATIVE_PRIORITY`) survived — `fs.read`,
        # `shell.exec`, `grep.search`, `web.search`, `memory.recall`, `skills.read`,
        # `job.get` and 10 more were unreachable from the index, so a model that wanted
        # `grep.search` found nothing and guessed a neighbour's vocabulary. A core tool
        # must be found by DESIGN, not by the alphabet (A76 measured `grep.search`
        # absent from a 246-name index under cap 80): growing the cap only postpones
        # the same defect. The core list wins the budget FIRST (imported, never copied:
        # one truth), the remaining slots stay alphabetical so the long tail is still
        # browsable.
        _core = [n for n in registry._NATIVE_PRIORITY if n in index]
        _rest = sorted(n for n in index if n not in _core)
        index = {n: index[n] for n in (_core + _rest)[:TOOL_INDEX_LIMIT]}
        capped = True
    out = {"ok": True, "count": len(native), "external_count": len(external),
           "native": sorted(native), "external": sorted(external),
           "enabled_count": len(enabled), "tools": {
               n: {k: (v[:TOOL_DESC_CHARS] + "…" if k == "description"
                       and isinstance(v, str) and len(v) > TOOL_DESC_CHARS else v)
                   for k, v in e.items()}
               for n, e in index.items()}}
    if query:
        out["query"] = query
        # BUG-014 (2026-12-13): harness actions were invisible to queries, so
        # `query:'todo plan'` read as "this harness has no task list". A fixed
        # actions list answers on every query (one truth: HARNESS_ACTION_NAMES).
        try:
            from longrun.agent import agent as _agent
            out["actions"] = list(getattr(_agent, "HARNESS_ACTION_NAMES", ()) or ())
        except Exception:  # noqa: BLE001 — actions are advisory
            out["actions"] = []
    if sem_used:
        out["semantic"] = True     # the rank blended the embedding half (hybrid)
    if capped:
        if query:
            out["capped"] = ("showing the %d best matches — narrow the words, or ask "
                             "for one tool by name" % TOOL_QUERY_LIMIT)
        else:
            out["capped"] = ("showing %d of %d tools — the %d core tools are always "
                             "shown, the rest alphabetical; search the others with "
                             "self {action:'tools', query:'<words>'} or ask for one tool "
                             "by name" % (len(index), total, len(_core)))
    out["hint"] = ("read a schema with self {action:'tools', tool:'<name>'} "
                   "BEFORE calling a tool you have not used in this session")
    if query and not native and not external:
        out["hint"] = ("no tool matches those words — try fewer/other words, or "
                       "call self {action:'tools'} without a query for the index")
    # BUG-003 (2026-12-13): unknown arguments were silently dropped
    # (`self.tools {tool:'fs.read', query:'both'}` answered ok:true and never
    # mentioned `query`). Echo what was ignored, never drop it silently.
    if extra:
        _ignored = sorted(extra)
        out["ignored_args"] = _ignored
        out["warning"] = ("ignored unknown argument(s): %s"
                          % ", ".join(_ignored))
    return out


def search_all(query, limit=10, kinds=None, semantic=None) -> dict:
    """ONE ranked answer across tools + MCP + skills + plugins (2026-11-24).

    The operator's rule: discovery must be able to SEARCH every library without
    listing any of them in the prompt. Each kind is ranked by the ranker that
    already OWNS it — `tools_report` for native tools, the registry's external
    (MCP) half, `skills.search_skills` (lexical + semantic when warm) and the
    plugin scan — so this function is a fan-out, never a second implementation.

    `semantic` is forwarded to the libraries that HAVE an embedding half (tools,
    skills); MCP's gateway `catalog_search` and the plugin scan are keyword-only
    by their own contract, and each row says which `kind` answered.

    Scores are NOT comparable across kinds (a tool's word score and a skill's
    cosine measure different things), so the merged list is ordered by each
    kind's own rank, best-first, and every row names its `kind`. The model then
    opens the ONE hit it wants with the `where` call.
    """
    q = str(query or "").strip()
    if not q:
        return {"ok": False, "error": "query required for a search",
                "exit_code": 64}
    lim = max(1, int(limit))
    want = set(kinds or ("tool", "mcp", "skill", "plugin"))
    rows = []

    def _add(kind, name, rank, description, where):
        rows.append({"kind": kind, "name": name, "rank": rank,
                     "description": (description or "").strip()[:160],
                     "where": where})

    # ---- tools: native + external (MCP), ranked by the ONE discovery surface ----
    tr = tools_report(query=q, semantic=semantic) or {}
    idx = tr.get("tools") or {}
    if "tool" in want:
        for i, n in enumerate((tr.get("native") or [])[:lim]):
            _add("tool", n, i + 1, (idx.get(n) or {}).get("description"),
                 "self.tools {tool:'%s'}" % n)
    if "mcp" in want:
        for i, n in enumerate((tr.get("external") or [])[:lim]):
            _add("mcp", n, i + 1, (idx.get(n) or {}).get("description"),
                 "call %s" % n)

    # ---- skills ----
    if "skill" in want:
        try:
            from longrun.memory import skills as _skills
            for i, h in enumerate(_skills.search_skills(q, limit=lim, semantic=semantic) or []):
                _add("skill", h.get("name"), i + 1, h.get("description"),
                     "skills.read {name:'%s'}" % h.get("name"))
        except Exception:  # noqa: BLE001 — one library failing must not kill the search
            pass

    # ---- plugins (market scan: names, never a prompt catalogue) ----
    if "plugin" in want:
        try:
            import re
            from longrun.core import market_plugins as _mp
            words = set(re.findall(r"[a-z0-9]{3,}", q.lower()))
            hits = []
            for pkg in ((_mp.scan() or {}).get("packages") or []):
                hay = " ".join(str(pkg.get(k) or "") for k in
                               ("name", "title", "description", "category")).lower()
                n = sum(1 for w in words if w in hay)
                if n:
                    hits.append((n, pkg))
            hits.sort(key=lambda x: (-x[0], str(x[1].get("name") or "")))
            for i, (_n, pkg) in enumerate(hits[:lim]):
                _add("plugin", pkg.get("name") or pkg.get("path"), i + 1,
                     pkg.get("description"), pkg.get("path"))
        except Exception:  # noqa: BLE001
            pass

    # Best of EACH kind first: rank 1 of every library outranks rank 2 of any.
    rows.sort(key=lambda r: (r["rank"], r["kind"], str(r["name"])))
    kinds_all = ("tool", "mcp", "skill", "plugin")
    out = {"ok": True, "query": q, "count": len(rows),
           "counts": {k: sum(1 for r in rows if r["kind"] == k) for k in kinds_all
                      if k in want},
           "results": rows}
    if not rows:
        out["hint"] = ("nothing matched — try fewer/different words; the tools "
                       "index alone is still readable with self.tools {}")
    return out


def namespaces(allow=None) -> dict:
    """Which tool NAMESPACES exist, how many tools each exposes, and who admits them.

    c20ef6c7c17a: `self.info` promised a capability report but answered with a flat list of
    dotted names, so "which namespaces do I have?" had no answer — a disabled
    namespace and an enabled one looked identical in the index. One owner for the
    grouping: `catalog()` names are `ns.sub` for native tools and `<client>__<tool>`
    for MCP, which are two different namespaces and are reported as such.

    `allow` is a delegated role's tool scope (`registry.in_scope`); `None` means
    unrestricted. Per namespace `admitted` counts the tools the scope lets through,
    so a scope that names ONE tool does not read as "the whole namespace is mine".
    """
    try:
        from longrun.tools import registry
        cat = registry.catalog()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "registry unavailable: %s" % e}
    rows = {}
    for t in cat:
        name = str(t.get("name") or "")
        if not name:
            continue
        if "__" in name and "." not in name.split("__", 1)[0]:
            ns = name.split("__", 1)[0]
        else:
            ns = name.split(".", 1)[0]
        row = rows.setdefault(ns, {"tools": 0, "enabled": 0, "admitted": 0})
        row["tools"] += 1
        if t.get("enabled", True):
            row["enabled"] += 1
        if t.get("enabled", True) and registry.in_scope(name, allow):
            # A DISABLED namespace is never admitted: `in_scope` only answers the
            # role question, so a namespace switched off in config could still be
            # listed as admitted and the report contradicted itself. Measured
            # 2026-10-30: MCP server `time` (disabled) appeared in `admitted` and
            # not in `enabled`, failing c20ef6c7c17a A7.
            row["admitted"] += 1
    admitted = sorted(n for n, r in rows.items() if r["admitted"])
    # ee6b13473e63: a policy entry that names NO provider is neither enabled nor disabled —
    # it is not a tool at all. `catalog()` drops it silently, so without this the
    # operator's config can hold dead capabilities (a rule that tells the model to
    # call a tool that answers `unknown tool`) and the report still reads clean.
    try:
        orphans = registry.orphan_policies()
    except Exception:  # noqa: BLE001
        orphans = {}
    return {"ok": True,
            "enabled": sorted(n for n, r in rows.items() if r["enabled"]),
            "disabled": sorted(n for n, r in rows.items() if not r["enabled"]),
            "admitted": admitted,
            "count": len(rows),
            "orphans": orphans,
            "namespaces": {n: rows[n] for n in sorted(rows)}}


def _example_args(props, required, any_of=None) -> dict:
    """The smallest valid call: the REQUIRED args, else `action`, else the first two."""
    if not isinstance(props, dict) or not props:
        return {}
    keys = [k for k in required if k in props]
    if not keys:
        for alternative in any_of or []:
            candidate = [k for k in alternative.get("required", []) if k in props]
            if candidate:
                keys = candidate
                break
    if not keys and "action" in props:
        keys = ["action"]
    if not keys:
        keys = list(props)[:2]
    return {k: _example(props[k]) for k in keys}


def _example(value) -> object:
    """A short plausible value for a schema property, for the discovery example.

    A description that already SPELLS a value (`e.g. 'status --short'`) IS the
    example. The old code cut every description at its first ".", so such a
    property became the literal `<e>` — the example handed to the model (by
    `self.tools` and by every usage error) was a value it could only copy
    wrongly. Measured 2026-11-07 on `git.run`, whose args description starts
    with "e.g.".
    """
    if not isinstance(value, dict):
        return "?"
    if value.get("enum"):
        return value["enum"][0]
    if value.get("default") is not None:
        return value["default"]
    # 2026-12-11: an explicit `examples` list (JSON Schema) IS the example. Without
    # this, `harness.status`'s `session` fell through to the description fallback and
    # the card handed the model the literal `<the session to report (status) or to
    # con>`; it copied that shape as `A91` instead. A schema that knows a valid value
    # must not have it replaced by prose.
    _exs = value.get("examples")
    if isinstance(_exs, list) and _exs:
        first = _exs[0]
        return first if not isinstance(first, str) else first[:40]
    _ex1 = value.get("example")
    if _ex1 is not None:
        return _ex1 if not isinstance(_ex1, str) else _ex1[:40]
    kind = value.get("type")
    if kind == "integer" or kind == "number":
        return 1
    if kind == "boolean":
        return False
    if kind == "array":
        return []
    if kind == "object":
        return {}
    desc = str(value.get("description") or "").strip()
    for lead in ("e.g. ", "eg. ", "e.g.", "for example ", "example: "):
        if desc.lower().startswith(lead):
            sample = desc[len(lead):].strip().strip("`\"'")
            if sample:
                return sample[:40]
            break
    # A spelled example may sit ANYWHERE in the description ("run: the git
    # subcommand, e.g. 'status --short'"). Extract the quoted value: the old
    # `split(".")` cut at the dot inside "e.g." and handed the model "<...>".
    spelled = re.search(r"(?:e\.g\.|eg\.|for example|example:)\s*[`'\"]?([^`'\"\n]+)[`'\"]?",
                        desc, re.I)
    if spelled:
        sample = spelled.group(1).strip().strip("`\"'")
        if sample:
            return sample[:40]
    return "<%s>" % (desc.split(".")[0][:40] or "value")
