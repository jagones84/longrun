#!/usr/bin/env python3
"""f549a369a673 — an installed Longrun page stays visible while a new service worker waits.

WHY: a self-evolved shell changed the worker fingerprint; skipWaiting + clients.claim
fired controllerchange and the WebUI called location.reload(), blanking the live page.
The /api/build chip already offers a deliberate reload, and server restarts can re-sync
the live modules without navigating away.

Run: python3 tests/acceptance/f549a369a673_an_installed_longrun_page_stays_visible_while_a_new_service_worker_waits.py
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
BOOT = read("webui", "assets", "app", "23-layout-boot.js")
RESTART = read("webui", "assets", "app", "14-models-approvals.js")
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the rule is found wherever the split put it (2026-12-08).
AGENT = _prompt_source.prompt_text()
EVOLVE = read("src", "longrun", "core", "evolution.py")
EVOLVE_SKILL = read("skills", "core", "gitevolve", "SKILL.md")

# 2026-12-13: the rule was "the worker NEVER activates". Measured on the phone + tablet
# the cost: an installed PWA that is only BACKGROUNDED never releases its last client,
# so the newer worker waited FOREVER and the app kept painting the previous shell
# (waiting:true, caches {longrun-shell-304b5e2771a3 serving, longrun-shell-a0d45e296e7a
# waiting}). The rule is now narrower and INTENDED: the worker activates ONLY on the
# page's explicit request (`SKIP_WAITING`), which the page sends only when idle
# (`03-pwa.js _healWaiting`). It still never activates on its own.
check("a new worker activates only on the page's request, never on its own",
      "self.clients.claim()" not in SW
      and SW.count("self.skipWaiting()") == 1
      and 'if (e.data && e.data.type === "SKIP_WAITING") self.skipWaiting();' in SW)

check("a service-worker controller change never navigates the page",
      'addEventListener("controllerchange"' not in PWA)

check("new build detection keeps its explicit reload action",
      "function _offerReload()" in BOOT
      and 't.onclick = () => location.reload();' in BOOT
      and "b !== _build0) { _build0 = b; location.reload(); }" not in BOOT)

_restart_fn = RESTART[RESTART.index("async function restartService"):RESTART.index("/* ---- approvals")]
check("an accepted service restart re-syncs the current page instead of reloading it",
      "location.reload()" not in _restart_fn
      and 'new Event("longrun:service-restarted")' in _restart_fn)

_event_start = BOOT.find('document.addEventListener("longrun:service-restarted"')
_event_end = BOOT.find("\nfunction _offerReload", _event_start)
_restart_sync = BOOT[_event_start:_event_end] if _event_start >= 0 and _event_end > _event_start else ""
_refresh_start = BOOT.find("function _refreshPageData")
_refresh_end = BOOT.find('document.addEventListener("DOMContentLoaded"', _refresh_start)
_refresh = BOOT[_refresh_start:_refresh_end] if _refresh_start >= 0 and _refresh_end > _refresh_start else ""
check("the current shell reattaches live data without clearing the transcript",
      _restart_sync and '_refreshPageData({ history: false })' in _restart_sync
      and "attachIfRunning(sessionId)" in _restart_sync
      and "connectFeed()" in _refresh
      and "loadSessions()" in _refresh
      and "if (history) loadHistory();" in _refresh)

check("Longrun's prompt says its browser tool cannot prove rendered UI",
      # 2026-12-29 (operator-ordered prompt halving): "cannot prove layout" was
      # condensed; the text-only + not-verified proof rule survives.
      "text-only" in AGENT and "not verified" in AGENT)

# 2026-12-27 (operator order): "agents shall reload the window autonomously, the
# harness tool is present" — the old "Never force `location.reload()`" line demanded a
# click-to-reload chip; the duty is INVERTED, so the pin is RE-POINTED (never revert
# the behavior): the skill now tells the agent to CALL the reload tool after a webui
# change, and still defers rendered-UI proof to Chrome DevTools.
check("the self-evolve prompt and skill preserve the live page and defer visual proof to CDP",
      "active page" in EVOLVE and "Chrome DevTools" in EVOLVE
      and "CALL `webui.reload`" in EVOLVE_SKILL
      and 'never leave the operator a "click to reload" chip' in EVOLVE_SKILL
      and "Chrome DevTools" in EVOLVE_SKILL)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
