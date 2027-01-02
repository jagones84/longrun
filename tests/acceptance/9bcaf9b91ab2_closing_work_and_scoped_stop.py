#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the turn that was still WORKING, and the Stop that killed the wrong turn.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""9bcaf9b91ab2 — the turn that was still WORKING, and the Stop that killed the wrong turn.

Two live reports from the operator (2026-12-04/05), both harness defects:

  A) "The turn ended before a final answer: the last message was still an action".
     Session `architect`, 22:57:31–53Z: the loop hit its iteration cap, the harness
     injected the forced "Answer the user now", and the model answered with three
     SUCCESSFUL `fs.edit` calls — it was still fixing the reported bug. Every one of
     those three rounds burned one of the three `_final_tries` attempts, the loop ran
     out and the turn closed on the tombstone; the operator had to prod it ("hai
     risolto?"). An action is WORK, not a failed answer: a closing round that carries a
     valid action is RUN and does NOT consume an answer attempt, up to
     `chat_close_actions` times. Pinned BEHAVIOURALLY, with an A/B: same script, the
     allowance ON → the prose RESULT is the answer and all three actions ran; the
     allowance OFF (`0`, the old rule) → the tombstone comes back.

  B) "architect si è interrotto bruscamente … non deve fermarsi". The WebUI Stop sent
     `{all: true}` on EVERY press, so a Stop meant for the session on screen killed
     turns in OTHER sessions too (measured event `chat.abort {session:null, all:2}` at
     00:18:32 while the architect turn was mid-edit). Stop now targets the session on
     screen and escalates to `all` only when nothing on screen is running.

Deterministic and offline: the LLM and the tool gate are mocked; a 1-iteration budget
forces the loop into its closing rounds at once (8a161ec98ac8 pattern).
Run: python3 tests/acceptance/9bcaf9b91ab2_closing_work_and_scoped_stop.py
"""
import os
import re
import sys
import tempfile

# A one-iteration loop budget: the turn reaches its forced-closing rounds at once.
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "1"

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

TMP = tempfile.mkdtemp(prefix="v1609-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}   # never spawn an MCP server from a parse path

from longrun.core import server  # noqa: E402
from longrun.agent import agent as A  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# ---- A. a WORKING closing round does not burn an answer attempt ------------------
calls = []


def gated_ok(tool, args, **kw):
    calls.append((tool, dict(args or {})))
    return {"status": "executed",
            "observation": "[%s] exit=0 ok=True backend=stub sandboxed=False\n"
                           "stdout: ok" % tool,
            "result": {"ok": True, "exit_code": 0, "stdout": "ok", "backend": "stub"}}


def _action(path):
    return '{"action":"tool","tool":"fs.edit","args":{"path":"%s"}}' % path


OPENING = _action("opening.py")
# The three productive closing rounds of the live session, then the RESULT.
CLOSING = [_action("edit-1.py"), _action("edit-2.py"), _action("edit-3.py")]
PROSE = "Ho la causa e l'ho corretta: il riconoscimento falliva in silenzio."

SCRIPT = [OPENING] + CLOSING + [PROSE]
TOMBSTONE = "The turn ended before a final answer"


class FakeStream:
    def __init__(self):
        self.n = 0

    def __call__(self, msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = SCRIPT[self.n] if self.n < len(SCRIPT) else PROSE
        self.n += 1
        on_delta("answer", text)
        return text, "", model


server.api_v02.gated_call = gated_ok


def run_turn(sid, allowance):
    """One turn with the closing-work allowance set to `allowance`.

    Returns the assistant message and the tools that actually ran.
    """
    calls.clear()
    A.CHAT_CLOSE_ACTIONS = allowance
    fake = FakeStream()
    server.stream_with_fallback = fake
    msg, _model = server.chat_once({"id": sid, "messages": [], "workspace": ""},
                                  "risolvi il problema del microfono",
                                  model="mock", on_delta=lambda c, t: None,
                                  on_event=lambda kind, **d: None)
    return str((msg or {}).get("content") or ""), list(calls), fake.n


_on, _ran_on, _rounds_on = run_turn("v1609-on", 3)
check("A1 the three productive closing rounds all RAN",
      all(any(a.get("path") == "edit-%d.py" % i for (_t, a) in _ran_on) for i in (1, 2, 3)),
      _ran_on)
check("A2 the turn ends on the model's prose RESULT, not on the tombstone",
      PROSE[:20] in _on and TOMBSTONE not in _on, _on[:300])
check("A3 the answer is not empty (a turn never hands back nothing)",
      bool(_on.strip()), _on)

_off, _ran_off, _rounds_off = run_turn("v1609-off", 0)
# 2026-12-06: with the allowance OFF the turn is still cut before the prose RESULT
# (the A/B premise, pinned by A5), but the close is no longer the tombstone: a turn
# cut right after an EXECUTED action now says what ran and offers to continue
# (`_mid_work_close_text`, pinned by ee27e87687c1) instead of quoting an action as a
# missing answer. Only the text changed; the cost of the allowance stays visible.
check("A4 A/B — with the allowance OFF the turn still stops before the RESULT",
      PROSE[:20] not in _off and "still working" in _off, _off[:300])
check("A5 A/B — and it cost fewer rounds than the rescued turn",
      _rounds_off < _rounds_on, (_rounds_off, _rounds_on))
A.CHAT_CLOSE_ACTIONS = 3


# ---- B. Stop is scoped to the session on screen ----------------------------------
IDX = _read_spa(REPO)
HTTP = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
_stop = IDX[IDX.index("function stopRun()"):IDX.index("function stopRun()") + 1600]
check("B1 Stop aborts the session ON SCREEN",
      'api("POST", "/api/chat/abort", { session: sessionId })' in _stop, _stop[:400])
check("B2 it escalates to `all` only when nothing on screen is running",
      "if (onScreen)" in _stop and 'api("POST", "/api/chat/abort", { all: true })' in _stop,
      _stop[:400])
check("B3 the panic path still EXISTS on the server (escalation is not removed)",
      'if body.get("all") or qs.get("all"):' in HTTP and "for _s in sids:" in HTTP)
check("B4 the on-screen test is the composer's own busy flag (not a second truth)",
      "const onScreen = composerBusy();" in _stop
      and "function composerBusy() { return !!(sessionId && runningSessions[sessionId]); }" in IDX)


# ---- C. the allowance is config-driven, never a Python literal -------------------
CFG = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
LIM = open(os.path.join(REPO, "src", "longrun", "model", "context_limits.py"),
           encoding="utf-8").read()
_ctx = re.search(r"^  chat_close_actions:\s*(\d+)\s*$", CFG, re.M)
check("C1 config/tools.yaml carries chat_close_actions", bool(_ctx),
      CFG[CFG.find("chat_tool_steps"):][:400] if not _ctx else "")
import ast as _ast
_zero_members = set()
try:
    for _n in _ast.walk(_ast.parse(LIM)):
        if isinstance(_n, _ast.Assign) and any(isinstance(tg, _ast.Name) and tg.id == "_ZERO_OK" for tg in _n.targets):
            _zero_members = {e.value for e in _ast.walk(_n.value) if isinstance(e, _ast.Constant) and isinstance(e.value, str)}
except Exception:
    _zero_members = set()
check("C2 the resolver has a DEFAULT, an env override and 0-is-meaningful",
      '"chat_close_actions": 3,' in LIM
      and '"chat_close_actions": "LONGRUN_CHAT_CLOSE_ACTIONS",' in LIM
      and "chat_close_actions" in _zero_members)
check("C3 agent.py reads it through the ONE resolver (no literal)",
      "CHAT_CLOSE_ACTIONS = ctx_limits.get(\"chat_close_actions\")" in
      open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read())

print("\nv1609: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
