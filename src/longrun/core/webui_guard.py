#!/usr/bin/env python3
"""WebUI-only breakage guard — detect, record, notify. NEVER roll back.

WHY THIS EXISTS (2026-12-08, operator: "this shall never happen again"). The
self-evolution watchdog (`src/longrun/watchdog.py`) only checks `GET /` 200.
A commit that boots the server fine but kills the browser bundle — measured:
`04-toolcards.js` imported `_attr` from `01-core.js`, which never exports it,
so every page load threw `does not provide an export named '_attr'` while the
watchdog kept reporting healthy and even recorded the broken HEAD as
`last_good` — sails straight through. `node --check` cannot see it either
(the syntax is valid); only resolving the ES import names against the sibling
files' export names can.

POLICY (decided with the operator):
  * server cannot boot  -> the watchdog owns it: tag + `reset --hard` +
    restart + `failed.json` (unchanged, this module never touches that path);
  * server boots but the WebUI module graph is broken -> NO rollback (the
    backend changes on the checkout are intact and valuable; a reset would
    throw them away for a two-line frontend import fix). Instead this guard
    records the exact breakage (`<state>/webui_failed.json`) and every agent
    turn carries the notice until it is fixed and acknowledged — the Architect
    sees WHICH symbol, WHICH files, WHICH commit, and delegates a targeted
    fix. The record auto-clears the moment the graph resolves again.

This module is deliberately BORING: stdlib only, fail-open (an audit crash
returns ""), read-only except for its own record file. It has no reset power,
no restart power, and `matrix_guard` needs no new exception for it.
"""
import json
import os
import re
import subprocess
import threading
import time

RECORD_NAME = "webui_failed.json"
APP_REL = os.path.join("webui", "assets", "app")

#: How often the in-process watch re-audits (the watchdog ticks every 60 s;
#: this stays on the same cadence). `LONGRUN_WEBUI_GUARD=0` disables the watch.
INTERVAL_S = float(os.environ.get("LONGRUN_WEBUI_GUARD_INTERVAL", "60") or 60)


def _repo():
    """The harness checkout being served (env seam for the acceptance pin)."""
    return os.environ.get("LONGRUN_WEBUI_GUARD_REPO") or os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _state_dir():
    from longrun.core import evolution
    return evolution.state_dir()


def audit(repo=None):
    """Resolve every ES import in the app graph against sibling exports.

    Returns "" when the graph resolves (or when there is no app dir, e.g. a
    throwaway test repo). Otherwise a short string naming each unresolved
    import, e.g. `"04-toolcards.js imports '_attr' from 01-core.js (missing)"`.
    Never raises.
    """
    try:
        app = os.path.join(repo or _repo(), APP_REL)
        if not os.path.isdir(app):
            return ""
        files = sorted(f for f in os.listdir(app) if f.endswith(".js"))
        if not files:
            return ""
        exports = {}
        imports = {}
        for fn in files:
            try:
                with open(os.path.join(app, fn), encoding="utf-8") as fh:
                    txt = fh.read()
            except OSError:
                continue
            ex = set()
            for m in re.finditer(r'export\s*\{([^}]+)\}', txt):
                for part in m.group(1).split(","):
                    part = part.strip()
                    if part:
                        ex.add(part.split(" as ")[-1].strip().split()[0])
            for m in re.finditer(
                    r'export\s+(?:function|const|let|var|class)\s+(\w+)', txt):
                ex.add(m.group(1))
            exports[fn] = ex
            lst = []
            for m in re.finditer(
                    r'import\s*\{([^}]+)\}\s*from\s*[\'"]([^\'"]+)[\'"]', txt):
                names = [p.strip().split(" as ")[-1].strip().split()[0]
                         for p in m.group(1).split(",") if p.strip()]
                lst.append((names, m.group(2)))
            imports[fn] = lst
        errs = []
        for fn, lst in imports.items():
            for names, src in lst:
                base = src.split("/")[-1]
                if not base.endswith(".js"):
                    base += ".js"
                if base not in exports:
                    continue  # outside the app graph — not ours to judge
                for n in names:
                    if n not in exports[base]:
                        errs.append("%s imports '%s' from %s (missing)"
                                  % (fn, n, base))
                        if len(errs) >= 3:
                            return "; ".join(errs)
        return "; ".join(errs)
    except Exception:  # noqa: BLE001 — fail open, never break boot/turns
        return ""


def _head_sha():
    try:
        out = subprocess.run(
            ["git", "-C", _repo(), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True).stdout.strip()
        return out or "unknown"
    except OSError:
        return "unknown"


def record_path():
    return os.path.join(_state_dir(), RECORD_NAME)


def check_and_record():
    """Audit once; write/refresh the record when broken, clear when healed.

    Returns the error string ("" when healthy). The record is only rewritten
    when its content changed, so a still-broken tree does not churn the file.
    """
    err = audit()
    p = record_path()
    if not err:
        try:
            os.remove(p)
        except OSError:
            pass
        return ""
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": "webui-only",
           "head": _head_sha(), "error": err}
    try:
        old = ""
        try:
            with open(p, encoding="utf-8") as fh:
                old = fh.read()
        except OSError:
            pass
        new = json.dumps(rec, indent=1, sort_keys=True)
        if old.strip() != new.strip():
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(new + "\n")
            os.replace(tmp, p)
    except OSError:
        pass
    return err


def failure():
    """The current WebUI-only failure record, or None (healthy/acked)."""
    try:
        with open(record_path(), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("error") else None


def ack_failure():
    """Clear the record once the graph is fixed (the watch also auto-clears)."""
    p = record_path()
    try:
        os.remove(p)
        return {"ok": True, "cleared": p}
    except OSError:
        return {"ok": True, "cleared": None}


def failure_block(limit=1600):
    """The per-turn notice that hands the breakage to the Architect.

    Empty when healthy. Rides the current user turn (never the system prompt),
    next to `evolution.boot_failure_block`: the server is UP and the checkout
    is UNTOUCHED by design — fix the import in place, prove it with the
    battery, then `evolve` action `ack-webuifailure`.
    """
    d = failure()
    if not d:
        return ""
    err = str(d.get("error") or "").strip()
    if len(err) > limit:
        err = "…" + err[-limit:]
    short = str(d.get("head") or "")[:12]
    when = str(d.get("ts") or "")
    return (
        "## The WebUI bundle is broken — the server is fine, do NOT roll back\n"
        "HEAD `%s`%s boots and serves `GET /` 200, but the browser app fails to\n"
        "load: the ES module graph does not resolve:\n```\n%s\n```\n"
        "The watchdog correctly did nothing (it guards the boot, and a reset\n"
        "would discard intact backend work for a frontend import fix). Fix the\n"
        "import at its source (the home module that exports the symbol, as every\n"
        "other consumer imports it), prove the graph resolves\n"
        "(`webui_guard.audit()` empty + the `80eabb635c85` pin green), then clear\n"
        "this notice with `evolve` action `ack-webuifailure`. The notice\n"
        "auto-clears the moment the graph resolves."
        % (short, (" (" + when + ")") if when else "", err or "(unknown error)"))


def _watch(interval=None):
    gap = float(interval if interval is not None else INTERVAL_S)
    while True:
        try:
            check_and_record()
        except Exception:  # noqa: BLE001 — a watch must never kill the server
            pass
        time.sleep(max(15.0, gap))


def start_async(interval=None):
    """Start the detect-only watch on a daemon thread (what httpapi calls)."""
    if os.environ.get("LONGRUN_WEBUI_GUARD", "") == "0":
        return None
    t = threading.Thread(target=_watch, kwargs={"interval": interval},
                         name="webui-guard", daemon=True)
    t.start()
    return t
