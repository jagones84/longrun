#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Team derivation + job-by-recipient + the simplified Orbit page (JAG-293).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5160c6071509 — Team derivation + job-by-recipient + the simplified Orbit page (JAG-293).

Locked here:
  * `team_of(ref)` = the agent plus its DIRECT reports (a job's auto team);
  * POST /api/jobs with `assignee` derives agents + coordinator from the org chart;
  * the simplified Orbit page: agents table (model + reports-to), a graphical
    org chart, a job form (goal + assignee); the old panels are gone; every id
    used by the JS exists in the markup.

Deterministic, no live model. Run: python3 tests/5160c6071509_orbit_simple.py
"""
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
sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-v291-")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


from longrun.agent import agents  # noqa: E402
from longrun.orchestrate import orchestration  # noqa: E402

AR = agents.REGISTRY
# 2026-11-08: A1 is RESERVED for the harness supervisor; read the minted ids.
A1 = AR.designate("sess-a", name="Ana", role="analyst")["agent"]["id"]
A2 = AR.designate("sess-b", name="Bob", reports_to=A1)["agent"]["id"]
A3 = AR.designate("sess-c", name="Cy", reports_to=A1)["agent"]["id"]
A4 = AR.designate("sess-d", name="Dee", reports_to=A2)["agent"]["id"]

# --- team_of = self + direct reports ---------------------------------------
check("team_of is the agent plus its DIRECT reports", AR.team_of(A1) == [A1, A2, A3])
check("team_of of a leaf is just itself", AR.team_of(A4) == [A4])
check("team_of of an unknown agent is empty", AR.team_of("A999") == [])


class FakeHandler:
    def __init__(self):
        self.sent = None

    def _send(self, code, obj, ctype=None):
        self.sent = {"code": code, "obj": obj}
        return True


# --- API: a job assigned to an agent derives its team ----------------------
fh = FakeHandler()
ok = orchestration.handle(fh, "POST", "/api/jobs", {}, {"goal": "build it", "assignee": A1})
job = fh.sent["obj"]["job"]
# 1ff7d486083f: the derived team is the assignee's ORG SUBTREE, not only its direct
# reports — `subjob_depth` (config/jobs.yaml, default 3) decides how deep. The
# fixture has A4 (Dee) reporting to A2 (Bob), so the job now covers her too and
# her subjob nests as JN.2.1.
check("POST /api/jobs with assignee derives the org subtree + coordinator",
      ok and job["agents"] == [A1, A2, A3, A4] and job["coordinator"] == A1,
      str(job["agents"]))
check("the derived job is coordinator mode", job["mode"] == "coordinator")

fh = FakeHandler()
ok = orchestration.handle(fh, "POST", "/api/jobs", {}, {"goal": "x", "assignee": "A999"})
check("a job for an unknown agent is refused", ok and fh.sent["obj"]["ok"] is False)

# --- UI wiring -------------------------------------------------------------
ui = _read_deck(REPO)
check("the agents table has a model + reports-to control (64dc10710223: compact value buttons)",
      'id="agBody"' in ui and 'data-aedit="model"' in ui and 'data-aedit="reports_to"' in ui)
check("agents are creatable with +",
      # 2026-11-08: the label is short now ("＋ agent") so the Agents bar fits ONE row
      # in a narrow panel; the accessible name and the form handler are unchanged.
      'id="agNew"' in ui and '＋ agent' in ui and 'aria-label="new agent"' in ui)
check("the job form is aim + assignee",
      'id="jobGoal"' in ui and 'id="jobTo"' in ui and "{aim, assignee}" in ui)
check("routines + feed are kept", 'id="rtCreate"' in ui and 'id="feed"' in ui)
check("the old panels are gone",
      "Tactical Task Graph" not in ui and "Model Bay" not in ui
      and "Decision queue" not in ui and "class BoardView" not in ui
      and "class ModelBayView" not in ui)

import re  # noqa: E402
_ids = set(re.findall(r'\$\("([A-Za-z0-9_]+)"\)', ui))
# 2026-12-13: `rtAgent`/`rtGoal` are DOCUMENTED legacy fallbacks, not dangling
# ids — the routine aim + agent picker moved from the inline bar into the Edit
# Automation Task modal (`.rt-aim`/`.rt-agent`), and 09-app.js keeps the old
# inline ids as a fallback for decks built before the modal
# (`document.querySelector(".rt-agent") || $("rtAgent")`,
# `document.querySelector(".rt-aim") || $("rtGoal")`). A guarded `if ($(...))`
# or `|| $(...)` fallback must not trip the every-id-exists invariant.
_LEGACY_FALLBACK_IDS = {"rtAgent", "rtGoal"}
_missing = sorted(i for i in _ids if ('id="%s"' % i) not in ui
                  and i not in _LEGACY_FALLBACK_IDS)
check("every $() id used by the JS exists in the markup", _missing == [],
      "missing=" + ",".join(_missing))

# --- org single-click opens the session but KEEPS the hosted float panel ----
# 2026-11-29 (operator): "when single click on org box the relevant index.html LH panel
# session shall open (… without closing the orbit float panel)". ONE open procedure
# (`longrun-open-task`) with a `keepPanel` flag — never a second implementation.
check("orbit: _deckGo carries the keepPanel flag onto the message",
      "keepPanel: !!keepPanel }" in ui and "gotoAgent(agent, keepPanel)" in ui)
check("orbit: a single click in the hosted ORG panel opens (keep), not only selects",
      "if (this.one && this.onOpen) this.onOpen(" in ui)
check("orbit: the float panel's double-click adds nothing (single already opened)",
      "if (!this.one && this.onGoTo)" in ui)
check("orbit: onOpen is wired to the keep-panel open path",
      "this.tac.gotoAgent(a, true)" in ui)
check("orbit: the node tooltip says the panel stays",
      "open this agent's session in the LH rail (panel stays)" in ui)

def _read_spa(_root):
    """index.html plus its extracted assets as one source string (M1-M3)."""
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


host = _read_spa(REPO)
check("host: showSessions honours keepPanel (does not tear the float panel down)",
      "function showSessions(keepPanel)" in host
      and "if (!keepPanel) _closeDeckPanel(true);" in host)
check("host: longrun-open-task reads keepPanel and keeps the panel",
      "const keepPanel = !!d.keepPanel;" in host
      and "try { showSessions(keepPanel); } catch (_) {}" in host)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

