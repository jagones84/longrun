#!/usr/bin/env python3
"""Frozen-experiment executors and the external-harness delegate — gated.

Nine modules implement the recursive harness experiment: record -> propose
(editors) -> probe (runner/whole/snapshot/gateway/unixshim) -> contrast ->
compose. A tenth, `external`, is a different shape: it delegates ONE chat turn
to an already installed external harness binary (`claude -p`, `codex exec`) and
streams its stdout back — see `external.py`, `config/harness.yaml` and
`HARNESS_PATH.md`. All of them EXECUTE a real run, spend tokens and spawn a
child process, which is why they are separated from `harness.checks/`.

The nine experiment modules are gated: no chat turn, agent tool or WebUI action
can start them — the only entry point is `POST /api/harness/cycle` with
`dry_run=false`, and `cycle.run` refuses before reaching them unless
`whole.readiness()` is satisfied (POSIX non-root, pinned sha256 image present,
fixed model, loopback gateway, docker reachable, `LONGRUN_HARNESS_ENABLED=1`).
`external` is the exception, and it is still gated: the chat seam runs it only
when the driver table sets `delegate: true`, and `POST
/api/sessions/<id>/harness/run` sets that for one call. The acceptance tests
exercise this package by injecting a fake runner/editor call, which bypasses
that readiness gate.
"""
