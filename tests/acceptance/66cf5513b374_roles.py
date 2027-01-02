#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Per-session ROLE.md: the role patch merged into the prompt (JAG-294).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""66cf5513b374 — Per-session ROLE.md: the role patch merged into the prompt (JAG-294).

Locked here:
  * `roles.py` stores ONE file per SESSION id (outside any workspace), so two
    agents sharing a folder never collide; empty write clears it;
  * the prompt has an `agent-role` DYNAMIC section (order >= 50, cache-safe) whose
    provider renders the session's role on top of the canonical prompt;
  * GET/POST/DELETE /api/roles — the single API both the primary WebUI and Orbit use;
  * agent names are unique across agents AND sessions (a duplicate is refused);
  * the CLI exposes roles/agents/jobs and the primary WebUI has the complete Rules
    panel (the per-session role + the global/project rules, JAG-361).

Deterministic, no live model. Run: python3 tests/66cf5513b374_roles.py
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

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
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


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-v292-")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


from longrun.agent import agents  # noqa: E402
from longrun.orchestrate import orchestration  # noqa: E402
from longrun.model import prompt  # noqa: E402
from longrun.orchestrate import roles  # noqa: E402

# --- storage: one file per session id --------------------------------------
w = roles.write("sess-a", "Role: analyst\n- be terse")
check("write returns ok + a per-session path", w["ok"] and w["path"].endswith("sess-a.md"))
check("read returns the text", roles.read("sess-a").startswith("Role: analyst"))
check("the key is filesystem-safe", roles.key("a/b c") == "a_b_c")
check("an empty write clears the file",
      roles.write("sess-a", "")["cleared"] and roles.read("sess-a") == "")
roles.write("sess-a", "R")
check("delete removes it", roles.delete("sess-a")["deleted"] and roles.read("sess-a") == "")
check("a session with no role reads empty", roles.read("nope") == "")

# --- prompt: the role rides as its own dynamic section ---------------------
sec = next((s for s in prompt.SECTIONS if s["id"] == "agent-role"), None)
check("agent-role is a DYNAMIC section", bool(sec) and sec["kind"] == "dynamic")
check("agent-role sits after the static front (order >= 50)", bool(sec) and sec["order"] >= 50)
roles.write("sess-a", "Role: analyst")
out = prompt._provider_role({"id": "sess-a"}, None, None)
check("the provider renders the role", "analyst" in out and "## Your role" in out)
check("a session with no role renders nothing", prompt._provider_role({"id": "nope"}, None, None) == "")

# --- API -------------------------------------------------------------------
class FakeHandler:
    def __init__(self):
        self.sent = None

    def _send(self, code, obj, ctype=None):
        self.sent = {"code": code, "obj": obj}
        return True


fh = FakeHandler()
ok = orchestration.handle(fh, "GET", "/api/roles", {"session": "sess-b"}, None)
check("GET /api/roles answers", ok and fh.sent["code"] == 200 and fh.sent["obj"]["text"] == "")

fh = FakeHandler()
ok = orchestration.handle(fh, "POST", "/api/roles", {}, {"session": "sess-b", "text": "Role: x"})
check("POST /api/roles writes", ok and fh.sent["obj"]["ok"] and roles.read("sess-b") == "Role: x")

fh = FakeHandler()
ok = orchestration.handle(fh, "DELETE", "/api/roles", {"session": "sess-b"}, None)
check("DELETE /api/roles clears", ok and roles.read("sess-b") == "")

fh = FakeHandler()
ok = orchestration.handle(fh, "GET", "/api/roles", {}, None)
check("GET without a session is a clean 400", ok and fh.sent["code"] == 400)

# --- unique names ----------------------------------------------------------
AR = agents.REGISTRY
AR.designate("s1", name="Alpha")
check("a fresh name is accepted", AR.get("s1").get("name") == "Alpha")
dup = AR.designate("s2", name="Alpha")
check("a duplicate agent name is refused", dup["ok"] is False and "already in use" in dup["error"])
check("the refused agent was not persisted", AR.get("s2") is None)
check("renaming to your own name is allowed", AR.designate("s1", name="Alpha")["ok"] is True)
ok2 = AR.designate("s2", name="Beta")
check("a different name is accepted", ok2["ok"] and AR.get("s2").get("name") == "Beta")
check("name_taken is case-insensitive", AR.name_taken("beta") is True)

# --- CLI + primary WebUI wiring --------------------------------------------
with open(os.path.join(REPO, "src", "longrun", "core/forge.py"), encoding="utf-8") as f:
    cli = f.read()
check("the CLI exposes roles/agents/jobs",
      'add_parser("roles")' in cli and 'add_parser("agents")' in cli
      and 'add_parser("jobs")' in cli and "def cmd_roles" in cli)
gui = _read_spa(REPO)
check("the primary WebUI has the Rules panel (per-session role)",
      'data-insp="rules"' in gui and "async function loadRole()" in gui
      and "/api/roles" in gui and "/api/rules" in gui)
oui = _read_deck(REPO)
check("the Orbit deck edits the same role API",
      '"/api/roles?session="' in oui and 'data-p="role"' in oui)
# JAG-367: the Orbit prompt editor must SHOW the fetched ROLE.md. It loads it ASYNC,
# but render()'s dirty-guard (added to protect an in-progress edit from the 5s poll)
# also blocked that load render, so the textarea stayed "" and looked VOID even though
# the same ROLE.md the primary UI shows had content. The fix writes the fetched text
# straight into the textarea instead of relying on a (blocked) re-render.
check("the Orbit prompt editor writes the fetched ROLE.md into the textarea",
      "if (this.open !== sid) return;" in oui
      and "const ta = $(\"agBody\").querySelector('textarea[data-p=\"role\"]');" in oui
      and "if (ta) ta.value = this.openText;" in oui, "")
check("the Orbit prompt load no longer depends on a render the poll guard can block",
      "this.openText = (r && r.text) || \"\";\n      this.render(null, null);" not in oui, "")

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

