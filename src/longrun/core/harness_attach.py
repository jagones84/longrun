#!/usr/bin/env python3
"""Resolve + probe an installed agent harness binary — the ONE name→path place.

Metaharness "paperclip": a third party is not a model, it is a whole agent
HARNESS (Claude Code, Codex CLI, OpenClaw, Hermes, Trae, Longrun itself...)
installed on this machine. Such a harness is now offered as a `kind: harness`
PROVIDER (config/providers.yaml): the operator picks it as the session's model
and that session's turns run ON the binary (owner:
harness/execution/external.py). A harness provider names its binary by NAME
(`claude`, `codex`) — never a host path, never a secret — and this module is
what turns that name into an absolute executable plus a working/dead verdict.

stdlib only, never raises, never reads secrets. It resolves a name or path to
an absolute one, checks it exists, and for an executable binary runs a
harmless `--version` (then `--help`) to record working vs dead. It never
spends tokens and never prints an environment file.
"""

import os
import shutil
import subprocess

# Longest a resolved harness path may be. The probe refuses anything longer, so
# a path the store cannot keep whole is never labelled working.
MAX_PATH_CHARS = 512
# A probe must never hang the CLI: version/help answer in well under this.
PROBE_TIMEOUT_SEC = 5.0


def normalize_harness_path(raw):
    """Resolve `raw` (a bare name or a path) to an absolute path, or "".

    A bare name (`claude`) resolves through PATH so the operator can type the
    binary name instead of its symlink. A path is made absolute from the
    caller's cwd. Empty/blank input normalises to "" (means: detached).
    Never raises.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        if not os.path.isabs(text) and os.sep not in text and shutil.which(text):
            return os.path.abspath(shutil.which(text))
        return os.path.abspath(os.path.expanduser(text))
    except Exception:  # noqa: BLE001 — normalisation must never break a caller
        return ""


def _run_probe(path, argv, timeout):
    """Run one harmless probe argv; return (exit_code, first_output_line)."""
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=float(timeout or 0) or PROBE_TIMEOUT_SEC,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, ""
    out = (proc.stdout or proc.stderr or "").strip()
    first = out.splitlines()[0][:200] if out else ""
    return proc.returncode, first


def probe_harness(raw, timeout=PROBE_TIMEOUT_SEC):
    """Validate (and harmlessly probe) a harness path. Never raises.

    Returns ``{"harness_path", "kind", "status", "version", "probe"}``:

    * `status` — `working` (exists + probe exit 0), `dead` (missing / not
      executable / probe failed), `unknown` (exists but the probe could not
      classify it — still attachable, the label says so honestly).
    * `kind` — `binary`, `directory` (a checkout), or `missing`.
    * `probe` — the exact harmless argv that was run, or "" when it was not
      run (directory / missing).
    """
    path = normalize_harness_path(raw)
    base = {"harness_path": path, "kind": "missing", "status": "dead",
            "version": None, "probe": "", "reason": ""}
    if not path:
        base["reason"] = "empty path"
        return base
    # eab7b685a001 (C-002): a 586-char existing dir probed `working` here
    # while the store truncated to [:512] — a persisted nonexistent path
    # wearing a working label. Anything the store cannot keep whole is
    # refused HERE (dead + reason), so both surfaces attach and forge/cli
    # refuse it, and probe and store can never disagree again.
    if len(path) > MAX_PATH_CHARS:
        if os.path.isdir(path):
            base["kind"] = "directory"
        elif os.path.exists(path):
            base["kind"] = "binary"
        base["reason"] = "over %d cap" % MAX_PATH_CHARS
        return base
    if not os.path.exists(path):
        return base
    if os.path.isdir(path):
        base.update(kind="directory", status="working")
        return base
    if not os.access(path, os.X_OK):
        base.update(kind="binary", status="dead")
        return base
    for flag in ("--version", "--help"):
        code, first = _run_probe(path, [path, flag], timeout)
        if code == 0:
            base.update(kind="binary", status="working", probe=flag,
                        version=first or None)
            return base
        if first and "usage:" in first.lower():
            # `--help` answered with usage text: the binary runs, its
            # argv shape just differs from the probe's expectation.
            base.update(kind="binary", status="working", probe=flag,
                        version=first or None)
            return base
    base.update(kind="binary", status="unknown")
    return base
