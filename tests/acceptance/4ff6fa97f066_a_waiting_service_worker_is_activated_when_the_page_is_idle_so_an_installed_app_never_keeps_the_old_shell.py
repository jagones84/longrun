#!/usr/bin/env python3
"""4ff6fa97f066 — a waiting service worker is activated when the page is idle so an installed app never keeps the old shell

WHY: operator, from an installed phone/tablet PWA — *"the app looks old ... is it an
old cache?"*. Measured live on the phone over adb + Chrome CDP:
    waiting:  true
    caches:   longrun-shell-304b5e2771a3   (old, serving the page)
              longrun-shell-a0d45e296e7a   (new, downloaded, never activated)
The server build was CURRENT. An installed PWA that is only BACKGROUNDED never
releases its last client, so the newer worker sat in `waiting` forever and the app
kept painting the PREVIOUS shell. Fix: the page asks the waiting worker to activate
ONLY when no turn is in flight, then reloads once. The worker still never activates
on its own (pin f549a369a673), so a streaming chat is never torn down.

Deterministic: source contracts only. No browser, no server, no model.
Run: python3 tests/acceptance/4ff6fa97f066_a_waiting_service_worker_is_activated_when_the_page_is_idle_so_an_installed_app_never_keeps_the_old_shell.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SW = read("webui", "sw.js")
PWA = read("webui", "assets", "app", "03-pwa.js")

# The page half: heal a waiting worker when safe.
check("the page defines the idle-gated activation (_healWaiting)",
      "function _healWaiting(reg)" in PWA)
check("it acts ONLY on a WAITING worker and only while the page is visible",
      "if (!reg || !reg.waiting || document.hidden) return;" in PWA)
check("it refuses while ANY session is running (never blanks a live chat)",
      "_healWaiting" in PWA
      and "runningSessions || {}).some(" in PWA
      and "if (busy) return;" in PWA)
check("it is throttled to one reload / 30 s (no loop)",
      "lr_sw_heal_ts" in PWA and "< 30000" in PWA)
check("it asks the worker to activate and reloads ONCE",
      'reg.waiting.postMessage({ type: "SKIP_WAITING" })' in PWA
      and 'setTimeout(function () { location.reload(); }, 200);' in PWA)
check("it runs at boot (delayed so runningSessions is populated) and on every resume",
      "setTimeout(function () { _healWaiting(reg); }, 8000);" in PWA
      and "reg.update().then(function () { _healWaiting(reg); })" in PWA
      and 'addEventListener("visibilitychange", function () { if (!document.hidden) update(); });' in PWA)

# The worker half: it must NOT self-activate — it activates ONLY on the page's message.
check("the worker handles SKIP_WAITING and nothing else activates it",
      'if (e.data && e.data.type === "SKIP_WAITING") self.skipWaiting();' in SW)
check("the worker still never claims clients (never hijacks an open page)",
      "self.clients.claim()" not in SW)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
