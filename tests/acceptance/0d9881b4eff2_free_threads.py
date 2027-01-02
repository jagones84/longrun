# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ("turn" chat-thread groups (JAG-431g).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
# REPIN-LOG 2027-01-02 sha256=5fa2bb52ff0730e97a0c34f0784d27b605fed42c50f1fde9138660119262e606 checks=13 justification: deliberate second _turnGroupClose() call site: a new user turn closes the previous group; scope nesting unchanged
"""0d9881b4eff2 — "turn" chat-thread groups (JAG-431g).

Between task groups a chat has "free" threads (a user turn + its answer). They are now
wrapped in a collapsible <details class="tgroup"> ("Turn.N") so they collapse/expand
with the SAME ⊞/⊟ controls as the task groups. Pins the wiring in webui/index.html.

Deterministic, offline.
"""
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



def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def _fn(src, header):
    lines = src[src.index(header):].splitlines()
    out = []
    for i, ln in enumerate(lines):
        out.append(ln)
        if i == 0 and ln.rstrip().endswith("}"):
            break
        # 2026-11-16: `who()` gained an indented block (the ↻ retry button) before
        # its free-group wiring; stop at the function's own column-0 brace, not at
        # the first indented `}`, or every body with a nested block is truncated.
        if i > 0 and ln.startswith("}"):
            break
    return "\n".join(out)


# --- the container + helpers -------------------------------------------------
check("1a the free-group state + helpers exist",
      all(s in HTML for s in ("function _turnGroupKids(", "function _turnGroupNew(",
                              "function _turnGroupAppend(", "function _turnGroupClose(")), "")
check("1b the group is labelled Turn.N (+ the agent title when the chapter is known)",
      '"Turn." + n' in HTML and "function _turnGroupPaint(" in HTML, "")
check("1c a .tgroup style is defined", ".tgroup > summary" in HTML, "")

# --- routing -----------------------------------------------------------------
la = _fn(HTML, "function _logAppend(")
# 2026-12-13: the tail now goes through `_logParent()`, which resolves to the `$("log")`
# root when no turn fold is open — the property pinned here is unchanged: no spurious
# new Turn.N for non-user messages.
# 2026-12-14 SUPERSEDE (operator: remove EVERY todo grouping from the chat thread):
# routing no longer goes through a todo scope at all — work rows land in the
# sequential batch (`_seqAppend`), every other row lands in the active free
# group or directly at the log root. No spurious Turn.N, same guarantee.
check("2a free content is appended to the active free group or directly to "
      "the log (no spurious new Turn.N for non-user messages)",
      "_turnGroupKids()" in la and "_seqAppend(el)" in la and "_logParent().appendChild" in la, "")
# 2026-12-14 SUPERSEDE: the "reuse the last section" tail rule dies with the todo
# wrappers — a turn's tail now stays inside its turn by construction (the batch
# and the turn are the only nesters, both chronological): `tc-kids` must be gone
# from the append path.
check("2f the turn tail stays inside its turn (no floating rows at the root)",
      "_seqAppend(el)" in la and "tc-kids" not in la, "")
sc = _fn(HTML, "function _scope(")
check("2b _scope() prefers the active task scope, then the free group",
      "_activeScope" in sc and "_turnGroupKids()" in sc, "")

who = _fn(HTML, "function who(")
check("2c a user turn opens a NEW free thread (unless inside a task group)",
      "_turnGroupClose()" in who and "_turnGroupAppend(d, chapter)" in who, "")
# 2026-12-14 SUPERSEDE (operator: one header per turn): a task step no longer closes
# the turn — work routes into a todo section INSIDE the open turn via activeScope, and
# the turn's answer lands in the turn. The group closes ONLY on the next user turn.
check("2d starting a task step keeps the turn group open (work nests via scope)",
      HTML.count("_turnGroupClose();") == 2, "count=%d" % HTML.count("_turnGroupClose();"))
check("2e reset clears the free groups",
      "_setTurnGroup(null); _setTurnN(0);" in _fn(HTML, "function _resetChatTree("), "")

# --- the ⊞/⊟ controls also drive free groups --------------------------------
ag = _fn(HTML, "function _allGroups(")
check("3a the group selector includes details.tgroup", "details.tgroup" in ag, "")
# 2026-12-14 SUPERSEDE (operator: gradual collapse by levels): no second fold
# exists anymore — the cycle walks batches open -> batches closed -> turns
# closed (TRAE-style sequential batches replaced the todo level entirely).
check("3b the one toggle cycles batches+turns through the 3 states, no second fold",
      "_applyGroupCycle(next)" in _fn(HTML, "function toggleGroups(")
      and "_allSeqs()" in _fn(HTML, "function _applyGroupCycle(")
      and "details.tgroup" in _fn(HTML, "function _applyGroupCycle(")
      and "turnhead" not in _fn(HTML, "function _applyGroupCycle("), "")
check("3c the controls show when any group exists",
      "_allGroups()" in _fn(HTML, "function _updateTreeTools("), "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
