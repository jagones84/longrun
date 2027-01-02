#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (UI/CLI consistency fixes (JAG-240..244).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""601920b0e2ef — UI/CLI consistency fixes (JAG-240..244).

JAG-240  WebUI: the reloaded/finished turn put the chain-of-thought BELOW its
         answer (`loadHistory` appended it to the message), while the live stream
         puts it ABOVE (ensureThink insertBefore) — the "final thought after the
         message". Now it renders as its own block BEFORE the answer.
JAG-241  CLI: `forge models ls` read `out["models"]` from `/api/models`, which
         returns {providers, router_models} — there is no top-level "models" key,
         so it printed NOTHING. Now it lists the router roster + providers.
JAG-242  `context_display` returned ITALIAN user-facing strings ("nessuna
         sessione", "usati … token", "sopra soglia") shown verbatim in the WebUI,
         the Android app and the CLI — violates the English-only rule.
JAG-243  CLI: `chat --stream` wrote the literal "[90m…think[0m" (ANSI code missing
         the ESC byte).
JAG-244  CLI: `plan show/toggle/set` couldn't target a session (`--session`), so
         they always hit the empty default (the plan is per-session).

Deterministic, no live server. Run:  python3 tests/601920b0e2ef_ui_cli.py
"""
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

_tmp = tempfile.mkdtemp(prefix="sf-240-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import server  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


ui = _read_spa(REPO)


def _fn(src, sig):
    i = src.find(sig)
    assert i >= 0, sig
    j = src.find("\nfunction ", i + 1)
    return src[i:j if j > 0 else len(src)]


fv = read("src", "longrun", "core/forge.py")
sv = read("src", "longrun", "core/server.py")

# ---- JAG-240: history render inserts the CoT BEFORE the answer -------------
# 2026-11-11: the anchor is null-safe — a HITL stop renders its CARD instead of an
# answer bubble, so the CoT has no `d` to sit before and is appended as its own
# block. The rule this pin owns is unchanged: the CoT goes ABOVE the answer.
check("JAG-240 loadHistory inserts the CoT before the answer",
      # 2026-12-14 (operator: TRAE-style, one CoT placement owner): the reload no
      # longer inlines an `insertBefore` — it hands the row to `_placeWork`, the
      # ONE owner shared with the live `ensureThink` (folds it with the turn's work
      # ABOVE the reply, else anchors immediately before the answer). The RULE is
      # unchanged: the CoT renders ABOVE its answer on the history rebuild.
      "if (t && !_placeWork(t, d)) _logAppend(t);" in ui)
check("JAG-240 the CoT is no longer appended below the answer in loadHistory",
      'd.appendChild(det)' not in ui)

# ---- JAG-255 -> JAG-274: history render never nests under a stale card --------
# Two turns sharing one plan node used to nest the 2nd answer inside the 1st
# turn's card (ABOVE the question it answered). JAG-274 replaced the drawnIdx
# heuristic with the open-at-bottom rule: a node's section is MOVED back to the
# bottom and REUSED (a second copy used to duplicate the whole todo tree).
# 2026-11-15: the move is now conditional — a USER message (or a free group) right
# after the section is a TURN BOUNDARY, and moving past it would drag the section
# below the operator's own message (operator: "il messaggio non appare nella chat").
# The rule this pin owns is unchanged: one section per node, reused, never a copy.
# 2026-12-14 SUPERSEDE (operator: no todo grouping in chat): there is no section
# to reuse or move — the invariant is the negative: no chat wrapper is ever
# created from `_openSection`, and no history row nests under anything stale.
check("JAG-274 no chat section is created by _openSection (never duplicated)",
      "_mkSection" not in _fn(ui, "function _openSection(")
      and "_activeScope = null" in _fn(ui, "function _openSection("))
check("JAG-274 history rows never nest under a section (stream order only)",
      "_seqAppend(el)" in _fn(ui, "function _logAppend(")
      and "tc-kids" not in _fn(ui, "function _logAppend("))
check("JAG-274 the section record is still registered for Plan fallback (detached)",
      "_chatNodes[node.id] = det;" in ui)
check("JAG-274 loadHistory drives placement through the node id",
      "_setActiveNodeId(_nid(m.node)); _setActiveScope(null);" in ui)
check("JAG-274 tool cards/injects set the node then reset",
      "_setActiveNodeId(_nid(v.node)); _setActiveScope(null);" in ui)
check("JAG-255 the brittle nest-scope helper is gone", "nestScope" not in ui)

# ---- JAG-241: models ls reads the right keys -------------------------------
check("JAG-241 cmd_models reads router_models", 'out.get("router_models")' in fv)
check("JAG-241 cmd_models reads providers", 'out.get("providers")' in fv)

# ---- JAG-242: context_display is English -----------------------------------
IT = ("nessuna", "sessione", "usati", "sopra soglia", "contesto n/d",
      "auto-compact al")
d_na = server.context_display(available=False)
d_norm = server.context_display(1000, 10000, 5)
d_near = server.context_display(8000, 10000, 5)
d_over = server.context_display(12000, 10000, 5)
blob = repr(d_na) + repr(d_norm) + repr(d_near) + repr(d_over)
check("JAG-242 no Italian left in context_display output",
      not any(w in blob for w in IT), blob[:120])
check("JAG-242 unavailable reason is English",
      d_na.get("reason") == "no session" and d_na.get("detail") == "context n/d",
      "%r / %r" % (d_na.get("reason"), d_na.get("detail")))
check("JAG-242 normal detail is English",
      d_norm.get("detail", "").startswith("used "), d_norm.get("detail"))
check("JAG-242 near state says auto-compact at",
      "auto-compact at" in d_near.get("detail", ""), d_near.get("detail"))
check("JAG-242 over state says over threshold",
      "over threshold" in d_over.get("detail", ""), d_over.get("detail"))

# ---- JAG-243: chat --stream ANSI has the ESC byte --------------------------
check("JAG-243 stream uses \\x1b[90m", "\\x1b[90m" in fv)
check("JAG-243 the literal [90m write is gone", 'sys.stdout.write("[90m' not in fv)

# ---- JAG-244: `plan` accepts --session -------------------------------------
check("JAG-244 plan subcommand exposes --session",
      'add_parser("plan")' in fv and 'p.add_argument("--session")' in fv)
check("JAG-244 cmd_plan forwards the session to /api/plan",
      '"/api/plan" + ("?session="' in fv)

# ---- JAG-246: CLI URL-encodes query values + req() never tracebacks --------
check("JAG-246 forge has a _q() url-encoder",
      "def _q(value):" in fv and "urllib.parse.quote" in fv)
check("JAG-246 memory search encodes the query", "(_q(query), args.limit)" in fv)
check("JAG-246 blackboard search encodes the query",
      "(_q(args.value), args.limit)" in fv)
check("JAG-246 req() returns an error dict on any client-side failure",
      "request failed:" in fv)
# no raw, unencoded user text left in a query string
check("JAG-246 no raw '&topic=' without _q", '"&topic=" + args.topic' not in fv)
check("JAG-246 no raw '?id=' without _q", '"?id=" + args.value' not in fv)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

