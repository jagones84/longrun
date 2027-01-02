#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the diagnostics badge EXPLAINS itself.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""ffef39d4246d — the diagnostics badge EXPLAINS itself.

2027-01-01 (operator mandate): the badge in the top bar showed a mute "1 issue"
— a COUNT with no way to know WHICH issue, since WHEN it has been standing, or
what the self-heal is doing about it. The count alone was the reported bug.

This pin locks the explanation end to end:
  * `diagnostics.first_seen` stamps the first sighting of every live issue code
    durably and PRUNES a code once it clears (the stamp measures the current
    streak, not the oldest sighting ever);
  * `diagnostics._explain` puts `since` / `since_ts` / `age_secs` on every issue;
  * `diagnostics_remediation.annotate` puts a `remediation` verdict on every
    issue — `manual` when no remedy is registered, otherwise
    scheduled / in_progress / cooldown / exhausted with the attempt count;
  * a self-heal that runs out of attempts publishes ONE `diagnostics.escalation`
    (never one per watch pass), and clearing the issue clears the flag;
  * the WebUI prints `Since:` / `Handling:` on the card and names the issue in
    the badge tooltip.

Deterministic: no model, server, network or browser. State files live in a temp
dir; the event bus is patched in-memory and restored.
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (("  :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.core import diagnostics as D  # noqa: E402
from longrun.core import diagnostics_remediation as R  # noqa: E402

UI = _read("webui", "assets", "app", "17-settings-window.js")

ISSUES = [
    {"code": "docs.review_overdue", "severity": "warning", "title": "Docs review due"},
    {"code": "service.stale", "severity": "warning", "title": "Service is stale"},
]

# --------------------------------------------------------------- A: first_seen ----
with tempfile.TemporaryDirectory() as tmp:
    s1 = D.first_seen(ISSUES, data_dir=tmp, now=1000.0)
    check("A1 every live code gets a first-sighting stamp",
          set(s1) == {"docs.review_overdue", "service.stale"}
          and s1["service.stale"] == 1000.0)
    p = os.path.join(tmp, "diagnostics_seen.json")
    check("A2 the stamp is durable (a state file holds it)",
          os.path.isfile(p) and json.load(open(p))["service.stale"] == 1000.0)
    s2 = D.first_seen(ISSUES, data_dir=tmp, now=5000.0)
    check("A3 an already-seen code keeps its ORIGINAL stamp",
          s2["service.stale"] == 1000.0)
    s3 = D.first_seen([ISSUES[0]], data_dir=tmp, now=6000.0)
    check("A4 a code that cleared is PRUNED (the stamp is the current streak)",
          set(s3) == {"docs.review_overdue"})
    s4 = D.first_seen(ISSUES, data_dir=tmp, now=7000.0)
    check("A5 a relapse re-stamps from the relapse, not from the old sighting",
          s4["service.stale"] == 7000.0)

# ----------------------------------------------------------------- B: _explain ----
with tempfile.TemporaryDirectory() as tmp:
    out = D._explain(ISSUES, data_dir=tmp, now=1000.0)
    one = out[0]
    check("B1 every explained issue carries since / since_ts / age_secs",
          one.get("since_ts") == 1000.0 and isinstance(one.get("since"), str)
          and one.get("age_secs") == 0.0)
    late = D._explain(ISSUES, data_dir=tmp, now=1000.0 + 90061.0)
    check("B2 the age grows with time", late[0].get("age_secs") >= 90000.0)

# ------------------------------------------------------------ C: remediation ----
import time as _t  # noqa: E402

now = _t.time()
with tempfile.TemporaryDirectory() as tmp:
    ann = R.annotate(ISSUES, data_dir=tmp, now=now)
    manual = ann[0]["remediation"]
    auto = ann[1]["remediation"]
    check("C1 a code with no registered remedy reads as 'manual' / needs the operator",
          manual["status"] == "manual" and manual["auto"] is False
          and "operator" in manual["auto_reason"])
    check("C2 a registered remedy reads as scheduled and names itself auto",
          auto["status"] == "scheduled" and auto["auto"] is True)
    # Burn the attempt budget inside the window -> exhausted.
    state = {"service.stale": {"attempts": [now - 3, now - 2, now - 1],
                               "pending": None}}
    R._write_state(state, tmp)
    ann2 = R.annotate(ISSUES, data_dir=tmp, now=now)
    check("C3 an exhausted self-heal says the operator must act",
          ann2[1]["remediation"]["status"] == "exhausted"
          and ann2[1]["remediation"]["attempts"] == 3)

# ------------------------------------------------------------ D: escalation ----
with tempfile.TemporaryDirectory() as tmp:
    R._write_state({"service.stale": {"attempts": [now - 3, now - 2, now - 1],
                                      "pending": None}}, tmp)
    pubs = []
    orig_pub = R._publish
    R._publish = lambda kind, **f: pubs.append((kind, f))
    try:
        R.check_once(now=now, data_dir=tmp, collect_fn=lambda: {"issues": ISSUES})
        R.check_once(now=now, data_dir=tmp, collect_fn=lambda: {"issues": ISSUES})
    finally:
        R._publish = orig_pub
    esc = [p for p in pubs if p[0] == "diagnostics.escalation"]
    check("D1 a self-heal that cannot act publishes ONE escalation, not one per pass",
          len(esc) == 1 and esc[0][1].get("code") == "service.stale")
    check("D2 the escalation carries a reason the operator can read",
          "operator" in str(esc[0][1].get("reason") if esc else ""))

with tempfile.TemporaryDirectory() as tmp:
    R._write_state({"service.stale": {"attempts": [now - 3, now - 2, now - 1],
                                      "pending": None, "escalated": True}}, tmp)
    R.check_once(now=now, data_dir=tmp, collect_fn=lambda: {"issues": []})
    st = R._read_state(tmp)
    check("D3 clearing the issue clears the escalation flag (a relapse re-alerts)",
          not st.get("service.stale", {}).get("escalated"))

# ------------------------------------------------------------------ E: WebUI ----
check("E1 the card prints SINCE and HANDLING lines",
      '"Since: "' in UI and '"Handling: "' in UI)
check("E2 the badge tooltip NAMES the issue, its age and who handles it",
      "_first.title" in UI and "since " in UI and "self-heal" in UI)
check("E3 the age is rendered in a human unit, not raw seconds",
      "function _ageLabel(secs)" in UI and '"d " ' in UI)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
