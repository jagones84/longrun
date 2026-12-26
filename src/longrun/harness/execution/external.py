#!/usr/bin/env python3
"""Delegate ONE chat turn to an EXTERNAL harness offered as a MODEL provider.

Metaharness "paperclip": an installed third-party agent HARNESS (Claude Code,
Codex CLI, ...) is offered in the model picker as a provider of ``kind: harness``
(``config/providers.yaml``, resolved by ``model/providers.py``). Picking it makes
the session's chat turns run on that binary instead of the in-process model loop
— and the harness REMEMBERS: the id of ITS OWN conversation is stored per Longrun
session (``harness_session``) and handed back on the next turn (``--resume`` /
``codex exec resume``), so the chat continues inside the harness too.

Layout: spawning a process and spending the harness's own tokens is
``harness/execution/`` by role (``coding-workflow.md`` §Source layout). There is
NO global on/off switch any more: selecting a harness provider IS the switch.

Drivers are CONFIG, not code: ``config/harness.yaml`` maps a harness basename
(``claude``, ``codex``) to the argv shape that runs one headless turn and, where
the CLI supports it, how to RESUME its session and how to read that session's id
back from structured (JSON / JSONL) output. A basename with no named driver is
REFUSED with a reason (never guessed) — the operator adds it under ``drivers:``.
The shipped drivers are verified live against Claude Code 2.1.345 and Codex CLI
0.174.0.
"""
from __future__ import annotations

import json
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
    "run_timeout_s": 600,
    "max_output_chars": 200000,
    "cwd": "",
    "extra_env": {},
}

_READ_CHUNK = 65536

#: G1 (2026-12-26): ONE home for the two names a delegated turn's observability
#: is filed under — the event kind `record_delegated_turn` publishes, and the
#: stop reason a non-timeout harness failure is recorded with. The metric, the
#: event and the chat seam read these names, so they cannot drift.
EVENT_KIND = "agent.external_turn"
FAIL_STOP = "external_harness"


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
        "run_timeout_s": (ENV_PREFIX + "RUN_TIMEOUT", int),
        "max_output_chars": (ENV_PREFIX + "MAX_OUTPUT", int),
    }
    for key, (name, kind) in env.items():
        raw = os.environ.get(name)
        if raw is None or not str(raw).strip():
            continue
        try:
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


def driver_for(harness: str, c: dict | None = None) -> tuple[str, dict]:
    """The driver claiming ``harness`` by basename, or ``("", {})``.

    Iterated in file order, so a ``"*"`` catch-all must be declared LAST.
    """
    c = c or cfg()
    base = os.path.basename(str(harness or "").strip()).lower()
    if not base:
        return "", {}
    for name, drv in (c.get("drivers") or {}).items():
        if not isinstance(drv, dict):
            continue
        matches = [str(m).strip().lower() for m in (drv.get("match") or [])]
        if base in matches or "*" in matches:
            return str(name), drv
    return "", {}


def build_command(harness: str, prompt: str, model: str = "", cwd: str = "",
                  resume: str = "", c: dict | None = None) -> tuple[dict | None, str]:
    """The exact argv + stdin for ONE headless turn, or ``(None, reason)``.

    Pure: computes the command BEFORE anything is spawned, so an unknown harness
    is refused without a process ever starting. `resume` (an id from a previous
    turn) is inserted with the driver's own shape: a bare ``resume_flag``
    (``claude --resume <id>``) or a ``resume_subcommand`` placed right after the
    driver's first argv token (``codex exec resume <id> ...``).
    """
    c = c or cfg()
    name, drv = driver_for(harness, c)
    if not drv:
        return None, ("no driver for %r — add it under `drivers:` in config/harness.yaml"
                      % os.path.basename(str(harness or "").strip()))
    args = [str(a) for a in (drv.get("argv") or [])]
    rid = str(resume or "").strip()
    if rid:
        sub = str(drv.get("resume_subcommand") or "").strip()
        flag = str(drv.get("resume_flag") or "").strip()
        if sub:
            args = (args[:1] + [sub, rid] + args[1:]) if args else [sub, rid]
        elif flag:
            args += [flag, rid]
    oflag = drv.get("output_format_flag")
    if oflag and drv.get("output_format"):
        args += [str(oflag), str(drv["output_format"])]
    # A driver may PIN its own model (`model:` in config/harness.yaml); otherwise
    # the caller's model applies. The chat seam passes "" on purpose, so a
    # Longrun routing ref is never handed to a harness expecting its OWN model
    # names ("sonnet", "gpt-5-codex").
    eff_model = str(drv.get("model") or model or "")
    if eff_model and drv.get("model_flag"):
        args += [str(drv["model_flag"]), eff_model]
    run_cwd = str(cwd or c.get("cwd") or "").strip()
    if run_cwd and drv.get("add_dir_flag"):
        args += [str(drv["add_dir_flag"]), run_cwd]
    if drv.get("permission_flag") and drv.get("permission"):
        args += [str(drv["permission_flag"]), str(drv["permission"])]
    via = str(drv.get("prompt_via") or "stdin").strip().lower()
    stdin_text = ""
    if via == "argv":
        args.append(str(prompt))
    else:
        stdin_text = str(prompt)
    return {"argv": [str(harness)] + args, "stdin": stdin_text,
            "driver": name, "drv": drv, "cwd": run_cwd}, ""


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


def _extract_output(stdout: str, drv: dict) -> tuple[str, str]:
    """``(reply_text, session_id)`` from a driver's structured stdout.

    Two shapes are tolerated because the shipped CLIs differ:

      * ONE JSON object (``claude --output-format json``): the reply is
        ``reply_key`` ("result") and the conversation id is ``session_id_key``;
      * JSONL, one object per line (``codex --json``): the LAST object carrying
        the session-id key wins, and the longest ``reply_key`` string is taken as
        the reply.

    A driver that declares neither key, or output that does not parse, is
    returned UNCHANGED with an empty id — a PLAIN-TEXT harness keeps working.
    """
    text = str(stdout or "")
    sid_key = str(drv.get("session_id_key") or "").strip()
    reply_key = str(drv.get("reply_key") or "").strip()
    if not sid_key and not reply_key:
        return text, ""
    stripped = text.strip()
    if not stripped:
        return text, ""
    if stripped[0] == "{":
        try:
            obj = json.loads(stripped)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            sid = str(obj.get(sid_key) or "").strip() if sid_key else ""
            if reply_key and isinstance(obj.get(reply_key), str):
                return obj[reply_key], sid
            return text, sid
    reply, sid = "", ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] != "{":
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if sid_key and rec.get(sid_key):
            sid = str(rec[sid_key])
        if reply_key:
            val = rec.get(reply_key)
            if isinstance(val, str) and len(val) > len(reply):
                reply = val
    return (reply or text), sid


def run_turn(harness: str, prompt: str, model: str = "", cwd: str = "",
             resume: str = "", c: dict | None = None, on_delta=None) -> dict:
    """Spawn the external harness for ONE turn and capture its reply.

    Streams stdout to ``on_delta(text)`` as it arrives (so a long turn shows
    progress), enforces ``run_timeout_s`` and caps stdout at ``max_output_chars``.
    Never raises for a missing/quiet/failing harness — it returns an honest dict:
    ``{ok, driver, exit_code, stdout, raw_stdout, session_id, stderr, duration_ms,
    timeout, truncated}``. When the driver has a structured contract
    (``reply_key``), ``stdout`` is the extracted reply and the deltas are not
    streamed (raw JSON is not human-readable mid-turn).
    """
    c = c or cfg()
    hp = str(harness or "").strip()
    if not hp or not os.path.exists(hp):
        return {"ok": False, "error": "harness not found: %s" % (hp or "(empty)")}
    built, why = build_command(hp, prompt, model=model, cwd=cwd, resume=resume, c=c)
    if not built:
        return {"ok": False, "error": why}
    drv = built.get("drv") or {}
    stream = not str(drv.get("reply_key") or "").strip()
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
            if stream:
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
    raw = "".join(chunks)
    reply, session_id = _extract_output(raw, drv)
    return {
        "ok": proc.returncode == 0 and not timed_out,
        "driver": built["driver"], "exit_code": proc.returncode,
        "stdout": reply, "raw_stdout": raw, "session_id": session_id,
        "stderr": stderr,
        "duration_ms": int((time.time() - t0) * 1000),
        "timeout": timed_out, "truncated": truncated, "argv": built["argv"],
    }


def delegate_turn(sess: dict | None, message: str, model: str = "",
                  on_delta=None) -> dict | None:
    """Run ONE turn on the harness provider named by ``model``, or return ``None``.

    ``None`` means "not applicable — run the normal Longrun turn": ``model`` does
    not name a ``kind: harness`` provider. A dict means the EXTERNAL harness owns
    this turn (see ``run_turn``), carrying the harness's own ``session_id`` (to be
    stored as the session's ``harness_session`` so the next turn RESUMES it). An
    installed-missing binary or a basename with no driver is a returned dict with
    an ``error`` — never an exception. This is the single seam ``agent.chat_once``
    calls.
    """
    try:
        from longrun.model import providers as providers_mod
        provider = providers_mod.harness_provider(model)
    except Exception:  # noqa: BLE001 — no catalogue, no delegation: normal turn
        return None
    if not provider:
        return None
    name = str(provider.get("harness") or "").strip()
    try:
        from longrun.core.harness_attach import normalize_harness_path
        binary = normalize_harness_path(name)
    except Exception:  # noqa: BLE001 — a broken resolver must not break the turn
        binary = ""
    if not name or not binary or not os.path.exists(binary):
        return {"ok": False, "provider": provider.get("id"),
                "harness": name or provider.get("id"),
                "error": "harness not installed: %s" % (name or provider.get("id"))}
    c = cfg()
    resume = str((sess or {}).get("harness_session") or "").strip()
    out = run_turn(binary, message, model="", cwd=str((sess or {}).get("workspace") or ""),
                   resume=resume, c=c, on_delta=on_delta)
    out["provider"] = provider.get("id")
    out["harness"] = name
    out["harness_session"] = str(out.get("session_id") or "")
    return out


def record_delegated_turn(sess: dict | None, result: dict | None,
                          model: str = "") -> dict:
    """Record the OUTCOME of one delegated external-harness turn (G1).

    The delegated branch of ``agent.chat_once`` RETURNS before the in-process
    loop's ``runmetrics.start``, so before this call a harness-owned turn left
    NO metrics ledger row, NO ``agent.*`` event and NO classified failure — the
    external loop was a black box in the observability seam. This is the ONE
    place that closes the gap: it writes the metrics ledger row (``runmetrics``),
    publishes an ``agent.external_turn`` event, and classifies the failure into
    the 4 cause buckets + the engineering layer. It never raises — bookkeeping
    must never break a turn — and returns the classification it wrote.
    """
    r = result if isinstance(result, dict) else {}
    # A session-less call gets a UNIQUE key: a shared "external" fallback
    # would collide every unknown session into one overwritten ledger row.
    sid = str((sess or {}).get("id") or "").strip() or (
        "external-%d" % int(time.time() * 1000))
    ok = bool(r.get("ok"))
    err = str(r.get("error") or r.get("stderr") or "").strip()
    outcome = "done" if ok else "failed"
    stop_reason = None if ok else ("timeout" if r.get("timeout") else FAIL_STOP)
    code = r.get("exit_code")
    try:
        dur_ms = int(float(r.get("duration_ms") or 0))
    except (TypeError, ValueError):
        dur_ms = 0
    cause = layer = None
    try:
        from longrun.model import runmetrics as rm
        rec = rm.finish(sid, outcome=outcome, stop_reason=stop_reason,
                        model=model or None, error=(err or None), code=code,
                        duration_s=dur_ms / 1000.0)
        cause = rec.get("failure_cause")
        layer = rec.get("failure_layer")
    except Exception:  # noqa: BLE001 — a ledger write must never break a turn
        pass
    try:
        from longrun.core.events import publish
        publish(EVENT_KIND, session=sid, ok=ok, harness=r.get("harness"),
                provider=r.get("provider"), driver=r.get("driver"),
                exit_code=code, duration_ms=dur_ms,
                failure_cause=cause, failure_layer=layer)
    except Exception:  # noqa: BLE001 — an event publish must never break a turn
        pass
    return {"ok": ok, "outcome": outcome, "stop_reason": stop_reason,
            "failure_cause": cause, "failure_layer": layer}
