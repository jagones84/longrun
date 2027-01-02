#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a headless turn on the OPEN session must reach the screen, and a job) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0d6f35b491d6 — a headless turn on the OPEN session must reach the screen, and a job
must not be "accepted" without its coordinator's reply (JAG-310).

Observed bug: the user watched the coordinator's session, saw the injected
"Team results:" prompt as the LAST message, and NO reply — "the coordinator
received a report but never replied". On disk the reply WAS persisted (chat.done,
5096 chars). Root cause (two independent holes):

  1. UI delivery: `attachIfRunning` ran only at session open/switch, and the
     global feed handler printed a one-line "user" note + `loadCtx()` — it never
     followed the turn and never rendered the answer. A turn that STARTS on an
     already-open session but was not begun by this browser (a headless JOB turn
     or a routine) was therefore invisible until a manual reload.
  2. Acceptance: `_run_agent` fell back to the last assistant message of the
     WHOLE session, so a job whose coordinator produced no NEW reply was still
     marked `done` with a STALE/duplicate answer.

Locked here:
  * the feed follows the open session's turn (attach) and pulls the reply on done;
  * `_run_agent` only ever returns THIS turn's reply (never a stale one);
  * `_run` refuses to mark a job `done` when the coordinator produced no reply.

Deterministic, no browser, no model. Run: python3 tests/0d6f35b491d6_agent_turn_delivery.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (M1-M3).

    Same contract used across the suite: the asset list is parsed from
    index.html itself and wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-v310-")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.orchestrate import jobs  # noqa: E402

OLD = {"role": "assistant", "content": "OLD REPLY from a previous run"}


class FakeSrv:
    """Minimal server stand-in: one headless turn that appends `turn_add`."""

    def __init__(self, msgs, turn_add):
        self.msgs = list(msgs)
        self.turn_add = list(turn_add)

    def get_or_create_session(self, sid):
        return {"id": sid, "messages": list(self.msgs)}

    def load_session(self, sid):
        return {"id": sid, "messages": list(self.msgs)}

    def chat_stream_gen(self, sess, message, model, mark, autonomous, jid,
                        sender=None, subjob=None, plan_only=False, parent_event=None,
                        sender_session=None):
        # 2026-12-13: the real `httpapi.chat_stream_gen` gained `parent_event`
        # (the job-activity bridge `d22ec1e9`, so a delegated turn republishes its
        # frames into the launching chat). This double must match the real
        # signature or `_run_agent` dies `TypeError: unexpected keyword 'parent_event'`.
        # 2026-12-27: `_run_agent` also forwards `sender_session=` (the dispatcher's
        # session id); accept it or the same TypeError returns.
        self.msgs = self.msgs + list(self.turn_add)
        return iter(())


_orig_srv = jobs._srv

# (a) a turn that produced NOTHING must NOT return the stale previous reply -------
jobs._srv = lambda: FakeSrv([OLD], [])
out = jobs.JOBS._run_agent("s1", "Team results: ...", model="m", jid=None)
check("a turn with no reply returns EMPTY, not a stale previous reply",
      out == "", "out=%r" % out)

# (b) a turn that DID reply returns THIS turn's reply -----------------------------
jobs._srv = lambda: FakeSrv([OLD], [{"role": "assistant", "content": "NEW REPLY this turn"}])
out = jobs.JOBS._run_agent("s1", "Team results: ...", model="m", jid=None)
check("a turn that replied returns THIS turn's reply",
      out == "NEW REPLY this turn", "out=%r" % out)

# (c) the substantial reply of THIS turn wins over a trailing summary -------------
jobs._srv = lambda: FakeSrv([OLD], [{"role": "assistant", "content": "DELIVERABLE " + "x" * 500},
                                    {"role": "assistant", "content": "done"}])
out = jobs.JOBS._run_agent("s1", "go", model="m", jid=None)
check("the substantial reply of THIS turn wins", out.startswith("DELIVERABLE"), "out=%r" % out[:40])

jobs._srv = _orig_srv

# (d) _run must REFUSE to accept a job whose coordinator produced no reply --------
from longrun.agent import agents as agents_mod  # noqa: E402

agents_mod.REGISTRY.designate("coordX", name="Coord", role="orchestrator")
aid = agents_mod.REGISTRY.get("coordX")["id"]      # e.g. "A1" (create takes AGENT ids)
jid = jobs.JOBS.create("goal X", coordinator=aid, agents=[aid])["job"]["id"]
jobs.JOBS._run_agent = lambda *a, **k: ""          # the coordinator answers NOTHING
jobs.JOBS._run(jid)
st = (jobs.JOBS.get(jid) or {}).get("status")
check("a job is NOT accepted when the coordinator answers nothing",
      st == "error", "st=%r" % st)

jid2 = jobs.JOBS.create("goal Y", coordinator=aid, agents=[aid])["job"]["id"]
jobs.JOBS._run_agent = lambda *a, **k: "FINAL ANSWER"
jobs.JOBS._run(jid2)
st2 = (jobs.JOBS.get(jid2) or {}).get("status")
check("a job IS accepted when the coordinator answers", st2 == "done", "st=%r" % st2)

# ------------------------------------------------------------------ source locks
j = read("src", "longrun", "orchestrate/jobs.py")
check("the reply is extracted from THIS turn only",
      # 2026-11-08: the slice is anchored on this turn's own user message
      # (`_turn_tail`), which is stronger than the raw count `[before:]` — it
      # survives a turn that started while the worker waited for the lock.
      '_best_reply(self._turn_tail(s.get("messages") or [], before,' in j
      and "def _turn_tail(" in j)
check("the whole-session stale fallback is gone",
      'for m in reversed(s.get("messages", [])):' not in j
      and "for m in reversed(turn):" not in j)
check("a job is refused when the coordinator produced no reply",
      "coordinator produced no final reply" in j)

ui = _read_spa(REPO)
# 05c68d0 (2026-11-10, "Keep the operator's own message in the chat") split the old
# one-line attach into an early return + render + attach, still inside the GLOBAL
# feed's `chat.user` listener (the last one in the file; the send path has its own).
_chat_user = ui[ui.rindex('es.addEventListener("chat.user"'):]
_chat_user = _chat_user[:_chat_user.index("});")]
check("the feed follows a turn that starts on the open session",
      "if (!d.session || d.session !== sessionId) return;" in _chat_user
      and "attachIfRunning(sessionId);" in _chat_user)
check("the feed pulls the reply when the turn ends off-stream",
      "function _rebuildOnFeedDone(sid)" in ui and "_rebuildOnFeedDone(d.session);" in ui)
check("the old one-line-only chat.done handler is gone",
      'es.addEventListener("chat.done", () => { push("💬 chat done"); loadCtx(); });' not in ui)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

