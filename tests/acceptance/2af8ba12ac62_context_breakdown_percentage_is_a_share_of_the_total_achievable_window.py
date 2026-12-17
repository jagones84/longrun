#!/usr/bin/env python3
"""2af8ba12ac62 — context breakdown percentage is a share of the total achievable window

WHY: the operator's screenshot (2026-12-18) showed the Context breakdown
contradicting itself — the headline read `context 3.6%` (used ÷ window) while
every part showed a share of the USED slice (conversation 30%, AGENTS.md 3.7%),
so a PART looked larger than the TOTAL. The rule: every pct is a share of the
TOTAL ACHIEVABLE (the model's context window), the SAME base as the meter's own
`pct`, so the parts sum to the headline and no part exceeds it.

This pin locks the fix, whose single source of truth is `httpapi.context_items`
+ `core/context_breakdown.py` (+ the WebUI renderer):
  * every breakdown entry pct == tokens ÷ window × 100;
  * the parts sum to the meter's `pct`;
  * no part pct exceeds the total pct (the exact defect reported);
  * every item pct is the same share of the window;
  * the WebUI bars/donut divide by the window (`_ctxMeta.budget`), not the used
    slice, and label the share "of window".

Deterministic, no live server, no network.
Run: python3 tests/acceptance/2af8ba12ac62_context_breakdown_percentage_is_a_share_of_the_total_achievable_window.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-ctxwin-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S  # noqa: E402
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}

os.makedirs(S.SESSIONS_DIR, exist_ok=True)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _near(a, b, tol=0.11):
    return abs(a - b) <= tol


sid = "ctxwin1"
S.save_session({"id": sid, "title": sid, "messages": [
    {"role": "user", "content": "hi " + "U" * 4000},
    {"role": "assistant", "content": '{"tool":"shell.exec","args":{"command":"ls"}}'},
    {"role": "user", "content": "Observation for tool shell.exec:\n" + "S" * 8000},
    {"role": "user", "content": "Observation for tool grep.search:\n" + "G" * 400},
    {"role": "assistant", "content": "done " + "A" * 2000},
]})

r = S.context_items(sid)
check("session available", r["available"] is True)
budget = r["budget_tokens"] or 0
check("the context window (total achievable) was read", budget > 0, str(budget))

bd = r["breakdown"]
check("breakdown is non-empty", len(bd) > 0, str(bd)[:160])

# 1) every part pct == tokens / window * 100 (the SAME base as the meter `pct`)
check("every breakdown part pct == tokens / window * 100",
      all(_near(b["pct"], (b["tokens"] or 0) / budget * 100) for b in bd),
      str([(b.get("key"), b["tokens"], b["pct"]) for b in bd])[:240])

# 2) the parts sum to the headline pct (they saturate the total, no more)
check("the parts sum to the meter's pct (share of the window)",
      _near(sum(b["pct"] for b in bd), r["pct"], 1.0),
      "%s vs %s" % (sum(b["pct"] for b in bd), r["pct"]))

# 3) NO part can read larger than the total — the exact defect reported
check("no part pct exceeds the total pct",
      all(b["pct"] <= r["pct"] + 0.2 for b in bd),
      str([(b.get("key"), b["pct"]) for b in bd])[:200])

# 4) every ITEM pct is the same share of the window
_item_bad = []
for kind, items in (r["categories"] or {}).items():
    for it in items or []:
        if it.get("tokens") and not _near(it["pct"], it["tokens"] / budget * 100):
            _item_bad.append((kind, it.get("label") or it.get("path"),
                              it["tokens"], it["pct"]))
check("every item pct == tokens / window * 100", not _item_bad, str(_item_bad)[:240])

# 5) the WebUI divides by the WINDOW (not the used slice) and labels it
with open(os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js"),
          encoding="utf-8") as f:
    js = f.read()
check("WebUI: the bar/donut base is the context window (_ctxMeta.budget)",
      "const base = (_ctxMeta && _ctxMeta.budget) ? _ctxMeta.budget : used;" in js)
check("WebUI: bars divide by that base",
      "(x.tokens || 0) / base * 100" in js)
check("WebUI: the donut divides by that base and takes (bd, base, used)",
      "(x.tokens / base) * 100" in js and "_ctxDonut(bd, base, used)" in js)
check("WebUI: the share is labelled 'of window'", "% of window" in js)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
