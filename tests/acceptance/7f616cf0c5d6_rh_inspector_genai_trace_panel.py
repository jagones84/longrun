#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (RH inspector GenAI trace panel.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7f616cf0c5d6 — RH inspector GenAI trace panel.

WHY: GET /api/runs/<id>/trace serves an additive `genai` block (span_name,
model, input/output tokens, join key, format — src/longrun/util/tracing.py
`get_run_trace`) but the WebUI never rendered it. This pins a 'Trace / GenAI'
section in the EXISTING right-hand inspector (#inspector, data-insp sections),
reusing the existing trace fetch on section open / refresh only — no new SSE,
no polling, no second feed/log stream.

Run: python3 tests/acceptance/7f616cf0c5d6_rh_inspector_genai_trace_panel.py
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


HTML = _read(os.path.join("webui", "index.html"))
INSP = _read(os.path.join("webui", "assets", "app", "18-inspector.js"))

check("A1 inspector has a data-insp=trace section", 'data-insp="trace"' in HTML)
check("A2 section header toggles via the existing toggleInsp door",
      'data-args=\'["trace"]\'' in HTML)
check("A3 section label is 'Trace / GenAI'", ">Trace / GenAI" in HTML)
check("A4 body slot #genaiBody exists", 'id="genaiBody"' in HTML)
check("A5 header summary slot #sTrace exists", 'id="sTrace"' in HTML)
check("A6 refresh button reuses the data-call dispatcher",
      'data-call="loadGenAITrace"' in HTML)
_sec = HTML.find('data-insp="trace"')
check("A7 section sits inside #inspector (after it, before codebase)",
      0 < HTML.find('id="inspector"') < _sec < HTML.find('data-insp="codebase"'))

check("B1 loader fetches the existing trace endpoint",
      '"/api/runs/"' in INSP and '"/trace"' in INSP)
check("B2 _loadInspector loads the trace section on open",
      'key === "trace"' in INSP and "loadGenAITrace()" in INSP)
check("B3 loader is exported for the data-call dispatcher",
      "loadGenAITrace" in INSP.split("export {")[-1])
_seg_start = INSP.find("function loadGenAITrace")
_seg = INSP[_seg_start:_seg_start + 4000] if _seg_start >= 0 else ""
for field in ("span_name", "model", "input_tokens", "output_tokens", "key", "format"):
    check("B4 renders genai.%s" % field, ("g." + field) in _seg or ("genai." + field) in _seg)
check("B5 run id comes from listRunId()/session (no invented source)",
      "listRunId()" in _seg and "sessionId" in _seg)
check("B6 values are escaped before innerHTML", "esc(" in _seg)

check("C1 missing genai block degrades to a plain message",
      "no GenAI trace" in _seg)
check("C2 no run selected degrades to a plain message", "no run" in _seg.lower())
check("C3 no new stream/polling in the loader (no EventSource/setInterval)",
      "EventSource" not in _seg and "setInterval" not in _seg)
check("C4 header summary is wired (_isum sTrace)", '_isum("sTrace"' in INSP)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
