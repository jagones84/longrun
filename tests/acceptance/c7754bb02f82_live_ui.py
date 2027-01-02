# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (WebUI live-UI fixes (JAG-431r8).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""c7754bb02f82 — WebUI live-UI fixes (JAG-431r8).

Three operator-reported issues, pinned deterministically:

  1) Paste an image from the clipboard into the composer → attachment (no paste
     listener existed).
  2) The chat window did not update live for a turn the browser did not begin
     (a job / routine / another tab): the re-attach stream replayed ONLY
     chat.delta, so tool cards / harness injects / todo nodes appeared only after
     the turn ended. Now the own-turn and re-attach streams share ONE handler set
     and the server replays the render events too.
  3) The RH "Plan" pane showed ONLY the current plan, so a session whose todos
     span several plans looked like it had a couple (Master: 19 todos across 5
     plans, panel showed the 2 of the last plan). Now every other plan is shown
     in a collapsible section.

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
HTTP = _read("src", "longrun", "core", "httpapi.py")
THREADS = _read("src", "longrun", "memory", "threads.py")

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
        if i > 0 and ln.strip() == "}":
            break
    return "\n".join(out)


# --- 1) paste an image/file from the clipboard ------------------------------
check("1a the composer has a paste listener that reads clipboard file items",
      'addEventListener("paste"' in HTML and "clipboardData" in HTML
      and "getAsFile" in HTML, "")
check("1b a pasted clipboard image is uploaded through the SAME attach path",
      "attachFiles(named)" in HTML and "attachFiles(" in HTML, "")
check("1c chat attachment ingestion is scoped to the session captured at start",
      "const attachSession = sessionId;" in HTML
      and "session: attachSession" in HTML, "")
check("1d indexing disables the composer and the send handler also gates sends",
      "function _setAttachmentBusy(" in HTML
      and "inp.disabled = busy" in HTML
      and "if (_attachmentPending(sessionId)) {" in HTML, "")
check("1e every backend-indexable attachment is routed before it is added to chat",
      "if (r.indexable)" in HTML
      and "finally" in HTML[HTML.index("async function attachFiles"):HTML.index("function togglePlus")],
      "")
check("1f a successful ingest refreshes the Session notebooks view",
      "kbLoadSessions();" in HTML[HTML.index("async function attachFiles"):HTML.index("function togglePlus")],
      "")

# --- 2) one shared render binder for own-turn + re-attach streams -----------
check("2a a single _bindRenderStream() binder exists",
      "function _bindRenderStream(" in HTML, "")
check("2b the own-turn stream (send) uses the shared binder",
      "_bindRenderStream(es, live, adopt)" in HTML, "")
check("2c the re-attach stream (attachTurn) uses the shared binder",
      "_bindRenderStream(es, live)" in HTML, "")
br = _fn(HTML, "function _bindRenderStream(")
check("2d the binder renders tools + harness injects + graph nodes",
      all(s in br for s in ('es.addEventListener("tool.call"', 'es.addEventListener("tool.result"',
                            'es.addEventListener("harness.inject"',
                            'es.addEventListener("graph.node.added"',
                            'es.addEventListener("graph.node.updated"')), "")
check("2e the server re-attach stream replays the render kinds (not just chat.delta)",
      all(('"%s"' % k) in HTTP for k in ("harness.inject", "tool.call",
                                         "graph.node.added", "graph.node.updated")), "")
# the old attachTurn-only-chat.delta wiring must be gone (extract the whole
# function region — `_fn` stops at the first `}` line, which lands inside its
# `end()` closure).
_at = HTML[HTML.index("function attachTurn("):HTML.index("async function attachIfRunning(")]
check("2f attachTurn no longer hand-codes a partial chat.delta-only stream",
      'es.addEventListener("chat.delta"' not in _at and "_bindRenderStream" in _at, "")

# --- 3) the RH Plan pane shows EVERY plan, not just the current one ---------
check("3a renderGraph computes the non-current plans",
      "const _older = (graph.nodes || []).filter" in HTML, "")
check("3b the other plans render in a collapsible 'older-plans' section",
      'class="older-plans"' in HTML and "older plan " in HTML, "")
check("3c task rows resolve against ALL nodes so older-plan rows are clickable",
      "(graph.nodes || []).find(x => String(x.id) === el.dataset.id)" in HTML, "")

# --- 4) Turn.N titles/summaries update LIVE (chapters tool) -----------------
check("4a set_title publishes a threads.updated feed event",
      'set_title' in THREADS and '_publish("threads.updated"' in THREADS
      and 'session=sid' in THREADS, "")
check("4b the WebUI repaints Turn.N labels on threads.updated (no reload)",
      'es.addEventListener("threads.updated"' in HTML
      and "loadThreadTitles(d.session || sessionId).then(applyThreadTitles)" in HTML, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
