#!/usr/bin/env python3
"""Delegate ONE chat turn to an already-installed EXTERNAL harness binary.

Metaharness "paperclip" (see ``HARNESS_PATH.md``): a session carries
``harness_path`` — the path of a third-party agent HARNESS installed on this
machine (Claude Code, Codex CLI, ...). ``core/harness_attach.py`` probes and
labels that wiring; THIS module is the other half — it EXECUTES a turn ON that
harness, so a session attached to ``claude`` or ``codex`` runs its chat turns on
that binary instead of the in-process model loop.

Layout: spawning a process and spending the harness's own tokens is
``harness/execution/`` by role (``coding-workflow.md`` §Source layout). OFF by
default (``config/harness.yaml`` ``delegate: false``): a delegated turn spends
the EXTERNAL harness's quota, so it is an explicit operator switch, never a
surprise.

Drivers are CONFIG, not code: ``config/harness.yaml`` maps a harness basename
(``claude``, ``codex``) to the argv shape that runs one headless turn. A
basename with no named driver is REFUSED with a reason (never guessed) — the
operator adds it under ``drivers:``. A missing ``drivers:`` table refuses too.
The shipped drivers are verified live against Claude Code 2.1.345 (``claude -p``)
and Codex CLI 0.174.0 (``codex exec``).
"""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
from typing import Any

from longrun.util import paths

#: Alternate config path (tests, a non-default checkout). Defaults to
#: ``<repo>/config/harness.yaml`` — the file the Settings ▸ Config-files panel
#: edits. The env prefix is DISTINCT from the internal-harness one
#: (``LONGRUN_HARNESS_*``, owned by ``harness/execution/probe.py``) so the two
#: never collide.
CFG_ENV = "LONGRUN_EXTHARNESS_CFG"
ENV_PREFIX = "LONGRUN_EXTHARNESS_"

#: Scalar defaults. The DRIVER table is NOT here: it lives in
#: ``config/harness.yaml`` (one home — ``docs-spec.md`` §SSOT), so a driver edit
#: is a config edit, never a code edit.
DEFAULTS: dict[str, Any] = {
    "delegate": False,
    "run_timeout_s": 600,
    "max_output_chars": 200000,
    "cwd": "",
    "extra_env": {},
}

_READ_CHUNK = 65536


def _cfg_path() -> str:
    """The config file this module reads (env override wins, else the checkout)."""
    env = os.environ.get(CFG_ENV)
    if env and env.strip():
        return os.path.abspath(os.path.expanduser(env.strip()))
    return os.path.join(paths.REPO_ROOT, "config", "harness.yaml")


def _local_path() -> str:
    """The gitignored operator overlay next to the config file, or ""."""
    base = _cfg_path()
    if base.endswith(".yaml"):
        return base[:-5] + ".local.yaml"
    if base.endswith(".yml"):
        return base[:-4] + ".local.yaml"
    return ""


def load_config() -> dict:
    """Shipped ``config/harness.yaml`` with the gitignored ``.local.yaml`` on top.

    Top-level scalars are replaced; ``drivers`` is a named map, so a local file
    replaces or adds ONE driver by name (``by_identity``, like ``devices.yaml``).
    A missing or broken file is skipped, never fatal.
    """
    out: dict = {"drivers": {}}
    for path in (_cfg_path(), _local_path()):
        if not path or not os.path.isfile(path):
            continue
        try:
            import yaml

            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except Exception:  # noqa: BLE001 — a broken config must not kill a turn
            continue
        if not isinstance(data, dict):
            continue
        for key, value in data.items():
            if key == "drivers" and isinstance(value, dict):
                merged = out.setdefault("drivers", {})
                for name, drv in value.items():
                    if isinstance(drv, dict):
                        merged[str(name)] = drv
            else:
                out[key] = value
    return out


def cfg(override: dict | None = None) -> dict:
    """Effective config: DEFAULTS <- ``config/harness.yaml`` <- env -> override."""
    out = dict(DEFAULTS)
    loaded = load_config()
    drivers = loaded.pop("drivers", {})
    out.update(loaded)
    out["drivers"] = drivers
    env = {
        "delegate": (ENV_PREFIX + "DELEGATE", bool),
        "run_timeout_s": (ENV_PREFIX + "RUN_TIMEOUT", int),
        "max_output_chars": (ENV_PREFIX + "MAX_OUTPUT", int),
    }
    for key, (name, kind) in env.items():
        raw = os.environ.get(name)
        if raw is None or not str(raw).strip():
            continue
        try:
            if kind is bool:
                out[key] = str(raw).strip().lower() not in ("0", "false", "no", "off")
            else:
                out[key] = int(raw)
        except ValueError:
            continue
    out.update(override or {})
    return out


def drivers(c: dict | None = None) -> list[dict]:
    """The declared drivers, in file order (for the CLI `drivers` verb)."""
    c = c or cfg()
    out = []
    for name, drv in (c.get("drivers") or {}).items():
        if not isinstance(drv, dict):
            continue
        out.append({"name": str(name),
                    "match": list(drv.get("match") or []),
                    "argv": list(drv.get("argv") or []),
                    "prompt_via": drv.get("prompt_via") or "stdin"})
    return out


def driver_for(harness_path: str, c: dict | None = None) -> tuple[str, dict]:
    """The driver claiming ``harness_path`` by basename, or ``("", {})``.

    Iterated in file order, so a ``"*"`` catch-all must be declared LAST.
    """
    c = c or cfg()
    base = os.path.basename(str(harness_path or "").strip()).lower()
    if not base:
        return "", {}
    for name, drv in (c.get("drivers") or {}).items():
        if not isinstance(drv, dict):
            continue
        matches = [str(m).strip().lower() for m in (drv.get("match") or [])]
        if base in matches or "*" in matches:
            return str(name), drv
    return "", {}


def build_command(harness_path: str, prompt: str, model: str = "", cwd: str = "",
                  c: dict | None = None) -> tuple[dict | None, str]:
    """The exact argv + stdin for ONE headless turn, or ``(None, reason)``.

    Pure: computes the command BEFORE anything is spawned, so an unknown harness
    is refused without a process ever starting.
    """
    c = c or cfg()
    name, drv = driver_for(harness_path, c)
    if not drv:
        return None, ("no driver for %r — add it under `drivers:` in config/harness.yaml"
                      % os.path.basename(str(harness_path or "").strip()))
    argv = [str(harness_path)] + [str(a) for a in (drv.get("argv") or [])]
    oflag = drv.get("output_format_flag")
    if oflag and drv.get("output_format"):
        argv += [str(oflag), str(drv["output_format"])]
    # A driver may PIN its own model (`model:` in config/harness.yaml); otherwise
    # the caller's model applies. The chat seam passes "" on purpose, so a
    # Longrun routing ref (e.g. `openrouter:deepseek/...`) is never handed to a
    # harness expecting its OWN model names ("sonnet", "gpt-5-codex").
    eff_model = str(drv.get("model") or model or "")
    if eff_model and drv.get("model_flag"):
        argv += [str(drv["model_flag"]), eff_model]
    run_cwd = str(cwd or c.get("cwd") or "").strip()
    if run_cwd and drv.get("add_dir_flag"):
        argv += [str(drv["add_dir_flag"]), run_cwd]
    if drv.get("permission_flag") and drv.get("permission"):
        argv += [str(drv["permission_flag"]), str(drv["permission"])]
    via = str(drv.get("prompt_via") or "stdin").strip().lower()
    stdin_text = ""
    if via == "argv":
        argv.append(str(prompt))
    else:
        stdin_text = str(prompt)
    return {"argv": argv, "stdin": stdin_text, "driver": name, "cwd": run_cwd}, ""


def _pump(pipe, q: "queue.Queue") -> None:
    """Read ``pipe`` in chunks into ``q``; push ``None`` at EOF (bounded memory)."""
    try:
        while True:
            chunk = pipe.read1(_READ_CHUNK)
            if not chunk:
                break
            q.put(chunk)
    except Exception:  # noqa: BLE001 — a closed pipe ends the pump
        pass
    finally:
        try:
            pipe.close()
        except Exception:  # noqa: BLE001
            pass
        q.put(None)


def _pump_list(pipe, sink: list) -> None:
    """Drain ``pipe`` into ``sink`` so a chatty stderr cannot deadlock the child."""
    try:
        while True:
            chunk = pipe.read1(_READ_CHUNK)
            if not chunk:
                break
            sink.append(chunk)
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            pipe.close()
        except Exception:  # noqa: BLE001
            pass


def _safe_delta(on_delta, text: str) -> None:
    if not on_delta:
        return
    try:
        on_delta(text)
    except Exception:  # noqa: BLE001 — a broken sink must not kill the turn
        pass


def run_turn(harness_path: str, prompt: str, model: str = "", cwd: str = "",
             c: dict | None = None, on_delta=None) -> dict:
    """Spawn the external harness for ONE turn and capture its reply.

    Streams stdout to ``on_delta(text)`` as it arrives (so a long turn shows
    progress), enforces ``run_timeout_s`` and caps stdout at ``max_output_chars``.
    Never raises for a missing/quiet/failing harness — it returns an honest dict:
    ``{ok, driver, exit_code, stdout, stderr, duration_ms, timeout, truncated}``.
    """
    c = c or cfg()
    if not c.get("delegate"):
        return {"ok": False, "skipped": True,
                "reason": "delegation is off (config/harness.yaml `delegate: false`)"}
    hp = str(harness_path or "").strip()
    if not hp or not os.path.exists(hp):
        return {"ok": False, "error": "harness not found: %s" % (hp or "(empty)")}
    built, why = build_command(hp, prompt, model=model, cwd=cwd, c=c)
    if not built:
        return {"ok": False, "error": why}
    timeout = float(c.get("run_timeout_s") or DEFAULTS["run_timeout_s"])
    cap = int(c.get("max_output_chars") or DEFAULTS["max_output_chars"])
    env = dict(os.environ)
    extra = c.get("extra_env")
    if isinstance(extra, dict):
        for k, v in extra.items():
            env[str(k)] = str(v)
    run_cwd = built["cwd"] if built["cwd"] and os.path.isdir(built["cwd"]) else None
    t0 = time.time()
    try:
        proc = subprocess.Popen(
            built["argv"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, cwd=run_cwd)
    except (OSError, ValueError) as e:
        return {"ok": False, "driver": built["driver"],
                "error": "cannot start harness: %s" % e}
    try:
        if built["stdin"] and proc.stdin is not None:
            proc.stdin.write(built["stdin"].encode("utf-8"))
        if proc.stdin is not None:
            proc.stdin.close()
    except OSError:
        pass
    q: "queue.Queue" = queue.Queue()
    err_chunks: list = []
    threading.Thread(target=_pump, args=(proc.stdout, q), daemon=True).start()
    threading.Thread(target=_pump_list, args=(proc.stderr, err_chunks), daemon=True).start()
    chunks, size, truncated, timed_out = [], 0, False, False
    deadline = t0 + timeout
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            timed_out = True
            break
        try:
            item = q.get(timeout=min(remaining, 0.5))
        except queue.Empty:
            continue
        if item is None:
            break
        text = item.decode("utf-8", "replace")
        size += len(text)
        if size <= cap:
            chunks.append(text)
            _safe_delta(on_delta, text)
        else:
            truncated = True
    if timed_out:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
    stderr = b"".join(err_chunks).decode("utf-8", "replace") if err_chunks else ""
    return {
        "ok": proc.returncode == 0 and not timed_out,
        "driver": built["driver"], "exit_code": proc.returncode,
        "stdout": "".join(chunks), "stderr": stderr,
        "duration_ms": int((time.time() - t0) * 1000),
        "timeout": timed_out, "truncated": truncated, "argv": built["argv"],
    }


def delegate_turn(sess: dict | None, message: str, model: str = "",
                  on_delta=None) -> dict | None:
    """Run ONE turn on the session's attached external harness, or return ``None``.

    ``None`` means "not applicable — run the normal Longrun turn": no harness is
    attached, or delegation is off. A dict means the EXTERNAL harness owns this
    turn (see ``run_turn``). This is the single seam ``agent.chat_once`` calls.
    """
    hp = str((sess or {}).get("harness_path") or "").strip()
    if not hp:
        return None
    c = cfg()
    if not c.get("delegate"):
        return None
    out = run_turn(hp, message, model=model,
                   cwd=str((sess or {}).get("workspace") or ""), c=c, on_delta=on_delta)
    out["harness_path"] = hp
    return out
