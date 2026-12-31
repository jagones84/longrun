#!/usr/bin/env python3
"""4bd039ef450d — diagnostics badge re-runs after a restart so it cannot keep a stale count

WHY (measured live 2026-12-13): the operator saw the top-bar "1 issue" badge as
ALWAYS on, and said it "disappears with diag run" but "remains one issue flag"
even when the run is otherwise clean. Root cause: the badge is a SNAPSHOT — it is
written ONLY by `renderDiagnostics` (driven by `loadDiagnostics`), and nothing
re-ran `/api/diagnostics` after the service was restarted. So the freshness
warning ("The running service is older than the code on disk", `service.stale`)
that was true BEFORE the restart kept lighting the badge AFTER it, until the
operator opened Settings ▸ Diagnostics (`openSettingsCategory("diagnostics")`
calls `runHealthChecks`) or reloaded the page.

The fix: the badge must follow the RUNNING build. `_startBuildWatch` (already
polls `/api/build`) re-runs the diagnostics when the served identity CHANGES
(the shell fingerprint OR the process `started_at` — a restart that changed ONLY
Python under `src/…` keeps the fingerprint identical, so the process identity is
required), the feed RE-open (a restart drops and reconnects it) does too, and so
does the tab regaining focus. All go through the shared debounced
`scheduleDiagnosticsRefresh`, so a burst cannot flood the endpoint.

Contract pinned here (source lock — the WebUI is static ES modules, no DOM here):
  A) `renderDiagnostics` is the ONE writer of the badge (so any refresh path is
     the only way it changes);
  B) the boot fan-out still loads diagnostics once (so A is reachable);
  C) `_startBuildWatch` refreshes diagnostics on a changed served identity — the
     SHELL fingerprint OR the process `started_at` — reassigns its seen marker
     (so the poll cannot re-fire forever) and still reveals the reload chip ONLY
     when the shell itself changed;
  D) `connectFeed` installs an `open` handler that refreshes on RE-open only
     (never on the first open — the boot fan-out already covers it);
  E) a focus/visibility hook exists and is installed from `connectFeed`;
  F) `scheduleDiagnosticsRefresh` is imported in `15-feed.js`;
  G) the changed script is syntactically valid (`node --check`, when node exists).

Deterministic: no model, no server, no network. Run:
  python3 tests/acceptance/4bd039ef450d_diagnostics_badge_re_runs_after_a_restart_so_it_cannot_keep_a_stale_count.py
"""
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FEED = os.path.join(REPO, "webui", "assets", "app", "15-feed.js")
SETTINGS = os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js")
BOOT = os.path.join(REPO, "webui", "assets", "app", "23-layout-boot.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


feed = _read(FEED)
settings = _read(SETTINGS)
boot = _read(BOOT)

# ---- A) ONE writer of the badge: the refresh path is the only way it changes --
check("A the badge is written ONLY by renderDiagnostics (settings window)",
      'settingsDiagBadge' in settings and 'settingsDiagBadge' not in feed
      and 'settingsDiagBadge' not in boot)
check("A2 renderDiagnostics hides the badge when the issue list is empty",
      # 2027-01-01 (mandate D): the badge counts the ENTRIES of the payload's own
      # `issues` list — never a sum of the severity counters (`summary.actionable`),
      # which could read "2 issues" over a one-entry list.
      'badge.hidden = issueCount <= 0;' in settings
      and 'const issueCount = issues.length;' in settings
      and 'const actionable = ' not in settings)

# ---- B) the boot fan-out still loads diagnostics once -----------------------
check("B boot loads diagnostics (the initial snapshot exists)",
      'loadDiagnostics();' in boot)

# ---- C) a changed served identity re-runs diagnostics ----------------------
check("C the build watch refreshes diagnostics (on a changed identity AND every tick)",
      # 2026-12-26: the guard became `if (_seen !== seen) { … }` and the refresh
      # moved AFTER it, so an UNCHANGED tick refreshes too (a diagnostics state
      # that clears with no build/feed/focus signal must still clear the badge).
      'if (_seen !== seen) {' in feed and 'scheduleDiagnosticsRefresh();' in feed)
check("C2 the reload chip is revealed ONLY when the SHELL itself changed",
      'b !== _seenBuild && _bc) _bc.hidden = false;' in feed)
check("C3 the watch also sees a restart that changed ONLY Python (`started_at`)",
      'd.started_at' in feed and '"|"' in feed)
check("C4 the seen marker is REASSIGNED so the poll cannot re-fire forever",
      '_seen = seen;' in feed and '_seenBuild = b;' in feed)

# ---- D) the feed RE-open refreshes; the first open does not -----------------
check("D connectFeed registers an `open` handler",
      'es.addEventListener("open"' in feed)
check("D2 the refresh is gated on `_feedOpenedOnce` (re-open only)",
      'if (_feedOpenedOnce) scheduleDiagnosticsRefresh();' in feed
      and '_feedOpenedOnce = true;' in feed
      and 'let _feedOpenedOnce = false;' in feed)

# ---- E) focus / visibility hook, installed from connectFeed -----------------
check("E a focus/visibility re-check exists",
      'visibilitychange' in feed and 'window.addEventListener("focus"' in feed)
check("E2 the hook is installed (not dead code)",
      '_installDiagOnFocus()' in feed and 'function _installDiagOnFocus(' in feed)

# ---- F) the shared debounced refresher is imported --------------------------
check("F scheduleDiagnosticsRefresh is imported in 15-feed.js",
      'scheduleDiagnosticsRefresh' in feed and
      "from './17-settings-window.js'" in feed)

# ---- G) syntax gate on the changed script ----------------------------------
node = shutil.which("node")
if node:
    proc = subprocess.run([node, "--check", FEED], capture_output=True, text=True)
    check("G node --check passes on the changed script",
          proc.returncode == 0, proc.stderr.strip()[:400])
else:
    print("SKIP G node not on PATH — syntax gate not run")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
