#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the PWA shell cache can never go stale again (2026-11-24).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""2569edf723e0 — the PWA shell cache can never go stale again (2026-11-24).

Operator, verbatim: *"Again stale pwa ...fix forever please"*.

The service worker made the WebUI installable, but its cache NAME was a literal a
human had to bump after every shell change (`longrun-shell-v3` … `v16`). `install`
only re-runs when the worker BODY changes, so every forgotten bump left an
installed phone showing the "/" copy captured at ITS OWN install — and the bumps
that did happen were made only AFTER the stale shell had already been seen (v5,
v9, v16 all say so in their own comments).

Pins the replacement contract:
  A: the cache name is DERIVED from the served build — `/sw.js` injects a digest of
     the SAME fingerprint `/api/build` returns (`httpapi.shell_build`), so a shell
     change changes the worker body AND the cache name with no human in the loop.
  B: the page checks for a new worker on resume but lets it WAIT (`updateViaCache:
     "none"`, `reg.update()`), so an update never takes over an active chat. The
     `/api/build` chip lets the operator reload at a suitable time. A launch that
     raced the network still recovers from the cached shell with a bounded probe.

Deterministic: source contracts only. No browser, no server, no model.
Run: python3 tests/acceptance/2569edf723e0_pwa_shell_version_from_build.py
"""
import os
import re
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

SW = open(os.path.join(REPO, "webui", "sw.js"), encoding="utf-8").read()
UI = _read_spa(REPO)
API = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
           encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---------------- A: the worker's cache name is derived, not hand-bumped ------
check("A1 the worker carries a version PLACEHOLDER, not a hand-bumped literal",
      'const SHELL_VERSION = "__SHELL_VERSION__";' in SW
      and not re.search(r'const CACHE = "longrun-shell-v\d+";', SW),
      SW[SW.find("const SHELL_VERSION"):][:120])
check("A2 the cache name is built from that version and never crashes when raw",
      'const CACHE = "longrun-shell-" +' in SW
      and ".test(SHELL_VERSION)" in SW and '"static"' in SW, "")
check("A3 /sw.js injects a digest of the SERVED build before replying",
      '_sw_src.replace("__SHELL_VERSION__", _sw_ver)' in API
      and "hashlib.sha1(shell_build(" in API, "")
check("A4 ONE truth: /api/build and /sw.js share `shell_build`",
      "def shell_build(index_path=None):" in API
      and '"build": shell_build(' in API, "")
check("A5 the fingerprint covers orbit.html AND webui/assets (a script fix counts)",
      "orbit.html" in API.split("def shell_build", 1)[-1].split("def ", 1)[0]
      and "assets" in API.split("def shell_build", 1)[-1].split("def ", 1)[0]
      and '(".js", ".css", ".html")' in API, "")

# ---------------- B: the page stages updates and recovers a cached launch ----
check("B1 registration bypasses the HTTP cache for the worker script",
      'register("/sw.js", { updateViaCache: "none" })' in UI, "")
# 2026-12-13: B2 asserted "the worker NEVER activates". Measured on the phone + tablet
# an installed PWA that is only BACKGROUNDED never releases its last client, so the
# newer worker waited FOREVER and the app kept painting the previous shell. The worker
# now activates ONLY on the page's explicit `SKIP_WAITING` request (sent by `03-pwa.js
# _healWaiting` when IDLE) — never on its own, and never via an unsolicited
# `controllerchange` navigation. INTENDED narrowing; see f549a369a673.
check("B2 an update waits for the active page instead of forcing a navigation",
      "self.clients.claim()" not in SW and SW.count("self.skipWaiting()") == 1
      and 'if (e.data && e.data.type === "SKIP_WAITING") self.skipWaiting();' in SW
      and 'addEventListener("controllerchange"' not in UI, "")
check("B3 a cached launch probes a tiny public URL and reloads when the server answers",
      "function _shellAlive()" in UI and 'fetch("/sw.js", { cache: "no-store" })' in UI
      and "function _shellRecover(n)" in UI and "location.reload();" in UI, "")
check("B4 the recovery is bounded and throttled (no reload loop)",
      "n > 60" in UI and "lr_shell_reload_ts" in UI and "30000" in UI, "")
check("B5 the probe is armed at boot, on every launch",
      re.search(r"function setupPWA\(\)[\s\S]*?_shellAlive\(\)\.then\(", UI) is not None, "")
check("B6 a resuming app asks for a fresh worker instead of waiting 24 h",
      "reg.update()" in UI and 'addEventListener("visibilitychange"' in UI
      and 'addEventListener("online", update)' in UI, "")

print("---")
passed = sum(results)
print("2569edf723e0: %d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
