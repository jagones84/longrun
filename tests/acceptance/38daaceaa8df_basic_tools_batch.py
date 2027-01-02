#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (deterministic batch smoke test for basic namespaced tools.""") — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""38daaceaa8df — deterministic batch smoke test for basic namespaced tools."""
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

TMP = tempfile.mkdtemp(prefix="sf-v521-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data",
    "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_DB": "events.db",
    "LONGRUN_SESSIONS_DIR": "sessions",
    "LONGRUN_GRAPH_DIR": "graphs",
    "LONGRUN_EDITS_DIR": "edits",
    "LONGRUN_RUNS_DIR": "runs",
    "LONGRUN_ROLES_DIR": "roles",
    "LONGRUN_COSTS_DIR": "costs",
    "LONGRUN_THREADS_DIR": "threads",
    "LONGRUN_PRICES_FILE": "prices.json",
    "LONGRUN_MATRIX_SRC": "matrix_src",
    "LONGRUN_MATRIX_DOT": "matrix_dot",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.core import server  # noqa: E402,F401
from longrun.core import httpapi  # noqa: E402
from longrun.agent import agent as agent_mod  # noqa: E402
from longrun.util import improve as improve_mod  # noqa: E402
from longrun.util import skills_miner as selfevolve_mod  # noqa: E402

registry._external_tools = lambda: {}
registry._matrix_tools = lambda: {}
registry._promoted_tools = lambda: {}

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def run(tool, args):
    return T._dispatch_execute(tool, args, run_id="38daaceaa8df")


propose_schema = (registry.tool_spec("improve.propose") or {}).get("schema") or {}
check("improve.propose requires exact scope and content",
      propose_schema.get("required") == ["scope", "content"]
      and (propose_schema.get("properties", {}).get("scope", {}).get("enum")
           == ["skill", "project", "global"]))

verify_schema = (registry.tool_spec("improve.verify") or {}).get("schema") or {}
# 0ffbc6d0a5b8: verify accepts the incumbent's `baseline_counts` as OPTIONAL paired
# evidence (the required list must stay ["path"] — a bare verify is still valid).
check("improve.verify requires only its proposal path",
      verify_schema.get("required") == ["path"]
      and set(verify_schema.get("properties") or {}) == {"path", "baseline_counts"},
      (verify_schema.get("required"), list(verify_schema.get("properties") or {})))

old_repo, old_verify = registry.REPO, selfevolve_mod.verify
proposal_root = os.path.join(TMP, "data", "proposals", "skills")
# 93447f12f805 repin: `path` must be a DRAFT, not the store root. `ensure_check` now
# refuses a folder with no proposal.json (it used to run a non-existent check.py
# and report the raw python error as a failed check). The fixture is a real
# draft with a HAND-WRITTEN check, which ensure_check never regenerates.
draft = os.path.join(proposal_root, "probe")
os.makedirs(draft, exist_ok=True)
with open(os.path.join(draft, "proposal.json"), "w", encoding="utf-8") as f:
    f.write('{"name": "probe", "pattern": ["fs.read", "fs.edit"]}')
with open(os.path.join(draft, "check.py"), "w", encoding="utf-8") as f:
    f.write("# hand written probe check\nprint('ok')\n")
registry.REPO = TMP
selfevolve_mod.verify = lambda path: {"ok": True, "green": True, "path": path}
try:
    verified = run("improve.verify", {"path": draft})
    verified_legacy = run(
        "improve.verify", {"scope": "skill", "path": draft})
finally:
    registry.REPO, selfevolve_mod.verify = old_repo, old_verify
check("improve.verify infers the mine scope and calls the verifier",
      verified.get("ok") is True
      and (verified.get("verify") or {}).get("green") is True,
      verified)
check("improve.verify ignores the stale, misleading skill scope",
      verified_legacy.get("ok") is True
      and (verified_legacy.get("verify") or {}).get("green") is True,
      verified_legacy)

bad_scope = run("improve.propose", {"scope": "skills", "content": "probe"})
check("improve.propose explains singular scope names",
      all(name in (bad_scope.get("error") or "")
          for name in ("skill", "project", "global")),
      bad_scope.get("error"))
skill_proposal = improve_mod.propose("skill", "38daaceaa8df disposable proposal")
skill_decision = improve_mod.decide(skill_proposal["id"], "approve")
check("skill proposals cannot be falsely accepted by the backend",
      # ad35cd6329db re-pin: a skill IS approvable now, but only a draft that exists and
      # passes its sandbox check — this proposal carries no draft folder, so it
      # is still refused, with the real reason instead of "not implemented".
      skill_decision.get("ok") is False
      and "nothing to install" in (skill_decision.get("error") or "")
      and improve_mod.get_proposal(skill_proposal["id"]).get("status") == "pending",
      skill_decision)

old_load, old_assemble = server.load_session, agent_mod.assemble_turn
compact_snapshot = {
    "id": "compact-test",
    "messages": [{"role": "system", "content": "persisted compact summary"}],
    "tool_cards": [{"tool": "context.compact"}],
}
server.load_session = lambda _sid: compact_snapshot  # noqa: E731
agent_mod.assemble_turn = lambda *_args, **_kwargs: (
    [{"role": "system", "content": "rebuilt compacted base"}],
    {"final_tokens": 12},
)
live_session = {"id": "compact-test", "messages": [{"role": "user", "content": "old"}]}
live_msgs = [
    {"role": "system", "content": "old context"},
    {"role": "assistant", "content": "work in progress"},
]
try:
    rebased, base, ctx = agent_mod._sync_compacted_turn(
        live_session, live_msgs, 1, "current request", {}, "test-model", False)
finally:
    server.load_session = old_load
    agent_mod.assemble_turn = old_assemble
check("agent rebases compacted storage and keeps only in-flight turn tail",
      live_session.get("messages") == compact_snapshot["messages"]
      and [m.get("content") for m in rebased]
      == ["rebuilt compacted base", "work in progress"]
      and base == 1 and ctx == {"final_tokens": 12})

# Agent compaction delegates to the same shared procedure as the RH button.
old_compact = httpapi.compact_session
compact_calls = []
httpapi.compact_session = lambda sid, *args, **kwargs: (
    compact_calls.append((sid, kwargs.get("origin")))
    or {"compacted": 2, "messages_after": 2, "summary": "extractive"})
try:
    # JAG-528: the tool refuses below the policy trigger; this check is about
    # DELEGATION, so it exercises the explicit-force path. The refusal itself is
    # pinned by a90ea3e6655d H1–H4.
    compact_result = T._context({"action": "compact", "force": True}, "38daaceaa8df")
finally:
    httpapi.compact_session = old_compact
check("context.compact uses the shared manual compaction procedure",
      compact_calls == [("38daaceaa8df", "tool")]
      and compact_result.get("ok") is True
      and compact_result.get("stats", {}).get("compacted") == 2)

# Tool discovery must return a real subset, not an empty success payload.
discovery = run("self.tools", {"query": "diff.text"})
check("self.tools.query finds diff.text",
      discovery.get("tools", {}).get("native") == ["diff.text"],
      discovery.get("tools", {}).get("native"))

# Read-only filesystem and text operations use the real dispatcher.
readme = run("fs.read", {"path": "README.md", "start_line": 1, "end_line": 8})
check("fs.read returns a requested line range",
      readme.get("ok") is True and "# Longrun" in (readme.get("content") or ""),
      readme.get("error") or readme.get("exit_code"))

files = run("glob.list", {
    "pattern": "*.py", "root": "tests/acceptance", "limit": 5})
check("glob.list finds bounded acceptance tests",
      files.get("ok") is True and 0 < files.get("count", 0) <= 5,
      files.get("count"))

diff = run("diff.text", {"text_a": "before\n", "text_b": "after\n"})
check("diff.text returns the changed lines",
      diff.get("ok") is True and "-before" in diff.get("stdout", "")
      and "+after" in diff.get("stdout", ""))

# Local, deterministic search substitute; no internet request is made.
old_search = T.web_search
T.web_search = lambda query, count, providers=None, opts=None: (
    [{"title": "stub result", "url": "https://example.invalid/",
      "snippet": "local test"}], "test", [])
try:
    web = run("web.search", {"query": "smoke test"})
finally:
    T.web_search = old_search
check("web.search validates and formats a provider result",
      web.get("ok") is True and "stub result" in web.get("stdout", ""))

# These executions are local snippets with no filesystem or network effects.
if os.name == "posix":
    python = run("python.run", {"code": "print(6 * 7)", "timeout_secs": 5})
    check("python.run executes a bounded deterministic snippet",
          python.get("ok") is True and "42" in (python.get("stdout") or ""),
          python.get("exit_code"))
    shell = run("shell.exec", {"command": "printf batch-ok", "timeout_secs": 5})
    check("shell.exec runs a bounded read-only command",
          shell.get("ok") is True and "batch-ok" in shell.get("stdout", ""),
          shell.get("exit_code"))
else:
    check("python.run is exercised by the DGX acceptance battery", True)
    check("shell.exec is Linux-host-only in this acceptance battery", True)

knowledge = run("knowledge.list_notebooks", {})
check("knowledge.list_notebooks returns structured data",
      knowledge.get("ok") is True and isinstance(knowledge.get("notebooks"), list))

core = run("memory.core", {})
check("memory.core returns without mutating stored memory",
      core.get("ok") is True and isinstance(core.get("stdout"), str))

ui = _read_spa(REPO)
_edit_chip = ui[ui.index("function editsChip(files)"):
                ui.index("/* After each chat turn", ui.index("function editsChip(files)"))]
_settler_start = ui.find("function _settleEditChip(")
_settler_end = ui.find("/* After each chat turn", _settler_start)
_edit_chip_settler = (ui[_settler_start:_settler_end]
                      if 0 <= _settler_start < _settler_end else "")
check("resolved chat edit cards mark the decision and disable both actions",
      '_settleEditChip(d, "approved")' in _edit_chip
      and '_settleEditChip(d, "rejected")' in _edit_chip
      and ".disabled = true" in _edit_chip_settler
      and "approved" in _edit_chip_settler
      and "rejected" in _edit_chip_settler)

_decision = ui[ui.index("async function decideImproveProposal"):
              # 19dd19c1c905 re-pin: the old `/* JAG-128B:` banner was replaced by the
              # 19dd19c1c905 comment above the proposal-card helpers. Slice up to the
              # first thing that follows decideImproveProposal, which is now the
              # store cache used to settle the cards.
              ui.index("let _impCache =", ui.index("async function decideImproveProposal"))]
check("proposal decisions report HTTP errors instead of false acceptance",
      'if (!r || !r.ok) throw new Error' in _decision)
_chat_proposal = ui[ui.index("function improveCard(d)"):
                    ui.index("/* JAG-447: the Improvement panel",
                             ui.index("function improveCard(d)"))]
check("skill proposal chat cards never show a dead accept",
      # ad35cd6329db re-pin: a skill proposal IS approvable now, so the old blanket
      # `d.scope === "skill"` disable is gone. The dead button that remains
      # impossible is the one on an event with no proposal id.
      'if (typeof pid !== "string" || !pid)' in _chat_proposal
      and 'd.scope === "skill"' not in _chat_proposal)
_proposal_panel = ui[ui.index("// ---- proposals (collapsible"):
                     ui.index("// ---- decided history")]
check("proposal panel has no duplicate decision controls",
      "approve all" not in _proposal_panel
      and 'ok.textContent = "accept"' not in _proposal_panel
      and "showApprovalsInbox()" in _proposal_panel)
_approval_panel = ui[ui.index("async function loadApprovals()"):
                     ui.index("async function decide(id, decision)")]
check("RH approvals is the single inbox for tool gates and improvement proposals",
      # 2026-12-13: the inbox now fetches pending+decided in one call (see
      # loadApprovals) — the single-inbox property is unchanged.
      '"/api/approvals?limit=200"' in _approval_panel
      and 'a.kind === "improvement"' in _approval_panel
      and "a.can_approve === false" in _approval_panel)
check("one decision endpoint handles both approval kinds",
      'api("POST", "/api/approvals/" + id' in ui
      and "decide_any(" in open(os.path.join(
          REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read())

print("---")
passed = sum(results)
print("\nv521: %d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
