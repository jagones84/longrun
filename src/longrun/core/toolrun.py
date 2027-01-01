"""Live in-flight registry + progress heartbeat for gated tool calls.

THE GAP THIS CLOSES (operator report, 2026-12-31 21:09): a session sat
inside ONE `shell.exec` call for 7+ minutes and every surface showed
NOTHING — no card, no running entry, no heartbeat. The turn was alive
(a 5-pin test loop, one pin spawning the battery), but:

- the chat card for a call is persisted only when its RESULT lands;
- `/api/tools/running` listed only SANDBOX jobs (`sandbox.running()`),
  and an inline host tool never enters that registry;
- no event of any kind is emitted while a call executes, however long
  it runs — the journal's last frame stays `tool.call` until
  `tool.result`, so a live turn and a dead turn look identical.

THE RULE (spec, general): a tool call in flight is a first-class live
object from dispatch to result. It is registered at the ONE choke point
every lane passes through (`api_v02.gated_call`), it is listed by
`/api/tools/running` alongside sandbox jobs, and while it runs past
`FIRST_PROGRESS_SECS` the harness publishes a `tool.progress` event
every `PROGRESS_INTERVAL_SECS` — session, tool, elapsed seconds and a
one-line summary of WHAT is running — so the journal, the feed and any
re-attached client can always answer "what is it doing right now?".
Silence from a running turn is a harness defect, never a state the
operator has to guess at.
"""

import threading
import time

FIRST_PROGRESS_SECS = 30.0
PROGRESS_INTERVAL_SECS = 30.0

_LOCK = threading.Lock()
_RUNNING: dict = {}    # token -> entry dict
_SEQ: list = [0]


def summary_of(tool, args):
    """One-line, bounded description of a call: the command for shell
    tools, otherwise the tool name plus its most identifying argument.
    A WAIT's identity is part of the summary: `job`/`job_id` name the job
    a `job.wait` is blocked on and `session` the peer a send/wait targets
    (2027-01-01: the running entry for a 9-minute `job.wait` read bare
    "job.wait" — WHAT it was waiting for was nowhere on any surface)."""
    try:
        if isinstance(args, dict):
            for key in ("command", "path", "query", "url", "name", "action",
                        "job", "job_id", "session"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    return "%s: %s" % (tool, " ".join(val.split())[:200])
        return str(tool)
    except Exception:  # noqa: BLE001 — a summary must never fail a call
        return str(tool)


def register(session, tool, args):
    with _LOCK:
        _SEQ[0] += 1
        token = _SEQ[0]
        _RUNNING[token] = {
            "session": str(session) if session else "",
            "tool": str(tool),
            "summary": summary_of(tool, args),
            "started": time.time(),
        }
        return token


def unregister(token):
    with _LOCK:
        _RUNNING.pop(token, None)


def list_running(now=None):
    """Entries shaped like `sandbox.running()` (job/pid/command/seconds)
    plus the session and tool, so the one `/api/tools/running` surface
    can merge both registries without the client knowing two shapes."""
    now = time.time() if now is None else now
    with _LOCK:
        items = list(_RUNNING.items())
    out = []
    for token, e in items:
        out.append({
            "job": "tool-%d" % token,
            "pid": None,
            "command": e["summary"],
            "seconds": round(now - e["started"], 2),
            "started": e["started"],
            "session": e["session"],
            "tool": e["tool"],
            "inline": True,
        })
    return out


def start_progress(session, tool, args, publish=None,
                   first_secs=None, interval_secs=None):
    """Spawn the heartbeat for one call; returns the stop callable.

    `publish` defaults to `longrun.core.events.publish`. The thread is
    a daemon and every publish is best-effort: a heartbeat failure must
    never fail, delay or kill the call it watches.
    """
    if publish is None:
        try:
            from longrun.core.events import publish as _publish
            publish = _publish
        except Exception:  # noqa: BLE001
            return lambda: None
    first = FIRST_PROGRESS_SECS if first_secs is None else float(first_secs)
    interval = (PROGRESS_INTERVAL_SECS if interval_secs is None
                else float(interval_secs))
    summary = summary_of(tool, args)
    stopped = threading.Event()
    t0 = time.time()

    def _beat():
        if stopped.wait(first):
            return
        while not stopped.is_set():
            try:
                publish("tool.progress",
                        session=str(session) if session else None,
                        tool=str(tool), summary=summary,
                        elapsed_s=int(time.time() - t0))
            except Exception:  # noqa: BLE001 — best-effort, see docstring
                pass
            if stopped.wait(interval):
                return

    th = threading.Thread(target=_beat, daemon=True,
                          name="tool-progress-%s" % tool)
    th.start()
    return stopped.set
