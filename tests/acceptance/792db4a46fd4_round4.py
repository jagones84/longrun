#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (JAG-451 round 4: fs.read of large files, chapter [UNTITLED], sand-theme buttons.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""792db4a46fd4 — JAG-451 round 4: fs.read of large files, chapter [UNTITLED], sand-theme buttons.

Three operator points, each pinned deterministically (no model, no network):

  A) Offload files must hold the RAW tool payload, not the observation wrapper.
     A big `chapters`/`fs.read` output used to be written to data/offload/… WITH
     its `[tool] exit=…` header, so when the agent read it back it saw a nested
     header and could not tell where the data began. `_clean_offload` strips that
     wrapper, and the offload reference now passes a large `max_bytes` so a file
     bigger than the fs.read default is still readable in one call.

  B) `chapters list` marks every unnamed free group `[UNTITLED]`, so the agent
     finds ALL of them (its own prompt used the `title=` token, which collided
     with the render output and left groups silently untitled).

  C) The floating chat controls (reveal/focus, expand/collapse, name-threads)
     were drawn dark-on-dark in the light Sand theme (a hardcoded dark background
     + `--dim`). They now use theme tokens.

Run: python3 tests/acceptance/792db4a46fd4_round4.py
"""
import json
import os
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

TMP = tempfile.mkdtemp(prefix="sf-v453-")
for _k, _v in (("CONFIG_DIR", "cfg"), ("SESSIONS_DIR", "sessions"),
               ("GRAPH_DIR", "graphs"), ("THREADS_DIR", "threads"),
               ("DATA_DIR", "data")):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _v)
    os.makedirs(os.path.join(TMP, _v), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server           # noqa: E402  (import order: server before agent)
from longrun.agent import agent as A      # noqa: E402
from longrun.memory import stores         # noqa: E402
from longrun.memory import threads as th  # noqa: E402
from longrun.tools import registry        # noqa: E402
from longrun.tools import tools as T      # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# ---- A: offload is clean + a large read reaches the model --------------------
wrap = ("[chapters] exit=0 backend=host sandboxed=False\n"
        "stdout: THREAD (this session) — 2 group(s)\n  #1 turn [UNTITLED] …")
check("A1 _clean_offload drops the [tool] header",
      A._clean_offload(wrap).startswith("THREAD (this session)"), A._clean_offload(wrap)[:40])
check("A2 _clean_offload drops the stdout:/content: prefix",
      "[chapters]" not in A._clean_offload(wrap) and "stdout: " not in A._clean_offload(wrap))
check("A3 _clean_offload is a no-op for already-clean text",
      A._clean_offload("plain payload\n") == "plain payload\n")

# behavioral: offload_observation writes the CLEAN text (not the wrapper)
sess = {"id": "v453-offload"}
ref = A.offload_observation(sess, "chapters", wrap)
offdir = os.path.join(TMP, "data", "offload", "v453-offload")
files = os.listdir(offdir) if os.path.isdir(offdir) else []
check("A4 the offload file is created", len(files) == 1, files)
if files:
    raw = open(os.path.join(offdir, files[0]), encoding="utf-8").read()
    check("A5 the offload file holds the CLEAN payload (no [tool] wrapper)",
          "[chapters]" not in raw and raw.startswith("THREAD (this session)"), raw[:50])
check("A6 the offload reference names the file path", "FULL OUTPUT FILE:" in ref
      and "offload/v453-offload" in ref)
# 2026-11-07: the reference now tells the model to read back in WINDOWS
# (start_line/end_line) instead of asking for one huge max_bytes — a 262144-byte
# read would be offloaded again, which the message itself explains.
# 2026-12-06: that window is no longer the literal 400 — a fixed 400 lines of a
# dense module is 13 005 chars against a 6 000-char observation budget, so the
# read-back was offloaded AGAIN and the model never saw the file.
# 2026-12-11: the window's bounds are now CONFIG (`context.offload_window_min`/`_max`,
# WebUI-settable); the max ships generous so a low-density payload reads more per call.
# The contract this pins is the one that matters: the reference names a BOUNDED window
# INSIDE the configured bounds, sized to fit the budget, and still warns that an
# unbounded read loops.
import re as _re
_ref_window = _re.search(r'"start_line":1,"end_line":(\d+)', ref)
check("A7 the offload reference names a bounded read-back window inside the config bounds",
      '"max_bytes":262144' not in ref
      and _ref_window is not None
      and int(A._OFFLOAD_WIN_MIN) <= int(_ref_window.group(1)) <= int(A._OFFLOAD_WIN_MAX)
      and "one huge fs.read would only be offloaded again" in ref,
      (_ref_window.group(0) if _ref_window else ref[:200]))

# a LARGE read (well past the 1600 default) still reaches the model at the chat
# loop's real observation budget (CHAT_OBS_FULL = LONGRUN_OFFLOAD_MAX, 200000).
big = {"tool": "fs.read", "ok": True, "exit_code": 0, "backend": "host",
       "sandboxed": False, "path": "/tmp/big.txt", "content": ("x" * 79 + "\n") * 1000}
obs = T.observation(big, max_chars=200000)
check("A8 a ~80KB read is NOT truncated at the chat-loop budget",
      len(obs) >= 79000 and "x" * 79 in obs, "obs_len=%d" % len(obs))

# ---- B: chapters marks untitled free groups --------------------------------
sid = "v453-threads"
stores.save_session({"id": sid, "title": "t", "created": time.time(), "messages": []})
s = stores.load_session(sid)
stores.append_message(s, "user", "first ask")
stores.append_message(s, "assistant", "first answer")
stores.append_message(s, "user", "second ask")
stores.append_message(s, "assistant", "second answer")
groups = th.outline(sid)
check("B1 two turn groups derived", len(groups) == 2
      and all(g["kind"] == "turn" for g in groups), [g["kind"] for g in groups])
out = T.execute("chapters", {"session": sid, "action": "list"}, run_id=sid).get("stdout", "")
check("B2 untitled turn groups are flagged [UNTITLED] in list",
      out.count("turn [UNTITLED]") == 2, out[:140])
T.execute("chapters", {"session": sid, "action": "title", "id": groups[0]["id"],
                       "title": "request to label the opener"}, run_id=sid)   # RH-25: prefix stripped
out = T.execute("chapters", {"session": sid, "action": "list"}, run_id=sid).get("stdout", "")
check("B3 after titling one, exactly one [UNTITLED] remains", out.count("turn [UNTITLED]") == 1)
check("B3b a title written through the tool drops the legacy 'request to ' prefix (RH-25)",
      (th.get(sid, groups[0]["id"]) or {}).get("title") == "label the opener",
      (th.get(sid, groups[0]["id"]) or {}).get("title"))
desc = (registry.TOOL_SCHEMAS.get("chapters") or {}).get("description", "")
check("B4 the chapters schema teaches the [UNTITLED] marker", "[UNTITLED]" in desc)

# ---- C: sand-theme button contrast -----------------------------------------
html = _read_spa(REPO)
check("C1 the floating chat controls no longer use a hardcoded dark background",
      "background: rgba(20,24,40,.72)" not in html)
check("C2 the controls use var(--txt) on var(--panel2) (visible on the light Sand theme)",
      "#toolsBar button {" in html and "background: var(--panel2)" in html
      and "color: var(--txt)" in html)
check("C3 the nameThreads prompt points at the [UNTITLED] marker",
      "UNTITLED Turn" in html and "action=untitled" in html)

# ---- D: pre-compaction auto-naming + a visible compaction card --------------
# (Compaction is triggered at 70% of the model budget, read from config/compaction.yaml.)
from longrun.model import compaction_config as cc   # noqa: E402
from longrun.model import rllm                      # noqa: E402
# The per-machine WebUI overlay (compaction.local.yaml) must never decide an
# acceptance assertion: point it at a scratch path so only the SHIPPED file rules.
_orig_cc_local = cc._LOCAL_PATH
cc._LOCAL_PATH = os.path.join(TMP, "compaction.local.yaml")
cc.reset_cache()
try:
    check("D1 the trigger threshold lives in config/compaction.yaml (70%)",
          float(cc.load()["trigger_pct"]) == 70.0 and float(rllm.AUTOCOMPACT_PCT) == 70.0,
          cc.load()["trigger_pct"])
    check("D2 the target_pct is also file-driven", float(rllm.AUTOCOMPACT_TARGET_PCT) == 30.0)
finally:
    cc._LOCAL_PATH = _orig_cc_local
    cc.reset_cache()

# a free-group label is a SUMMARY of the request, never a copy of the prompt
# (operator, 2026-11-07: "e solo una copia"). The deterministic titler is gone.
sid4 = "v453-titles"
stores.save_session({"id": sid4, "title": "t", "created": time.time(), "messages": []})
s4 = stores.load_session(sid4)
stores.append_message(s4, "user", "please audit the longrun codebase for bugs")
stores.append_message(s4, "assistant", "on it")
stores.append_message(s4, "user", "now summarise the book report")
stores.append_message(s4, "assistant", "done")
untitled = [g for g in th.outline(sid4) if g["kind"] == "turn" and not g.get("title")]
check("D3 two free groups start untitled", len(untitled) == 2, len(untitled))
_ok4, _err4 = th.set_title(sid4, untitled[0]["id"],
                           "please audit the longrun codebase")
check("D4 a title that only reprints the request is REFUSED (it says what to do instead)",
      _ok4 is False and "summary" in str(_err4).lower() and "copy" in str(_err4).lower(),
      _err4)
_ok5, _g5 = th.set_title(sid4, untitled[0]["id"], "Audit the codebase for bugs")
check("D5 a paraphrase is stored as the title",
      _ok5 is True and (th.get(sid4, untitled[0]["id"]) or {}).get("title")
      == "Audit the codebase for bugs", (th.get(sid4, untitled[0]["id"]) or {}).get("title"))
# a ledger written by the OLD deterministic fallback is repaired on read
_thp = th.path_for(sid4)
with open(_thp, encoding="utf-8") as f:
    _doc4 = json.load(f)
_turn4 = [g for g in _doc4["groups"] if g["kind"] == "turn"]
_turn4[1]["title"] = "now summarise the book report"          # a COPY of its own request
_turn4[1]["summary"] = "now summarise the book report"
with open(_thp, "w", encoding="utf-8") as f:
    json.dump(_doc4, f)
_g4 = [g for g in th.outline(sid4) if g["kind"] == "turn"]
check("D6 a stored COPY title+summary is dropped when the ledger is read",
      not _g4[1].get("title") and not _g4[1].get("summary"),
      (_g4[1].get("title"), _g4[1].get("summary")))
with open(_thp, encoding="utf-8") as f:
    _disk4 = [g for g in json.load(f)["groups"] if g["kind"] == "turn"]
check("D6b the repair is PERSISTED (one truth: the ledger file spells it too)",
      not _disk4[1].get("title") and not _disk4[1].get("summary"),
      (_disk4[1].get("title"), _disk4[1].get("summary")))
_g4b = [g for g in th.outline(sid4) if g["kind"] == "turn"]
check("D7 the normaliser is idempotent (a second read changes nothing)",
      _g4b[1].get("title") is None and (_g4b[0].get("title") or "") == "Audit the codebase for bugs")
# nothing names a group from its own request any more
_api = _read("src", "longrun", "core", "httpapi.py")
_th = _read("src", "longrun", "memory", "threads.py")
check("D8 the pre-compaction copy titler is gone (naming is a model job only)",
      "autotitle_untitled" not in _api and "def autotitle_untitled" not in _th
      and "def _short_ask" not in _th, "")
check("D9 an auto-compaction drops a user-visible card at the tail of the chat",
      '{"kind": "compact", "text": sys_marker' in _api)

print("---")
okc = sum(results)
print("\nv453: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
