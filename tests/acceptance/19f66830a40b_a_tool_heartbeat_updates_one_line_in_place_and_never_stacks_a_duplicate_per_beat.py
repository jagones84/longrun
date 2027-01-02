#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a tool heartbeat is STATE: one line, replaced in place.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""19f66830a40b — a tool heartbeat is STATE: one line, replaced in place.

2027-01-01 (operator screenshot, session 0f3d55228d16): a long `shell.exec` showed
the SAME `⏳ still running` line three times in one card — 600s, 630s, 660s — one
per 30-second `tool.progress` beat, truncated by the viewport. It read as if the
call had restarted three times and buried the card's real output.

Cause: the `tool.progress` listener handed the beat to `liveToolOutput()`, which
ACCUMULATES into `.tc-out` (`outEl.textContent += text`) — correct for
`tool.output` (a stream), wrong for a heartbeat (a STATE snapshot). The pin that
covers the heartbeat (`f1d26a5d08b4`) only asserted that the listener EXISTS
(E4), so nothing forbade the stack.

The contract pinned here, for every future beat:
  A) `toolBeat` renders ONE `.tc-beat` element per pending card and REPLACES its
     text — N beats leave exactly one line;
  B) the `tool.progress` listener calls it and does NOT feed `liveToolOutput`;
  C) the beat line is cleared when the call settles (it is no longer "still
     running");
  D) `tool.output` stays a stream (the accumulate path is untouched) — the fix
     must not silence real streaming output.

The checks are TWO halves: source (the wiring) AND BEHAVIOUR — the real
`toolBeat` function is extracted from 04-toolcards.js and RUN in node over a
minimal stub DOM, 5 beats, asserting exactly ONE line whose text is the LAST
beat. Deterministic: no browser, no server, no network.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB = os.path.join(REPO, "webui", "assets", "app")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


send_js = _read("webui", "assets", "app", "08-slash-send.js")
cards_js = _read("webui", "assets", "app", "04-toolcards.js")
css = _read("webui", "assets", "app.css")

# ---- A: the beat renders ONE element and REPLACES its text -------------------
m = re.search(r"function toolBeat\(data\) \{.*?\n\}", cards_js, re.S)
check("A0 toolBeat exists in the tool-cards module", bool(m))
body = m.group(0) if m else ""
check("A1 it looks up an existing `.tc-beat` before creating one",
      'querySelector(".tc-beat")' in body)
check("A2 it sets the line's text (assignment, never accumulation)",
      "el.textContent =" in body and "el.textContent +=" not in body)
check("A3 it creates the element only when absent",
      'createElement("div")' in body and "if (!el)" in body)
check("A4 the beat names the elapsed seconds and the summary",
      "elapsed_s" in body and "summary" in body)

# ---- B: the listener routes the heartbeat to toolBeat, not to the stream -----
# Slice from this listener to the NEXT one: a non-greedy `});` stops inside the
# body (toolCard(...) ends with `});` too) and the captured text would not even
# contain the call being pinned.
_at = send_js.find('addEventListener("tool.progress"')
_nxt = send_js.find("es.addEventListener(", _at + 1)
# Both ends must be FOUND: an arbitrary window would silently truncate or
# over-include and make B1/B2 pass or fail for the wrong reason.
check("B0 the tool.progress listener exists and its end is locatable",
      _at >= 0 and _nxt > _at)
lbody = send_js[_at:_nxt] if (_at >= 0 and _nxt > _at) else ""
check("B1 it calls toolBeat", "toolBeat(" in lbody)
check("B2 it does NOT push the beat into the streaming output path",
      "liveToolOutput(" not in lbody,
      "a heartbeat appended through liveToolOutput stacks one line per beat")
# and the old stacked shape must be gone from the whole file
check("B3 no `⏳ still running` text is fed to liveToolOutput anywhere",
      not re.search(r'liveToolOutput\(\{[^}]*still running', send_js))

# ---- C: a settled call is no longer "still running" --------------------------
settle = cards_js[cards_js.find("function updateToolCard("):]
settle = settle[:settle.find("\nfunction ")] if "\nfunction " in settle else settle
check("C1 the result path clears the beat line",
      'querySelectorAll(".tc-beat")' in settle and ".remove()" in settle)

# ---- D: real output still streams (the fix must not silence it) --------------
check("D1 liveToolOutput still accumulates streamed output",
      "outEl.textContent += text" in cards_js)
_oat = send_js.find('addEventListener("tool.output"')
_onxt = send_js.find("es.addEventListener(", _oat + 1)
obody = send_js[_oat:_onxt if _onxt > 0 else _oat + 800] if _oat >= 0 else ""
check("D2 the tool.output listener still feeds liveToolOutput",
      "liveToolOutput(d)" in obody, len(obody))

# ---- E: the beat line is styled (visible, not a bare unstyled div) -----------
check("E1 .tc-beat is styled in the stylesheet", ".tc-beat" in css)


# ---- F: BEHAVIOUR — run the REAL toolBeat over 5 beats in a stub DOM --------
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

_node = shutil.which("node") or shutil.which("nodejs")
check("F0 a JS runtime is available to execute the handler", bool(_node))

if _node and body:
    _harness = """
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const HEAD = 'function toolBeat(data) {';
const at = src.indexOf(HEAD);
if (at < 0) { console.log(JSON.stringify({error: 'toolBeat not found'})); process.exit(0); }
let depth = 0, end = -1;
for (let i = at + HEAD.length - 1; i < src.length; i++) {
  if (src[i] === '{') depth++;
  else if (src[i] === '}') { depth--; if (depth === 0) { end = i + 1; break; } }
}
const fnSrc = src.slice(at, end);
let created = 0, beats = null;
const bodyEl = { children: [], insertBefore(n){ this.children.unshift(n); beats = n; } };
const card = { dataset: { tool: 'shell.exec' },
  querySelector(sel){
    if (sel === '.toolcard-body') return bodyEl;
    if (sel === '.tc-beat') return this._beat || null;
    return null; } };
const document = {
  createElement(){ created += 1;
    const el = { className: '', attrs: {}, textContent: '',
      setAttribute(k, v){ this.attrs[k] = v; } };
    card._beat = el; return el; },
  querySelectorAll(){ return [card]; } };
const $ = (id) => id === 'log' ? { querySelectorAll: document.querySelectorAll } : null;
const toolBeat = new Function('document', '$', fnSrc + '; return toolBeat;')(document, $);
for (let i = 1; i <= 5; i++)
  toolBeat({ tool: 'shell.exec', elapsed_s: i * 30, summary: 'sleep 42' });
console.log(JSON.stringify({ created, lines: bodyEl.children.length,
  text: (beats || {}).textContent || '' }));
"""
    _hp = os.path.join(REPO, ".agent", "toolbeat-harness.js")
    os.makedirs(os.path.dirname(_hp), exist_ok=True)
    with open(_hp, "w", encoding="utf-8") as fh:
        fh.write(_harness)
    _cards = os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")
    _r = subprocess.run([_node, _hp, _cards], capture_output=True, text=True, timeout=30)
    try:
        _res = json.loads((_r.stdout or "{}").strip().splitlines()[-1])
    except Exception:
        _res = {"error": ((_r.stdout or "") + (_r.stderr or ""))[:300]}
    check("F1 the REAL toolBeat ran (no error)", "error" not in _res, _res.get("error"))
    check("F2 5 heartbeats left ONE line, never five (the operator bug)",
          _res.get("created") == 1 and _res.get("lines") == 1,
          "created=%s lines=%s" % (_res.get("created"), _res.get("lines")))
    check("F3 the line shows the LAST beat (150s), replaced in place",
          "150s" in str(_res.get("text") or "")
          and "30s" not in str(_res.get("text") or ""), _res.get("text"))
    check("F4 the beat line is not an assertive live region (aria-hidden)",
          'aria-hidden' in cards_js and 'role="status"' not in body)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
