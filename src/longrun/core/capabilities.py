"""Live capability state for the agent's own context (awareness fix).

WHY: on 2026-12-15 the operator asked longrun about its Google Calendar
connector and longrun answered that it did not know what it was. The
connector was installed (disabled, missing its OAuth credentials file),
but nothing in the agent's context described the harness's own installed
capabilities, so the agent could only guess from general knowledge.

This module renders ONE compact block, rebuilt every turn next to the
operator-memory block (`model/prompt.memory_block`), from the live state
of each subsystem:

  * connectors catalogue: installed / enabled / missing key NAMES
    (`core/connectors.available()` — names only by design);
  * MCP servers from the merged client doc (name + enabled);
  * scheduler: enabled, job count, run count (`core/scheduler.summary()`);
  * vault: available + how many secret NAMES it holds (never a value);
  * devices: configured device names (`tools/devices.load_config()`).

Rules: NAMES and STATES only — a secret value must never appear here
(the pin greps the block for a seeded vault value). Every section is
independently guarded: a down subsystem renders an honest "unavailable"
line and the rest of the block (and the prompt) survives. The block is
capped so it stays a summary, not a dump.
"""
from __future__ import annotations

MAX_BLOCK_CHARS = 1800

_HEADER = ("## Your own installed capabilities (live state — names and "
           "states only, never secret values)")


def _connectors_line() -> str:
    from longrun.core import connectors

    rows = connectors.available().get("connectors") or []
    parts = []
    for row in rows:
        if row.get("enabled"):
            state = "installed, enabled"
        elif row.get("installed"):
            state = "installed, DISABLED"
        else:
            state = "not installed"
        seg = "%s (%s): %s" % (row.get("name"), row.get("title") or "",
                               state)
        missing = row.get("missing") or []
        if missing:
            seg += "; missing: " + ", ".join(missing)
        parts.append(seg)
    return "Connectors: " + ("; ".join(parts) if parts else "none")


def _mcp_line() -> str:
    from longrun.interop import mcp_client

    clients = mcp_client.load_doc().get("clients") or {}
    parts = ["%s (%s)" % (name, "enabled" if (spec or {}).get("enabled")
                           else "disabled")
             for name, spec in sorted(clients.items())]
    return "MCP servers (%d): %s" % (len(parts), ", ".join(parts))


def _scheduler_line() -> str:
    from longrun.core import scheduler

    s = scheduler.summary()
    return "Scheduler: %s, %d job(s), %d run(s) recorded" % (
        "enabled" if s.get("enabled") else "disabled",
        s.get("jobs") or 0, s.get("runs_total") or 0)


def _vault_line() -> str:
    from longrun.model import vault

    if not vault.available():
        return "Secret vault: unavailable (legacy .env fallback)"
    return "Secret vault: active, %d secret name(s) held" % len(vault.names())


def _devices_line() -> str:
    from longrun.tools import devices

    cfg = devices.load_config()
    names = [d["name"] for d in (cfg.get("devices") or [])
             if isinstance(d, dict) and isinstance(d.get("name"), str)
             and d.get("name")]
    return "Devices tool: configured for " + (
        ", ".join(names) if names else "no devices")


_SECTIONS = (
    ("Connectors", _connectors_line),
    ("MCP servers", _mcp_line),
    ("Scheduler", _scheduler_line),
    ("Secret vault", _vault_line),
    ("Devices tool", _devices_line),
)


def context_block() -> str:
    """The capability-state block for the current turn. Never raises."""
    lines = [_HEADER]
    for label, fn in _SECTIONS:
        try:
            lines.append("- " + fn())
        except Exception:  # noqa: BLE001 — one down subsystem, one honest line
            lines.append("- %s: unavailable" % label)
    block = "\n".join(lines)
    if len(block) > MAX_BLOCK_CHARS:
        block = block[:MAX_BLOCK_CHARS].rstrip() + " …[truncated]"
    return block
