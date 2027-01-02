#!/usr/bin/env python3
"""03339b1fe8db — a suspended pending approval expires; the inbox shows its age.

WHY (autodebug 20270102-0545, filed by the Architect 2027-01-02): a pending TOOL
approval created because 'untrusted content in proposing context - standing
auto-approval suspended' was written with `expires_at: null`, so it could NEVER
leave `pending`. The live row `d1d04ad3d0` (tool skills.list, ts 2026-12-22) had
been pending 11 days and `approvals.unified_bundle()` still counted it, so the
inbox never drained by itself and `pending_total` disagreed with the approvals
probe.

Locked here:
  A a suspended pending approval is created WITH a deadline (expires_at);
  B a pending approval that did NOT suspend a standing auto-approval keeps no
    deadline — the operator may answer a plain question whenever;
  C once the deadline passes the record is EXPIRED by the read path (stats(),
    list_all(), unified_bundle()) and leaves `pending` / `pending_total`;
  D a LEGACY suspended row written before the TTL (expires_at: null, old ts) is
    judged from its own ts and resolves itself — no hand edit of the store;
  E a fresh suspended row is NOT expired;
  F the inbox row carries its AGE, and the stats carry the oldest pending age;
  G the config knob disables the lifetime when it is 0.

Deterministic: temp approvals store + temp config, no network, no model.
Run: python3 tests/acceptance/03339b1fe8db_a_suspended_pending_approval_expires_and_the_inbox_shows_its_age.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-0333-")
os.environ["LONGRUN_APPROVALS"] = os.path.join(TMP, "approvals.json")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _p in (os.path.dirname(os.environ["LONGRUN_APPROVALS"]), os.environ["LONGRUN_CONFIG_DIR"],
           os.environ["LONGRUN_SESSIONS_DIR"], os.environ["LONGRUN_EDITS_DIR"],
           os.environ["LONGRUN_RUNS_DIR"]):
    os.makedirs(_p, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import approvals  # noqa: E402
from longrun.tools import registry    # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SUSPENDED = ("untrusted content in proposing context - "
             "standing auto-approval suspended")


# ---- A: the suspended pending row carries a deadline ------------------------
r_new = approvals.create("skills.list", {"action": "list"}, run_id="s1",
                         decision="pending", reason=SUSPENDED)
check("A a suspended pending approval is created WITH a deadline",
      isinstance(r_new.get("expires_at"), (int, float))
      and r_new["expires_at"] > time.time(), r_new.get("expires_at"))

# ---- E: it is NOT expired yet ------------------------------------------------
check("E a fresh suspended row stays pending",
      approvals.get(r_new["id"])["status"] == "pending",
      approvals.get(r_new["id"])["status"])

# ---- B: a plain pending question keeps NO deadline --------------------------
r_plain = approvals.create("fs.write", {"path": "x"}, run_id="s2",
                           decision="pending", reason="needs the operator")
check("B a non-suspended pending approval keeps no deadline",
      r_plain.get("expires_at") is None, r_plain.get("expires_at"))

# ---- C: past the deadline the read path expires it -------------------------
r_old = approvals.create("shell.exec", {"command": "x"}, run_id="s3",
                         decision="pending", reason=SUSPENDED)
with approvals._lock:
    for rec in approvals._load()["approvals"]:
        if rec["id"] == r_old["id"]:
            rec["expires_at"] = time.time() - 10
    approvals._persist()
st = approvals.stats()
check("C1 stats() expires a row past its deadline",
      approvals.get(r_old["id"])["status"] == "expired",
      approvals.get(r_old["id"])["status"])
check("C2 the expired row leaves the pending count",
      st["pending"] == 2 and st["expired"] >= 1, st)
_rows, _st = approvals.unified_bundle("pending")
check("C3 the inbox no longer lists it as pending",
      all(r.get("id") != r_old["id"] for r in _rows), [r.get("id") for r in _rows])

# ---- D: a LEGACY suspended row (expires_at null, old ts) resolves itself ----
_legacy = {"id": "legacy01", "ts": time.time() - 11 * 86400, "run_id": "s4",
           "turn_scope": "s4", "tool": "skills.list", "args": {"action": "list"},
           "summary": "skills.list", "status": "pending", "reason": SUSPENDED,
           "decided_by": None, "decided_ts": None, "uses_left": 1,
           "expires_at": None, "digest": approvals._digest("skills.list", {"action": "list"})}
with approvals._lock:
    approvals._load()["approvals"].append(_legacy)
    approvals._persist()
st2 = approvals.stats()
_lg = approvals.get("legacy01")
check("D1 a legacy suspended row resolves from its own ts",
      _lg["status"] == "expired" and _lg.get("decided_by") == "timeout",
      {k: _lg.get(k) for k in ("status", "decided_by", "expires_at")})
check("D2 its expires_at is backfilled so the record is self-describing",
      isinstance(_lg.get("expires_at"), (int, float)), _lg.get("expires_at"))

# ---- F: the inbox surfaces the AGE ------------------------------------------
rows_f, stats_f = approvals.unified_bundle(None)
by_id = {r.get("id"): r for r in rows_f}
row = by_id.get(r_new["id"]) or {}
check("F1 a pending inbox row carries age_secs and age_days",
      isinstance(row.get("age_secs"), int) and isinstance(row.get("age_days"), float),
      {k: row.get(k) for k in ("age_secs", "age_days")})
check("F2 the stats carry the oldest pending age",
      isinstance(stats_f.get("oldest_pending_age_secs"), (int, float)),
      stats_f.get("oldest_pending_age_secs"))
check("F3 a pending row with a deadline reports expires_in_secs",
      isinstance(row.get("expires_in_secs"), int), row.get("expires_in_secs"))

# ---- H: an OLD plain pending row is NOT expired (the operator may answer) ----
_plain_old = {"id": "plainold1", "ts": time.time() - 30 * 86400, "run_id": "s6",
              "turn_scope": "s6", "tool": "fs.write", "args": {"path": "y"},
              "summary": "y", "status": "pending", "reason": "needs the operator",
              "decided_by": None, "decided_ts": None, "uses_left": 1,
              "expires_at": None, "digest": approvals._digest("fs.write", {"path": "y"})}
with approvals._lock:
    approvals._load()["approvals"].append(_plain_old)
    approvals._persist()
approvals.stats()
check("H an old NON-suspended pending row is never expired by the sweep",
      approvals.get("plainold1")["status"] == "pending",
      approvals.get("plainold1")["status"])

# ---- I: a decision cannot act on a card past its deadline -------------------
r_late = approvals.create("shell.exec", {"command": "late"}, run_id="s7",
                          decision="pending", reason=SUSPENDED)
with approvals._lock:
    for rec in approvals._load()["approvals"]:
        if rec["id"] == r_late["id"]:
            rec["expires_at"] = time.time() - 5
    approvals._persist()
_dec = approvals.decide(r_late["id"], "approve", by="test")
check("I approving a card past its deadline resolves it EXPIRED, never approved",
      _dec and _dec["status"] == "expired", _dec and _dec["status"])

# ---- J: a caller-supplied expiry cannot stretch a suspended card ------------
r_clamp = approvals.create("shell.exec", {"command": "clamp"}, run_id="s8",
                           decision="pending", reason=SUSPENDED,
                           expires_at=time.time() + 365 * 86400)
check("J the suspended path owns its TTL (a far-future caller expiry is clamped)",
      isinstance(r_clamp.get("expires_at"), (int, float))
      and r_clamp["expires_at"] < time.time() + 30 * 86400, r_clamp.get("expires_at"))

# ---- G: the knob disables the lifetime --------------------------------------
_cfg = registry.load_config()
_ap = _cfg.setdefault("approvals", {})
_saved = _ap.get("pending_ttl_days")
_ap["pending_ttl_days"] = 0
try:
    r_off = approvals.create("skills.list", {"action": "list"}, run_id="s5",
                             decision="pending", reason=SUSPENDED)
finally:
    if _saved is None:
        _ap.pop("pending_ttl_days", None)
    else:
        _ap["pending_ttl_days"] = _saved
check("G pending_ttl_days=0 disables the lifetime",
      r_off.get("expires_at") is None, r_off.get("expires_at"))

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
