#!/usr/bin/env python3
"""dface37debc4 — new session creation announces itself so an open webui rail shows it

WHY: measured live 2026-12-11. An agent chat created by the CLI/API path
(`agents new`, a job, a dispatch) was written to disk but published NO
`session.created`, and the WebUI rail only reconciles on that event (or a manual
reload). The operator, watching the page, saw no session at all while a real
turn was running in it ("I saw no session in the WebUI"). ONE function creates
every session (`stores.get_or_create_session`), so the announcement belongs
there — and it must fire ONCE per creation, never on every reuse.

Run: python3 tests/acceptance/dface37debc4_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="session-created-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.memory import stores  # noqa: E402

calls = []
_orig = stores.publish
stores.publish = lambda kind, **kw: calls.append((kind, kw))

# A1: creating a NEW session announces it with its id + title.
s = stores.get_or_create_session(None, "announce probe")
created = [kw for kind, kw in calls if kind == "session.created"]
check("A1 creation publishes session.created with the new id and title",
      len(created) == 1 and created[0].get("session") == s["id"]
      and created[0].get("title") == "announce probe", created)

# A2: reusing an EXISTING session must not announce it again (no rail churn).
calls.clear()
again = stores.get_or_create_session(s["id"])
check("A2 reuse of an existing session announces nothing",
      again["id"] == s["id"] and not calls, calls)

# A3: an explicit id created for the first time announces THAT id.
calls.clear()
s2 = stores.get_or_create_session("probe-fixed-id", "explicit")
created2 = [kw for kind, kw in calls if kind == "session.created"]
check("A3 first use of an explicit id announces that id",
      s2["id"] == "probe-fixed-id" and len(created2) == 1
      and created2[0].get("session") == "probe-fixed-id", created2)

# A4: a broken event bus can never fail a creation (the store write wins).
def _boom(kind, **kw):
    raise RuntimeError("event bus down")


stores.publish = _boom
try:
    s3 = stores.get_or_create_session(None, "resilient")
    ok3 = bool(s3.get("id")) and stores.load_session(s3["id"]) is not None
except Exception as e:  # noqa: BLE001
    ok3 = False
    s3 = {"error": str(e)}
check("A4 an event failure never fails the creation", ok3, s3)
stores.publish = _orig

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
