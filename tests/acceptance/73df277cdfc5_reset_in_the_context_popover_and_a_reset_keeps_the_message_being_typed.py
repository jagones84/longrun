#!/usr/bin/env python3
"""73df277cdfc5 — reset is in the context popover, and a reset keeps what you are typing.

Operator (2026-12-19), verbatim:
  *"in the compaction tab that opens clicking on the circular context saturation icon
   in the message box, it appears also the reset command, not only compaction and
   settings commands, also the reset one"*
  *"the reset tool already present function in the backend to reset the session, shall
   not delete the currently message boxes that is being typed by the user. Because I
   can reset while I am, for example, registering a message to you in the message box"*

Contract pinned here:
  A) the SHARED context card (`_ctxCardHTML`) carries a third action — `reset` —
     beside compact and settings, and BOTH surfaces that draw the card wire it to
     the ONE reset door (`resetChat`): the composer popover and the `/context` window;
     the inspector's static copy of the same card carries the same control.
  B) `resetChat` wipes the TRANSCRIPT only: it never clears the composer draft
     (`_draftClear`) and never empties the composer box, so a reset typed mid-message
     leaves that message where it is.

Deterministic: static pins over the shipped WebUI. No browser, no model, no server.
Run: python3 tests/acceptance/73df277cdfc5_....py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read_spa(_root):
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


HTML = _read_spa(REPO)


def body(src, sig):
    """Brace-matched body of the function opened by `sig` (naive but enough here)."""
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("{", i)
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[j:k + 1]
    return ""


# ---- A: the reset command is in the context card ---------------------------
CARD = HTML.split("function _ctxCardHTML(d)")[1].split("function _ctxPopover(")[0] \
    if "function _ctxCardHTML(d)" in HTML else ""
check("A1 the shared card carries a reset action (cp-reset)",
      'class="cp-reset lnk"' in CARD, CARD[:400])
check("A2 compact and settings are still there (reset was ADDED, not swapped)",
      'class="cp-compact lnk"' in CARD and 'class="cp-settings lnk"' in CARD)
POP = HTML.split("function _ctxPopover(anchor)")[1][:4000] \
    if "function _ctxPopover(anchor)" in HTML else ""
check("A3 the composer popover wires reset to the ONE reset door",
      'pop.querySelector(".cp-reset").onclick = () => { _closeCtxPop(); resetChat(); };' in POP,
      POP[-300:])
CTX = HTML.split("async function openContextDetails(sid)")[1][:2500] \
    if "async function openContextDetails(sid)" in HTML else ""
check("A4 the /context window wires reset to the SAME door",
      'card.querySelector(".cp-reset").onclick = () => { close(); resetChat(); };' in CTX,
      CTX[-300:])
check("A5 the inspector's static copy of the card carries a reset control too",
      'data-call="resetChat"' in HTML and "resetChat" in HTML)

# ---- B: a reset never discards the message being typed --------------------
SESS = os.path.join(REPO, "webui", "assets", "app", "10-session-actions.js")
with open(SESS, encoding="utf-8") as fh:
    SRC = fh.read()
RC = body(SRC, "async function resetChat(sid)")
check("B1 resetChat is locatable", "function resetChat" in SRC and bool(RC))
check("B2 resetChat does NOT clear the composer draft",
      "_draftClear(" not in RC, "resetChat still calls _draftClear")
check("B3 resetChat does NOT empty the composer box",
      'inp.value = ""' not in RC and 'inp.value=""' not in RC)
check("B4 resetChat keeps the typed text as the session's draft",
      "_draftSaveSoon(sessionId)" in RC and "_draftFlush()" in RC, RC[:600])
check("B5 the transcript is still wiped (the reset did not get weaker)",
      '$("log").innerHTML = ""' in RC and "_resetChatTree()" in RC
      and "/clear" in RC)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
