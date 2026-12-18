#!/usr/bin/env python3
"""da2da72bd5f4 — routine.create/update forward `cron` and `name` so a calendar routine can be scheduled.

autodebug 20261217-0715 (muse-skills-video): the registry
(`orchestrate/routines.py` `REGISTRY.create(..., cron=None, name=None)`) accepts and
validates a cron, but the tool layer dropped the field: `_routine_create` passed
only every_seconds/model, the schema listed no `cron`, and `routine.update` never
forwarded `cron`/`name`. A monthly `0 5 1 * *` routine could not be created by any
agent — the caller had to fall back to a 30-day interval, which drifts on the
creation time-of-day.

Locked here (isolated routine store — deterministic, no model, no server):
  A) the tool schemas DECLARE cron (both verbs) and name; every_seconds is no
     longer a hard required (a cron cadence is enough);
  B) `_routine_create` with a cron stores it and leaves every_seconds None;
  C) `_routine_update` retargets a routine onto a cron (and back to an interval);
  D) an invalid cron is still refused; the registry stays the ONE validator.
Run: python3 tests/acceptance/da2da72bd5f4_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-da2da-")
for k, v in {
    "LONGRUN_ROUTINES_FILE": os.path.join(TMP, "routines.json"),
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
    "LONGRUN_MESSAGES_DIR": os.path.join(TMP, "messages"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import architect as L            # noqa: E402
from longrun.orchestrate import routines as routines_mod   # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# the roster hop is not what this test is about
L._resolve_agent_session = lambda a: ("session-da2da72bd5f4", {"id": "A1"})
routines_mod._canonical_agent = lambda a: (True, "A1")

# ---- A) the schemas DECLARE the cadence the registry accepts -------------------
for verb in ("routine.create", "routine.update"):
    props = (L.TOOL_SCHEMAS.get(verb) or {}).get("properties") or {}
    check("A1 %s declares cron" % verb, "cron" in props, sorted(props))
    check("A2 %s declares name" % verb, "name" in props, sorted(props))
create_schema = L.TOOL_SCHEMAS["routine.create"]
check("A3 every_seconds is no longer the only cadence required",
      "every_seconds" not in list(create_schema.get("required") or []),
      create_schema.get("required"))
alts = list(create_schema.get("anyOf") or [])
check("A4 an anyOf branch pairs aim+every_seconds and aim+cron",
      {"required": ["aim", "every_seconds"]} in alts
      and {"required": ["aim", "cron"]} in alts, alts)
check("A5 the goal alias gets the same two cadence branches",
      {"required": ["goal", "every_seconds"]} in alts
      and {"required": ["goal", "cron"]} in alts, alts)

# ---- B) a cron routine is created with the cron stored ------------------------
res = L._routine_create({"agent": "A1", "aim": "monthly skill review",
                         "cron": "0 5 1 * *", "name": "skill-value-review"})
rec = res.get("routine") or {}
check("B1 create with cron succeeds", res.get("ok") is True, res.get("error"))
check("B2 the cron is stored", rec.get("cron") == "0 5 1 * *", rec.get("cron"))
check("B3 the interval is None (one cadence at a time)",
      rec.get("every_seconds") is None, rec.get("every_seconds"))
check("B4 the name is stored", rec.get("name") == "skill-value-review", rec.get("name"))
import datetime as _dt                              # noqa: E402
_nr = _dt.datetime.fromtimestamp(float(rec.get("next_run") or 0))
check("B5 next_run lands ON the cron (05:00 on the 1st), not on an interval",
      _nr.hour == 5 and _nr.minute == 0 and _nr.day == 1, _nr.isoformat())
check("B6 the registry's own cron helper agrees with next_run",
      abs(float(rec.get("next_run") or 0)
          - float(routines_mod.cron_next("0 5 1 * *", rec.get("created") or 0)
                  or 0)) < 1.5,
      (rec.get("next_run"), rec.get("created")))

# ---- C) update retargets onto a cron and back to an interval -------------------
upd = L._routine_update({"routine": rec["id"], "cron": "30 6 * * 1-5"})
got = (L._routine_get({"routine": rec["id"]}) or {}).get("routine") or {}
check("C1 update sets a new cron", upd.get("ok") is True
      and got.get("cron") == "30 6 * * 1-5", (upd, got.get("cron")))
back = L._routine_update({"routine": rec["id"], "every_seconds": 900})
got2 = (L._routine_get({"routine": rec["id"]}) or {}).get("routine") or {}
check("C2 update back to an interval clears the cron",
      back.get("ok") is True and got2.get("every_seconds") == 900
      and not got2.get("cron"), (back, got2.get("cron"), got2.get("every_seconds")))
named = L._routine_update({"routine": rec["id"], "name": "renamed-routine"})
got3 = (L._routine_get({"routine": rec["id"]}) or {}).get("routine") or {}
check("C3 update sets the name", named.get("ok") is True
      and got3.get("name") == "renamed-routine", (named, got3.get("name")))
# the cron="" clear path the schema documents: clear the cron, keep the interval
clr = L._routine_update({"routine": rec["id"], "cron": "", "every_seconds": 600})
got4 = (L._routine_get({"routine": rec["id"]}) or {}).get("routine") or {}
check("C4 cron='' clears the cron and falls back to the interval",
      clr.get("ok") is True and not got4.get("cron")
      and got4.get("every_seconds") == 600, (clr, got4.get("cron"), got4.get("every_seconds")))

# ---- D) an invalid cron is still refused by the registry ----------------------
bad = L._routine_create({"agent": "A1", "aim": "never", "cron": "0 0 30 2 *"})
check("D1 an impossible cron is refused (registry stays the validator)",
      bad.get("ok") is False and "cron" in str(bad.get("error") or "").lower(),
      bad.get("error"))
bad_upd = L._routine_update({"routine": rec["id"], "cron": "0 0 30 2 *"})
check("D2 update refuses an impossible cron too",
      bad_upd.get("ok") is False
      and "cron" in str(bad_upd.get("error") or "").lower(), bad_upd.get("error"))
# one cadence at a time: both at once resolves to the cron (the registry's own
# precedence, asserted instead of assumed — a future change that starts keeping
# BOTH fields would be a silent double-schedule).
both = L._routine_create({"agent": "A1", "aim": "both", "cron": "0 5 1 * *",
                          "every_seconds": 300})
_brec = both.get("routine") or {}
check("D3 both cadences at once keeps ONLY the cron",
      both.get("ok") is True and _brec.get("cron") == "0 5 1 * *"
      and _brec.get("every_seconds") is None, both)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
