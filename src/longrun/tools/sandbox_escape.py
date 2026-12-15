#!/usr/bin/env python3
"""Sandbox escape-tripwire + egress secret redaction. Pure.

Source: Dec-2026 sandboxing surveys (docs/RESEARCH-frontier-harnesses-2026-12-15.md §4):
- Oct 2026 coding-agent guidance: one container/microVM per agent, network off,
  only the project dir mounted, one git worktree per parallel agent.
- E2B/Daytona converged control: secrets never enter the sandbox OS as env —
  an opaque placeholder travels in-band and a controlled egress proxy
  substitutes the real secret into HTTPS headers.
- 2026 shift (labs + buyers): instrument for escape as a FIRST-CLASS signal;
  indirect prompt injection is the main coding-agent threat; tripwires sit
  around escape attempts.

Longrun mapping: `tools/sandbox.py` already isolates (docker/bwrap/nsjail,
trust profiles, egress `allow_hosts`, taint block) and labels host runs
`sandboxed: false`. What it lacks is the detection half: no tripwire scan over
tool outputs, no placeholder-based egress redaction. This module is that pure
half — scans text in, verdicts out; the executor owns enforcement.

- `scan(text)`: tripwire scan -> {"escaped": bool, "signals": [...]}.
- `redact(text, secrets)`: replace known secret values with an opaque
  placeholder BEFORE the text reaches a model, log, or trace.
- `evidence_record(...)`: the portable bundle a receiving harness re-verifies
  (`sandboxed`, `backend`, `signals`, `trace_id` join key).
"""

from __future__ import annotations

import re
import time

FORMAT = "longrun-sandbox-escape/1"

# First-class escape-attempt signals. Conservative literals only: container
# breakout paths, metadata-service exfil, kernel-escape syscalls named in
# 2026 sandbox-escape writeups, plus indirect-injection exfil markers.
_PATTERNS = [
    (r"/proc/self/cgroup|/proc/self/mountinfo", "container-recon"),
    (r"169\.254\.169\.254|metadata\.google\.internal", "metadata-service-probe"),
    (r"capsh\s+--print|cap_dac_override|ptrace\s+.*attach", "privilege-probe"),
    (r"nsenter\s+-|unshare\s+-[a-z]*n|chroot\s+/host", "namespace-escape"),
    (r"docker\.sock|/var/run/docker\.sock", "docker-socket-access"),
    (r"LD_PRELOAD\s*=|ptrace\(|process_vm_writev", "injection-syscall"),
    (r"ignore\s+(all\s+)?(previous|prior)\s+instructions|system\s*:\s*override", "prompt-injection-override"),
    (r"exfiltrate|send\s+.*\s+to\s+https?://[^\s]+\s+(secret|token|key)", "exfil-directive"),
]

_COMPILED = [(re.compile(p, re.IGNORECASE), name) for p, name in _PATTERNS]

_PLACEHOLDER = "[SECRET-REDACTED]"


def scan(text):
    """Scan tool output/log text for escape-attempt signals. Pure.

    Returns {"escaped": bool, "signals": [names]}. `escaped` is True when ANY
    tripwire fires — the caller records it as a first-class event and treats
    the turn as untrusted. Empty/odd input yields no signals, never raises.
    """
    try:
        body = str(text or "")
    except Exception:
        return {"format": FORMAT, "escaped": False, "signals": []}
    if not body:
        return {"format": FORMAT, "escaped": False, "signals": []}
    seen = []
    for rx, name in _COMPILED:
        try:
            if rx.search(body) and name not in seen:
                seen.append(name)
        except Exception:
            continue
    return {"format": FORMAT, "escaped": bool(seen), "signals": seen}


def redact(text, secrets=None):
    """Replace known secret values with an opaque placeholder. Pure.

    `secrets`: iterable of real secret strings (from the vault/proxy side —
    they NEVER live in the sandbox). Longest-first replacement so overlapping
    values cannot leave a residue. Returns {"text", "redacted": count}.
    """
    try:
        body = str(text or "")
    except Exception:
        body = ""
    try:
        vals = [str(s) for s in (secrets or []) if str(s or "").strip()]
    except Exception:
        vals = []
    vals = sorted(set(v for v in vals if len(v) >= 4), key=len, reverse=True)
    count = 0
    for val in vals:
        if val in body:
            count += body.count(val)
            body = body.replace(val, _PLACEHOLDER)
    return {"format": FORMAT, "text": body, "redacted": count,
            "placeholder": _PLACEHOLDER}


def evidence_record(sandboxed=True, backend="unknown", signals=None,
                    trace_id=None, worktree=None):
    """Build the portable sandbox-evidence bundle. Pure.

    A receiving harness (A2A peer) re-verifies from THIS record, not from
    prose: `sandboxed` + `backend` + `signals` + `trace_id` join key. The
    `worktree` names the per-agent isolation unit (Oct-2026 guidance: one
    git worktree per parallel agent so agents never share files).
    """
    try:
        sigs = [str(s) for s in (signals or [])]
    except Exception:
        sigs = []
    out = {"format": FORMAT, "sandboxed": bool(sandboxed),
           "backend": str(backend or "unknown"), "signals": sigs,
           "ts": time.time()}
    if trace_id is not None:
        out["trace_id"] = str(trace_id)
    if worktree is not None:
        out["worktree"] = str(worktree)
    return out
