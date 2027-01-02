#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a reset/delete of the bound Telegram session must not wipe the channel.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""2c3c184a52f0 — a reset/delete of the bound Telegram session must not wipe the channel.

WHY (measured 2026-12-13, this DGX): the operator issued one instruction —
"/reset all sessions, delete all NO TEAMS agents" — and the Architect ran
`sessions.reset {session:AX}` (transcript only, correct) AND THEN
`agent.delete {agent:AX}`. `events.db` shows the chain exactly:

    1797199449.577 tables.reset{"session":"AX"} -> 1797199449.666 session.cleared{"session":"telegram"}
    1797199499.316 agent.delete{"agent":"AX"}    -> 1797199518.029 session.deleted{"session":"telegram"}

The `sessions.reset` was harmless (chat object only). The DELETION was not: it
ran `telegram.on_session_deleted`, which resets `<data home>/telegram.json`, so
the bot identity AND the paired operator chat were destroyed and the channel had
to be re-onboarded from scratch. A "reset" must never reach that.

Contract:
  A) while the channel is onboarded, deleting the bound session is REFUSED and
     the binding (bot + paired) is untouched;
  B) `agent.delete` of the bound resident is REFUSED through the same guard;
  C) an ordinary session still deletes;
  D) `logout()` releases the guard, so the operator can still drop the channel;
  E) `is_bound` is the ONE predicate both guards read (no second copy).

Deterministic: temp data dir, no shell executed, no model, no server, no network.
Run: python3 tests/acceptance/2c3c184a52f0_the_telegram_bound_session_cannot_be_deleted_or_agent_deleted_so_a_reset_never_wipes_the_channel_binding.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-2c3c184a52f0-")
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
for d in ("graphs", "edits", "runs", "cfg"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_TELEGRAM"] = os.path.join(TMP, "telegram.json")
os.environ["LONGRUN_GRAPH_DIR"] = TMP
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402
from longrun.core import httpapi  # noqa: E402
from longrun.core.telegram import binding  # noqa: E402
from longrun.core import telegram as tg  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def arm():
    """Onboard the channel: enabled + a bot identity + one paired operator chat."""
    doc = binding.load()
    doc["enabled"] = True
    doc["mode"] = "paired"
    doc["bot"] = {"id": 9228489781, "username": "Jago_agent"}
    doc["paired"] = [{"chat_id": 4242, "name": "operator"}]
    binding.save(doc)


# a session file must exist for a delete to be meaningful
sid = server.get_or_create_session(None, title="2c3c184a52f0")["id"]
server.get_or_create_session("telegram", title="Telegram")

# ── A · bound session delete is refused, binding untouched ──────────────────
arm()
before = binding.load()
check("A0 is_bound names the bound session", tg.is_bound("telegram") is True)
res = httpapi.delete_session("telegram")
check("A1 delete refused", res.get("ok") is False, res)
check("A2 refusal is explicit", res.get("status") == 409, res)
after = binding.load()
check("A3 binding still enabled", after.get("enabled") is True, after)
check("A4 pairing preserved",
      [p.get("chat_id") for p in (after.get("paired") or [])] == [4242], after)
check("A5 bot identity preserved",
      (after.get("bot") or {}).get("username") == "Jago_agent", after)
check("A6 no binding reset", before.get("enabled") == after.get("enabled"))

# ── B · agent.delete routes through the SAME guard ──────────────────────────
src = open(os.path.join(REPO, "src", "longrun", "agent", "architect.py"),
           encoding="utf-8").read()
check("B1 _agent_delete consults is_bound (one predicate)",
      "is_bound(" in src)
check("B2 no second 'binding.reset' was added to a delete path",
      src.count("binding.reset(") == 0)

# ── C · an ordinary session still deletes ───────────────────────────────────
res = httpapi.delete_session(sid)
check("C1 ordinary session still deletable", res.get("ok") is True, res)

# ── D · logout releases the guard so the operator can drop the channel ───────
tg.logout()
check("D1 is_bound false after logout", tg.is_bound("telegram") is False)
res = httpapi.delete_session("telegram")
check("D2 bound session deletable after logout", res.get("ok") is True, res)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
