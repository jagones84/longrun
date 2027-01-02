#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a delegated job worker turn carries the dispatcher's session id so its chat links back to the di) — pins wording/structure/call-shape in core, orchestrate, src/longrun/core; drift reddens it with the behaviour intact
"""3ef02f5780df — a delegated job worker turn carries the dispatcher's session id so its chat links back to the dispatch card

WHY: the WebUI builds the "back to the dispatch card" link from the turn's
`sender_session` (`03-pwa.js` `who()`: `if (sender && senderSession) _whoLink(...)`).
A DELEGATED worker turn passed only `sender` — the human-readable LABEL — and
never the dispatcher's session id, so a worker's chat showed WHO asked it (fixed
2026-12-26) but offered NO one-click link back to the dispatch. The origin
session was already resolved live (`jobs._one_impl` -> `_psid`); it was simply
never threaded through `_run_agent` into `chat_stream_gen`, which from then on
already carries `sender_session` end to end (transcript meta + `chat.user` SSE).

Deterministic: no model, server, network or browser. The one behavioural check
patches `jobs._srv` with a fake and restores it.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# ------------------------------------------------- the delegated WORKER turn ---
from longrun.orchestrate import jobs as jobs_mod  # noqa: E402
from longrun.core import api_v02  # noqa: E402

_captured = {}
_orig_srv = jobs_mod._srv
_orig_gate = api_v02.usd_gate


class _FakeSrv:
    """Stands in for the `server` facade: only the three names `_run_agent` reads."""

    def get_or_create_session(self, sid):
        return {"id": sid, "messages": []}

    def load_session(self, sid):
        return {"id": sid, "messages": []}

    def chat_stream_gen(self, sess, message, model, mark, **kw):
        _captured.update(kw)
        _captured["_sess"] = sess["id"]
        _captured["_message"] = message
        return iter(())


try:
    jobs_mod._srv = lambda: _FakeSrv()
    api_v02.usd_gate = lambda sid: {"over": False}
    jobs_mod.JOBS._run_agent(
        "worker-session", "do the thing",
        sender="A23 (Research Lead)", subjob="J168.1",
        sender_session="dispatcher-session")
finally:
    jobs_mod._srv = _orig_srv
    api_v02.usd_gate = _orig_gate

check("A1 the delegated turn forwards the dispatcher's session id to chat_stream_gen",
      _captured.get("sender_session") == "dispatcher-session", _captured)
check("A2 the sender LABEL and subjob id still ride the same turn (unchanged)",
      _captured.get("sender") == "A23 (Research Lead)"
      and _captured.get("subjob") == "J168.1", _captured)
check("A3 the turn is still marked autonomous for this session",
      _captured.get("autonomous") is True and _captured.get("_sess") == "worker-session",
      _captured)

# ------------------------------------------------------------- the wiring -----
JOBS_SRC = _read("src", "longrun", "orchestrate", "jobs.py")
HTTPAPI = _read("src", "longrun", "core", "httpapi.py")
PWA = _read("webui", "assets", "app", "03-pwa.js")

check("B1 _one_impl derives the dispatcher's session (self-link excluded) and passes it on",
      '_sender_sid = _psid if (_psid and _psid != sid) else ""' in JOBS_SRC
      and "sender_session=_sender_sid" in JOBS_SRC)
check("B2 _run_agent accepts sender_session and hands it to chat_stream_gen",
      "plan_only=False, parent_event=None, sender_session=None" in JOBS_SRC
      and "sender_session=sender_session" in JOBS_SRC)
check("B3 the downstream canvas is already wired (httpapi publishes it; the SPA links on it)",
      '"sender_session": sender_session' in HTTPAPI
      # 2026-01-01: who() now splits the sender into its three attribution states; the
      # back-link belongs to the recorded FOREIGN sender (`_aff`), never to unauthored
      # or operator turns (see 8ddbf4f6d0e6).
      and "if (_aff && senderSession) _whoLink(d, senderSession);" in PWA)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
