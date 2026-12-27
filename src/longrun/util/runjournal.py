"""Run journal — ONE durable, append-only file that reconstructs a run.

Operator request (2026-12-28): an agent can call tools, delegate to other agents
and do a lot of work; is there ONE log file an agent can read to rebuild, instant
by instant, the whole timeline — turns, tool calls with their inputs and outputs,
delegations, the chat session — plus every warning, error and tool failure? Debug
and automatic bug-finding depend on it.

Today that reconstruction is SPLIT across stores and the one that carries the
timeline is PRUNED: `core/events.py` is a REPLAY buffer (its `events` table is
trimmed to `limits.events_keep`, JAG-300), the per-session lossless log
(`memory/stores.py`, `longrun-recall-log/1`) holds the MESSAGES, the run manifest
(`util/tracing.py`, `data/runs/<run>/manifest.json`) holds the CONDITIONS, and
delegation lives in `orchestrate/jobs.py`. No ONE file joins them.

This module OWNS that one file: `data/sessions/<sid>.journal.jsonl` — an
append-only, newline-delimited JSON log of the RUNTIME events of ONE session
(what the harness and the agent DID), written at the single `events.publish`
choke point. It sits BESIDE the lossless message log (`<sid>.log`): the message
log is the model's turns and tool cards (the full output BODIES), the journal is
the runtime's decisions (the spine), and the reader (`tools/diag.py` `timeline`)
presents the journal as the ONE timeline and NAMES the message log and each run's
manifest it points at — so the complete bodies and the run conditions are one hop
away, with no second timeline to reconcile.

Policy — what is NOT written (see `is_streaming`): the high-frequency streaming
frames (`chat.delta`, the per-line `tool.output`, `agent.think`/`agent.thought`)
are excluded, because the journal is the SPINE an agent reads, not a copy of the
live feed — a tool's FULL output is already the session's tool card (the message
log) this file points at. Everything else a session emits is kept: an ALLOW list
would silently drop the next error kind, a DENY list cannot.

Pure and stdlib-only. The writer is called from `core/events.py`; the reader
that joins the message log is `tools/diag.py` `timeline`. This module never
imports the app packages at load time, so the hot `publish` path stays free of
import cycles — it owns the format, the append and the parse of the file.
"""
from __future__ import annotations

import json
import os
import re
import time

from longrun.util.paths import SESSIONS_DIR
from longrun.model import context_limits as ctx_limits

FORMAT = "longrun-run-journal/1"

#: Streaming frames excluded from the journal (see the module docstring). The
#: per-line `tool.output` and every `*.delta` carry the live feed, not the spine;
#: the tool's full output is the session's tool card in the message log.
_STREAM_KINDS = frozenset((
    "chat.delta", "chat.phase", "tool.output",
    "agent.think", "agent.thought", "model.delta", "model.token",
))

#: Kinds that ARE a failure on their own. The reader filters on this so an agent
#: finds every error without grepping prose (`severity_of`).
_ERROR_KINDS = frozenset((
    "turn.failure", "chat.error", "graph.error", "harness.error", "lane.error",
    "model.error", "tool.blocked", "effect.blocked", "egress.blocked",
    "tool.result.failed",
))
#: Kinds that are a warning on their own (a degradation, not a hard failure).
_WARN_KINDS = frozenset((
    "model.failover", "model.fallback", "model.escalated", "prefix.warning",
    "chat.interrupted", "agent.budget_capped", "improve.nudge", "route.unmatched",
))

_SEV_ORDER = ("info", "warning", "error")


def is_streaming(kind):
    """True for a high-frequency streaming frame the journal deliberately drops."""
    k = str(kind or "")
    return k in _STREAM_KINDS or k.endswith(".delta")


def severity_of(kind, data=None):
    """The timeline severity of one event: `info` | `warning` | `error`.

    A payload `severity` wins (the settings diagnostics carry their own); then the
    kind's own class; then two payload facts (`tool.result ok=false`, a failed
    `chat.done`). Anything else is `info` — the journal never invents an error.
    """
    d = data if isinstance(data, dict) else {}
    given = str(d.get("severity") or "").lower()
    if given in _SEV_ORDER:
        return given
    k = str(kind or "")
    if k in _ERROR_KINDS:
        return "error"
    if k in _WARN_KINDS:
        return "warning"
    if k == "tool.result" and d.get("ok") is False:
        return "error"
    if k == "chat.done" and str(d.get("status") or "") in ("error", "failed"):
        return "error"
    return "info"


def _safe_sid(sid):
    """A session id safe to use as a filename, else "" (reuses the ONE validator)."""
    sid = str(sid or "")
    if not sid:
        return ""
    try:
        from longrun.memory.stores import valid_sid
        return sid if valid_sid(sid) else ""
    except Exception:  # noqa: BLE001 — the store must never break on a bad import
        return sid if re.match(r"^[A-Za-z0-9_.-]{1,64}$", sid) else ""


def journal_path(session, journal_dir=None):
    """The append-only journal file for one session ("" for an invalid id)."""
    sid = _safe_sid(session)
    if not sid:
        return ""
    base = journal_dir or SESSIONS_DIR
    return os.path.join(base, "%s.journal.jsonl" % sid)


def _header(session):
    return json.dumps({"format": FORMAT, "session": str(session),
                       "created_ts": round(time.time(), 3)}, ensure_ascii=False)


def append(session, kind, data=None, ts=None, sev=None, journal_dir=None, cap=None):
    """Append ONE runtime event to the session's journal. Fail-open -> path | "".

    One JSON object per line. A fresh file starts with a header line naming the
    format and the session. An entry larger than `limits.journal_max_chars` keeps
    its head and a marker, so one giant tool payload can never bloat the file.
    Never raises: the journal must not break a turn.
    """
    try:
        path = journal_path(session, journal_dir)
        kind = str(kind or "")
        if not path or not kind or is_streaming(kind):
            return ""
        d = dict(data) if isinstance(data, dict) else {}
        rec = {"ts": round(float(ts), 3) if ts is not None else round(time.time(), 3),
               "kind": kind, "sev": sev or severity_of(kind, d), "d": d}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        try:
            lim = int(cap if cap is not None else ctx_limits.limit("journal_max_chars"))
        except Exception:  # noqa: BLE001 — a config hiccup must not drop the event
            lim = 20000
        if lim >= 1 and len(line) > lim:
            rec["d"] = {"truncated": True, "full_chars": len(line),
                        "head": line[:max(1, lim // 2)]}
            line = json.dumps(rec, ensure_ascii=False, default=str)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            if fh.tell() == 0:
                fh.write(_header(session) + "\n")
            fh.write(line + "\n")
        return path
    except Exception:  # noqa: BLE001 — the journal must never break a turn
        return ""


def append_event(event, journal_dir=None):
    """Journal one `events.publish` event (the ONE write hook). Fail-open.

    The event's envelope `id` is kept as a link back to `events.db` while that row
    still lives; `kind`/`session` ride the record, everything else is the payload.
    """
    ev = event if isinstance(event, dict) else {}
    sid = ev.get("session") or ev.get("session_id")
    if not sid:
        return ""
    data = {k: v for k, v in ev.items()
            if k not in ("kind", "session", "session_id", "ts")}
    return append(sid, ev.get("kind"), data, ts=ev.get("ts"),
                  journal_dir=journal_dir)


def entries(text):
    """Parse a journal file into `{ts, kind, sev, data}` records, in file order.

    The header line and any unparsable line are skipped, so a torn tail (a crash
    mid-write) never breaks the read.
    """
    out = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:  # noqa: BLE001 — a torn line is skipped, not fatal
            continue
        if isinstance(obj, dict) and "kind" in obj and "ts" in obj:
            d = obj.get("d")
            out.append({"ts": obj.get("ts"), "kind": str(obj.get("kind")),
                        "sev": str(obj.get("sev") or "info"),
                        "data": d if isinstance(d, dict) else {}})
    return out


def read(session, limit=None, kind=None, errors_only=False, journal_dir=None):
    """The session's journal records (oldest FIRST), optionally filtered/capped.

    Ordered by `(ts, event id)`: the append happens outside the publish lock (so
    it never throttles the feed), which means two threads may write out of id
    order — the sort restores the true order, id breaking a `ts` tie.
    """
    path = journal_path(session, journal_dir)
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            recs = entries(fh.read())
    except Exception:  # noqa: BLE001 — an unreadable journal is simply empty
        return []
    recs.sort(key=lambda r: (float(r.get("ts") or 0.0),
                             int(r.get("data", {}).get("id") or 0)))
    if kind:
        recs = [r for r in recs if r["kind"] == str(kind)]
    if errors_only:
        recs = [r for r in recs if r["sev"] in ("error", "warning")]
    if limit:
        try:
            recs = recs[-max(1, int(limit)):]
        except (TypeError, ValueError):
            pass
    return recs


def errors(session, journal_dir=None):
    """Convenience: only the error/warning records of a session's journal."""
    return read(session, errors_only=True, journal_dir=journal_dir)
