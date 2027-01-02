#!/usr/bin/env python3
# REPIN-LOG 2027-01-02 sha256=254a490a010444316ad9a094693031dc6e4390d0361021b28c2f9f20361ec006 checks=8 justification: 0edeedd5334f: A5 calls the REAL router_stream, so the pin declares stubbed_network() (entered and closed); expectations unchanged
"""0edeedd5334f — chain exhaustion raises the REAL provider error, not the
last candidate's reachability probe.

Measured live 2026-12-20 00:31-00:32 CET (sessions resumed after the 00:28
restart, event store `model.failover`/`turn.failure`): OpenRouter answered
HTTP 403 "Key limit exceeded (total limit) $97.01 of $97.00 used" for
glm-5.3-flash, while DeepSeek — the chain's LAST candidate — never got a
request out: `router_stream`'s pre-flight probe (JAG-217) raised its
synthetic URLError first. `stream_with_fallback` raised the LAST
candidate's error, so every resumed turn died as `provider.unreachable`,
the agent loop classified THAT (transient -> 2 pointless retries) and the
operator message blamed the wrong provider; the actionable 403 sat buried
in the failover events.

The walk now remembers the last error that is NOT a probe failure (the
probe error is tagged `probe_unreachable` at its raise site in rllm) and
raises THAT when the chain exhausts; `failed_model` names its alias. If
every candidate only probe-failed, the probe error still surfaces.

  A1 real HTTP error first, probe failure last: the HTTP error is raised,
     failed_model names the HTTP candidate.
  A2 every candidate probe-fails: the probe error still surfaces.
  A3 probe failure first, real HTTP error last: the HTTP error is raised.
  A4 probe failure then a success: the success is returned (walk intact).
  A5 the real router_stream tags its probe failure `probe_unreachable`.
"""
import io
import os
import sys
import tempfile
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-mask-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S  # noqa: E402
from longrun.model import rllm  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def probe_err(url="https://probe.invalid/v1/chat/completions"):
    e = urllib.error.URLError("provider unreachable: %s" % url)
    e.probe_unreachable = True
    return e


def http_err(code, body):
    return urllib.error.HTTPError("https://provider.invalid/v1/chat/completions",
                                  code, "Forbidden", hdrs=None,
                                  fp=io.BytesIO(body.encode("utf-8")))


REPLIES = {}
CALLS = []


def stub(messages, alias, on_delta, timeout, usage, guard, cancel,
         no_reasoning=False, max_tokens=None, temperature=None, seed=None, tools=None):
    CALLS.append(alias)
    r = REPLIES.get(alias)
    if isinstance(r, Exception):
        raise r
    return r if r is not None else ("ok:" + alias, "")


# 2027-01-02 (autodebug 20270101-1508): the server-level chain is stubbed, but
# A5 below calls the REAL `rllm.router_stream` (its probe must tag the error),
# so the pin declares its double explicitly — LONGRUN_OFFLINE forbids a SOCKET,
# not a stub.
_stub_net = rllm.stubbed_network()
_stub_net.__enter__()

S.router_stream = stub
S.routing.model_chain = lambda role: ["m2"]
S.routing.order_candidates = lambda c: c


def run():
    CALLS.clear()
    try:
        out = S.stream_with_fallback([{"role": "user", "content": "x"}], "m1",
                                     "chat", lambda *a: None)
        return ("ok", out)
    except Exception as e:  # noqa: BLE001 — the raised error IS the subject
        return ("raise", e)


# A1: the incident shape — glm's real 403 first, DeepSeek's probe last.
REPLIES = {"m1": http_err(403, "Key limit exceeded (total limit)"),
           "m2": probe_err()}
kind, got = run()
check("A1 chain raises the real provider error, not the last probe",
      kind == "raise" and isinstance(got, urllib.error.HTTPError)
      and got.code == 403, "%s %r" % (kind, got))
check("A1 failed_model names the real error's alias",
      kind == "raise" and getattr(got, "failed_model", None) == "m1",
      getattr(got, "failed_model", None))

# A2: nothing but probes — the probe error is the only truth available.
REPLIES = {"m1": probe_err(), "m2": probe_err()}
kind, got = run()
check("A2 all-probe chain still raises the probe error",
      kind == "raise" and isinstance(got, urllib.error.URLError)
      and not isinstance(got, urllib.error.HTTPError), "%s %r" % (kind, got))

# A3: probe first, real error last — the real one wins either way.
REPLIES = {"m1": probe_err(), "m2": http_err(500, "boom")}
kind, got = run()
check("A3 real error after a probe failure is raised",
      kind == "raise" and isinstance(got, urllib.error.HTTPError)
      and got.code == 500
      and getattr(got, "failed_model", None) == "m2", "%s %r" % (kind, got))

# A4: probe failure then success — the walk is untouched.
REPLIES = {"m1": probe_err(), "m2": ("ANSWER", "")}
kind, got = run()
check("A4 probe failure still fails over to a success",
      kind == "ok" and got[0] == "ANSWER" and got[2] == "m2", "%s %r" % (kind, got))

# A5: the real raise site tags its probe failure.
rllm.chat_endpoint = lambda model: ("https://probe.invalid/v1/chat/completions",
                                    {}, "probe-model")
rllm._reachable = lambda url, timeout=None: False
try:
    rllm.router_stream([{"role": "user", "content": "x"}], "probe:model",
                       lambda *a: None, timeout=5)
    check("A5 router_stream probe failure is tagged", False, "no error raised")
except urllib.error.URLError as e:
    check("A5 router_stream probe failure is tagged",
          getattr(e, "probe_unreachable", False) is True, str(e)[:80])

# 0edeedd5334f closes the declared double (A1-A5 above ran inside it).
_stub_net.__exit__(None, None, None)
print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
