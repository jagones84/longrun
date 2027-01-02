#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (`harness.status`: the ONE deterministic session report (tool + `/status`).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ee89181a5a15 — `harness.status`: the ONE deterministic session report (tool + `/status`).

Operator, 2026-11-21:
  *"in the commands (slash /) list there shall be created a command status that reports
  everything information on the session, context saturation, max context, LLM used … that
  command can be deterministically run as tools also by any agent … a generic tool harness
  already present for restart, there shall be put the status command."*

Deterministic: temp stores, no server, no network, no model.
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

TMP = tempfile.mkdtemp(prefix="lr-v1238-")
for key, path in (
        ("LONGRUN_CONFIG_DIR", os.path.join(TMP, "cfg")),
        ("LONGRUN_SESSIONS_DIR", os.path.join(TMP, "sessions")),
        ("LONGRUN_DATA_DIR", os.path.join(TMP, "data")),
        ("LONGRUN_DB", os.path.join(TMP, "events.db")),
        ("LONGRUN_PROJECTS_DIR", os.path.join(TMP, "projects")),
        ("LONGRUN_WORKSPACE", os.path.join(TMP, "ws"))):
    os.environ[key] = path
    if key.endswith(("_DIR", "_WORKSPACE")):
        os.makedirs(path, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry          # noqa: E402
from longrun.tools import tools as T        # noqa: E402
from longrun.memory import stores           # noqa: E402
from longrun.core import slash              # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A: the registry contract (schema + field map + guidance) --------------
SCHEMA = registry.LEGACY_SCHEMAS["harness"]
check("A1 status is a declared harness action",
      "status" in (SCHEMA["properties"]["action"].get("enum") or []),
      SCHEMA["properties"]["action"].get("enum"))
check("A2 the canonical subtool has an explicit field map",
      registry._SUBTOOL_FIELDS["harness"].get("status") == ["session"],
      registry._SUBTOOL_FIELDS["harness"].get("status"))
check("A3 it has one actionable guidance line",
      "harness.status" in registry._SUBTOOL_GUIDANCE,
      list(registry._SUBTOOL_GUIDANCE))
check("A4 canonicalisation keeps restart as the bare-name default",
      registry.canonical_name("harness", {}) == "harness.restart")
check("A5 status is not gated (read-only must never ask)",
      registry.subtool_gate("harness.status", {}) is None)

# ---- B: the handler on a real session record -------------------------------
sess = stores.get_or_create_session(None, title="ee89181a5a15 probe",
                                    workspace=os.environ["LONGRUN_WORKSPACE"])
sid = sess["id"]
res = T._harness({"action": "status", "session": sid}, run_id=None)
check("B1 it answers ok with a session_status kind", res.get("ok") is True
      and res.get("kind") == "session_status", res)
check("B2 it reports identity, model and workspace",
      (res.get("identity") or {}).get("id") == sid
      and "model" in (res.get("identity") or {})
      and "workspace" in (res.get("identity") or {}), res.get("identity"))
check("B3 context saturation vs the MAX context is reported",
      (res.get("context") or {}).get("max_tokens") is not None
      and (res.get("context") or {}).get("tokens_used") is not None
      and "pct" in (res.get("context") or {}), res.get("context"))
check("B4 the live plan, approvals and running state are present",
      isinstance(res.get("plan"), dict) and "open" in res["plan"]
      and isinstance(res.get("approvals"), dict)
      and "running" in res, {k: res.get(k) for k in ("plan", "approvals", "running")})
check("B5 the org identity (agent id / teams / role) is present",
      isinstance(res.get("agent"), dict) and "id" in res["agent"]
      and "teams" in res["agent"], res.get("agent"))
check("B6 there is a one-line human summary", "status[" in (res.get("stdout") or ""),
      res.get("stdout"))
# A31 (tester session, 2026-11-21): the one-liner an agent reads most had no archive
# status while the tool's own guidance promised it — the terse report names it too now.
check("B6b the one-liner carries the archive status",
      "curated=" in (res.get("stdout") or ""), res.get("stdout"))
check("B7 an unknown session is a refusal, not a crash",
      T._harness({"action": "status", "session": "nope-nope"}, None).get("ok") is False)
check("B8 it is JSON-serialisable (the tool result is shipped as-is)",
      bool(json.dumps(res)))
# VISTA (arXiv:2606.30005 §3): state proprioception needs the remaining budget in
# absolute tokens, not only a percentage — plus the archive status of curated payloads.
check("B9 the context block carries the remaining-token headroom",
      "remaining_tokens" in res["context"] and "headroom_pct" in res["context"]
      and res["context"]["remaining_tokens"] == res["context"]["max_tokens"]
          - res["context"]["tokens_used"], res["context"])
check("B10 the curated-payload archive status is reported",
      isinstance(res.get("curation"), dict) and "curated" in res["curation"]
      and "tool_cards" in res["curation"], res.get("curation"))

# ---- C: the `/status` slash builtin ----------------------------------------
check("C1 /status is a built-in UI command",
      any(c.get("id") == "status" and c.get("kind") == "ui" for c in slash.BUILTINS),
      [c.get("id") for c in slash.BUILTINS])
check("C2 the built-in token is reserved (a user command cannot shadow it)",
      "status" in slash.RESERVED and "status" in slash.catalog(sid)["reserved"])

# ---- D: the WebUI wires the same tool --------------------------------------
UI = _read_spa(REPO)
check("D1 the composer runs /status through the tool, not a re-derivation",
      # 2026-11-24: the call targets the session captured at send time (`S`).
      "status: (sid) => openSessionStatus(sid)," in UI
      and 'action: "status", session: S' in UI
      and 'tool: "harness"' in UI)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
