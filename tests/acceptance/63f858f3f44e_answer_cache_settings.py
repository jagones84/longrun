#!/usr/bin/env python3
"""63f858f3f44e: the Settings ▸ Harness "Answer cache" card exists and WORKS — it shows
the live value, flipping it writes the same sparse overlay and goes live with no
restart, and a bad value is refused. Source: S-2026-12-04-005.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1528-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import settings  # noqa: E402
from longrun.model import answer_cache as ac  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _sec():
    return next((s for s in settings.view()["sections"] if s["file"] == "tools.yaml"), None)


# --- the card ---------------------------------------------------------------
sec = _sec()
check("1a a tools.yaml section is published", sec is not None)
check("1b it is the answer-cache card on the Harness panel",
      sec and sec["id"] == "answer_cache" and sec["panel"] == "harness", sec and sec["id"])
paths = sorted(f["path"] for f in (sec["fields"] if sec else []))
check("1c the three fields are the switch, the TTL and the cap",
      paths == ["answer_cache.enabled", "answer_cache.max_entries", "answer_cache.ttl_secs"], paths)
check("1d the live value is OFF by default", sec and sec["values"]["answer_cache.enabled"] is False,
      sec and sec["values"])
check("1e the reader agrees it is off", ac.enabled() is False)

# --- flipping it on: writes the overlay and goes live, no restart ------------
res = settings.update({"file": "tools.yaml", "values": {"answer_cache.enabled": True}})
check("2a the save is accepted", res.get("ok") is True, res.get("error"))
check("2b the switch is LIVE immediately (no restart)", ac.enabled() is True)
_overlay = os.path.join(os.environ["LONGRUN_DATA_DIR"], "tools.overlay.yaml")
check("2c the sparse overlay was written (never the shipped file)", os.path.exists(_overlay))
check("2d the card now reports the new value", _sec()["values"]["answer_cache.enabled"] is True)
check("2e saving did NOT touch config/tools.yaml",
      not os.path.exists(os.path.join(os.environ["LONGRUN_CONFIG_DIR"], "tools.yaml")))

# --- a bad value is refused ------------------------------------------------
check("3a an unknown field is refused",
      settings.update({"file": "tools.yaml", "values": {"answer_cache.nope": 1}}).get("ok") is False)
check("3b a non-integer TTL is refused",
      settings.update({"file": "tools.yaml", "values": {"answer_cache.ttl_secs": "xx"}}).get("ok") is False)
check("3c an out-of-range cap is refused",
      settings.update({"file": "tools.yaml", "values": {"answer_cache.max_entries": -1}}).get("ok") is False)

# --- flipping it back off restores the default ------------------------------
res = settings.update({"file": "tools.yaml", "values": {"answer_cache.enabled": False}})
check("4a the revert is accepted", res.get("ok") is True, res.get("error"))
check("4b back to the OFF default", ac.enabled() is False)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
