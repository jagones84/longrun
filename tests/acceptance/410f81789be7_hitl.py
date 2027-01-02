#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (HITL: no gate on a headless turn + the card survives a reload (JAG-295);) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""410f81789be7 — HITL: no gate on a headless turn + the card survives a reload (JAG-295);
plus the Orbit tactical view / role editor / main-app link.

Locked here:
  * keepgoing.hitl_gate: open steps + a real stop + a human present; NEVER on a
    headless (autonomous) job/routine turn;
  * the server gates via the helper and persists the open list (hitl_open) so the
    card is replayable;
  * the WebUI rebuilds the card from history when a message carries meta.hitl;
  * Orbit: clicking an org-chart box opens the constellation window; the role
    editor is large and says it is the shared ROLE.md; the main-app link carries
    the token.

Deterministic, no live model. Run: python3 tests/410f81789be7_hitl.py
"""
import os
import sys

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

sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


from longrun.plan import keepgoing as kg  # noqa: E402

# --- the gate helper -------------------------------------------------------
check("the gate fires with open steps + a real stop + a human",
      kg.hitl_gate("budget", [1, 2, 3]) is True)
check("the gate does NOT fire on a headless (autonomous) turn",
      kg.hitl_gate("budget", [1, 2], autonomous=True) is False)
check("the gate does NOT fire with no open steps",
      kg.hitl_gate("goal_reached", []) is False)
check("the gate does NOT fire on a user pivot", kg.hitl_gate("user_pivot", [1]) is False)

# --- server wiring ---------------------------------------------------------
with open(os.path.join(REPO, "src", "longrun", "core/server.py"), encoding="utf-8") as f:
    srv = f.read()
with open(os.path.join(REPO, "src", "longrun", "agent/agent.py"), encoding="utf-8") as f:
    srv += f.read()
check("the card is the AGENT's call (human.ask), never a harness stop reflex",
      "_human_ask_args(act)" in srv and '"reason": "asked"' in srv
      and '_kg.hitl_gate(_dec["reason"], _open,' not in srv)
check("a headless turn cannot park for a human who is not there",
      "nobody is attached" in srv)
check("the server persists the open list (hitl_open)",
      '"hitl_open": _hitl["open"]' in srv)
check("append_message merges meta FLAT into the message",
      "msg.update(meta)" in open(os.path.join(REPO, "src", "longrun", "memory/stores.py"), encoding="utf-8").read())

# --- WebUI replay ----------------------------------------------------------
gui = _read_spa(REPO)
check("the WebUI rebuilds the HITL card from history (flat keys)",
      "m.hitl" in gui and "m.hitl_open" in gui and "hitlCard(" in gui)
check("the WebUI does NOT read a nested meta.hitl (contract mismatch)",
      "m.meta.hitl" not in gui)

# --- Orbit deck ------------------------------------------------------------
ui = _read_deck(REPO)
check("Orbit opens the constellation from an org-chart box",
      'id="constPanel"' in ui and 'id="constSvg"' in ui and "class Constellation" in ui
      and "this.tac.open(a" in ui)
check("the constellation labels nodes AX.nY", ".nY" in ui and "'.n' +" in ui)
check("the Orbit role editor is large", "min-height:190px" in ui)
check("the Orbit role editor says it is the shared ROLE.md",
      "SAME <b>ROLE.md</b>" in ui and "Inspector" in ui)
check("the Orbit main-app link carries the token",
      '"/?token="' in ui and "encodeURIComponent(this.api.token)" in ui)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
