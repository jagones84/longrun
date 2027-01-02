#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the permit gate is ONE truth and secrets never reach the model.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""79bc40383511 — the permit gate is ONE truth and secrets never reach the model.

Operator proof: session b7329cccf94c ("Head of Longrun Testing") had NO
Teamorg grant, so job.get rightly answered 126 — while "FULL = anything
goes, anywhere" was written in the Tool panel. And the same agent then
lifted LONGRUN_TOKEN from the repo .env via shell and curled the HTTP API
around the gate. Three fixes, each pinned:

  A  ONE gate: registry.classify() delegates verdict+reason to
     architect.check_dual_permission (the execute path's function).
     No second inline copy of the denial to drift.
  B  ONE choke point: tools.execute() scrubs operator secret VALUES from
     every model-bound result (shell/fs/python/…). Names stay, values go.
  C  Honest copy: FULL names its three locks; exclusive rows show
     "grant still required", never "FULL => auto".
  D  The system-prompt "delta" stays display-only: the model always gets
     the full prompt; only the chat reprint is deduped.

Deterministic: temp dirs, probe env names, no server, no model, no network.
Run: python3 tests/acceptance/79bc40383511_permit_gate_and_secrets.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v616-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_TOKEN_V616_PROBE"] = "v616-super-secret-98765"
os.environ["LONGRUN_TOKEN_V616_SHORT"] = "abc"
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

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402
from longrun.tools import tools as TOOLS  # noqa: E402
from longrun.agent import architect as LRA  # noqa: E402
from longrun.memory import stores as STORES  # noqa: E402


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)
AGENT_SRC = _read("src", "longrun", "agent", "agent.py")
REG_SRC = _read("src", "longrun", "tools", "registry.py")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


SID = "v616-gate-probe"
STORES.get_or_create_session(SID)

# ---------------- A: one gate, one message ----------------------
# 7597c6d8188c: `job.*` is no longer an EXCLUSIVE tool (it is delegation-gated by org
# position), so the one-truth pair is pinned on a tool that is still exclusive.
_GATED = "team.member_add"
_d, _r = REG.classify(_GATED, {"run_id": SID})
_ok, _why = LRA.check_dual_permission(_GATED, SID)
check("A1 classify and check_dual_permission deny identically (one truth)",
      _d == "denied" and _r == _why and "dual-permission gate" in _why, _r)
check("A2 no second inline copy of the denial survives in the registry",
      "requires architect " not in REG_SRC
      and "system session or allow_architect grant)" not in REG_SRC
      and "check_dual_permission(tool, sess_ref)" in REG_SRC)
LRA.set_session_access(SID, True)
_d2, _r2 = REG.classify(_GATED, {"run_id": SID})
check("A3 the Teamorg grant opens the gate on BOTH paths",
      LRA.session_has_access(SID) is True
      and LRA.check_dual_permission(_GATED, SID)[0] is True
      and "dual-permission" not in str(_r2), (_d2, _r2))
LRA.set_session_access(SID, False)

# ---------------- B: secrets never reach the model ----------------------
PROBE = "v616-super-secret-98765"
check("B1 probe secret is collected, short values are not",
      PROBE in TOOLS.secret_values() and "abc" not in TOOLS.secret_values())
dirty = {"ok": True, "stdout": "grep found LONGRUN_TOKEN_V616_PROBE=" + PROBE + " here",
         "nested": {"content": "again " + PROBE}, "args": {"x": "clean"}}
clean = TOOLS._scrub_result_secrets(dirty)
check("B2 values redacted in stdout AND nested content",
      PROBE not in str(clean) and clean["stdout"].count("[redacted-secret]") == 1
      and "[redacted-secret]" in clean["nested"]["content"], clean)
check("B3 names survive (presence stays visible), keys untouched",
      "LONGRUN_TOKEN_V616_PROBE=" in clean["stdout"]
      and set(clean.keys()) == {"ok", "stdout", "nested", "args"})
echoed = TOOLS.execute("no.such.tool.79bc40383511", {"x": PROBE})
check("B4 execute() scrubs even echoed args on the error path",
      PROBE not in str(echoed) and echoed["args"]["x"] == "[redacted-secret]"
      and echoed["exit_code"] == 127, echoed.get("exit_code"))


class _MagicList(list):
    def __contains__(self, key):
        return super().__contains__(key) or super().__contains__(key + ".run")


_mag = TOOLS._scrub_result_secrets({"tools": _MagicList(["echo_plus.run"])})
check("B5 scrub preserves container types with magic membership (v500-C)",
      isinstance(_mag["tools"], _MagicList) and "echo_plus" in _mag["tools"])

# ---------------- C: honest FULL copy ----------------------
check("C1 FULL no longer claims anything-goes",
      "anything goes, anywhere" not in HTML
      and "Three things stay locked even on FULL" in HTML
      # 5146ea684a88 (parallel stream `9b9cffd`) rewrote the tool-access sentence: the
      # Tools panel now names the three real classes per row instead of the old
      # "per-session Teamorg grant" phrase. Same contract, new copy.
      and "any session · team lead · Architect or a granted session" in HTML)
check("C2 the per-tool policy is the only per-row state (64dc10710223: no repeated grant badge)",
      'title="even on FULL this tool answers permission-denied' not in HTML
      and 'const isExcl = String(t.origin || "") === "exclusive"' in HTML
      and 'data-ap="${nmRaw}" data-cur="${ap}"' in HTML)

# ---------------- D: the prompt card is display-only ----------------------
check("D1 the prompt still goes to the model every turn (dedup is display)",
      "display rule, not a context change" in AGENT_SRC
      and 'inject_kind="system"' in AGENT_SRC
      # 228f4f23f666 moved the prompt from an injected system TEXT to the assembled turn's
      # real system message; the contract is the same: it is sent on every request.
      and 'msgs = [{"role": "system", "content": sys}]' in AGENT_SRC
      and "system-delta" not in AGENT_SRC)

print("---")
ok = sum(results)
print("\nv616: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
