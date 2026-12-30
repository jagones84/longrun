#!/usr/bin/env python3
"""c71a0d4be9f2 — an undecided proposal must not strand silently (2026-12-30).

Measured: eight scope='registry' proposals, origin='optimizer', sat pending for
13 days. `approvals.kinds.proposals: required`, so nothing auto-applies them;
no surface said how old they were, whether they could still land, or how many
were waiting. This pin locks the three halves of the fix:
  * age_days: a pending proposal carries its age in DAYS (fixed ts, never now());
  * stale_reason: a registry delta the owner validator refuses, or a prompt
    anchor that no longer occurs exactly once, is VISIBLY dead (blocked, not
    approvable) — and the approval view shows it that way;
  * pending_backlog: the undecided backlog as one cheap read derived from the
    SAME listing (pending / oldest_age_days / by_scope), with `exclude` so a
    freshly created proposal can report the OTHERS;
  * the required-policy wake-up reaches the operator and names the backlog,
    while a policy of 'auto' wakes nobody;
  * NOTHING here auto-approves a required-policy proposal: the operator
    decision is still the only door.

Run: python3 tests/acceptance/c71a0d4be9f2_pending_proposal_backlog_carries_age_staleness_and_a_wake_up.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="c71a0d4b-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROPOSALS_DIR"] = os.path.join(TMP, "proposals")
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _d in ("data", "cfg", "graphs", "proposals"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
if os.path.join(REPO, "src") not in sys.path:
    sys.path.insert(0, os.path.join(REPO, "src"))

FAILED, CHECKS = [], []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % str(detail)[:220]) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


from longrun.util import improve  # noqa: E402

NOW = 1798650000.0
DAY = 86400.0
OLD = {"id": "old-reg", "ts": NOW - 13 * DAY, "scope": "registry", "status": "pending",
       "origin": "optimizer", "delta": {"target": "shell.exec", "field": "auto_approve"}}
NEW = {"id": "new-reg", "ts": NOW - 1 * DAY, "scope": "registry", "status": "pending",
       "origin": "optimizer", "delta": {}}

# A. age, in days, from a FIXED clock (never time.time())
check("A1 age_days counts whole days since ts", improve.age_days(OLD, now=NOW) == 13.0,
      improve.age_days(OLD, now=NOW))
check("A2 age_days is 0.0 with an unusable ts", improve.age_days({"ts": None}, now=NOW) == 0.0)
check("A3 age is not negative for a future ts",
      improve.age_days({"ts": NOW + DAY}, now=NOW) == 0.0)

# B. the backlog is ONE read derived from the listing
rows = [OLD, NEW, {"id": "done", "ts": NOW - 40 * DAY, "scope": "registry",
                    "status": "approved"}]
b = improve.pending_backlog(now=NOW, rows=rows)
check("B1 backlog counts only PENDING proposals", b.get("pending") == 2, b)
check("B2 backlog names the oldest proposal", b.get("oldest") == "old-reg", b)
check("B3 backlog carries the oldest age in days", b.get("oldest_age_days") == 13.0, b)
check("B4 backlog groups by scope", b.get("by_scope") == {"registry": 2}, b)
b2 = improve.pending_backlog(now=NOW, rows=rows, exclude="old-reg")
check("B5 exclude drops ONE proposal (count of the OTHERS)",
      b2.get("pending") == 1 and b2.get("oldest") == "new-reg", b2)

# C. staleness has ONE owner and a dead proposal is visibly dead
stale = improve.stale_reason({"status": "pending", "scope": "registry",
                              "delta": {"target": "no.such.tool", "field": "nope",
                                        "add": ["x"]}})
check("C1 an unusable registry delta is stale", bool(stale) and "cannot be applied" in stale,
      stale)
check("C2 a prompt proposal without an anchor is not falsely stale",
      improve.stale_reason({"status": "pending", "scope": "prompt", "delta": {}}) is None)
# C3: an EMPTY delta is judged by the owner validator too — "delta has no
# target" IS dead (it can never be applied), so staleness must say so rather
# than let the card render as a live button.
empty = improve.stale_reason({"status": "pending", "scope": "registry", "delta": {}})
check("C3 an empty registry delta reads as stale", bool(empty), empty)
# C4: an APPROVED proposal is history, never stale.
check("C4 a decided proposal is never reported stale",
      improve.stale_reason({"status": "approved", "scope": "registry",
                            "delta": {}}) is None)

# D. the wake-up: only a policy of 'required' wakes the operator
seen = []
try:
    from longrun.core import events as _ev
    _orig_pub = _ev.publish
    _ev.publish = lambda kind, **kw: seen.append((kind, kw)) or True
    try:
        from longrun.core import telegram as _tg
        if hasattr(_tg, "notify_operator"):
            _tg.notify_operator = lambda text: True
    except Exception:  # noqa: BLE001
        pass
    w_req = improve.wake_pending(OLD, pol="required", now=NOW, rows=[OLD, NEW])
    w_auto = improve.wake_pending(OLD, pol="auto", now=NOW, rows=[OLD, NEW])
finally:
    try:
        _ev.publish = _orig_pub
    except Exception:  # noqa: BLE001
        pass
check("D1 a required-policy proposal produces a wake-up line", bool(w_req.get("notice")), w_req)
# The backlog EXCLUDES the proposal being announced, so the "other" pending is
# the 1-day one (NEW) — the 13-day proposal IS the one waiting in this call.
check("D2 the wake-up names the OTHER pending count and the oldest age",
      "1 other" in str(w_req.get("notice")) and "1.0" in str(w_req.get("notice")),
      w_req.get("notice"))
check("D3 an auto-policy proposal wakes nobody", not w_auto.get("notice"), w_auto)
check("D4 the wake-up reaches the SSE feed",
      any(k == "improve.proposal_waiting" for k, _ in seen), [k for k, _ in seen])

# E. the gate is NOT weakened: a required-policy proposal still needs the operator
rec = improve.propose("project", "rule text for the pin", reason="pin")
pid = (rec or {}).get("id") or ""
pending = improve.get_proposal(pid) or {}
check("E1 a freshly proposed project rule stays PENDING (not auto-applied)",
      pending.get("status") == "pending", pending.get("status"))
check("E2 proposing it did not decide it",
      not pending.get("decided_at") and not pending.get("installed_to"),
      {k: pending.get(k) for k in ("status", "decided_at", "installed_to")})

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
