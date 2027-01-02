#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the WebUI must escape model/graph-controlled text inside innerHTML.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""96cc517bda8e — the WebUI must escape model/graph-controlled text inside innerHTML.

Regression for a proven XSS (JAG-226): a crafted `tool.call` name and an
`agent.thought` payload executed JavaScript (verified in-browser: window.__pwn=1
and two <img> injected into #log). toolCard(), the agent thought/tool lines,
showNodeDetail() and the "finished" toast all interpolated that text into
innerHTML unescaped. `esc()` (escaping & < > " ') is now applied at each site.

This is a static guard: it fails if any of those exact dangerous templates ever
comes back. Deterministic, no browser. Run:  python3 tests/96cc517bda8e_webui_escaping.py
"""
import os
import re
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

HTML = os.path.join(REPO, "webui", "index.html")

src = _read_spa(REPO)

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


# esc() exists and neutralises the attribute-break-out chars (incl. quotes)
check("esc() is defined", "function esc(s)" in src)
check("esc() escapes the double quote (attribute break-out)", '&quot;' in src)
check("esc() escapes the single quote (attribute break-out)", "&#39;" in src)

# the exact dangerous templates must be GONE
check("toolCard data-tool= is escaped", 'data-tool="${name}"' not in src)
check("toolCard tool-name text is escaped",
      '<span class="tc-name">${name}</span>' not in src)
# JAG-431o: the ⚡ run-agent chat UI (which rendered `agent.thought`/`tool.call` lines
# through innerHTML) was REMOVED — the XSS site itself is gone. The event NAME
# `agent.thought` legitimately survives (feed subscriptions, M2/M3 modules), so pin
# the removed RENDERER: its `.agentline` class, the observation field, and any
# `agent.thought` occurrence in an innerHTML-building context.
_thought_html = [m for m in re.finditer(r"agent\.thought", src)
                 if "innerHTML" in src[max(0, m.start() - 200):m.end() + 200]]
check("the removed run-agent lines (the old XSS site) are GONE",
      "agentline" not in src and "agent.observation" not in src and not _thought_html)
check("showNodeDetail escapes the evidence text", "${esc(ev)}" in src)
check("finished-toast escapes the session title", 'esc(name || "session")' in src)
check("approvals panel escapes tool name + summary",
      # 19dd19c1c905 re-pin: the inbox row no longer interpolates `a.summary` directly —
      # it first resolves a description (`what`), falling back to the draft or a
      # "no description recorded" sentence, and escapes THAT. The guarantee is
      # unchanged: untrusted proposal text never reaches innerHTML raw.
      # 2026-12-13: the card body moved to the shared helper `approvalCardHTML`
      # (01-core.js:415), which escapes every field through the injected escFn
      # (`E(P.tool)`, `E(P.intent)`); the caller passes `esc`.
      'function approvalCardHTML(a, escFn)' in src
      and 'approvalCardHTML(a, esc)' in src
      and "${E(P.tool)}" in src and "${E(P.intent)}" in src)
check("renderProviders escapes provider name/base_url/model id",
      '${p.base_url || ""}' not in src and "${esc(p.name || p.id" in src)

print("---")
ok = sum(1 for r in results if r)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

