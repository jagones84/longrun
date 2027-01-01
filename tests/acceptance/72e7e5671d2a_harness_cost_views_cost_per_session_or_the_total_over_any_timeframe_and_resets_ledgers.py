#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=c9edda02b1eef28a3b759c46ac9205cf0daabc036133079a76c470b4cafe2a9f checks=29 justification: new pin: content filled in after minting the stub
"""72e7e5671d2a — cost.status views cost per session or the total over any timeframe; cost.reset clears ledgers

WHY: the priced per-session cost ledger existed (model/costs.py, /api/costs,
the Cost panel) but no harness tool could read it: asking "what did session X
spend in the last hour" or "total cost since yesterday" needed the browser or
the shell, and no tool could clear a ledger. `cost.status` / `cost.reset` are that door:

  A  view a session (default whole ledger) reports its calls, tokens and USD
  B  timeframe bounds the read: relative span ('5m', 'last hour')
  C  timeframe accepts a custom range ('A..B') and an ISO date (from that day)
  D  view total sums every session ledger, plus the embedding rollup (windowed)
  E  a bad timeframe fails loudly (exit 64), never widens to the whole ledger
  F  an unknown session answers honestly (0 calls, ledger_found false)
  G  reset a session clears ONLY that ledger and reports what it removed
  H  reset total clears every ledger + the embedding log and reports counts
  I  reset + timeframe is refused (a reset is never a silent partial wipe)
  J  the legacy cost.status call shape still answers and its embedding is real
  K  schema, field map, guidance, canonical name and the reset approval gate
  L  parse_timeframe unit contracts (all/today/relative/ISO/epoch/bad/reversed)

Deterministic: temp data/config/session dirs, no model, no network, no server.
Run: python3 tests/acceptance/72e7e5671d2a_harness_cost_views_cost_per_session_or_the_total_over_any_timeframe_and_resets_ledgers.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-72e7-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_HARNESS_DIR"] = os.path.join(_tmp, "harness")
for _d in (os.environ["LONGRUN_CONFIG_DIR"], os.environ["LONGRUN_SESSIONS_DIR"],
           os.path.join(os.environ["LONGRUN_HARNESS_DIR"], "runs")):
    os.makedirs(_d, exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import costlog  # noqa: E402
from longrun.model import costs  # noqa: E402
from longrun.tools import registry  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.tools.promoted import cost as legacy_cost  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def row(ts, usd, prompt=100, completion=10, model="deepseek:deepseek-v4-flash"):
    return {"ts": ts, "model": model, "prompt": prompt, "completion": completion,
            "cached": 0, "cache_write": 0, "usd": usd, "src": "estimate",
            "run": None, "status": "completed", "usage_basis": "reported"}


NOW = time.time()
os.makedirs(costs.COSTS_DIR, exist_ok=True)
# sessA: 2h ago $0.10, 10m ago $0.20, 1m ago $0.30  -> total $0.60 (3 calls)
json.dump([row(NOW - 7200, 0.10), row(NOW - 600, 0.20), row(NOW - 60, 0.30)],
          open(costs.path("sessA"), "w", encoding="utf-8"))
# sessB: 30m ago $0.40 (1 call)
json.dump([row(NOW - 1800, 0.40)],
          open(costs.path("sessB"), "w", encoding="utf-8"))

# Embedding ledger: 10m ago $0.05 (100 tok), 2h ago $0.01 (50 tok) -> $0.06.
_c = costlog._conn()
_c.execute("INSERT INTO batches(ts, model, provider, tokens, est_cost_usd, "
           "real_cost_usd, scope, scope_id, op) VALUES (?,?,?,?,?,?,?,?,?)",
           (NOW - 600, "emb-model", "", 100, 0.05, None, "codebase", "w", "index"))
_c.execute("INSERT INTO batches(ts, model, provider, tokens, est_cost_usd, "
           "real_cost_usd, scope, scope_id, op) VALUES (?,?,?,?,?,?,?,?,?)",
           (NOW - 7200, "emb-model", "", 50, 0.01, None, "codebase", "w", "index"))
_c.close()

# ------------------------------------------------ A: view ONE session ---------
a_all = T.execute("cost.status", {"session": "sessA"})
check("A1 view session: ok, view echoed, calls=3 usd=$0.60",
      a_all.get("ok") is True and a_all.get("view") == "sessA"
      and a_all.get("calls") == 3 and abs(a_all.get("total_usd", 0) - 0.60) < 1e-6,
      {k: a_all.get(k) for k in ("ok", "view", "calls", "total_usd", "error")})
check("A2 it carries the ledger's own breakdown and a stdout line",
      isinstance(a_all.get("by_model"), dict) and isinstance(a_all.get("by_role"), dict)
      and a_all.get("ledger_found") is True
      and str(a_all.get("stdout", "")).startswith("cost sessA")
      and "$0.600000" in a_all.get("stdout", ""),
      {k: a_all.get(k) for k in ("by_model", "stdout", "ledger_found")})

# ------------------------------------------- B: relative timeframe ------------
b_5m = T.execute("cost.status", {"session": "sessA", "timeframe": "5m"})
check("B1 '5m' keeps only the 1m-old call (1 call, $0.30)",
      b_5m.get("ok") is True and b_5m.get("calls") == 1
      and abs(b_5m.get("total_usd", 0) - 0.30) < 1e-6, b_5m.get("stdout"))
b_1h = T.execute("cost.status", {"session": "sessA", "timeframe": "last hour"})
check("B2 'last hour' keeps the 10m and 1m calls (2 calls, $0.50)",
      b_1h.get("ok") is True and b_1h.get("calls") == 2
      and abs(b_1h.get("total_usd", 0) - 0.50) < 1e-6, b_1h.get("stdout"))

# ------------------------------------------- C: custom range + ISO date -------
c_rng = T.execute("cost.status", {
    "timeframe": "%d..%d" % (int(NOW - 3600), int(NOW - 300))})
check("C1 range 'A..B' across sessions: 2 calls ($0.20 sessA + $0.40 sessB), $0.60",
      c_rng.get("ok") is True and c_rng.get("calls") == 2
      and c_rng.get("sessions_counted") == 2
      and abs(c_rng.get("total_usd", 0) - 0.60) < 1e-6,
      {k: c_rng.get(k) for k in ("calls", "sessions_counted", "total_usd", "window")})
c_iso = T.execute("cost.status", {"timeframe": "2020-01-01"})
check("C2 an ISO date ('2020-01-01') includes every retained call",
      c_iso.get("ok") is True and c_iso.get("calls") == 4
      and abs(c_iso.get("total_usd", 0) - 1.00) < 1e-6, c_iso.get("stdout"))

# ------------------------------------------- D: total + embedding rollup -----
d_all = T.execute("cost.status", {})
emb = d_all.get("embedding") or {}
check("D1 total sums both sessions: 2 sessions, 4 calls, $1.00 LLM",
      d_all.get("ok") is True and d_all.get("view") == "total"
      and d_all.get("sessions_counted") == 2 and d_all.get("calls") == 4
      and abs(d_all.get("total_usd", 0) - 1.00) < 1e-6,
      {k: d_all.get(k) for k in ("sessions_counted", "calls", "total_usd")})
check("D2 embedding rollup is real ($0.06, 150 tokens) and combined=$1.06",
      abs(float(emb.get("total_cost_usd") or 0) - 0.06) < 1e-6
      and int(emb.get("total_tokens") or 0) == 150
      and abs(d_all.get("combined_total_usd", 0) - 1.06) < 1e-6,
      {"embedding": emb, "combined": d_all.get("combined_total_usd")})
d_1h = T.execute("cost.status", {"timeframe": "last hour"})
d_emb = d_1h.get("embedding") or {}
check("D3 the window bounds BOTH ledgers (LLM $0.90, embedding $0.05, combined $0.95)",
      d_1h.get("ok") is True and abs(d_1h.get("total_usd", 0) - 0.90) < 1e-6
      and abs(float(d_emb.get("total_cost_usd") or 0) - 0.05) < 1e-6
      and abs(d_1h.get("combined_total_usd", 0) - 0.95) < 1e-6,
      {"stdout": d_1h.get("stdout"), "embedding": d_emb})

# ------------------------------------------- E: bad timeframe fails loudly ----
e_bad = T.execute("cost.status", {"timeframe": "banana"})
check("E1 an unparsable timeframe is exit 64 with the reason, never the whole ledger",
      e_bad.get("ok") is False and e_bad.get("exit_code") == 64
      and "timeframe" in str(e_bad.get("error") or ""), e_bad)

# ------------------------------------------- F: unknown session is honest ----
f_unk = T.execute("cost.status", {"session": "no-such-session"})
check("F1 unknown session: ok, 0 calls, ledger_found false, says so",
      f_unk.get("ok") is True and f_unk.get("calls") == 0
      and f_unk.get("ledger_found") is False
      and "no ledger file" in str(f_unk.get("stdout") or ""), f_unk)

# ------------------------------------------- J: legacy cost.status still works
j_tot = legacy_cost.execute({})
j_emb = j_tot.get("embedding") or {}
check("J1 legacy cost.status session path unchanged (sessB: 1 call $0.40)",
      legacy_cost.execute({"session": "sessB"}).get("ok") is True
      and legacy_cost.execute({"session": "sessB"}).get("total_usd") == 0.4, "")
check("J2 legacy cost.status.total sums all sessions AND its embedding is real",
      j_tot.get("ok") is True and j_tot.get("calls") == 4
      and abs(j_tot.get("total_usd", 0) - 1.00) < 1e-6
      and abs(float(j_emb.get("total_cost_usd") or 0) - 0.06) < 1e-6,
      {"calls": j_tot.get("calls"), "embedding": j_emb})

# ------------------------------------------- G: reset ONE session ------------
g = T.execute("cost.reset", {"session": "sessA"})
check("G1 reset session reports what it removed (3 calls, $0.60) and the file is gone",
      g.get("ok") is True and g.get("reset") == "sessA"
      and (g.get("removed") or {}).get("calls") == 3
      and abs((g.get("removed") or {}).get("total_usd", 0) - 0.60) < 1e-6
      and (g.get("removed") or {}).get("ledger_found") is True
      and not os.path.exists(costs.path("sessA")), g)
check("G2 the other session ledger is untouched",
      os.path.exists(costs.path("sessB"))
      and abs(T.execute("cost.status", {}).get("total_usd", 0) - 0.40) < 1e-6,
      T.execute("cost.status", {}).get("stdout"))
g_unk = T.execute("cost.reset", {"session": "ghost-session"})
check("G3 resetting a ledger that does not exist says so (found false, 0 calls)",
      g_unk.get("ok") is True and (g_unk.get("removed") or {}).get("ledger_found") is False
      and (g_unk.get("removed") or {}).get("calls") == 0, g_unk)

# ------------------------------------------- I: reset + timeframe refused ----
i_bad = T.execute("cost.reset", {"session": "sessB", "timeframe": "1h"})
check("I1 reset + timeframe is refused (exit 64) and sessB survives",
      i_bad.get("ok") is False and i_bad.get("exit_code") == 64
      and os.path.exists(costs.path("sessB")), i_bad)

# ------------------------------------------- H: reset total -----------------
h = T.execute("cost.reset", {"session": "total"})
h_rem = h.get("removed") or {}
check("H1 reset total clears every ledger and the embedding log, reporting counts",
      h.get("ok") is True and h.get("reset") == "total"
      and h_rem.get("sessions") == 1 and h_rem.get("calls") == 1
      and abs(h_rem.get("total_usd", 0) - 0.40) < 1e-6
      and h_rem.get("embedding_rows") == 2, h)
h_after = T.execute("cost.status", {})
check("H2 after total reset: 0 sessions, 0 calls, $0 LLM and $0 embedding",
      h_after.get("ok") is True and h_after.get("calls") == 0
      and h_after.get("sessions_counted") == 0
      and h_after.get("total_usd") == 0.0
      and float((h_after.get("embedding") or {}).get("total_cost_usd") or 0) == 0.0
      and not costs.session_ids(), h_after.get("stdout"))

# ------------------------------------------- K: schema / fields / gate ------
# 2027-01-02: the cost view lives in the `cost` NAMESPACE (`cost.status` /
# `cost.reset`), not as a `harness.cost` action: one namespace per surface, the
# same normalized `namespace.subtool` shape every other tool uses.
_COST_SPEC = (registry.tool_spec("cost.status") or {})
_COST_RESET_SPEC = (registry.tool_spec("cost.reset") or {})
check("K1 the cost namespace serves status + reset, both with a real schema",
      bool(_COST_SPEC.get("schema")) and bool(_COST_RESET_SPEC.get("schema"))
      and "harness.cost" not in registry._CANONICAL_SCHEMAS, "")
check("K2 cost.status declares exactly session/timeframe/tail; cost.reset session/target/timeframe",
      set((_COST_SPEC.get("schema") or {}).get("properties") or {})
      == {"session", "timeframe", "tail"}
      and set((_COST_RESET_SPEC.get("schema") or {}).get("properties") or {})
      == {"session", "target", "timeframe"}
      and (_COST_SPEC.get("schema") or {}).get("required") == [],
      (_COST_SPEC.get("schema") or {}).get("properties"))
check("K3 both subtools are advertised, described and canonical",
      registry.canonical_name("cost.status", {}) == "cost.status"
      and registry.canonical_name("cost.reset", {}) == "cost.reset"
      and len(str((_COST_SPEC.get("schema") or {}).get("description") or "")) > 40
      and len(str((_COST_RESET_SPEC.get("schema") or {}).get("description") or "")) > 40, "")
check("K3b a legacy `cost` + action resolves to the RIGHT subtool, never to reset",
      registry.canonical_name("cost", {"action": "status"}) == "cost.status"
      and registry.canonical_name("cost", {"action": "reset"}) == "cost.reset"
      and T.execute("cost", {"action": "status"}).get("tool") == "cost.status",
      (registry.canonical_name("cost", {"action": "status"}),
       T.execute("cost", {"action": "status"}).get("tool")))
# A BARE `cost` with no action must default to the READ, never to the
# alphabetically-first subtool (`cost.reset` is the destructive one).
check("K3c a bare `cost` with no action resolves to cost.status, not cost.reset",
      registry.canonical_name("cost", {}) == "cost.status"
      and registry.canonical_name("cost", {"session": "sessA"}) == "cost.status",
      (registry.canonical_name("cost", {}),
       registry.canonical_name("cost", {"session": "sessA"})))
check("K3d harness.cost is GONE from every table (enum, fields, gate, guidance, schemas)",
      "cost" not in (((registry.LEGACY_SCHEMAS.get("harness") or {})
                      .get("properties") or {}).get("action") or {}).get("enum", [])
      and "cost" not in (registry._SUBTOOL_FIELDS.get("harness") or {})
      and "harness.cost" not in registry._SUBTOOL_GATES
      and "harness.cost" not in registry._SUBTOOL_GATE_WHEN
      and "harness.cost" not in registry._SUBTOOL_GUIDANCE
      and "harness.cost" not in registry._CANONICAL_SCHEMAS, "")
check("K4 a reset asks approval; a plain status does not",
      registry.subtool_gate("cost.reset", {})
      == ("required", "clears a session's (or every session's) cost ledger")
      and registry.subtool_gate("cost.status", {}) is None, "")

# ------------------------------------------- L: parse_timeframe contracts ---
now = 1800000000.0
check("L1 empty/all -> whole ledger",
      costs.parse_timeframe(None, now) == (None, None)
      and costs.parse_timeframe("all", now) == (None, None), "")
check("L2 relative spans ('1h', 'last 2 days', '30m', '1w')",
      costs.parse_timeframe("1h", now) == (now - 3600, None)
      and costs.parse_timeframe("last 2 days", now) == (now - 172800, None)
      and costs.parse_timeframe("30m", now) == (now - 1800, None)
      and costs.parse_timeframe("1w", now) == (now - 604800, None), "")
check("L3 today -> local midnight; epoch and ISO pass through",
      costs.parse_timeframe("today", now) == (costs.local_midnight(now), None)
      and costs.parse_timeframe("1800000000", now) == (1800000000.0, None)
      and costs.parse_timeframe("2027-01-02", now)[0] == costs._parse_instant("2027-01-02", now)
      and costs.parse_timeframe("2027-01-02T10:00:00", now)[0] < costs.parse_timeframe("2027-01-02", now)[0] + 86400, "")
try:
    costs.parse_timeframe("whenever", now)
    _bad_ok = False
except ValueError:
    _bad_ok = True
check("L4 an unparsable spec raises ValueError", _bad_ok, "")
try:
    costs.parse_timeframe("1800000100..1800000000", now)
    _rev_ok = False
except ValueError:
    _rev_ok = True
check("L5 a reversed range raises ValueError", _rev_ok, "")

print("\n---\n72e7e5671d2a: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
