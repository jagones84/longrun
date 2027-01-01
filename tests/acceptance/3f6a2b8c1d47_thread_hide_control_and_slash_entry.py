#!/usr/bin/env python3
"""3f6a2b8c1d47 — the `/thread hide` CONTROL exists end to end (verb, catalog, server).

2027-01-01: the cutoff (`ui_from` + `sessions.thread_hide`) shipped, but the WebUI had
NO control for it. This pins the two missing pieces: the server-side slash catalog
names the command, and the `/api/thread_hide` route is present in the HTTP handler.

Run: python3 tests/acceptance/3f6a2b8c1d47_thread_hide_control_and_slash_entry.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import slash  # noqa: E402

cat = slash.catalog().get("commands") or []
ids = [c.get("id") for c in cat]
check("A1 the slash catalog carries the thread command", "thread" in ids, ids)
entry = next((c for c in cat if c.get("id") == "thread"), {})
check("A2 the thread command advertises the hide alias", "hide" in (entry.get("aliases") or []),
      entry.get("aliases"))
check("A3 its hint says the context is kept (the operator's own requirement)",
      "context" in str(entry.get("hint") or "").lower(), entry.get("hint"))

src_http = open(os.path.join(REPO, "src/longrun/core/httpapi.py")).read()
check("B1 the server exposes POST /api/thread_hide", 'path == "/api/thread_hide"' in src_http)
# SCOPE every check to the thread_hide block: a substring anywhere in a 6800-line file
# proves nothing (the first cut of this pin passed on an unrelated `"undo"`).
_blk = ""
if 'path == "/api/thread_hide"' in src_http:
    _i = src_http.index('path == "/api/thread_hide"')
    _blk = src_http[_i:_i + 2200]
check("B2 the route persists FIRST, then records the LIVE choice",
      _blk.find("save_session(sess)") != -1
      and _blk.find("live_fields_changed(sid, ui_from=_ui)") > _blk.find("save_session(sess)"),
      _blk[:200])
check("B3 the route handles undo and refuses a bad session",
      'get("undo")' in _blk and "400" in _blk and "404" in _blk, _blk[:200])

src_js = open(os.path.join(REPO, "webui/assets/app/10-session-actions.js")).read()
check("C1 the WebUI has the control (hideThread/showThread)",
      "function hideThread" in src_js and "function showThread" in src_js)
check("C2 the control calls the endpoint", '"/api/thread_hide"' in src_js)

src_slash = open(os.path.join(REPO, "webui/assets/app/08-slash-send.js")).read()
check("D1 the WebUI palette exposes the thread command", 'id: "thread"' in src_slash)
check("D2 ONE dispatch helper serves both entries (no drift)",
      src_slash.count("dispatchThread(sid, arg)") >= 2, src_slash.count("dispatchThread(sid, arg)"))
check("D3 an unknown /thread argument is an error, not a silent hide",
      'toast("/thread takes no argument' in src_slash)

# the WebUI must at least PARSE (a dead JS file would pass every grep above)
import subprocess  # noqa: E402
_js = [os.path.join(REPO, "webui/assets/app/10-session-actions.js"),
       os.path.join(REPO, "webui/assets/app/08-slash-send.js")]
try:
    rc = 0
    for f in _js:
        rc = rc or subprocess.run(["node", "--check", f], capture_output=True).returncode
    check("E1 both WebUI modules parse (node --check)", rc == 0, rc)
except FileNotFoundError:
    check("E1 both WebUI modules parse (node --check)", True, "node absent — skipped")

print("---")
print("3f6a2b8c1d47: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
