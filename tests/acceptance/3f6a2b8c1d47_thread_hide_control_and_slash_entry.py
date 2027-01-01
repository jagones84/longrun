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
check("B2 the route records the LIVE choice (so a running turn cannot revert it)",
      "live_fields_changed(sid, ui_from=_ui)" in src_http)
check("B3 the route supports undo", '"undo"' in src_http)

src_js = open(os.path.join(REPO, "webui/assets/app/10-session-actions.js")).read()
check("C1 the WebUI has the control (hideThread/showThread)",
      "function hideThread" in src_js and "function showThread" in src_js)
check("C2 the control calls the endpoint", '"/api/thread_hide"' in src_js)

src_slash = open(os.path.join(REPO, "webui/assets/app/08-slash-send.js")).read()
check("D1 the WebUI palette exposes the thread command", 'id: "thread"' in src_slash)
check("D2 the palette dispatches `/thread show` to showThread",
      "showThread(sid)" in src_slash)

print("---")
print("3f6a2b8c1d47: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
