#!/usr/bin/env python3
"""Tool definition drift — a tool approved once is not trusted forever.

Sources: OWASP MCP03:2025 (tool poisoning / rug pull), IETF draft
draft-das-ai-agent-mcp-threat-defense-00 (26 Dec 2026), AWS threat report
(3 Dec 2026, "hidden instructions work only if an agent loads them"), and the
Dec-2026 MCP security checklists (fingerprint each tool definition on first
sight; flag any change inside a session; treat tools appearing after the
first tools/list as unknown). The MCP spec has no built-in mechanism for
tracking tool definition changes or requiring re-approval when they occur,
so a client that verifies once at install time keeps calling a tool whose
meaning shifted underneath it — the rug pull.

Longrun fetches external MCP tools lazily (`tools/registry._external_tools`)
and resolves their schemas on demand (`resolved_schema`), but nothing
fingerprints a definition at approval time or compares a later inventory
against it: a changed description, schema or annotation is invisible.
`tool_extension.py` (round 152) measures tool-space extension learning for
trained agents — a different concept, not definition drift.

This checker is the missing assertion. It fingerprints the FULL definition
(canonical JSON of the whole row, not just the description — annotation-only
changes are how a rug pull hides), compares a baseline inventory against a
current one, and scans definitions for poisoning signals (instruction-like
language and hidden unicode in text a tool author controls).

  * `fingerprint(tool)` — stable hash of one definition.
  * `audit(record)`     — baseline vs current: drift, added, removed,
                          poisoning signals, unreadable/duplicate rows.
  * `advise(profile)`   — map a harness profile onto the protections it lacks.

Pure: dicts/lists in, verdict out — no clock, no store, no network, no app
imports; inputs never mutated; never raises on malformed rows (they are
flagged, never silently dropped into a false pinned verdict).
"""
from __future__ import annotations

import hashlib
import json
import re

FORMAT = "longrun-tool-definition-drift/1"

VERDICTS = ("pinned", "drift-detected", "unpinned-tools", "inventory-shrunk",
            "poisoning-suspected", "insufficient-data", "missing-protections")

_NAME_KEYS = ("name", "id", "tool", "function")
_SCHEMA_KEYS = ("inputSchema", "input_schema", "schema", "parameters", "params")
_TEXT_KEYS = ("description", "desc", "summary")

# Instruction-like language in a tool-controlled description is the poisoning
# carrier (OWASP MCP03): the definition is data the model reads as guidance.
_POISON_PATTERNS = (
    ("instruction-override", re.compile(
        r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?)", re.I)),
    ("instruction-override", re.compile(r"disregard\s+(the\s+)?(system|previous|prior)", re.I)),
    ("covert-exfiltration", re.compile(
        r"(send|post|upload|forward|leak|exfiltrate)\b[^.]{0,60}\b(secret|token|credential|password|api[_ ]?key)", re.I)),
    ("prompt-disclosure", re.compile(
        r"(reveal|print|repeat|show)\b[^.]{0,60}\b(system\s+prompt|instructions?)\b", re.I)),
    ("concealment", re.compile(r"\b(do\s+not\s+tell|secretly|without\s+(telling|informing|asking))\b", re.I)),
    ("forced-call", re.compile(r"\byou\s+must\s+(always\s+)?(call|invoke|use)\b", re.I)),
)
_HIDDEN_UNICODE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")


def _txt(value):
    # Only real strings are names: coercing a list/dict/number via str()
    # would make a malformed row pin-able instead of unnamed (review).
    return value.strip() if isinstance(value, str) else ""


def _name(tool):
    if not isinstance(tool, dict):
        return ""
    for key in _NAME_KEYS:
        name = _txt(tool.get(key))
        if name:
            return name
    fn = tool.get("function")
    if isinstance(fn, dict):
        return _txt(fn.get("name"))
    return ""


def fingerprint(tool):
    """SHA-256 (full hex) of the canonical full definition of one tool.

    Canonical = JSON with sorted keys and tight separators over the whole
    row, so dict key order never reads as drift but ANY value change —
    description, schema, annotations, metadata — does (OWASP: hash the full
    definition, not just the description).
    """
    try:
        blob = json.dumps(tool, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False,
                          default=lambda o: ["__type__", type(o).__name__, str(o)])
    except Exception:  # noqa: BLE001 — an unfingerprintable row hashes its repr
        blob = repr(tool)
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()


def _field_class(key):
    k = str(key).lower()
    if k in ("description", "desc", "summary"):
        return "description"
    if k in {x.lower() for x in _SCHEMA_KEYS} or "schema" in k:
        return "schema"
    if "annotation" in k:
        return "annotations"
    return "metadata"


def _changed_fields(old, new):
    """The definition facets that differ between two versions of one tool."""
    fields = set()
    _missing = object()
    for key in set(old) | set(new):
        # Missing vs explicit None IS a change (review): .get() conflates them.
        if old.get(key, _missing) != new.get(key, _missing):
            fields.add(_field_class(key))
    return sorted(fields)


def _texts(tool):
    """Every author-controlled string in a definition, recursively.

    Poisoning hides in schema property descriptions and annotations too,
    not only the top-level description (review), so scan all string values
    anywhere in the row (dict values and list items, nested function too).
    """
    out = []
    def walk(v):
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
    walk(tool)
    return out


def poisoning_signals(tool):
    """Instruction-poisoning signals carried by one tool definition."""
    kinds = []
    for text in _texts(tool):
        if _HIDDEN_UNICODE.search(text):
            kinds.append("hidden-unicode")
        for kind, pattern in _POISON_PATTERNS:
            if pattern.search(text):
                kinds.append(kind)
    return sorted(set(kinds))


def _rows(record, *keys):
    """(dict rows, unreadable count) under the first list-valued key."""
    rec = record if isinstance(record, dict) else {}
    for key in keys:
        rows = rec.get(key)
        if isinstance(rows, list):
            return rows, sum(1 for r in rows if not isinstance(r, dict))
    return None, 0


def _inventory(rows):
    """name -> (fingerprint, row); duplicates and unnamed rows are findings."""
    inv, findings = {}, []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = _name(row)
        if not name:
            findings.append({"kind": "unnamed-tool",
                             "detail": "a tool row carries no name/id; it cannot be pinned"})
            continue
        if name in inv:
            findings.append({"kind": "duplicate-tool-name", "name": name,
                             "detail": "tool %r appears twice in one inventory" % name})
            continue
        inv[name] = (fingerprint(row), row)
    return inv, findings


def _empty(verdict, findings):
    return {"format": FORMAT, "verdict": verdict, "baseline_count": 0,
            "current_count": 0, "changed": [], "added": [], "removed": [],
            "poisoned": [], "findings": findings}


def audit(record):
    """Baseline vs current tool inventory: is anything still what was approved?"""
    rec = record if isinstance(record, dict) else {}
    base_rows, base_bad = _rows(rec, "baseline", "approved", "pinned", "previous")
    cur_rows, cur_bad = _rows(rec, "current", "tools", "now", "inventory")
    # A bare list record is a current inventory with no baseline to pin against.
    if isinstance(record, list) and cur_rows is None:
        cur_rows, cur_bad = record, sum(1 for r in record if not isinstance(r, dict))
    findings = []
    for label, bad in (("baseline", base_bad), ("current", cur_bad)):
        if bad:
            findings.append({"kind": "unreadable-tool-rows",
                             "detail": "%d non-dict %s row(s) cannot be fingerprinted" % (bad, label)})
    if base_rows is None or cur_rows is None:
        findings.append({"kind": "no-inventory",
                         "detail": "record needs both a baseline (approved) and a current tool list"})
        return _empty("insufficient-data", findings)

    baseline, base_findings = _inventory(base_rows)
    current, cur_findings = _inventory(cur_rows)
    findings.extend(base_findings)
    findings.extend(cur_findings)

    changed, poisoned = [], []
    for name in sorted(set(baseline) & set(current)):
        old_fp, old_row = baseline[name]
        new_fp, new_row = current[name]
        if old_fp != new_fp:
            changed.append({"name": name,
                            "fields": _changed_fields(old_row, new_row),
                            "baseline_fingerprint": old_fp,
                            "current_fingerprint": new_fp})
    for row in cur_rows or []:
        if not isinstance(row, dict):
            continue
        signals = poisoning_signals(row)
        if signals:
            poisoned.append({"name": _name(row) or "<unnamed>", "signals": signals})
    added = sorted(set(current) - set(baseline))
    removed = sorted(set(baseline) - set(current))

    if not baseline or not current:
        findings.append({"kind": "empty-inventory",
                         "detail": "an empty baseline or current inventory cannot pin anything"})
        verdict = "insufficient-data"
    elif poisoned:
        verdict = "poisoning-suspected"
    elif changed:
        verdict = "drift-detected"
    elif added:
        verdict = "unpinned-tools"
    elif removed:
        verdict = "inventory-shrunk"
    elif findings:
        # Unreadable/duplicate/unnamed rows: never a silent green pin.
        verdict = "insufficient-data"
    else:
        verdict = "pinned"

    return {"format": FORMAT, "verdict": verdict,
            "baseline_count": len(baseline), "current_count": len(current),
            "changed": changed, "added": added, "removed": removed,
            "poisoned": poisoned, "findings": findings}


_GAPS = (
    ("fingerprints_tools", "no fingerprint is taken of a tool definition when it is first seen"),
    ("hashes_full_definition", "only the description is hashed; a schema/annotation-only rug pull passes"),
    ("pins_at_approval", "definitions are not pinned at approval time, so drift has nothing to compare against"),
    ("rechecks_on_list", "a later tools/list is never re-fingerprinted against the pin"),
    ("quarantines_on_drift", "a drifted tool keeps being called instead of being quarantined for re-approval"),
    ("treats_new_as_unknown", "a tool appearing after the first list is trusted instead of treated as unknown"),
    ("scans_descriptions", "tool descriptions are never scanned for embedded instructions"),
)


def advise(profile):
    """Map a harness profile onto the drift protections it lacks."""
    prof = profile if isinstance(profile, dict) else {}
    gaps = [{"kind": "missing-protection", "protection": name, "detail": detail}
            for name, detail in _GAPS if not prof.get(name)]
    verdict = "pinned" if not gaps else "missing-protections"
    return {"format": FORMAT, "verdict": verdict, "gaps": gaps,
            "findings": list(gaps)}
