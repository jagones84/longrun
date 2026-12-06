#!/usr/bin/env python3
"""v606 (RED) — sidebar session rows must never fabricate an agent id.

The rail badge used `A${_anum}` for EVERY session: a roster agent shows its
real id (A49), but an agentless session (e.g. cmptest1, sequence 189) rendered
`A189` — an agent that does not exist (same phantom class as A155, v604).
Rule (UP-1): the A-namespace is roster-only; a session sequence renders J.

Deterministic: static HTML checks only. Run: python tests/acceptance/v606_sidebar_owner_truth.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string.
    2026-12-06: the SPA's inline <style>/<script> moved to webui/assets/;
    the wrapping tags keep the pre-split textual shape for parsers and
    grep anchors alike."""
    import io as _io
    _parts = []
    for _rel, _wrap in (("webui/index.html", None),
                        ("webui/assets/app.css", "style"),
                        ("webui/assets/app.js", "script")):
        _p = os.path.join(_root, _rel)
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap) if _wrap else _c)
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("T1 no phantom-A badge in sidebar rows",
      '"session sequence"}">A${_anum}' not in HTML,
      "the old unconditional A<sequence> render must be gone")

check("T2 there is no 'agentless' session any more (EV-30 reversed this)",
      # This used to assert a J sequence for sessions without a roster agent. The
      # operator rule made every session an agent, so a row with no roster record
      # renders NO chip (never a fabricated id) and the J namespace is gone.
      "J${_anum}" not in HTML and "no designated agent" not in HTML,
      "no J chip, no 'no designated agent' tooltip")

check("T3 a roster agent still renders its real A id",
      ">A${_anum}</span>" in HTML and "agent id ${esc(ag.id)}" in HTML,
      "A-namespace kept for real roster agents only")

check("T4 _agentNum resolves ONLY against the roster (no sequence fallback)",
      "function _agentNum(s)" in HTML
      and "a.n || String(a.id" in HTML
      and "(s && s.job)" not in HTML,
      "the session sequence fallback is gone with the sequence")

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
