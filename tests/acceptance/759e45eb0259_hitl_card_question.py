#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the HUMAN IN THE LOOP card carries the DECISION, not a generic form.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""759e45eb0259 — the HUMAN IN THE LOOP card carries the DECISION, not a generic form.

Operator, 2026-11-11: *"quando esce la finestra human in the loop la domanda fatta
scompare dalla chat history, non la vedo più"*. Two holes, one decision:

  * the card rendered only "Stopped with N open steps …". The QUESTION and the
    OPTIONS the agent proposed are persisted on the message (`question`/`options`)
    but the card never read them — neither live nor on reload;
  * the synthesized "⏸ Your decision is needed: …" reply is built AFTER the model
    stream, persisted, and never streamed; the WebUI does not reload the chat on
    `done`, so the live chat asked the operator to decide without showing what was
    asked. (Verified on the live home: no `chat.delta` in the answer channel
    carries that text; session `b7329cccf94c` msg 417 holds the question and its 5
    options.)

Locks:
  A  the `hitl.request` event carries the question, the open steps AND the options;
  B  the card renders the question and one button per proposed option, every button
     with an accessible name, and the empty slots are collapsed;
  C  a reload rebuilds the card from the persisted fields, and the canned reply is
     NOT drawn as a second copy of the same decision;
  D  the transcript still persists the decision (nothing is lost server-side).

Deterministic: source pins, no server, no model, no network.
Run: python3 tests/acceptance/759e45eb0259_hitl_card_question.py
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

results = []


def check(name, ok, detail=None):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


AGENT = read("src/longrun/agent/agent.py")
GUI = _read_spa(REPO)

# --- A: the event carries the decision --------------------------------------
check("A1 the hitl.request event carries the question",
      'on_event("hitl.request"' in AGENT and "question=_q" in AGENT)
check("A2 ... and the proposed options",
      'options=_hitl["options"]' in AGENT)
check("A3 the options are the agent's own `human.ask` list, capped at 6",
      '"options": [str(o) for o in (_ask.get("options") or [])][:6]' in AGENT)
check("A4 exactly ONE place emits hitl.request",
      AGENT.count('on_event("hitl.request"') == 1,
      AGENT.count('on_event("hitl.request"'))

# --- B: the card IS the question ---------------------------------------------
_i0 = GUI.index("function hitlCard(d)")
_card = GUI[_i0:GUI.index("\nfunction ", _i0 + 1)]
check("B1 the card has a slot for the question", 'class="hitl-q"' in _card)
check("B2 ... filled from d.question", 'String(d.question || "")' in _card and "qe.textContent = _q" in _card)
check("B3 the proposed options become buttons", 'class="hitl-opts"' in _card and "_opts.forEach" in _card)
check("B4 every option button has an accessible name",
      'b.setAttribute("aria-label", "answer: " + o)' in _card)
check("B5 an option SELECTS its decision — the one-message-per-click is gone (2026-11-21)",
      # Operator: "additional info of human in the loop doesn't merge, [it] queues another
      # different message — make that choice panel correct". An option no longer sends its
      # own message; it selects, so "send choice" can merge everything into one.
      "b.onclick = () => _select(o);" in _card
      and 'send(n ? o + " — " + n : o)' not in _card)
check("B5b one 'send choice' merges the choice + Other + additional info into ONE message",
      "let s = other || _choice;" in _card
      and 's += (s ? " — " : "") + "additional info: " + note;' in _card)
check("B5c the card LOCKS after one decision (no second queued message)",
      'card.querySelectorAll("button, input").forEach(el => { el.disabled = true; });' in _card)
check("B5d the quick actions SELECT too (one decision, one send)",
      'b.classList.add("hitl-act"); b.dataset.val = ACT[a];' in _card)
check("B6 both slots start hidden (no empty reserved row)",
      '<div class="hitl-q" hidden>' in _card and '<div class="hitl-opts" hidden>' in _card)
check("B7 the hidden slots are collapsed in CSS",
      ".hitl-q[hidden], .hitl-opts[hidden] { display: none; }" in GUI)

# --- C: a reload rebuilds the SAME decision, once ----------------------------
_replay = GUI[GUI.index("// JAG-295 + 2026-11-11"):GUI.index("// JAG-295 + 2026-11-11") + 1400]
check("C1 the reload passes the persisted question and options",
      "question: m.question || \"\"" in _replay and "options: m.options || []" in _replay)
check("C2 the canned reply is not drawn as a second copy",
      "} else {\n        d = who(\"ai\", reply" in _replay and "hitlCard({" in _replay)

# --- D: the transcript still keeps the decision ------------------------------
check("D1 the stop is persisted with question, reason and the open list",
      '"hitl": True' in AGENT and '"question": _hitl.get("question") or ""' in AGENT
      and '"hitl_open": _hitl["open"]' in AGENT)
check("D2 the persisted reply still names the question",
      '("⏸ Your decision is needed: %s" % _hitl["question"]' in AGENT)

ok = sum(1 for r in results if r)
print("\n%d/%d checks passed" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
