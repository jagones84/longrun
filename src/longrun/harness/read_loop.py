#!/usr/bin/env python3
"""Per-path re-read loop — stop a run that keeps re-reading the same file.

Source: CMU/SFSU, "Self-Induced Livelock in LLM Agent Harnesses"
(arXiv:2612.29384, Dec 2026). Rolling summaries evict files the agent still
needs; the agent re-reads them, compaction evicts another file, and the
treadmill forwarded 132M input tokens in one harness run. Two fixes broke
the livelock in their evaluation: externalize completed state (longrun
already does — the task list lives outside the rolling summary) and a hard
repetition monitor on re-reads (48/48 scripted loops stopped, 48/48 control
runs completed).

Longrun already blocks a VERBATIM successful re-run whose observation is
byte-identical past `repeat_success_cap` (agent.py, `_same_obs_n`). Neither
that guard nor JAG-183 sees the livelock shape: the SAME file re-read with a
VARYING window (different start_line/end_line/max_bytes) changes the call
hash every time, yet no new fact arrives. This module counts executed reads
per path and returns one note at every `limit`; a write to the path resets
its count (re-reading after an edit is legitimate work). It only ever adds
a note — it never blocks a call.

  observe(counts, tool, args, limit=3)  -> (counts, note|"")
  text(path, count)                     -> the note

The caller owns the state (a plain dict, one per turn). Nothing is stored here.
"""
from __future__ import annotations

import os

FORMAT = "longrun-read-loop/1"

READ_TOOLS = ("fs.read",)
WRITE_TOOLS = ("fs.write", "fs.edit", "fs.append")
DEFAULT_LIMIT = 3


def _path(tool, args, tools):
    """The file this call touches, or "" when it is not one of `tools`."""
    if tool not in tools:
        return ""
    raw = args if isinstance(args, dict) else {}
    value = raw.get("path") or raw.get("file") or ""
    value = str(value).strip()
    return os.path.normpath(value) if value else ""


def observe(counts, tool, args, limit=DEFAULT_LIMIT):
    """Count one read (a write resets) and return the note owed, if any."""
    counts = counts if isinstance(counts, dict) else {}
    written = _path(tool, args, WRITE_TOOLS)
    if written:
        counts.pop(written, None)
        return counts, ""
    path = _path(tool, args, READ_TOOLS)
    if not path:
        return counts, ""
    count = int(counts.get(path) or 0) + 1
    counts[path] = count
    if int(limit) <= 0 or count % int(limit):
        return counts, ""
    return counts, text(path, count)


def text(path, count):
    """The reconsider note. It names the evidence gap, never the solution."""
    return ("SYSTEM (harness) — READ LOOP: you have read `%s` %d times this turn.\n"
            "You already hold those bytes: another read of the same file, even "
            "with a different window, brings no new fact unless the file changed. "
            "Externalize progress instead of re-deriving it — close the todo step "
            "with its evidence, or note what you found — then make the edit, run "
            "the check, or take a different route. Do not keep re-reading this "
            "file without new evidence."
            % (path, int(count)))
