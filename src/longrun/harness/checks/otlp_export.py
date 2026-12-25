#!/usr/bin/env python3
"""OTLP export — encode local RunTrace spans into the OTLP/JSON wire shape.

Source: the carried gap `G-03` (2026-12-22 frontier, re-checked 2026-12-25):
`model/otel_tracing.py` records spans and `GET /api/runs/<id>/trace` serves
them, but only LOCALLY — there is no OTLP export, so an external collector
cannot join (no named consumer today). This is the pure encoder half: local
span records in, an OTLP/JSON `resourceSpans` document out. It performs no
egress — a caller ships the payload, the encoder never opens a socket.

  * `to_unix_nano(value)` — nanoseconds from ns / seconds / ISO-8601 text.
  * `key_values(attrs)` — a dict as ordered OTLP `KeyValue` entries.
  * `span(rec)` — one local span record as an OTLP span.
  * `export(run_id, spans, ...)` — the whole `resourceSpans` document.
  * `validate(payload)` — the OTLP/JSON shape check the encoder promises.

Pure and stdlib-only: deterministic ids for a span that carries none, keys
sorted, so the same record always encodes to the same bytes.
"""
from __future__ import annotations

import hashlib
import json

FORMAT = "longrun-otlp/1"
SCOPE_NAME = "longrun"
# OTLP StatusCode: 0 UNSET (omitted), 1 OK, 2 ERROR.
_STATUS = {"ok": 1, "error": 2, "unset": 0}


def _num(value):
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def to_unix_nano(value):
    """Nanoseconds since the epoch from ns / seconds / ISO-8601 text (0 on miss)."""
    n = _num(value)
    if n is not None:
        # 1e14 ns is year 1970+; anything smaller is seconds or ms.
        if abs(n) >= 1e14:
            return int(n)
        if abs(n) >= 1e11:
            return int(n * 1e6)
        return int(n * 1e9)
    if isinstance(value, str) and value.strip():
        from datetime import datetime, timezone
        text = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return 0
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1e9)
    return 0


def _attr_value(value):
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [_attr_value(v) for v in value]}}
    if value is None:
        return {"stringValue": ""}
    return {"stringValue": str(value)}


def key_values(attrs):
    """A dict as OTLP `KeyValue` entries, ordered by key for determinism."""
    if not isinstance(attrs, dict):
        return []
    return [{"key": str(k), "value": _attr_value(attrs[k])}
            for k in sorted(attrs, key=lambda x: str(x))]


def _id(value, width, fallback):
    """A lowercase hex id of `width` chars, or a deterministic hash of `fallback`."""
    if isinstance(value, str):
        text = value.strip().lower()
        if text and all(c in "0123456789abcdef" for c in text) and len(text) == width:
            return text
    return hashlib.sha256(str(fallback).encode("utf-8")).hexdigest()[:width]


def span(rec, run_id=None):
    """One local span record as an OTLP span."""
    r = rec if isinstance(rec, dict) else {}
    name = str(r.get("name") or "span")
    start = r.get("start_ns") or to_unix_nano(r.get("ts") or r.get("start"))
    end = r.get("end_ns")
    if not end:
        end = to_unix_nano(r.get("end")) or start
    attrs = dict(r.get("attributes") or {})
    if run_id is not None and "longrun.run_id" not in attrs:
        attrs["longrun.run_id"] = run_id
    out = {
        "traceId": _id(r.get("trace_id"), 32, run_id or name),
        "spanId": _id(r.get("span_id"), 16, "%s|%s" % (name, start)),
        "name": name,
        "startTimeUnixNano": str(int(start or 0)),
        "endTimeUnixNano": str(int(end or 0)),
        "attributes": key_values(attrs),
    }
    parent = r.get("parent_span_id")
    if isinstance(parent, str) and parent.strip():
        out["parentSpanId"] = _id(parent, 16, parent)
    code = _STATUS.get(str(r.get("status") or "").strip().lower())
    if code:
        out["status"] = {"code": code}
    return out


def export(run_id, spans, resource=None, scope=SCOPE_NAME):
    """The whole OTLP/JSON `resourceSpans` document for one run."""
    res = {"service.name": "longrun"}
    if isinstance(resource, dict):
        res.update(resource)
    return {
        "format": FORMAT,
        "resourceSpans": [{
            "resource": {"attributes": key_values(res)},
            "scopeSpans": [{
                "scope": {"name": str(scope or SCOPE_NAME)},
                "spans": [span(s, run_id) for s in (spans or []) if isinstance(s, dict)],
            }],
        }],
    }


def validate(payload):
    """The OTLP/JSON shape check the encoder promises. Pure."""
    errors = []
    doc = payload.get("resourceSpans") if isinstance(payload, dict) else None
    if not isinstance(doc, list) or not doc:
        return {"format": FORMAT, "ok": False, "spans": 0,
                "errors": ["resourceSpans: a non-empty list required"]}
    count = 0
    for rs in doc:
        scopes = rs.get("scopeSpans") if isinstance(rs, dict) else None
        if not isinstance(scopes, list):
            errors.append("resourceSpans[]: scopeSpans list required")
            continue
        for ss in scopes:
            for s in (ss.get("spans") if isinstance(ss, dict) else None) or []:
                count += 1
                if not isinstance(s, dict):
                    errors.append("scopeSpans[].spans[]: object required")
                    continue
                tid, sid = s.get("traceId"), s.get("spanId")
                if not (isinstance(tid, str) and len(tid) == 32):
                    errors.append("span %r: traceId must be 32 hex chars" % s.get("name"))
                if not (isinstance(sid, str) and len(sid) == 16):
                    errors.append("span %r: spanId must be 16 hex chars" % s.get("name"))
                if not str(s.get("name") or "").strip():
                    errors.append("span: name required")
                if s.get("startTimeUnixNano") is None or s.get("endTimeUnixNano") is None:
                    errors.append("span %r: start/endTimeUnixNano required" % s.get("name"))
    return {"format": FORMAT, "ok": not errors, "spans": count, "errors": errors}


def to_json(payload):
    """The document as deterministic JSON text (sorted keys, no spaces)."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
