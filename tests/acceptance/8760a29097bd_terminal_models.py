#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (real terminal, model menu, browser copy-URLs, max-context + thinking effort.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""8760a29097bd — real terminal, model menu, browser copy-URLs, max-context + thinking effort.

Locks in JAG-281:
  * term.py is a PERSISTENT per-session shell (cd/env survive across commands);
  * /api/term/{exec,poll,reset} are wired;
  * the model popover is anchored above its own button and opaque;
  * the Browser panel copies all stacked URLs;
  * the provider form can declare a context_length (id:context_length);
  * thinking effort is OPT-IN and only then adds `reasoning_effort` (safe default).

Deterministic, no live model. Run: python3 tests/8760a29097bd_terminal_models.py
"""
import os
import re
import sys
import tempfile
import time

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

TMP = tempfile.mkdtemp(prefix="sf-v281-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A     # noqa: E402
from longrun.core import server as S       # noqa: E402
from longrun.tools import term as T         # noqa: E402
import longrun.tools.registry as REG        # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def _drain(sh, cmd, timeout=8.0):
    start = sh.seq
    sh.run(cmd)
    end = time.time() + timeout
    while time.time() < end:
        p = sh.poll(start)
        if any(e["kind"] == "done" for e in p["events"]):
            return p
        time.sleep(0.05)
    return sh.poll(start)


def _out(p):
    return "".join(e["text"] for e in p["events"] if e["kind"] == "out")


# --- 1) term.py: a PERSISTENT shell ------------------------------------------
sh = T.get("8760a29097bd", cwd=TMP)
check("a command streams its stdout", "hello-term" in _out(_drain(sh, "echo hello-term")))
_drain(sh, "cd /tmp && pwd")
check("the cwd PERSISTS across commands (real terminal)",
      "/tmp" in _out(_drain(sh, "pwd")))
check("shell arithmetic works", "42" in _out(_drain(sh, "echo $((20+22))")))
check("a command with no trailing newline still completes",
      "hi" in _out(_drain(sh, "printf hi")))
_p = _drain(sh, "false")
check("the exit code is reported",
      any(e["kind"] == "done" and e["code"] == 1 for e in _p["events"]))
check("reset drops the shell", T.reset("8760a29097bd") is True and T.peek("8760a29097bd") is None)

# --- 2) the HTTP surface -----------------------------------------------------
r = A.term_exec({"session": "v281t", "cmd": "echo api-term"})
check("term_exec accepts a command", r.get("ok") is True)
_deadline = time.time() + 5.0
pol = {"events": []}
while time.time() < _deadline:
    pol = A.term_poll({"session": "v281t", "cursor": "0"})
    if any(e.get("kind") == "out" and "api-term" in e.get("text", "")
           for e in pol.get("events", [])):
        break
    time.sleep(0.05)
check("term_poll returns the streamed output",
      any(e.get("kind") == "out" and "api-term" in e.get("text", "")
          for e in pol.get("events", [])))
check("term_poll reports the cwd", isinstance(pol.get("cwd"), str))
check("term_reset kills the shell", A.term_reset({"session": "v281t"}).get("ok") is True)
check("term_exec requires a command", A.term_exec({"session": "x"}).get("error") == "cmd required")

# --- 3) thinking effort (opt-in) ---------------------------------------------
_orig = REG.load_config
REG.load_config = lambda reload=False: {"reasoning": {"enabled": True, "effort": "high"}}
check("enabled reasoning adds reasoning_effort",
      S.completion_body("m", [{"role": "user", "content": "hi"}], False)
      .get("reasoning_effort") == "high")
REG.load_config = lambda reload=False: {"reasoning": {"enabled": False, "effort": "high"}}
check("disabled reasoning OMITS the field (safe default)",
      "reasoning_effort" not in S.completion_body("m", [], False))
REG.load_config = lambda reload=False: {"reasoning": {"enabled": True, "effort": "bogus"}}
check("an unknown effort is not sent",
      "reasoning_effort" not in S.completion_body("m", [], False))
REG.load_config = _orig
check("the body keeps the OpenAI-compatible shape",
      S.completion_body("m", [{"role": "user", "content": "x"}], True).get("stream") is True)

# --- 4) source wiring --------------------------------------------------------
with open(os.path.join(REPO, "src", "longrun", "model/rllm.py"), encoding="utf-8") as f:
    srv = f.read()
with open(os.path.join(REPO, "src", "longrun", "core/api_v02.py"), encoding="utf-8") as f:
    av = f.read()
with open(os.path.join(REPO, "src", "longrun", "tools/term.py"), encoding="utf-8") as f:
    trm = f.read()
ui = _read_spa(REPO)

check("server has the reasoning helper + field",
      # 2026-11-01: the flat `body["reasoning_effort"] = effort` pin was the bug this
      # feature replaced — one shape for every provider. The body now merges the shape the
      # model's DIALECT needs (`reasoning_fields`), so the pin follows the new truth.
      "def reasoning_effort" in srv and "body.update(reasoning_fields(" in srv)
check("update_policy accepts a reasoning section", 'body.get("reasoning")' in av)
check("GET /api/tools exposes reasoning",
      '"reasoning": registry.load_config().get("reasoning")' in av)
check("the terminal routes are registered",
      '"/api/term/exec"' in av and '"/api/term/poll"' in av and '"/api/term/reset"' in av)
check("term.py uses a persistent bash + a completion sentinel",
      # 98dc3414 (2026-11-18): the POSIX executable is no longer the literal
      # `"/bin/bash"` here — `osutil.shell_path()` is the ONE answer (override,
      # `$SHELL`, `/bin/bash`, `/bin/sh`), shared with host execution and hooks.
      "osutil.shell_path()" in trm and "__SF_DONE__" in trm)

# --- 5) UI -------------------------------------------------------------------
check("the model popover is anchored above its own button",
      ".model-wrap { position: relative" in ui and "bottom: calc(100% + 8px)" in ui)
# 2026-11-01: the pin used to require the literal `--menubg: #0f1320`, which the
# "Graphite Instrument" theme pass legitimately re-paletted (`#14181f` and eight more
# theme families). The INTENT is "the popover cannot be translucent", i.e. every
# `--menubg` in the file is a solid 6-digit hex — an rgba() would let the chat read
# through the menu. Pin the shape, not one palette's value.
check("the model popover is opaque (not translucent)",
      "background: var(--menubg)" in ui
      and re.search(r"--menubg:\s*#[0-9a-fA-F]{6}\s*;", ui) is not None
      and re.search(r"--menubg:\s*(rgba|transparent|hsla)", ui) is None
      and "position: fixed; bottom: 92px" not in ui)
check("the duplicate Browser panel is gone (JAG-403h)",
      'data-insp="browser"' not in ui and "function browserGo" not in ui
      and "function _renderBrowserUrls" not in ui)
check("the terminal uses exec/poll/reset (persistent shell)",
      "function termSend" in ui and "/api/term/exec" in ui
      and "/api/term/poll" in ui and "function termReset" in ui)
check("the terminal has command history (up/down)",
      "ArrowUp" in ui and "_termHist" in ui)
check("the provider form can declare context_length",
      "id:context_length" in ui and "context_length: parseInt" in ui)
check("the models panel has a thinking-effort control",
      'id="reEffort"' in ui and "function saveReasoning" in ui
      and "loadReasoning" in ui)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

