#!/usr/bin/env python3
"""handoff limits: no hardcoded cap — config/tools.yaml limits.* + jobs.handoff.max_hops, WebUI-synced.

WHY (operator: "no hardcoded limit please, you know the rule config webui sync"):
the handoff path carried literals — `session_inbox.MAX_EVENTS = 500`,
`handoff_policy.budget_ok(max_hops=8)` (+ fallback 8), and `jobs.handoff.max_hops`
was config-only with NO Settings field. Each limit now has ONE home read live:
  * `limits.session_inbox_max_events` (tools.yaml) — util/session_inbox._trim
  * `limits.handoff_max_hops` (tools.yaml) — pure budget_ok fallback only
  * `jobs.handoff.max_hops` (jobs.yaml) — the LIVE cap, Settings field
    `handoff.max_hops` on the Team jobs card, nested on save via set_path.
Sync is pinned the house way (cf. 43a3a4e1e1cd): YAML value == LIMITS_DEFAULTS,
env override present, Settings field path+type present, no literal in the
reader module, and the readers actually honour a changed value.

Run: python3 tests/acceptance/7a91e9d5834e_handoff_limits_config_sync.py
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


import yaml  # noqa: E402
_cfg = yaml.safe_load(_read("config/tools.yaml")) or {}
_limits = _cfg.get("limits") or {}
_jobs = yaml.safe_load(_read("config/jobs.yaml")) or {}
_handoff = ((_jobs.get("jobs") or {}).get("handoff") or {})

from longrun.model import context_limits as CL  # noqa: E402
from longrun.orchestrate import handoff_policy as hp  # noqa: E402
from longrun.core import settings as S  # noqa: E402

# A — the three homes exist and agree (YAML == defaults, env present, zero-ok).
for _k in ("session_inbox_max_events", "handoff_max_hops"):
    check("A1 limits.%s in tools.yaml == LIMITS_DEFAULTS" % _k,
          _limits.get(_k) == CL.LIMITS_DEFAULTS.get(_k), (_limits.get(_k), CL.LIMITS_DEFAULTS.get(_k)))
    check("A2 limits.%s has an env override" % _k, _k in CL.LIMITS_ENV, CL.LIMITS_ENV.get(_k))
    check("A3 limits.%s is zero-ok (0 = no cap/unbounded)" % _k, _k in CL._ZERO_OK)
check("A4 jobs.handoff.max_hops declared in jobs.yaml", "max_hops" in _handoff, _handoff)

# B — no literal cap left in the reader modules.
_si = _read("src/longrun/util/session_inbox.py")
check("B1 session_inbox carries no MAX_EVENTS literal", "MAX_EVENTS = 500" not in _si
      and "session_inbox_max_events" in _si)
_hp = _read("src/longrun/orchestrate/handoff_policy.py")
check("B2 budget_ok carries no literal 8 default/fallback",
      "max_hops=8" not in _hp and "cap = 8" not in _hp and "handoff_max_hops" in _hp)

# C — WebUI sync: Settings fields exist with the SAME dotted paths.
_paths = {}
for _sec in S.sections():
    for _f in _sec.get("fields") or []:
        _paths[_f["path"]] = _f
for _p in ("limits.session_inbox_max_events", "limits.handoff_max_hops", "handoff.max_hops", "handoff.fields"):
    _want = "strlist" if _p == "handoff.fields" else "int"
    check("C1 Settings field %s present (%s)" % (_p, _want),
          _p in _paths and _paths[_p].get("type") == _want, sorted(p for p in _paths if "handoff" in p or "inbox" in p))

# D — the readers honour a changed config value (live, no restart).
check("D1 budget_ok fallback reads limits.handoff_max_hops (0 = no cap)",
      hp.budget_ok([1, 2, 3]).get("ok") is True, hp.budget_ok([1, 2, 3]))
check("D2 budget_ok honours an explicit cap", hp.budget_ok([1, 2, 3], 3).get("ok") is False)
from longrun.util import session_inbox as sib  # noqa: E402
_doc = {"events": [{"state": "consumed", "id": str(i)} for i in range(600)]}
_orig = sib._max_events
try:
    sib._max_events = lambda: 500
    sib._trim(_doc)
    check("D3 _trim honours the configured cap", len(_doc["events"]) == 500, len(_doc["events"]))
finally:
    sib._max_events = _orig

# E — jobs form round-trips the nested hop cap.
from longrun.orchestrate import jobs as J  # noqa: E402
_c = J.config()
check("E1 jobs.config() exposes nested handoff.max_hops", (_c.get("handoff") or {}).get("max_hops") == _handoff.get("max_hops"), _c.get("handoff"))
check("E1b jobs.config() exposes nested handoff.fields", (_c.get("handoff") or {}).get("fields") == _handoff.get("fields"), _c.get("handoff"))
_doc2 = {}
for _p, _v in {"handoff.max_hops": 7}.items():
    S.set_path(_doc2, _p, _v)
check("E2 set_path nests handoff.max_hops", _doc2 == {"handoff": {"max_hops": 7}}, _doc2)
check("E3 get_path reads it back", S.get_path(_doc2, "handoff.max_hops") == 7)

# F — the LIVE chain honours a changed value via env (no reader monkeypatch).
os.environ["LONGRUN_HANDOFF_MAX_HOPS"] = "2"
try:
    check("F1 budget_ok fallback honours LONGRUN_HANDOFF_MAX_HOPS=2",
          hp.budget_ok([1, 2]).get("ok") is False, hp.budget_ok([1, 2]))
finally:
    del os.environ["LONGRUN_HANDOFF_MAX_HOPS"]
os.environ["LONGRUN_SESSION_INBOX_MAX_EVENTS"] = "123"
try:
    _doc3 = {"events": [{"state": "consumed", "id": str(i)} for i in range(600)]}
    sib._trim(_doc3)
    check("F2 _trim honours LONGRUN_SESSION_INBOX_MAX_EVENTS=123 live",
          len(_doc3["events"]) == 123, len(_doc3["events"]))
finally:
    del os.environ["LONGRUN_SESSION_INBOX_MAX_EVENTS"]

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
