#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the agent-run loop records a scrubbed failover reason.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""3298707cc0dd — the agent-run loop records a scrubbed failover reason.

WHY (the measurement): the CHAT path (`server.stream_with_fallback`) was fixed on
2026-12-03 because "the operator's GLM 403 was invisible" — its `model.failover`
names the failure CLASS + HTTP status + disposition, `model.fallback` carries the
reason, and the provider's own message is kept with a secret scrubbed (pins
`be0eb8c2036e` A8–A14). The AGENT-RUN loop (`api_v02.agent_run_v2` — the path a
JOB, a SUBAGENT, `/api/agent/run`, ACP/MCP and the evals use) emitted
`model.failover {run, failed, next_model: None}` and `model.fallback {run,
from_model, to_model}` — NO reason anywhere, and an unscrubbed `str(err)` on
`model.retry`. So a run/job/subagent failover was undiagnosable (the same defect
the chat path had already fixed), and a provider body echoing the operator's key
could leak. This pin drives the REAL run loop with a stubbed router.

Deterministic: router stubbed (primary fails, fallback answers), no model, no
network, no server.
Run: python3 tests/acceptance/3298707cc0dd_the_agent_run_loop_records_a_scrubbed_failover_reason_on_model_failover_and_model_fallback_so_a_run_job_subagent_failover_is_as_diagnosable_as_the_chat_path.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-w4-failover-reason-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "ROLES_DIR", "DB",
           "COSTS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    val = os.path.join(TMP, _k.lower() + (".json" if _k.endswith("_FILE") else ""))
    if not _k.endswith("_FILE") and _k != "DB":
        os.makedirs(val, exist_ok=True)
    os.environ["LONGRUN_" + _k] = val
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A             # noqa: E402
from longrun.core import server as srv            # noqa: E402
from longrun.tools import registry                # noqa: E402

registry._external_tools = lambda: {}

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# A provider error whose BODY echoes the operator's key (the A14 case).
SECRET = "sk-or-v1-ZZZZdeadbeefZZZZ0123456789secretvalue"
os.environ["OPENROUTER_API_KEY"] = SECRET


class _BodyErr(Exception):
    code = 403

    def read(self):
        return ('{"error":{"message":"Key limit exceeded (total limit); key '
                + SECRET + '"}}').encode()


CALLS = []


def _fake_router(msgs, model, on_delta, *a, **kw):
    CALLS.append(model)
    if model == "m1":
        raise _BodyErr("forbidden")
    return ('{"thought":"x","action":"finish","summary":"done"}', "")


srv.router_stream = _fake_router
A._srv = lambda: srv

EVENTS = []


def _ev(kind, **d):
    EVENTS.append((kind, d))


out = A.agent_run_v2("w4 failover reason", max_steps=2, model="m1",
                     fallbacks=["m2"], session="s-w4", on_event=_ev)

fo = [d for k, d in EVENTS if k == "model.failover"]
fb = [d for k, d in EVENTS if k == "model.fallback"]

check("A1 the run fell over from the broken primary to the fallback",
      "m1" in CALLS and "m2" in CALLS, CALLS)
check("A2 a `model.failover` event was emitted", bool(fo), EVENTS[-8:])
check("A3 model.failover names the failure class + HTTP status + disposition",
      fo and "403" in str(fo[0].get("error") or "")
      and "fatal" in str(fo[0].get("error") or ""), fo)
check("A4 the provider's own actionable message is kept",
      fo and "Key limit exceeded" in str(fo[0].get("error") or ""), fo)
check("A5 a secret echoed in the body is scrubbed, the message kept",
      fo and SECRET not in str(fo[0].get("error") or "")
      and "[redacted-secret]" in str(fo[0].get("error") or ""), fo)
check("A6 model.failover names the NEXT model actually tried",
      fo and str(fo[0].get("next_model") or "") == "m2", fo)
check("A7 `model.fallback` carries the reason the primary was skipped",
      fb and "403" in str(fb[0].get("reason") or ""), fb)

# The same scrubbed label is the ONE implementation the chat path uses.
check("B1 the run path reuses the public `server.fail_reason` (no private reach)",
      callable(getattr(srv, "fail_reason", None))
      and getattr(srv, "fail_reason") is getattr(srv, "_fail_reason", None))
_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
            encoding="utf-8").read()
check("B2 the run loop calls srv.fail_reason (not a private name, not a raw str)",
      "srv.fail_reason(_e)" in _src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if all(RESULTS) else 1)
