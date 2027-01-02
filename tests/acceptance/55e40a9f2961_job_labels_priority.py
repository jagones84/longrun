#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((IS-1) — a Job carries the issue's categorization: `labels` + `priority`.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""55e40a9f2961 (IS-1) — a Job carries the issue's categorization: `labels` + `priority`.

Operator chose "Durable issues + board" (Paperclip tracker parity). Gap analysis:
the Job (JN) already IS the durable issue (id + status lifecycle + assignee +
subjobs + relations); what was MISSING is the tracker metadata — `labels` (tags)
and `priority` (Paperclip's fixed 0–4 scale), plus the write paths to set them.

Contract pinned here:
  * `JOBS.create`/`JOBS.update` store `labels` (trimmed, deduped case-insensitively,
    ≤12 items, each ≤24 chars) and `priority` (int 0–4, clamped; 0 = none);
  * `readable_job` (list / create / update / detail) always exposes both, so an OLD
    record reads back as `labels: [], priority: 0`;
  * a non-list / junk value never raises — it degrades to [] / 0;
  * the write paths carry them: POST /api/jobs, PATCH /api/jobs (→ JOBS.update),
    the CLI (`jobs new --labels --priority`, `jobs set`), and the `job.create` /
    `job.update` tool schemas;
  * the Orbit Jobs panel renders them.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/55e40a9f2961_job_labels_priority.py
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
TMP = tempfile.mkdtemp(prefix="sf-v1486-")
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

# ---- A) create stores + normalizes labels and priority ----------------------
_r = J.JOBS.create("categorize me", coordinator=A, agents=[A],
                   labels=["security", " UI ", "security", "", "ui"],
                   priority=2)
check("A1 create returns ok", _r.get("ok") is True, _r.get("error"))
_j = _r.get("job") or {}
check("A2 labels trimmed + deduped (case-insensitive) + blanks dropped",
      _j.get("labels") == ["security", "UI"], _j.get("labels"))
check("A3 priority stored as given", _j.get("priority") == 2, _j.get("priority"))
JID = _j.get("id")

# ---- B) defaults when nothing is given --------------------------------------
_r2 = J.JOBS.create("plain", coordinator=A, agents=[A])
_j2 = _r2.get("job") or {}
check("B1 default labels = []", _j2.get("labels") == [], _j2.get("labels"))
check("B2 default priority = 0", _j2.get("priority") == 0, _j2.get("priority"))

# ---- C) priority clamps to 0..4, junk degrades to 0 -------------------------
check("C1 priority 9 clamps to 4", J._clean_priority(9) == 4)
check("C2 priority -3 clamps to 0", J._clean_priority(-3) == 0)
check("C3 priority 'x' degrades to 0", J._clean_priority("x") == 0)
check("C4 priority '3' (string int) accepted", J._clean_priority("3") == 3)

# ---- D) label bounds --------------------------------------------------------
check("D1 a bare string is accepted as ONE label",
      J._clean_labels("solo") == ["solo"], J._clean_labels("solo"))
many = J._clean_labels(["l%d" % i for i in range(30)])
check("D2 at most 12 labels kept", len(many) == 12, len(many))
check("D3 each label capped at 24 chars",
      J._clean_labels(["x" * 60])[0] == "x" * 24, len(J._clean_labels(["x" * 60])[0]))

# ---- E) update edits labels/priority ----------------------------------------
_r3 = J.JOBS.update(JID, labels=["done"], priority=1)
check("E1 update sets labels", (_r3.get("job") or {}).get("labels") == ["done"],
      (_r3.get("job") or {}).get("labels"))
check("E2 update sets priority", (_r3.get("job") or {}).get("priority") == 1)
_r4 = J.JOBS.update(JID, aim="renamed")
check("E3 update WITHOUT labels keeps them",
      (_r4.get("job") or {}).get("labels") == ["done"],
      (_r4.get("job") or {}).get("labels"))
check("E4 update WITHOUT priority keeps it",
      (_r4.get("job") or {}).get("priority") == 1)

# ---- F) an OLD record (no labels/priority) reads back with the defaults ------
_store = json.load(open(os.environ["LONGRUN_JOBS_FILE"], encoding="utf-8"))
_store["jobs"]["J900"] = {"id": "J900", "n": 900, "aim": "legacy", "mode": "run",
                          "coordinator": A, "agents": [A], "deps": {},
                          "blocked_by": [], "status": "created", "created": 0.0,
                          "runs": {}}
json.dump(_store, open(os.environ["LONGRUN_JOBS_FILE"], "w", encoding="utf-8"))
_rows = {j["id"]: j for j in J.JOBS.list()["jobs"]}
check("F1 legacy job reads back labels=[]",
      _rows.get("J900", {}).get("labels") == [], _rows.get("J900", {}).get("labels"))
check("F2 legacy job reads back priority=0",
      _rows.get("J900", {}).get("priority") == 0, _rows.get("J900", {}).get("priority"))

# ---- G) the write paths carry them ------------------------------------------

# G1 — POST /api/jobs passes labels/priority into JOBS.create
class _H:
    def __init__(self):
        self.code = None
        self.obj = None

    def _send(self, code, obj):
        self.code, self.obj = code, obj


_h = _H()
ORC.handle(_h, "POST", "/api/jobs",
           {}, {"aim": "via api", "agents": [A], "labels": ["api"], "priority": 3})
check("G1 POST /api/jobs carries labels + priority",
      _h.code == 200 and (_h.obj.get("job") or {}).get("labels") == ["api"]
      and (_h.obj.get("job") or {}).get("priority") == 3,
      (_h.code, (_h.obj or {}).get("job", {}).get("labels")))

# G2 — PATCH /api/jobs updates them
_h2 = _H()
_patch_job = _h.obj["job"]["id"]
ORC.handle(_h2, "PATCH", "/api/jobs", {}, {"id": _patch_job, "labels": ["patched"],
                                           "priority": 4})
check("G2 PATCH /api/jobs updates labels + priority",
      _h2.code == 200 and (_h2.obj.get("job") or {}).get("labels") == ["patched"]
      and (_h2.obj.get("job") or {}).get("priority") == 4,
      (_h2.code, _h2.obj))

# G3 — the route is declared once in forge.ROUTES
_fsrc = open(os.path.join(REPO, "src/longrun/core/forge.py"), encoding="utf-8").read()
check("G3 forge.ROUTES declares api_jobs_patch",
      '"api_jobs_patch"' in _fsrc and '("PATCH", "/api/jobs")' in _fsrc)
check("G4 CLI jobs parser has --labels + --priority",
      "--labels" in _fsrc and "--priority" in _fsrc)
check("G5 CLI jobs has a 'set' action", '"set"' in _fsrc and "jobs set" in _fsrc.lower() or
      '"set"' in _fsrc)

# G6 — the architect tool schemas carry the fields
_asrc = open(os.path.join(REPO, "src/longrun/agent/architect.py"), encoding="utf-8").read()
check("G6 job.create + job.update schemas expose labels & priority",
      _asrc.count('"labels"') >= 2 and _asrc.count('"priority"') >= 2,
      (_asrc.count('"labels"'), _asrc.count('"priority"')))

# G7 — the panel renders them
_osrc = _read_deck(REPO)
check("G7 the Orbit Jobs panel renders labels + priority",
      "job-labels" in _osrc and "jpri" in _osrc and "_tagHtml" in _osrc)
check("G8 the live filter matches labels",
      "j.labels" in _osrc)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
