#!/usr/bin/env python3
"""f9eda2e15f59 — a session RENAMED mid-turn keeps its title when the turn saves.

Measured 2026-12-07 on the `architect` session: `session.rename` returned OK, the
file it wrote carried the new title, and one read later the OLD title was back on
disk. Root cause is the same race `model` had on 2026-11-02: a turn loads the
session at its START and writes the WHOLE dict at its end (and on every tool
card), so the running copy overwrote a field another owner had already changed.
`stores.LIVE_OPERATOR_FIELDS` is the defence — the owner endpoint records the
value, `save_session` re-applies it — and `title` was missing from that tuple,
so the defence never armed for a rename.

Contract:
  A `title` is a LIVE operator field (the list that save_session re-applies)
  B an owner endpoint records it: after `live_fields_changed`, a STALE copy's
    `save_session` writes the NEW title, not the old one
  C the value survives several stale writes (a turn saves on every tool card)
  D a session nobody renamed is untouched (no invented field)
  E the same holds for a title changed while the turn is mid-flight and then
    re-read from disk (the round trip the operator actually sees)

Deterministic and offline: a temporary data dir, no model, no network.
Run: python3 tests/acceptance/f9eda2e15f59_title_is_a_live_field.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1713-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores      # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


SID = "v1713sid"
OLD = "session v1713s"
NEW = "Renamed while the turn ran"


# ---- A) the field is in the live list ---------------------------------------
check("A1 `title` is a LIVE operator field",
      "title" in stores.LIVE_OPERATOR_FIELDS, stores.LIVE_OPERATOR_FIELDS)

# ---- B) a stale copy cannot resurrect the old title ------------------------
base = {"id": SID, "title": OLD, "messages": [], "tool_cards": [], "injects": []}
stores.save_session(dict(base))
stale = stores.load_session(SID)          # the running turn's snapshot
stores.live_fields_changed(SID, title=NEW)
stale["title"] = OLD                      # the turn still believes the old title
stores.save_session(stale)
on_disk = (stores.load_session(SID) or {}).get("title")
check("B1 a stale turn save keeps the NEW title", on_disk == NEW, on_disk)

# ---- C) it survives repeated stale writes (a save per tool card) -----------
for i in range(3):
    s = dict(base)
    s["title"] = OLD
    s["messages"] = [{"role": "user", "content": "card %d" % i}]
    stores.save_session(s)
after = (stores.load_session(SID) or {}).get("title")
check("C1 three later stale saves still carry the NEW title", after == NEW, after)

# ---- D) no invention: a session nobody renamed is untouched ----------------
OTHER = "v1713other"
stores.save_session({"id": OTHER, "title": "Untouched", "messages": [],
                     "tool_cards": [], "injects": []})
plain = stores.load_session(OTHER) or {}
plain["messages"] = [{"role": "user", "content": "hi"}]
stores.save_session(plain)
kept = (stores.load_session(OTHER) or {}).get("title")
check("D1 an un-renamed session keeps its own title", kept == "Untouched", kept)

# ---- E) the round trip the operator sees -----------------------------------
writer = stores.load_session(SID) or {}
stores.live_fields_changed(SID, title="Third title")
writer["title"] = NEW
stores.save_session(writer)
seen = (stores.load_session(SID) or {}).get("title")
check("E1 a second rename in the same process also wins", seen == "Third title", seen)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
