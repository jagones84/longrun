#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (reset is in the context popover, and a reset keeps what you are typing.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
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
INSP = HTML.split('<div class="ctxacts">')[1].split("</div>")[0] \
    if '<div class="ctxacts">' in HTML else ""
# With THREE ctxacts blocks in the source (popover card builder + inspector card +
# the CSS), anchor on the STATIC inspector markup: its compact button carries the id.
_STATIC = ""
for _seg in HTML.split('<div class="ctxacts">')[1:]:
    _chunk = _seg.split("</div>")[0]
    if 'id="compactBtn"' in _chunk:
        _STATIC = _chunk
        break
check("A5 the inspector's static card carries a reset control wired to the same door",
      'data-call="resetChat"' in _STATIC and "resetChat" in _STATIC,
      _STATIC[:300])
check("A5b resetChat is exposed on window (the data-call dispatcher resolves there)",
      "pickCurrentDir, resetChat });" in HTML,
      "resetChat not in the window exposure block")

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

# ---- C) executed: the shipped draft block survives the reset sequence ------
import json as _json  # noqa: E402
import shutil as _shutil  # noqa: E402
import subprocess as _sp  # noqa: E402
import tempfile as _tf  # noqa: E402

_BEGIN = "/* ---- composer drafts:"
_END = "/* ---- end composer drafts ---- */"
_block = ""
if _BEGIN in HTML and _END in HTML:
    _block = HTML[HTML.index(_BEGIN):HTML.index(_END)]

if not _block:
    check("C0 the draft block is present and delimited", False, "markers missing")
elif not _shutil.which("node"):
    print("SKIP the draft block was not executed (node not installed)")
else:
    _harness = r"""
const _store = Object.create(null);
globalThis.localStorage = {
  getItem: k => (k in _store ? _store[k] : null),
  setItem: (k, v) => { _store[k] = String(v); },
  removeItem: k => { delete _store[k]; },
};
const _box = { value: "", style: {} };
globalThis.$ = id => (id === "inp" ? _box : null);
globalThis.sessionId = "s1";
globalThis._growInp = () => {};
globalThis._renderCmdChips = () => {};
globalThis.refreshSendBtn = () => {};
globalThis.window = { addEventListener: () => {} };
globalThis.document = { addEventListener: () => {}, hidden: false };
__BLOCK__
const out = [];
const t = (n, ok, d) => out.push({ name: n, ok: !!ok, detail: d === undefined ? "" : String(d) });
// the operator is typing a message, then a reset fires mid-sentence
_box.value = "sto scrivendo un messaggio lungo";
_draftSaveSoon(sessionId); _draftFlush();          // what resetChat now does
// a same-session re-select empties the box and restores from the draft map
t("C1 the typed text is in the draft map after the reset",
  JSON.parse(_store.sf_drafts || "{}").s1 === _box.value, _store.sf_drafts);
_draftSwap("s1", "s1");
t("C2 a same-session re-select puts the SAME text back in the box",
  _box.value === "sto scrivendo un messaggio lungo", _box.value);
// the OLD resetChat called _draftClear(S): the map entry is dropped, so the next
// boot/reload (an EMPTY box restored from the map) finds nothing.
_draftClear("s1");
_box.value = "";                       // a reload starts with an empty composer
t("C3 CONTRAST: the old _draftClear path leaves a reload with NO text",
  _draftRestore("s1") === false, _store.sf_drafts);
// and with the shipped behaviour the draft is there to restore
_box.value = "sto scrivendo un messaggio lungo";
_draftSaveSoon(sessionId); _draftFlush();
_box.value = "";
t("C4 reload restores the draft the reset kept",
  _draftRestore("s1") === true && _box.value === "sto scrivendo un messaggio lungo",
  _box.value);
console.log(JSON.stringify(out));
""".replace("__BLOCK__", _block)
    _d = _tf.mkdtemp(prefix="sf-73df-")
    _js = os.path.join(_d, "h.js")
    with open(_js, "w", encoding="utf-8") as _fh:
        _fh.write(_harness)
    _p = _sp.run(["node", _js], capture_output=True, text=True, timeout=60)
    _rows = []
    try:
        _rows = _json.loads((_p.stdout or "[]").strip().splitlines()[-1])
    except Exception as _e:  # noqa: BLE001
        check("C0 the draft harness ran", False, (_p.stderr or str(_e))[:200])
    check("C0 the draft harness ran", bool(_rows), (_p.stderr or "")[:200])
    for _r in _rows:
        check(_r.get("name"), _r.get("ok") is True, _r.get("detail"))
    _shutil.rmtree(_d, ignore_errors=True)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
