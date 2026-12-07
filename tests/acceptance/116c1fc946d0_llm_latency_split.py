#!/usr/bin/env python3
"""116c1fc946d0 (AISHC-6) — the LLM latency SPLIT: TTFT (prefill) vs decode rate.

Total latency says WHERE the time is not: a slow turn is either a long prompt
(prefill = the wait before the first output token) or a slow answer (decode).
llama.cpp reports both in the response `usage.timings` — `prompt_ms` (prefill),
`predicted_ms` (decode) and `predicted_per_second` (the decode rate). Longrun
already read `usage.timings.cache_n`, so the numbers were reaching the harness but
were never kept; the Cost panel only showed the total.

This pins `model/costs.timings_split` (pure, provider-shape aware) and its wiring:
`record()` stores the split on the SAME row as `latency_ms`, and `summary()`
aggregates it as a p50. A provider that reports no timings (the OpenAI-compatible
shape) contributes nothing — never a fake split.

Deterministic, no live model, no network, no server.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1531-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "data", "costs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server              # noqa: E402,F401 — breaks the import cycle
from longrun.model import costs              # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# A real llama.cpp `timings` block (captured from this host's router).
LLAMA = {"prompt_n": 16, "prompt_ms": 380.709, "prompt_per_token_ms": 23.79,
         "predicted_n": 20, "predicted_ms": 526.617, "predicted_per_second": 37.978,
         "cache_n": 0}

# 1. the pure split.
s = costs.timings_split({"timings": LLAMA})
check("1a prompt_ms becomes ttft_ms (the prefill / time to first token)",
      s.get("ttft_ms") == 380.709, s)
check("1b predicted_ms becomes decode_ms", s.get("decode_ms") == 526.617, s)
check("1c predicted_per_second becomes tokens_per_sec",
      s.get("tokens_per_sec") == 37.978, s)

# 2. no provider timings -> no split invented.
check("2a an empty usage has no split", costs.timings_split({}) == {})
check("2b a usage without timings has no split",
      costs.timings_split({"prompt_tokens": 10, "completion_tokens": 5}) == {})
check("2c a non-dict timings is ignored", costs.timings_split({"timings": "n/a"}) == {})

# 3. a PARTIAL block keeps only the fields the provider actually sent.
part = costs.timings_split({"timings": {"prompt_ms": 30.097}})
check("3a only prompt_ms present -> only ttft_ms", part == {"ttft_ms": 30.097}, part)

# 4. `record` rides the split on the SAME row as latency_ms.
row = costs.record("S1", "m", {"prompt_tokens": 16, "completion_tokens": 20,
                               "timings": LLAMA}, latency_ms=910)
check("4a the row carries ttft_ms", row.get("ttft_ms") == 380.709, row.get("ttft_ms"))
check("4b the row carries decode_ms", row.get("decode_ms") == 526.617, row.get("decode_ms"))
check("4c the row carries tokens_per_sec", row.get("tokens_per_sec") == 37.978,
      row.get("tokens_per_sec"))
check("4d the total latency_ms is untouched", row.get("latency_ms") == 910, row.get("latency_ms"))

# 5. a provider WITHOUT timings adds no split keys (no fake).
plain = costs.record("S2", "m", {"prompt_tokens": 5, "completion_tokens": 3}, latency_ms=120)
check("5a a timings-less row has no ttft_ms", "ttft_ms" not in plain, sorted(plain))
check("5b a timings-less row has no tokens_per_sec", "tokens_per_sec" not in plain)

# 6. the summary aggregates the split as a p50, over the rows that reported it.
sm = costs.summary("S1")
check("6a summary exposes ttft_ms_p50", sm.get("ttft_ms_p50") == 380.709, sm.get("ttft_ms_p50"))
check("6b summary exposes decode_ms_p50", sm.get("decode_ms_p50") == 526.617, sm.get("decode_ms_p50"))
check("6c summary exposes tokens_per_sec_p50", sm.get("tokens_per_sec_p50") == 37.978,
      sm.get("tokens_per_sec_p50"))
check("6d the split does not touch the token totals", sm.get("tokens_in") == 16, sm.get("tokens_in"))

# 7. a session whose calls all lack timings reports None, never a fake 0.
sm2 = costs.summary("S2")
check("7a no timings anywhere -> ttft_ms_p50 is None", sm2.get("ttft_ms_p50") is None,
      sm2.get("ttft_ms_p50"))
check("7b no timings anywhere -> tokens_per_sec_p50 is None",
      sm2.get("tokens_per_sec_p50") is None)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
