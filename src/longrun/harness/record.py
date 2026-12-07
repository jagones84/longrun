#!/usr/bin/env python3
"""H2-1 — evidence assembled from session cards and current workspace files.

A harness edit is only comparable if a third party can see WHAT the base run did:
the goal, the model, every tool call with its outcome, the files it produced, and
the harness it ran under. Today Longrun keeps the two halves apart — the run
manifest holds digests only (`util/tracing.py:85-112`) and the transcript holds
the `tool_cards` — and nothing ties them together.

This module builds that artifact from already-persisted data. Cards are a session
aggregate, not bound to an individual run. Deliverables, skills and hooks are read
at build time, not immutable historical evidence. A requested run manifest adds
its stored fields only; it does not establish a matched run.
No hook in the agent loop, no model call, no write to the workspace.

Secrets: tool arguments are **digested**, never copied. The record keeps
`args_keys` (top-level key names), `args_digest` (sha256 of the canonical JSON)
and `args_len`, so two runs can be compared without a bearer token or a file body
ever landing in `data/harness/`.

Reference: `research/papers/harness2/harness2_2610.14224.txt:276-297` (the
Propose step is conditioned on the reference execution, not on a score).
"""
import hashlib
import json
import os

from longrun.memory import skills as skills_mod
from longrun.tools import hooks as hooks_mod
from longrun.util import fswrite
from longrun.util import paths
from longrun.util import skills_miner
from longrun.util import tracing

SCHEMA = 1
GOAL_MAX = 400
ERROR_MAX = 200
MAX_DELIVERABLES = 50
WRITE_TOOLS = ("fs.write", "fs.edit", "fs.append", "fs.replace", "patch")
_HARNESS_TAG = "[harness]"


# ------------------------------------------------------------------ paths ---
def _safe_name(value):
    """Filesystem-safe token for a run id (same policy as `tracing`)."""
    return "".join(c for c in str(value or "") if c.isalnum() or c in "-_.") or "run"


def dir_path():
    """The harness data dir (`LONGRUN_HARNESS_DIR` -> `<DATA_DIR>/harness`)."""
    return os.path.abspath(os.path.expanduser(
        os.environ.get("LONGRUN_HARNESS_DIR") or os.path.join(paths.DATA_DIR, "harness")))


def path_for(run_id):
    """Absolute path of one record artifact."""
    return os.path.join(dir_path(), "runs", _safe_name(run_id) + ".json")


# ------------------------------------------------------------------ utils ---
def _canonical(obj):
    """Canonical JSON text (sorted keys, no whitespace) — the digest input."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(obj):
    """sha256 of the canonical form of `obj` (str, dict, list or None)."""
    return hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()


def _parse_args(raw):
    """Tool args as a dict: they are a JSON string on the card, a dict sometimes."""
    if isinstance(raw, dict):
        return raw
    try:
        got = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _inside(path, workspace):
    """True when `path` resolves inside `workspace` (no prefix trap, no symlink)."""
    if not workspace:
        return True
    try:
        root = os.path.realpath(workspace)
        got = os.path.realpath(path)
    except (OSError, ValueError):
        return False
    return got == root or got.startswith(root + os.sep)


def _abs(path, workspace):
    """Resolve a tool-supplied path against the workspace (fs tools do the same)."""
    if not path:
        return ""
    p = os.path.expanduser(str(path))
    if not os.path.isabs(p) and workspace:
        p = os.path.join(workspace, p)
    return os.path.normpath(p)


def artifact_identity(path, workspace):
    """Workspace-relative identity; never rebase an artifact outside the root."""
    resolved = _abs(path, workspace)
    if workspace and _inside(resolved, workspace):
        resolved = os.path.relpath(os.path.realpath(resolved), os.path.realpath(workspace))
    return resolved.replace(os.sep, "/")


def _goal(session):
    """The task text: the first real user turn, not a harness inject."""
    for msg in session.get("messages") or []:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        if msg.get("internal"):
            continue
        text = str(msg.get("content") or "").strip()
        if not text or text.startswith(_HARNESS_TAG):
            continue
        return text
    return ""


# --------------------------------------------------------------- harness ----
def _hooks_digest(reload=True):
    """Digest of the EFFECTIVE hook list (overlay wins, never the raw file).

    A file digest would miss the WebUI overlay (`tools/hooks.py:31-36`), the same
    trap that makes a `config/*.yaml` edit dead at runtime.
    """
    try:
        got = hooks_mod.load(reload=reload) or []
    except Exception:  # noqa: BLE001 — a broken hook file is data, not a crash
        got = []
    return {"count": len(got), "sha256": _digest(got)}


def _skills_digest():
    """Digest of the skills the PROMPT actually sees (canonical view).

    Walking `SKILLS_DIR` alone missed the Matrix runtime skills and counted a
    shadowed duplicate as a second, different skill. The loader's canonical list
    is the only view that matches what the model receives.
    """
    rows = []
    try:
        rows = sorted([[s.get("name"), s.get("digest")]
                       for s in skills_mod.list_skills() if s.get("digest")])
    except Exception:  # noqa: BLE001 — a broken store is data, not a crash
        rows = []
    return {"count": len(rows), "sha256": _digest(rows)}


def _harness(run_id=None):
    """Stored manifest fields plus explicitly live skills/hooks and fallbacks."""
    manifest = tracing.read_manifest(run_id) if run_id else None
    manifest = manifest if isinstance(manifest, dict) else {}
    sources = {name: "manifest" if name in manifest else "live"
               for name in ("revision", "config", "overlay")}
    sources.update({"prompt": "manifest" if "prompt" in manifest else "unknown",
                    "skills": "live", "hooks": "live"})
    out = {
        "source": "mixed" if manifest else "live",
        "sources": sources,
        "revision": manifest["revision"] if "revision" in manifest else tracing.git_revision(),
        "config": manifest["config"] if "config" in manifest else tracing.config_digests(),
        "overlay": manifest["overlay"] if "overlay" in manifest else tracing.file_digest(
            os.path.join(paths.DATA_DIR, "tools.overlay.yaml")),
        "prompt": manifest.get("prompt"),
        "skills": _skills_digest(),
        "hooks": _hooks_digest(reload=False),
    }
    return out


# ----------------------------------------------------------------- steps ----
def _steps(cards):
    """One entry per executed tool call, in execution order."""
    out = []
    for i, card in enumerate(cards or [], start=1):
        if not isinstance(card, dict):
            continue
        args = _parse_args(card.get("args"))
        out.append({
            "n": i,
            "tool": str(card.get("tool") or ""),
            "node": card.get("node"),
            "ts": card.get("ts"),
            "ok": card.get("ok") if isinstance(card.get("ok"), bool) else None,
            "exit_code": card.get("exit_code"),
            # Round 49: a failed card's text can sit in `result` (partial stdout /
            # shell stderr) while `error` is empty; without the fallback those
            # steps reached the register as `(no error text)`.
            # Round 53: the fallback is the SHARED `failure_text`, not the raw
            # `result` — the first line a program prints is usually output
            # (`dill 0.4.1`), not the failure, and the recorder must class a call
            # exactly as its session card does (12 of 18 `shell.exec · tool-error`
            # classes were such singleton output heads).
            # Round 90: `failure_text` names a FAILURE. Applied to a successful
            # card it returns its first output line, so the record said
            # `ok: true` with `error: "candidate inspection completed"` — a
            # successful step carried a fake error (b935d6ac529a's `success` case).
            "error": ("" if card.get("ok") is True
                      else str(skills_miner.failure_text(card))[:ERROR_MAX]),
            "backend": card.get("backend") or "",
            "args_keys": sorted(args.keys()),
            "args_len": len(_canonical(args)),
            "args_digest": _digest(args),
            "obs_chars": len(str(card.get("result") or "")),
        })
    return out


def _written(cards, workspace):
    """Workspace files a WRITE tool touched, deduped and sorted."""
    seen = set()
    for card in cards or []:
        if not isinstance(card, dict) or str(card.get("tool") or "") not in WRITE_TOOLS:
            continue
        if card.get("ok") is not True:
            continue
        args = _parse_args(card.get("args"))
        path = _abs(args.get("path") or args.get("file"), workspace)
        if path and _inside(path, workspace):
            seen.add(path)
    return sorted(seen)


def _deliverables(files, workspace):
    """Existing produced files, with workspace-relative identity and live digest."""
    out = []
    for path in files[:MAX_DELIVERABLES]:
        try:
            if not os.path.isfile(path):
                continue
            out.append({"path": artifact_identity(path, workspace), "bytes": os.path.getsize(path),
                        "sha256": tracing.file_digest(path)})
        except OSError:
            continue
    return out


def _usage(session_id, run_id):
    """Tokens AND priced cost of one run, from the two ledgers that own them.

    `runmetrics` is keyed by SESSION (`agent.py` starts it with `sess["id"]`), so
    a run-bound build used to ask for the run id and get None. It is asked by
    session here, with the run id only as a first try for older callers.
    The money/cache half comes from the per-call cost ledger, filtered by the
    `run` tag every chat call already carries (`costs.for_run`) — one truth,
    no second pricing path.
    """
    tokens = None
    try:
        from longrun.model import runmetrics
        got = (runmetrics.get(run_id) if run_id else None) \
            or runmetrics.get(session_id) or {}
        val = got.get("tokens")
        tokens = int(val) if isinstance(val, (int, float)) else None
    except Exception:  # noqa: BLE001 — metrics are optional
        tokens = None
    money = {"usd": None, "cached": None, "cache_write": None, "calls": None}
    try:
        from longrun.model import costs
        spent = costs.for_run(session_id, run_id) if session_id else {}
        if spent.get("calls"):
            money = {"usd": spent.get("usd"), "cached": spent.get("cached"),
                     "cache_write": spent.get("cache_write"), "calls": spent.get("calls")}
    except Exception:  # noqa: BLE001 — a record must never fail on cost
        pass
    return {"tokens": tokens, **money}


# ------------------------------------------------------------------ build ---
def build(session_id, run_id=None, session=None):
    """A session aggregate with optional manifest fields, never a bound run.

    Args:
        session_id: the session whose transcript holds the tool cards.
        run_id: when given, its manifest supplies revision/config/prompt digests.
        session: an already-loaded session dict (tests, callers holding one).
    Returns:
        {schema, run_id, session_id, goal, ts, model, workspace, harness,
         budget, steps, files_touched, deliverables}
    """
    from longrun.memory import stores
    sess = session if isinstance(session, dict) else (stores.load_session(session_id) or {})
    key = run_id or session_id
    return _assemble(key, session_id, _goal(sess), sess.get("created"),
                     sess.get("model"), sess.get("workspace"),
                     sess.get("tool_cards") or [], _harness(run_id),
                     _usage(session_id, run_id))


def _assemble(run_id, session_id, goal, created, model, workspace, cards, harness, usage):
    """The one record shape both entry points return (one truth, two sources)."""
    workspace = str(workspace or "")
    steps = _steps(cards)
    files = _written(cards, workspace)
    stamps = [s["ts"] for s in steps if isinstance(s.get("ts"), (int, float))]
    span = round(max(stamps) - min(stamps), 3) if len(stamps) >= 2 else 0.0
    usage = usage or {}
    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "session_id": session_id,
        "goal": str(goal or ""),
        "goal_display": str(goal or "")[:GOAL_MAX],
        "ts": round(float(created or 0.0), 3),
        "model": str(model or ""),
        "workspace": workspace,
        "evidence": {"scope": "session_aggregate", "run_binding": "unverified",
                     "steps_source": "session_tool_cards",
                     "goal_source": "first_user_message", "model_source": "session_current",
                     "deliverables_source": "live_workspace"},
        "harness": harness,
        "budget": {"steps": len(steps), "seconds": span,
                   "tokens": usage.get("tokens"),
                   "usd": usage.get("usd"),
                   "cached": usage.get("cached"),
                   "cache_write": usage.get("cache_write"),
                   "calls": usage.get("calls")},
        "steps": steps,
        "files_touched": files,
        "deliverables": _deliverables(files, workspace),
    }


def save(rec):
    """Write one record atomically; returns its path, or None on failure."""
    if not isinstance(rec, dict):
        return None
    path = path_for(rec.get("run_id"))
    try:
        fswrite.write_json(path, rec)
        return path
    except Exception:  # noqa: BLE001 — an artifact is never worth a broken run
        return None


def load(run_id):
    """The stored record, or None when absent/corrupt."""
    try:
        with open(path_for(run_id), "r", encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else None
    except Exception:  # noqa: BLE001
        return None
