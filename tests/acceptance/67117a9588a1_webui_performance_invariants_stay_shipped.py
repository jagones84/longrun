#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the WebUI performance work must stay shipped, not drift back.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""67117a9588a1 — the WebUI performance work must stay shipped, not drift back.

WHY: 2026-12-08 the WebUI was optimized with measured wins (gzip −74%, HTTP/1.1
keep-alive, Last-Modified/304 = 0 bytes on reload, boot DOM −31.6%, session-switch
front-load ~31→~9 requests, scroll coalesced+passive). Each was a small edit that a
later refactor can silently undo. This pin locks the INVARIANTS (the mechanism), not
the numbers, so a regression is caught in the battery instead of by the operator.

Run: python3 tests/acceptance/67117a9588a1_webui_performance_invariants_stay_shipped.py
"""
import glob
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SPA = _read("webui", "index.html") + "\n" + "\n".join(
    _read(p) for p in sorted(glob.glob(os.path.join(REPO, "webui", "assets", "app", "*.js"))))
HTTPAPI = _read("src", "longrun", "core", "httpapi.py")
APIV2 = _read("src", "longrun", "core", "api_v02.py")

# ---- A: server — transport wins (compression, conditional GET, keep-alive) ----
check("A1 text responses are gzip-compressed when the client accepts it",
      "_is_compressible" in HTTPAPI and 'send_header("Content-Encoding", "gzip")' in HTTPAPI)
check("A2 static assets send Last-Modified and answer If-Modified-Since with 304",
      'send_header("Last-Modified", last_modified)' in HTTPAPI
      and 'self._send(304' in HTTPAPI and 'If-Modified-Since' in HTTPAPI)
check("A3 static assets revalidate (no-cache), API state stays no-store",
      'cache_control="no-cache"' in HTTPAPI and 'cache_control="no-store"' in HTTPAPI)
check("A4 HTTP/1.1 keep-alive is enabled",
      'protocol_version = "HTTP/1.1"' in HTTPAPI)
check("A5 the CSV export is framed with Content-Length (keep-alive-safe)",
      'send_header("Content-Length", str(len(_csv)))' in APIV2)

# ---- B: frontend — render/defer/coalesce/scroll wins -------------------------
check("B1 the hidden Settings window builds no Skill rows until opened",
      "if (_sw && _sw.hidden) return;" in SPA)
check("B2 closing Settings reclaims the lazily-built Skill rows",
      '_sl.innerHTML = ""' in SPA)
check("B3 boot paints first: side panels fill one idle tick later",
      "requestIdleCallback(_panels" in SPA)
check("B4 a session switch defers the side panels (coalesced, sid-guarded)",
      "function _loadSessionPanels(" in SPA and "_loadSessionPanels(s.id)" in SPA)
check("B5 the cost panel render is trailing-coalesced",
      "_scheduleCostRender" in SPA)
check("B6 the panel-settle loop re-measures in <=2 frames, not 24",
      "++n < 2" in SPA and "++n < 24" not in SPA)
# 2026-12-13 re-pointed (the behaviour is INTENDED and stronger, not lost): the guard
# used to be a visibility-only wrapper (`_pollWhenVisible`); it is now `_pollOnly`,
# which ALSO skips a tick while the previous request is still in flight. Measured the
# same day: /api/status took 4.1 s and the 5 s interval queued a second GET on the
# single-GIL server, so the browser held ~1000 pending requests. Both halves are pinned.
check("B7 status/approvals/running polls skip while hidden or still in flight",
      "_pollOnly" in SPA and "if (document.hidden || busy) return;" in SPA)
check("B8 the sessions-rail search is debounced, not reloaded per keystroke",
      "setTimeout(loadSessions, 150)" in SPA)
check("B9 the document scroll re-measure is passive and frame-coalesced",
      '{ capture: true, passive: true }' in SPA and "document.addEventListener(\"scroll\", () => _scheduleJump()" in SPA)
check("B10 heavy vendor (marked/purify) is deferred, not parser-blocking",
      'defer src="/assets/vendor/marked.min.js"' in SPA)
check("B11 no inline <script> blocks the browser at the end of <body> for vendor",
      '<script src="/assets/vendor/marked.min.js"></script>' not in SPA)
_imp = SPA[SPA.find("async function loadImprovement()"):]
_imp = _imp[:_imp.find("\nfunction", 1)] if "\nfunction" in _imp[1:] else _imp
check("B12 the ~391 KB improvement panel is not fetched while Settings is closed",
      "async function loadImprovement()" in SPA and 'if (_sw && _sw.hidden) return;' in _imp)
_check_cs = SPA[SPA.find("function closeSettings()"):]
_check_cs = _check_cs[:_check_cs.find("\n", _check_cs.find("_paintKbSessionBtn"))]
check("B13 closing Settings also reclaims the improvement nodes",
      '"impRecords"' in _check_cs and '"impLedger"' in _check_cs)
check("B14 the transcript's OWN scroll re-measure is frame-coalesced, not per event",
      # 2026-12-17: the stick verdict is now guarded on the height not shrinking (a fold
      # clamp is not a reader gesture), so the coalesced _scheduleJump() sits on its own
      # line — the per-event updateJump() must still be absent.
      "if (log.scrollHeight >= _logSh) _setStick(_nearBottom());" in SPA
      and "_logSh = log.scrollHeight;\n  _scheduleJump();" in SPA
      and "_setStick(_nearBottom()); updateJump();" not in SPA)
# 2026-12-08 (measured): firing the panel fan-out together with the history fetch made the
# single-GIL server serve BOTH slowly (approvals 1.7 s, slash 0.8 s, graph 0.7 s, against
# 40 ms idle). The fill now waits for loadHistory() to paint and runs in two waves, so the
# transcript's request is never queued behind twenty side-panel handlers.
check("B15 the switch's panel fill waits for the transcript and runs in two waves",
      "loadHistory().then(() => {" in SPA
      and "_loadSessionPanels(s.id);" in SPA
      and "_sessPanelsT2 = setTimeout(" in SPA
      and "loadSessions(); loadHistory(); loadCtx();" not in SPA)
# 2026-12-08 (measured): loadHistory awaited history -> graph -> thread-titles ONE AFTER
# ANOTHER (~40 + 43 + threads ms each). They are independent, so the switch now STARTS all
# three together and awaits them in consumption order; re-serialising costs ~80 ms a switch.
check("B16 the switch's independent fetches start together (history/graph/titles)",
      'const _pHist = api("GET", "/api/history?session="' in SPA
      and 'const _pGraph = api("GET", "/api/sessions/" + encodeURIComponent(_historySid) + "/graph")' in SPA
      and 'const _pTitles = loadThreadTitles(_historySid);' in SPA
      and 'const s = await _pHist;' in SPA
      and 'const s = await api("GET", "/api/history?session="' not in SPA)

print("\n---")
print("67117a9588a1: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
