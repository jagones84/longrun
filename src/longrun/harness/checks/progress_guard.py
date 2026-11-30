#!/usr/bin/env python3
"""Progress guard — a round that ran tools but moved nothing is not progress.

Source: arXiv:2610.01415, "Beyond Memory: Harnessing Long-Horizon Agents with
Explicit Belief States" (PoS). Two agents can run the same NUMBER of tool calls
while only one MOVES the task; PoS names the other state **Belief Trapping** —
the agent keeps acting without meaningful progress toward the goal. PoS validates
the belief's consistency and monitors task progress, then tailors recovery to the
trapping pattern and to the unresolved requirement (`:1`, abstract).

This module is the deterministic read-out over a session's PERSISTED tool cards —
the `{"tool": ..., "ok": ..., "args": ..., "node": ...}` records the harness
already writes at every call (`memory/stores.persist_tool_card`). A card is a
DURABLE change when it wrote or edited a file, or ran a host command that is NOT
read-only; every other tool call is a READ. The read-out names the trailing run
of READ-ONLY rounds since the last durable change and, when the OPEN plan steps
are supplied, whether any of those rounds touched an OPEN step. A long read-only
tail with nothing touched is the trapping state, and the recovery hint is chosen
from WHAT is missing (a written artifact vs a step advanced vs any evidence).

  * `classify(card)` — "write" | "read" | None (a tool card, or a non-tool item).
  * `analyze(cards, open_nodes=None)` — the progress read-out over the sequence.
  * `trapping(readout, threshold=…)` — the verdict + the tailored recovery.
  * `advise(profile)` — map a harness profile onto the paper's failure modes.

Pure: cards in, a read-out out; nothing is executed and nothing is imported from
the app. The one dependency is the shipped purity gate `harness.shellread` (a
harness-root module, not an app package), so the read-only judgement is the SAME
one the tool gate uses.
"""
from __future__ import annotations

FORMAT = "longrun-progress-guard/1"

# A trailing run of this many consecutive read-only rounds with no OPEN step
# touched is the trapping state. Chosen WELL ABOVE the harness's own anti-loop
# nudges (a 2-round failure streak, a single identical repeat) so a short
# verification burst is never flagged — only a long read-only run with the goal
# standing still.
READ_ONLY_TRAPPING_N = 8

# Tools the harness ships that only READ (they never mutate the workspace/state).
READ_TOOLS = frozenset((
    "fs.read", "grep.search", "glob.list", "diff", "diff.file", "sessions.inspect",
    "sessions.card", "sessions.history", "sessions.tree", "memory.list",
    "memory.read", "memory.recent", "skills", "web.fetch", "web.search", "graph.get",
))
WRITE_TOOLS = frozenset(("fs.write", "fs.edit"))
# Host-execution tools: judged by the command text, never assumed harmless.
HOST_EXEC = frozenset(("shell", "shell.exec", "python", "python.run", "git", "git.run"))


def _card_tool(card):
    return str((card or {}).get("tool") or "")


def _cmd_text(card):
    args = (card or {}).get("args")
    if isinstance(args, str):
        return args
    if isinstance(args, dict):
        for k in ("command", "cmd", "code", "command_line"):
            if isinstance(args.get(k), str):
                return args[k]
    return ""


def classify(card):
    """`"write"` | `"read"` | `None` for one persisted tool card.

    A file write/edit is a durable change. A shipped read-only tool is a read. A
    host command is judged by the SHIPPED purity gate (`harness.shellread`); when
    that is unavailable or the tool is unknown, the card counts as a WRITE — the
    conservative direction, so an unclassifiable call is never mistaken for
    harmless busywork. A card with no `tool` (a chat turn, an inject) is `None`.
    """
    tool = _card_tool(card)
    if not tool:
        return None
    if tool in WRITE_TOOLS:
        return "write"
    if tool in READ_TOOLS:
        return "read"
    if tool in HOST_EXEC:
        try:
            from longrun.harness import shellread
            verdict = shellread.reads_only(_cmd_text(card))
            ok = verdict[0] if isinstance(verdict, tuple) else bool(verdict)
            return "read" if ok else "write"
        except Exception:  # noqa: BLE001 — an unclassifiable host call is a write
            return "write"
    return "write"


def analyze(cards, open_nodes=None):
    """The progress read-out over a session's tool cards, in order.

    `read_only_tail` counts the trailing consecutive READ rounds; `last_write_at`
    is the index of the last durable change (-1 when the session never wrote);
    `since_write` counts the tool rounds after it; `touched_open` is True when any
    tail round carries a `node` in `open_nodes` — the signal that even a read-only
    run IS advancing the task.
    """
    open_set = set(open_nodes or [])
    kinds = []
    for c in cards or []:
        k = classify(c)
        if k is None:
            continue
        kinds.append((k, c))
    tail = 0
    touched_open = False
    for k, c in reversed(kinds):
        if k != "read":
            break
        tail += 1
        if open_set and (c or {}).get("node") in open_set:
            touched_open = True
    last_write = max((i for i, (k, _) in enumerate(kinds) if k == "write"), default=-1)
    writes = sum(1 for k, _ in kinds if k == "write")
    return {
        "format": FORMAT,
        "tool_cards": len(kinds),
        "writes": writes,
        "reads": len(kinds) - writes,
        "read_only_tail": tail,
        "last_write_at": last_write,
        "since_write": (len(kinds) - 1 - last_write) if last_write >= 0 else len(kinds),
        "touched_open": touched_open,
    }


def trapping(readout, threshold=READ_ONLY_TRAPPING_N):
    """The Belief-Trapping verdict, with recovery tailored to WHAT is missing.

    Trapping = a read-only tail of at least `threshold` rounds AND (no OPEN step
    was touched in it, or there are no open steps to touch). The recovery names
    the concrete missing object in this order: a written artifact (nothing has
    been written at all), a step advanced (a step is being read about but never
    moved), or simply evidence for the work already done.
    """
    ro = readout or {}
    thr = int(threshold or READ_ONLY_TRAPPING_N)
    tail = int(ro.get("read_only_tail") or 0)
    since = int(ro.get("since_write") or 0)
    touched = bool(ro.get("touched_open"))
    base = {"format": FORMAT, "tail": tail, "threshold": thr,
            "since_write": since, "touched_open": touched}
    if tail < thr:
        return {**base, "trapping": False, "recovery": None}
    if touched:
        return {**base, "trapping": False, "recovery": None,
                "note": "an OPEN step was read — that is progress, not trapping"}
    writes = int(ro.get("writes") or 0)
    if writes == 0:
        recovery = ("no file has been written for this session — produce the "
                    "deliverable or write, then close a step; reading cannot deliver")
    elif since > 0:
        recovery = ("%d read-only round(s) since the last write — act on what you "
                    "read (edit, or close a step with evidence), or state precisely "
                    "what is missing" % since)
    else:
        recovery = ("%d read-only round(s) with no step advanced — move an OPEN "
                    "step or ask the user one precise question" % tail)
    return {**base, "trapping": True, "recovery": recovery}


def advise(profile):
    """Map a harness profile onto the paper's failure modes (PoS)."""
    p = profile or {}
    findings = []
    if not p.get("monitors_progress", False):
        findings.append({
            "kind": "no-progress-monitor",
            "detail": "nothing reads whether a round MOVED the task, so Belief "
                      "Trapping cannot be seen until the budget is spent",
        })
    if not p.get("distinguishes_open", False):
        findings.append({
            "kind": "open-step-blind",
            "detail": "reading an OPEN step is progress; a monitor that cannot tell "
                      "it apart over-reports trapping",
        })
    if not p.get("tailors_recovery", False):
        findings.append({
            "kind": "generic-recovery",
            "detail": "recovery is not chosen from the trapping pattern (a missing "
                      "write vs an unadvanced step vs missing evidence)",
        })
    return {"format": FORMAT,
            "verdict": "clear" if not findings else "gaps",
            "findings": findings}
