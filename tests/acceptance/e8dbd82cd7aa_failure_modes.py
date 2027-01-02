#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (every failure MODE has its own harness message, and nothing is hidden.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""e8dbd82cd7aa — every failure MODE has its own harness message, and nothing is hidden.

Operator rule (2026-11-16): "all that goes to llm I want to see in chat history …
chat session shall be chronological and no hiding things … every failure mode
triggers a specific harness message".

Pins:
  A  the transport records WHY a reply was empty (`finish_reason`, `reasoning_tokens`)
  B  a reasoning-only / output-limit reply first gets ONE same-model round that
     keeps the thinking and asks for the answer (never "think less")
  C  a second failure names the failover explicitly
  D  a completely blank reply has its OWN message (provider defect)
  E  the failed attempt is persisted as a UI-only card (`model.attempt`) and emitted
     live, so a reload shows the same chronological chat
  F  the card is labelled and does not count as a work step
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



def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


agent = _read("src/longrun/agent/agent.py")
rllm = _read("src/longrun/model/rllm.py")
html = _read_spa(REPO)

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


check("A1 finish_reason captured",
      'usage["finish_reason"] = _choices[0]["finish_reason"]' in rllm)
check("A2 reasoning tokens captured",
      'usage["reasoning_tokens"] = _details["reasoning_tokens"]' in rllm)
check("B1 one same-model round keeps the thinking", "_reasoning_retry_used = False" in agent
      and "if not _reasoning_retry_used and not is_aborted" in agent)
check("B2 the message names the mode and asks for the ANSWER, never for less thinking",
      "Keep the thinking" in agent and "it was reasoning-only" in agent
      and "Think LESS" not in agent
      and "the reply hit the completion envelope (max_tokens=" in agent)
check("C1 the second failure names the failover", "continues on the next configured model" in agent)
check("D1 a blank reply has its own message", "The provider returned a BLANK message" in agent)
check("E1 the failed attempt is persisted as a UI-only card",
      '"model.attempt", True' in agent)
check("E2 the same record is emitted live", 'tool="model.attempt"' in agent)
check("E3 the reasoning is the card body", 'result=str(think or "")[:4000]' in agent)
check("F1 the card has a human label", "Model attempt · " in html)
check("F2 it carries its own icon", "alert: '<svg" in html)
check("F3 it is not counted as a work step",
      't === "model.attempt") return;   // plan bookkeeping / a record, not work' in html)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
