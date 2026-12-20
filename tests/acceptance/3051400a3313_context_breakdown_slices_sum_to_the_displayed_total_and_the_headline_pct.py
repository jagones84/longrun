#!/usr/bin/env python3
"""3051400a3313 — context breakdown slices sum to the displayed total + headline pct

WHY: the operator's screenshot (2026-12-20) — the Context inspector showed a
headline `context 10.7%`, a meter total from the LAST model call, a donut
centre from the slice sum, and a cache % on a third base (of used), all
unlabelled. When the transcript had moved after the last call, the meter's
`used_tokens` and the breakdown's slice sum were DIFFERENT numbers on one
screen and the parts visibly did not add up to the total.

The rule locked here (single source: `httpapi.context_items` + the WebUI
renderer in 11-context-costs.js):
  * sum(breakdown.tokens) == tokens_total, ALWAYS — in both directions of
    meter disagreement (overhead absorbs a larger meter count; a larger
    estimator sum stands as the total, never a silent excess);
  * the headline `pct` is tokens_total / window — the same numerator the
    slices sum to, so slice pcts add up to the headline;
  * the WebUI displays tokens_total as THE used number, labels the context
    share "of window" and the cache share "of used", and the inspector's
    big % is the same one-decimal pct.

Deterministic, no live server, no network.
Run: python3 tests/acceptance/3051400a3313_context_breakdown_slices_sum_to_the_displayed_total_and_the_headline_pct.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-ctxsum-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi  # noqa: E402
from longrun.core import server as S  # noqa: E402
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}

os.makedirs(S.SESSIONS_DIR, exist_ok=True)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


sid = "ctxsum1"
S.save_session({"id": sid, "title": sid, "messages": [
    {"role": "user", "content": "hi " + "U" * 4000},
    {"role": "assistant", "content": '{"tool":"shell.exec","args":{"command":"ls"}}'},
    {"role": "user", "content": "Observation for tool shell.exec:\n" + "S" * 8000},
    {"role": "assistant", "content": "done " + "A" * 2000},
]})

_real_usage = httpapi.context_usage


def _run_case(label, fake_used):
    def _fake(session_id, sections=None, transcript_tokens=None):
        return {"tokens_used": fake_used, "cached_tokens": 0, "cache_hit_pct": 0.0}
    httpapi.context_usage = _fake
    try:
        out = httpapi.context_items(sid)
    finally:
        httpapi.context_usage = _real_usage
    bd = out.get("breakdown") or []
    ssum = sum(b.get("tokens") or 0 for b in bd)
    total = out.get("tokens_total") or 0
    budget = out.get("budget_tokens") or 0
    check(label + ": slices sum == tokens_total", ssum == total,
          "sum=%r total=%r" % (ssum, total))
    if budget:
        want = round(total / budget * 100, 1)
        check(label + ": headline pct == tokens_total/window",
              abs((out.get("pct") or 0) - want) < 1e-9,
              "pct=%r want=%r" % (out.get("pct"), want))
        psum = sum(b.get("pct") or 0 for b in bd)
        check(label + ": slice pcts add up to headline (rounding)",
              abs(psum - (out.get("pct") or 0)) <= 0.1 * max(1, len(bd)),
              "psum=%r pct=%r" % (psum, out.get("pct")))
    return out


# Case A: the meter's last-call count is LARGER than the estimator walk —
# the gap must land in the overhead slice and the sum must equal the meter.
big = _run_case("meter-larger", 10_000_000)
check("meter-larger: total follows the meter count",
      big.get("tokens_total") == 10_000_000, big.get("tokens_total"))
ov = [b for b in big["breakdown"] if b["key"] == "overhead"]
check("meter-larger: overhead carries the gap", bool(ov) and ov[0]["tokens"] > 0)

# Case B: the transcript grew after the last call — the estimator sum is
# LARGER than the meter count. The slices must still sum to the displayed
# total (no silent excess over the headline).
small = _run_case("meter-smaller", 10)
check("meter-smaller: total is the slice sum, not the stale meter count",
      small.get("tokens_total") == sum(b["tokens"] for b in small["breakdown"])
      and small.get("tokens_total") > 10, small.get("tokens_total"))

# WebUI: one total, labelled bases.
js = open(os.path.join(REPO, "webui/assets/app/11-context-costs.js"),
          encoding="utf-8").read()
check("webui displays tokens_total as the used number",
      "r.tokens_total" in js)
check("webui labels the context share 'of window'",
      "of window" in js and "ctxbdnote" in js)
check("webui labels the cache share 'of used'", "of used" in js)
check("webui inspector big % uses the items pct", "_ctxMeta.pct" in js)

print("== %d/%d passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
