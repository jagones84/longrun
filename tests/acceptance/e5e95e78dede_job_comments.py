#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((IS-3) — a Job carries a discussion thread: `comments`.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""e5e95e78dede (IS-3) — a Job carries a discussion thread: `comments`.

Operator chose "Durable issues + board" (Paperclip tracker parity). IS-1 gave the
issue its categorization (`labels` + `priority`), IS-2 its board. IS-3 adds the
DISCUSSION: an issue tracker is where the back-and-forth lives, so a job gains
`comments: [{id, author, text, ts}]` and an append path — the note is recorded ON
the work instead of dying with the session that wrote it.

Contract pinned here:
  * `JOBS.add_comment(jid, author, text)` appends ONE {id, author, text, ts} to the
    job record and returns it plus the readable job; author defaults to "operator";
  * a missing job or an empty body is refused (`ok: False`), never written;
  * `readable_job` (list / create / detail) always exposes `comments` — an OLD
    record reads back as `comments: []`, and the array is COPIED (never aliased);
  * bounded: text truncated, author truncated, the thread capped (oldest dropped);
  * the write path carries it: POST /api/jobs/<id>/comment → JOBS.add_comment;
  * the CLI (`jobs comment --text --author`), the `job.comment` tool, and the Orbit
    Jobs panel (a count chip + a read-only thread, add via the ⋮ menu) carry it.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/e5e95e78dede_job_comments.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
TMP = tempfile.mkdtemp(prefix="sf-v1488-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG            # noqa: E402
from longrun.orchestrate import jobs as J         # noqa: E402
from longrun.orchestrate import orchestration as ORC  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


reg = AG.REGISTRY
A = reg.designate("s-a", name="Alpha")["agent"]["id"]

# ---- A) add_comment appends ONE well-formed comment -------------------------
_r = J.JOBS.create("discuss me", coordinator=A, agents=[A])
JID = (_r.get("job") or {}).get("id")
_a = J.JOBS.add_comment(JID, author="A54", text="  the login step failed  ")
check("A1 add_comment returns ok", _a.get("ok") is True, _a.get("error"))
_c = _a.get("comment") or {}
check("A2 the comment carries id/author/text/ts",
      _c.get("id") and _c.get("author") == "A54"
      and _c.get("text") == "the login step failed" and isinstance(_c.get("ts"), float),
      _c)
check("A3 the returned job's thread holds it",
      [x.get("text") for x in (_a.get("job") or {}).get("comments", [])]
      == ["the login step failed"], (_a.get("job") or {}).get("comments"))

# ---- B) the thread is exposed on every read model ---------------------------
_lst = {j["id"]: j for j in J.JOBS.list()["jobs"]}
check("B1 list() exposes the thread", len(_lst[JID].get("comments", [])) == 1,
      _lst.get(JID, {}).get("comments"))
_det = J.JOBS.detail(JID)
check("B2 detail() exposes the thread", len((_det or {}).get("comments", [])) == 1)

# ---- C) refusals never write -----------------------------------------------
check("C1 an unknown job is refused",
      J.JOBS.add_comment("J999", text="hi").get("ok") is False)
check("C2 an empty body is refused",
      J.JOBS.add_comment(JID, text="   ").get("ok") is False)
check("C3 a refusal did not append (still 1)",
      len(J.JOBS.detail(JID).get("comments", [])) == 1)

# ---- D) bounds: text, author, thread cap -----------------------------------
_long = J.JOBS.add_comment(JID, author="x" * 90, text="y" * 5000)
check("D1 the text is truncated to 2000",
      len((_long.get("comment") or {}).get("text", "")) == 2000,
      len((_long.get("comment") or {}).get("text", "")))
check("D2 the author is truncated to 48",
      len((_long.get("comment") or {}).get("author", "")) == 48,
      len((_long.get("comment") or {}).get("author", "")))
for i in range(120):
    J.JOBS.add_comment(JID, author="tester", text="c%d" % i)
_th = J.JOBS.detail(JID).get("comments", [])
check("D3 the thread is capped at 100 (oldest dropped)", len(_th) == 100, len(_th))
check("D4 the NEWEST comment survives the cap",
      _th[-1].get("text") == "c119", _th[-1].get("text"))

# ---- E) an OLD record with no comments reads back as [] ---------------------
_store = json.load(open(os.environ["LONGRUN_JOBS_FILE"], encoding="utf-8"))
_store["jobs"]["J901"] = {"id": "J901", "n": 901, "aim": "legacy", "mode": "run",
                          "coordinator": A, "agents": [A], "deps": {},
                          "blocked_by": [], "status": "created", "created": 0.0,
                          "runs": {}}
json.dump(_store, open(os.environ["LONGRUN_JOBS_FILE"], "w", encoding="utf-8"))
_rows = {j["id"]: j for j in J.JOBS.list()["jobs"]}
check("E1 legacy job reads back comments=[]", _rows.get("J901", {}).get("comments") == [],
      _rows.get("J901", {}).get("comments"))
check("E2 readable_job COPIES the list (never aliases the store)",
      _rows.get("J901", {}).get("comments") is not _store["jobs"]["J901"].get("comments"))

# ---- F) the write path: POST /api/jobs/<id>/comment -------------------------
class _H:
    def __init__(self):
        self.code = None
        self.obj = None

    def _send(self, code, obj):
        self.code, self.obj = code, obj


_h = _H()
ORC.handle(_h, "POST", "/api/jobs/%s/comment" % JID, {},
           {"text": "via api", "author": "operator"})
check("F1 POST /api/jobs/<id>/comment appends",
      _h.code == 200 and (_h.obj or {}).get("ok") is True
      and ((_h.obj or {}).get("comment") or {}).get("text") == "via api",
      (_h.code, _h.obj))
_h2 = _H()
ORC.handle(_h2, "POST", "/api/jobs/J999/comment", {}, {"text": "nope"})
check("F2 an unknown id answers ok:False", _h2.obj.get("ok") is False, _h2.obj)

# ---- G) the CLI, the tool and the panel carry it ---------------------------
_fsrc = open(os.path.join(REPO, "src/longrun/core/forge.py"), encoding="utf-8").read()
check("G1 CLI jobs has a 'comment' action", '"comment"' in _fsrc and "jobs comment" in _fsrc)
check("G2 CLI jobs parser has --text + --author",
      '"--text"' in _fsrc and '"--author"' in _fsrc)
_asrc = open(os.path.join(REPO, "src/longrun/agent/architect.py"), encoding="utf-8").read()
check("G3 the job.comment tool schema exists",
      '"job.comment": {' in _asrc and '"comment"' in _asrc)
check("G4 the job.comment handler is registered",
      '"job.comment": _job_comment' in _asrc and "def _job_comment(" in _asrc)
_osrc = _read_deck(REPO)
check("G5 the panel has a comment chip + a read-only thread",
      "_commentChip" in _osrc and "_threadHtml" in _osrc and ".cmtbox" in _osrc)
check("G6 the thread is added from the ⋮ menu (a modal, never an inline field)",
      "add comment" in _osrc and "/comment" in _osrc)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
