#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (every chat shows its own context snapshot, and a manager sees its team.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""57b290c514fe — every chat shows its own context snapshot, and a manager sees its team.

Operator 2026-11-16: *"each chat context status shall be visible in the sessions webui
even if not the active one selected at the moment … and the boss team of an agent
(report to) shall know the status of its sub agents teams (the ones that can be
dispatched by him) including llm, context saturation etcetera"*.

Before: the rail painted a ctx ring ONLY on the active row (`_ctxRingHtml` returned ""
for every other session), so switching chats was the only way to learn how full a
session was, and a manager had no per-agent status at all.

The number is ONE value, recorded where it is already known: at turn end the chat loop
writes `sess["ctx"]` from the router's real `prompt_tokens` of its last request and the
budget of the model that served it. `stores.list_sessions` serves it for every row (and
overlays the LIVE router number while a turn still runs), the rail paints a pill per
row, `sessions.list` prints it for a manager, and `/api/orbit/sessions` feeds the deck's
AGENTS table.

  A1 a persisted ctx reaches the session row (pct / tokens / budget)
  A2 a session that never ran has NO number (None, never a fabricated 0)
  A3 a running turn's router number overrides the persisted one
  B1 the turn records sess["ctx"] before the reply is saved
  C1 the rail renders the pill for a NON-active row too
  C2 sessions.list prints model and ctx for every row
  C3 the orbit roster carries ctx_pct
  C4 the deck's AGENTS row paints it beside the role
  D1 the ⋮ menu closes from ONE persistent listener (it re-opens after a close)

Deterministic: temp stores, no model, no network, no server.
"""
import json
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

TMP = tempfile.mkdtemp(prefix="sf-v1048-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

SID, NEVER = "aaaaaaaaaaaa", "bbbbbbbbbbbb"

from longrun.core import server as _srv  # noqa: E402,F401 — import order (agent cycle)
from longrun.core import events  # noqa: E402 — owns the live-turn registry
from longrun.memory import stores  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.util import tracing as TR  # noqa: E402


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)
AGENT_SRC = _read("src", "longrun", "agent", "agent.py")
REGISTRY_SRC = _read("src", "longrun", "orbit", "registry.py")
ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def seed(sid, ctx=None):
    doc = {"id": sid, "title": "t-" + sid[:4],
           "messages": [{"role": "user", "content": "hi"},
                        {"role": "assistant", "content": "ok"}]}
    if ctx:
        doc["ctx"] = ctx
    stores.save_session(doc, truncate=True)


def row(sid):
    for r in stores.list_sessions():
        if r.get("id") == sid:
            return r
    return {}


# The background backfill runs its own thread; keep it out of a deterministic test.
stores._ctx_backfill_request = lambda sid, stamp=None: None


# --- A) the row carries the real number -----------------------------------
seed(SID, {"tokens_used": 640, "budget_tokens": 1000, "pct": 64.0,
           "model": "local:x", "at": 1.0})
r = row(SID)
check("A1 a persisted ctx reaches the session row",
      r.get("ctx_pct") == 64.0 and r.get("ctx_tokens") == 640
      and r.get("ctx_budget") == 1000, r)

seed(NEVER)
r2 = row(NEVER)
check("A2 a session that never ran has NO number (never a fabricated 0)",
      r2.get("ctx_pct") is None and r2.get("ctx_tokens") is None, r2)

# A3 — the live router number is fresher than the persisted one: a turn in flight.
#      Only a RUNNING turn may override: after the turn the persisted snapshot wins,
#      otherwise the rail would mix a live count with an older budget forever.
with events._ACTIVE_CHAT_LOCK:
    events._ACTIVE_CHAT[SID] = {"id": SID}
TR.set_real_tokens(SID, prompt=800)
r3 = row(SID)
check("A3 a running turn's router number overrides the persisted one",
      r3.get("ctx_pct") == 80.0 and r3.get("ctx_tokens") == 800, r3)
TR.forget_real_tokens(SID)
with events._ACTIVE_CHAT_LOCK:
    events._ACTIVE_CHAT.pop(SID, None)

# A4 — an old session (no recorded ctx) is served the background value once computed.
stores._CTX_BACKFILL[NEVER] = {"pct": 12.5, "tokens_used": 125, "budget_tokens": 1000}
r4 = row(NEVER)
check("A4 the background pass fills a session that never recorded a number",
      r4.get("ctx_pct") == 12.5 and r4.get("ctx_tokens") == 125, r4)
stores._CTX_BACKFILL.pop(NEVER, None)

# --- B) where the number is written ---------------------------------------
_i_ctx = AGENT_SRC.find('sess["ctx"] = {"tokens_used"')
_i_append = AGENT_SRC.find('reply = append_message(sess, "assistant", content')
check("B1 the turn records sess[\"ctx\"] before the reply is saved",
      0 < _i_ctx < _i_append
      and "real_prompt_tokens(sess[\"id\"])" in AGENT_SRC
      and "context_budget(model)" in AGENT_SRC, (_i_ctx, _i_append))

# --- C) every surface -----------------------------------------------------
_i_ring = HTML.find("function _ctxRingHtml(")
_ring = HTML[_i_ring:HTML.find("function _setCmpRing(", _i_ring)]
# 2026-12-05 (operator: "il context del pannello sinistro è diverso da quello della
# message box"): the ACTIVE row is the SAME chat the composer meters, so it shows the
# composer's live number (_ctxPct) — one chat, one number, everywhere. Every OTHER row
# still paints only its own snapshot: the override is an exception scoped to s.id ===
# sessionId, never a global repaint target (no id= hook the live poll could hit).
check("C1 every rail row paints its own snapshot; the ACTIVE row shows the composer's live number",
      "s.ctx_pct" in _ring and "s.id === sessionId" in _ring and "ctx_pct: _ctxPct" in _ring
      and "isActive" not in _ring and 'id="ctxRing"' not in _ring
      and 'id="ctxPctTop"' not in _ring, _ring[:260])

# 2026-11-16 (operator): "i don't have space neither horizontal neither vertical" — the
# rail meter is a bare 13px ring + a 10.5px number (the rail's legibility floor, 39b4919681df),
# with no padding/border/background, and it sits BEFORE the ⋮ so it is never clipped.
check("C1b the rail meter is compact and cannot add a line to the row",
      # 2026-11-29: `margin: 0` is part of the pin — the generic `.meter` margin (6/8)
      # silently added 14px to EVERY rail row (measured 32px/row) until it was zeroed.
      ".sess-ctx .pill.meter { gap: 2px; padding: 0; margin: 0; border: 0; background: transparent;" in HTML
      and ".sess-ctx .mring { width: 13px; height: 13px; }" in HTML
      and '${jid}${_ctxRingHtml(s)}<span class="n">${_sessAgeText(s)}</span>' in HTML, "")
check("C1b2 the ring's class attribute is CLOSED before its title (a missing quote made "
      "the tooltip words bogus attributes and grew the row)",
      # 2026-12-08: the band class now comes from the ONE `_ctxLvl` shared with the composer
      # ring (it used to be `hot` only at 70%); the attribute is still closed before title=.
      '<span class="pill meter \' + _ctxLvl(pct)\n    + \'" title="\' + esc(tip)' in HTML, "")
check("C1c one name, no message count, the ring beside the A-id",
      "function _sessAgeText(" in HTML and "_sessCountText" not in HTML
      and '${s.messages} msg${age}' not in HTML and "${s.messages}·" not in HTML
      and 'class="nrl"' not in HTML and ".sess .nrl {" not in HTML, "")
check("C1d the NAME is line 1 and the A-id below; the team glyphs are gone; headers stick",
      '<span class="t">${pin}${voidMark}${esc(s.title || s.id)}</span>${jid}' in HTML
      and "agtag" not in HTML and "tchips" not in HTML
      and "position: sticky; top: 0;" in HTML, "")

TOOLS_SRC = _read("src", "longrun", "tools", "tools.py")
check("C2 sessions.list prints model and ctx for every row",
      "model=%s%s" in TOOLS_SRC and "ctx=%s%%" in TOOLS_SRC
      and "r.get(\"ctx_pct\")" in TOOLS_SRC, "")

check("C3 the orbit roster carries ctx_pct",
      '"ctx_pct": s.get("ctx_pct")' in REGISTRY_SRC
      and '"ctx_tokens": s.get("ctx_tokens")' in REGISTRY_SRC, "")

check("C4 the deck's AGENTS row paints it beside the role",
      'class="actx' in ORBIT and "a.ctx_pct" in ORBIT
      and "ctxChip" in ORBIT
      # 2026-12-08: the role cell became an EDITABLE button when the agent has a role
      # (operator: "edit prompt role in the menu of agents doesnt work"), so the literal
      # `ctxChip + '<span class="arole">'` pairing no longer exists — the span is only
      # the fallback for an agent with no role. The pin's real claim is that the chip is
      # painted in the SAME cell, immediately before the role, whichever form it takes.
      and "ctxChip +" in ORBIT and 'arole' in ORBIT, "")

# --- D) the ⋮ menus re-open after a close ---------------------------------
def _fn(text, name):
    """The function's own body, bounded by the NEXT top-level `function` line.

    A comment sentinel is brittle: another stream edited these openers (pointer
    placement) and removed the marker the slice used to end on, which silently
    stretched the body to the end of the file.
    """
    i = text.find(name)
    if i < 0:
        return ""
    j = text.find("\nfunction ", i + len(name))
    return text[i:(j if j > 0 else i + 6000)]


_open = _fn(HTML, "async function openSessMenu(")
_team = _fn(HTML, "function openTeamMenu(")
check("D1 the ⋮ menus close from ONE persistent listener (they re-open after a close)",
      "closeSessMenu, { once: true }" not in HTML
      and "function _wireSessMenuClose(" in HTML
      and 'document.addEventListener("DOMContentLoaded", _wireSessMenuClose);' in HTML
      and "{ once: true }" not in _open and "{ once: true }" not in _team,
      _open[-120:])
check("D2 both rail menus are the same body-level popover, placed from their trigger",
      "document.body.appendChild(m)" in _open and "_placeMenu(m," in _open
      and "document.body.appendChild(m)" in _team and "_placeMenu(m," in _team, "")
check("D3 a second click on the SAME ⋮ closes its menu (toggle)",
      'if (_sessMenuFor === row && document.querySelector(".sess-menu")) { closeSessMenu(); return; }' in _open
      and 'if (_sessMenuFor === head && document.querySelector(".sess-menu")) { closeSessMenu(); return; }' in _team, "")

with open(os.environ["LONGRUN_AGENTS_FILE"], "w", encoding="utf-8") as fh:
    json.dump({"agents": {}, "seq": 0}, fh)

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
