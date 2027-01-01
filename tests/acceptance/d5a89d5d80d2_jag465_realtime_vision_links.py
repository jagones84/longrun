#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — input_modalities roster text; deliberate capability changes redden it (run 2027-01-01_030636Z)
"""d5a89d5d80d2 — JAG-465: live honesty (vision, realtime UI, cross-chat links).

One round, five operator-reported defects:
  * a local model that HAS a projector was treated as text-only, so image
    attachments were never delivered (the harness even told the model it cannot
    see) — detection must trust the router's REAL launch args (`--mmproj`);
  * the WebUI did not apply the events it missed while the SSE feed was
    disconnected, so a chat kept a stale `doing`/empty todo row until a manual
    reload — the backlog must be replayed into the same handlers as live events;
  * a `dispatch`ed assignment was invisible in the receiving chat until a reload,
    and neither chat linked to the other;
  * the `/` picker only offered 8 skills by name prefix out of 174;
  * the full SYSTEM prompt card was re-printed on every user message.

Deterministic: no model, server, network or browser. The vision checks patch the
HTTP call and the provider resolver in-memory and restore them.
"""
import json
import os
import sys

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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)
AGENT = _read("src", "longrun", "agent", "agent.py")
HTTPAPI = _read("src", "longrun", "core", "httpapi.py")

# ---------------------------------------------------------------- A: vision --
from longrun.model import rllm  # noqa: E402
from longrun.model import providers  # noqa: E402

_roster = rllm._parse_roster({"data": [
    {"id": "with-proj", "status": {"value": "loaded",
                                   "args": ["-m", "w.gguf", "--mmproj", "p.gguf"]}},
    {"id": "no-proj", "status": {"value": "loaded", "args": ["-m", "n.gguf"]}},
]})
_by = {m["alias"]: m for m in _roster}
check("A1 the roster exposes the live --mmproj signal",
      _by["with-proj"]["mmproj"] is True and _by["no-proj"]["mmproj"] is False,
      _roster)


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_payload = {"data": [
    {"id": "m", "status": {"value": "loaded",
                           "args": ["-m", "x.gguf", "--mmproj", "mm.gguf"]}},
]}
# 2027-01-01: this pin REPLACES the opener with a double, so it declares
# `stubbed_network()` — LONGRUN_OFFLINE (exported by tests/battery.sh)
# forbids a SOCKET, not a question asked of a stub (a63949d17f06).
_stub_net = rllm.stubbed_network()
_stub_net.__enter__()
_orig_resolve, _orig_open = providers.resolve, rllm.urllib.request.urlopen
try:
    providers.resolve = lambda a: ({"local": True, "models": []}, "m")
    rllm.urllib.request.urlopen = lambda *a, **k: _Resp(_payload)
    check("A2 a loaded projector makes the model vision-capable (live args, not the dead meta field)",
          rllm.model_supports_vision("m") is True)

    _payload = {"data": [{"id": "m", "status": {"value": "loaded", "args": ["-m", "x.gguf"]}}]}
    check("A3 no projector -> still text-only (no false positive)",
          rllm.model_supports_vision("m") is False)

    providers.resolve = lambda a: ({"local": False, "models": []}, "m")
    _payload = {"data": [{"id": "m", "status": {"value": "loaded",
                                                "args": ["--mmproj", "p.gguf"]}}]}
    check("A4 a REMOTE provider is never granted vision by a local roster",
          rllm.model_supports_vision("m") is False)
finally:
    providers.resolve = _orig_resolve
    rllm.urllib.request.urlopen = _orig_open

# Secondary hint: `architecture.input_modalities` WITHOUT a projector. The live
# router exposes `architecture` at the TOP LEVEL of the roster entry; older
# shapes nest it under `meta`. Both must grant vision, and a text-only
# architecture must not.
try:
    providers.resolve = lambda a: ({"local": True, "models": []}, "m")
    _payload = {"data": [{"id": "m", "status": {"value": "loaded", "args": ["-m", "x.gguf"]},
                           "architecture": {"input_modalities": ["text", "image"]}}]}
    rllm.urllib.request.urlopen = lambda *a, **k: _Resp(_payload)
    check("A4b top-level architecture.input_modalities grants vision without --mmproj",
          rllm.model_supports_vision("m") is True)

    _payload = {"data": [{"id": "m", "status": {"value": "loaded", "args": ["-m", "x.gguf"]},
                           "meta": {"architecture": {"input_modalities": ["text", "image"]}}}]}
    rllm.urllib.request.urlopen = lambda *a, **k: _Resp(_payload)
    check("A4c meta-nested architecture.input_modalities grants vision too",
          rllm.model_supports_vision("m") is True)

    _payload = {"data": [{"id": "m", "status": {"value": "loaded", "args": ["-m", "x.gguf"]},
                           "architecture": {"input_modalities": ["text"]}}]}
    rllm.urllib.request.urlopen = lambda *a, **k: _Resp(_payload)
    check("A4d a text-only architecture stays text-only (no false positive)",
          rllm.model_supports_vision("m") is False)
finally:
    providers.resolve = _orig_resolve
    rllm.urllib.request.urlopen = _orig_open

# Signal 1 of `model_supports_vision` is the catalogue's OWN `vision: true`
# declaration. Proven with a fixture provider: the SHIPPED providers.yaml carries
# no local model any more (f8c775e91f5c), so the claim must not be read from that file.
try:
    providers.resolve = lambda a: ({"local": True,
                                   "models": [{"id": "m", "vision": True}]}, "m")
    check("A5 a catalogue `vision: true` is honoured (declared flag, signal 1)",
          rllm.model_supports_vision("m") is True)
    providers.resolve = lambda a: ({"local": True, "models": [{"id": "m"}]}, "m")
    _payload = {"data": [{"id": "m", "status": {"value": "loaded", "args": ["-m", "x.gguf"]}}]}
    rllm.urllib.request.urlopen = lambda *a, **k: _Resp(_payload)
    check("A6 no declared flag and no projector -> not vision-capable (no false positive)",
          rllm.model_supports_vision("m") is False)
finally:
    providers.resolve = _orig_resolve
    rllm.urllib.request.urlopen = _orig_open
check("A7 the live roster id is matched case-insensitively",
      'str(m.get("id") or "").lower() != str(mid or "").lower()' in _read(
          "src", "longrun", "model", "rllm.py"))

# ------------------------------------------------------- B: system card ------
# 2026-11-10: the guard is now `publish_system_prompt`, keyed on the SESSION field
# `sys_prompt_hash` (a stable SHA-1), so the rule survives a service restart. The
# display contract is unchanged: one chip, only when the text changes, verbatim.
check("B1 the full SYSTEM card is published once, and again only when the prompt CHANGES",
      "def publish_system_prompt(" in AGENT
      and 'sess.get("sys_prompt_hash") == digest' in AGENT
      and "publish_system_prompt(sess, msgs, on_event)" in AGENT)
check("B2 a change re-publishes the prompt VERBATIM, never a summary of it",
      'inject_kind="system"' in AGENT and "role=\"system\"" in AGENT
      and "system-delta" not in AGENT)
check("B3 the system prompt is still sent to the model every turn (display rule only)",
      "msgs[0].get(\"role\") != \"system\"" in AGENT and "text = msgs[0].get(\"content\")" in AGENT)

# ------------------------------------------------- C: dispatch + links -------
# ff28324 moved the SSE producer into `_start_chat_worker`; `chat_stream_gen`
# still accepts the argument and hands it over positionally.
check("C1 chat_stream_gen accepts and persists the ORIGINATING session",
      "sender_session=None" in HTTPAPI and '"sender_session": sender_session' in HTTPAPI
      and "sender_session, goal_mode" in HTTPAPI)
check("C2 the attach replay carries the assignment message",
      '"chat.run", "chat.delta", "chat.done", "chat.user",' in HTTPAPI)
check("C3 an agentcall.launch card renders the job sheet (retired: navigation is the job thread, not a session link)",
      # 2026-12-12 (evo/retire-dispatch): delegation cards navigate via the JOB
      # (same `_jobSheetInto` renderer every launch card uses); the old
      # dispatch-only session xlink stays for history.
      'tool === "agentcall.launch"' in HTML and "_jobSheetInto(card, _aj)" in HTML)
check("C4 the receiver's chat renders the assignment live and attributed",
      'es.addEventListener("chat.user"' in HTML
      and "who(\"user\", clean || txt, null, d.sender, d.subjob, null, d.sender_session);" in HTML)
check("C5 both directions get a one-click cross-chat link",
      "_openSessionAt(senderSession, { tool: \"dispatch\" })" in HTML
      and "function _openSessionAt(sid, want)" in HTML
      and "function _alignElTop(log, el)" in HTML)
check("C6 the delegated bubble is attributed with a link button",
      # 2026-01-01: the class is built from the THREE attribution states (operator /
      # recorded foreign sender / unattributed) — a foreign sender still gets .deleg,
      # and only a recorded foreign sender gets the back-link.
      '(_aff ? " deleg" : "")' in HTML and '(_unatt ? " unatt" : "")' in HTML
      and "if (_aff && senderSession) _whoLink(d, senderSession);" in HTML
      and "function _xlinkBtn(label, title, fn)" in HTML)

# ------------------------------------------------------------- D: realtime ---
check("D1 one dispatcher applies BOTH live and replayed feed events",
      "function _feedReplay(ev)" in HTML and "arr.forEach(_feedReplay)" in HTML)
check("D2 the reconnect resumes from the last seen event id",
      '"since=" + feedSince' in HTML)
check("D3 a missed gap is repaired from the durable stores (no manual reload)",
      "function _resyncDurable()" in HTML and "_resyncDurable();" in HTML
      and 'document.addEventListener("visibilitychange"' in HTML)
check("D4 already-rendered todo rows are repainted from the loaded graph",
      "function _repaintChatNodes()" in HTML
      and HTML.count("_repaintChatNodes();") >= 2)
check("D5 another session's turn end no longer rebuilds THIS Context panel",
      "if (!d.session || d.session === sessionId) loadCtx();" in HTML)

# --------------------------------------------------------------- E: skills ---
check("E1 the picker searches the WHOLE catalogue, not 8 name prefixes",
      ".slice(0, 8)" not in HTML.split("function skillsAutocomplete")[1][:2200]
      and "_SLASH_CAP" in HTML and "let _matched" in HTML and "_rankSkills(_skills, q)" in HTML)
check("E2 the popup scrolls instead of clipping the results",
      "#slashMenu { max-height: 46vh; overflow-y: auto; }" in HTML)

# ------------------------------------------------------------- F: plan / UI ---
check("F1 only a step of a LIVE turn is marked (persisted 'doing' is not)",
      'el.classList.add("live")' in HTML and 'n.status === "doing" && runningSessions[sessionId]' in HTML)
check("F2 the marker follows the turn's start/stop",
      "if (sid === sessionId) { try { renderGraph(); } catch (e) {} }" in HTML)
check("F3 the badge borders derive from the theme colour (cream readability)",
      "color-mix(in srgb, currentColor 45%, transparent)" in HTML
      and "rgba(74,222,128,.4)" not in HTML)
check("F4 the pulse respects prefers-reduced-motion",
      "@media (prefers-reduced-motion: reduce) { .task.live .st.doing { animation: none; } }" in HTML)

# ------------------------------------------------- G: mid-turn compaction ----
check("G1 a long turn trims its own oldest context between rounds",
      "def _trim_midturn():" in AGENT and "_tr = _trim_midturn()" in AGENT)
check("G2 the trim never drops the system prompt or the last few entries",
      '_m.get("role") == "system":' in AGENT and "_keep = 6" in AGENT)

_stub_net.__exit__(None, None, None)
print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
