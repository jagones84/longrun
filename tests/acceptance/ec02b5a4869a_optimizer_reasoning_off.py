#!/usr/bin/env python3
"""ec02b5a4869a — IR-10: the optimizer asks the model to STOP reasoning so it returns its JSON.

Topic: the integration audit's live finding — recent optimizer runs ended
`"model call failed: the reply was cut at the token limit (finish_reason=length, no
content)"`. A reasoning model handed the huge registry prompt spends the whole budget
thinking and returns empty; raising the budget was measured not to help (round 77:
1024 then 8192, both empty). The fix asks the provider to disable thinking through the
harness's ONE reasoning authority (`rllm.reasoning_fields`), and retries once without
the hint if the provider refuses it.

What this pins (all against a FAKE provider — no network, no model):
  A  a successful call carries a reasoning-disable hint and returns the content;
  B  max_tokens is present and > the old 1024;
  C  a provider that refuses the hint (400 naming reasoning) is retried WITHOUT it;
  D  an empty reply cut at the length limit is still reported as such (diagnostic kept).

Deterministic: `urllib.request.urlopen` and `providers.endpoint` are stubbed.
Run: python3 tests/acceptance/ec02b5a4869a_optimizer_reasoning_off.py
"""
import io
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1340-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_OPTIMIZER"] = "0"
for d in ("cfg", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


from longrun.evolve import optimizer as opt          # noqa: E402
from longrun.model import providers as prov_mod     # noqa: E402

MODEL = "deepseek/deepseek-chat"
_orig_endpoint = prov_mod.endpoint
_orig_urlopen = urllib.request.urlopen
prov_mod.endpoint = lambda m: ("http://fake.local/v1/chat", {}, MODEL)


class _Resp:
    def __init__(self, obj):
        self._b = json.dumps(obj).encode("utf-8")

    def read(self, *a):
        return self._b


def _ok(content, finish="stop"):
    return _Resp({"choices": [{"message": {"content": content}, "finish_reason": finish}]})


def _has_off_hint(body):
    if body.get("reasoning") == {"enabled": False}:
        return True
    if isinstance(body.get("thinking"), dict) and body["thinking"].get("type") == "disabled":
        return True
    if body.get("reasoning_effort") == "none":
        return True
    kw = body.get("chat_template_kwargs") or {}
    return isinstance(kw, dict) and kw.get("enable_thinking") is False


def _has_any_reasoning_key(body):
    return any(k in body for k in ("reasoning", "thinking", "reasoning_effort", "chat_template_kwargs"))


try:
    # ── A + B · a success carries the disable hint and a real budget ─────────
    seen = []

    def fake_ok(req, timeout=30):
        seen.append(json.loads(req.data.decode()))
        return _ok('{"skip": true}')

    urllib.request.urlopen = fake_ok
    out = opt._call_model("PROMPT", model=MODEL)
    check("A1 the reply content is returned", out == '{"skip": true}', out)
    check("A2 the request asked the provider to stop reasoning",
          bool(seen) and _has_off_hint(seen[-1]), seen[-1] if seen else None)
    check("A3 max_tokens is present and > 1024",
          bool(seen) and isinstance(seen[-1].get("max_tokens"), int) and seen[-1]["max_tokens"] > 1024,
          seen[-1].get("max_tokens") if seen else None)
    check("A4 stream is off and temperature is set",
          bool(seen) and seen[-1].get("stream") is False and "temperature" in seen[-1],
          seen[-1] if seen else None)

    # ── C · a provider that refuses the hint is retried WITHOUT it ───────────
    calls = []

    def fake_reject(req, timeout=30):
        body = json.loads(req.data.decode())
        calls.append(body)
        if len(calls) == 1:
            raise urllib.error.HTTPError("http://fake.local/v1/chat", 400,
                                         "Bad Request", {},
                                         io.BytesIO(b"Reasoning is not supported on this model"))
        return _ok('{"skip": true}')

    urllib.request.urlopen = fake_reject
    out = opt._call_model("PROMPT", model=MODEL)
    check("C1 the call succeeds after the retry", out == '{"skip": true}', out)
    check("C2 the first attempt carried the disable hint",
          len(calls) >= 1 and _has_off_hint(calls[0]), calls[:1])
    check("C3 the retry dropped every reasoning field",
          len(calls) == 2 and not _has_any_reasoning_key(calls[1]), calls[1:])

    # ── D · an empty reply cut at the limit is still named ───────────────────
    def fake_len(req, timeout=30):
        return _ok("", finish="length")

    urllib.request.urlopen = fake_len
    out = opt._call_model("PROMPT", model=MODEL)
    check("D1 an empty length-cut reply returns None", out is None, out)
    check("D2 its cause names the token limit",
          "token limit" in (opt._LAST_CALL_ERROR or ""), opt._LAST_CALL_ERROR)
finally:
    urllib.request.urlopen = _orig_urlopen
    prov_mod.endpoint = _orig_endpoint

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
