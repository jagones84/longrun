/* Longrun service worker (JAG-390).
 *
 * Minimal on purpose: it makes the WebUI INSTALLABLE (Chrome needs a service
 * worker with a fetch handler for the rich "Install app" flow) and keeps a
 * tiny offline shell. The harness is LIVE-ONLY — /api (including the SSE
 * streams) is never intercepted or cached, so the app can never show stale
 * data or a frozen stream.
 *
 * 2026-11-01 — the cache name is a VERSION, and it must be bumped whenever the
 * shell changes shape. `install` only runs once per worker body, so an unchanged
 * name kept the "/" copy captured at install time alive forever: the phone PWA
 * opened offline (Tailscale not up yet) fell back to that copy and rendered a
 * MONTHS-OLD shell — new sections missing, controls in the old places — while
 * /api/diagnostics answered 200 from the same page. A recovery reload fixed it,
 * which is exactly what a version bump makes unnecessary.
 * 2026-11-03 (RH-20) — bumped to v4: the Subagents draft control and the landscape
 * rail changed the shell's shape, and an unchanged name would have kept a phone PWA
 * on the v3 copy captured at its own install. (This began the hand-bump rule that
 * the 2026-11-24 entry below replaces: it was forgotten between shell changes.)
 * 2026-11-16 — bumped to v5, measured on the tablet over Tailscale: its installed
 * PWA still held the 2026-11-09 "/" copy (1,052,587 B vs 1,203,162 B served) while
 * a week of shell changes shipped. A failed launch (Tailscale not up yet) therefore
 * rendered a week-old shell, and every failed script/style was answered with that
 * HTML — "not working PWA". The cache name is the ONLY thing that retires an old
 * copy for an already-installed app.
 * 2026-11-16 — bumped to v6: the Tools page gained its search field and the Rules
 * row moved the ✨ onto the path row, so the "/" shell changed shape again.
 * 2026-11-17 — bumped to v7 (JAG-933): the chat header gained the session-file
 * copy button, so the shell changed shape again.
 * 2026-11-17 — bumped to v8 (JAG-934): the phone transcript gutter changed, so the
 * "/" shell changed shape again.
 * 2026-11-17 — bumped to v9 (JAG-935/936): the composer doc bar closes on a
 * rejected document and the sessions rail head wraps instead of clipping.
 * 2026-11-23 — bumped to v10: 2026-11-21 shipped the compact status strip, the
 * themed selects, the Rules/Skills editors and the session-queue changes, but
 * the cache name stayed at v9, so an installed phone PWA could still render the
 * 2026-11-17 shell whenever the tailnet was not up yet.
 * 2026-11-24 — bumped to v11: the Rules panel now lists every loaded rules folder
 * (and each row names its own folder) instead of one wrong path, so the shell changed.
 * 2026-11-24 — bumped to v12: the active session's live context meter no longer
 * overwrites its per-session snapshot in the LH rail; all rail rows stay stable
 * across focus changes.
 * 2026-11-24 — bumped to v13: the Rules panel lists the GLOBAL files too (harness
 * `AGENTS.md` + optional `Global_rules.md`), so the shell changed shape.
 * 2026-11-24 — bumped to v14: a `/` command is pinned to the session it was typed in
 * (never the one selected afterwards), and a trailing space no longer turns it into
 * prose for the model.
 * 2026-11-24 — bumped to v15: `/reset` now resets the chat it is typed in (the same
 * session id, the harness's own `sessions.reset`), and the fresh-chat verb is `/new`.
 * 2026-11-24 — bumped to v16: `/restart` waits for the service to come back and
 * reloads the page (it called a `feedReconnect()` that does not exist), and a
 * message / `/goal` runs in the chat it was typed in.
 * 2026-11-24 — THE HAND-BUMP IS GONE (v3 … v16 were each bumped only AFTER a
 * phone had already painted an old shell). `SHELL_VERSION` is a placeholder the
 * server replaces, when it serves this file, with a hash of the SERVED build —
 * the SAME fingerprint `/api/build` returns. Any shell change therefore changes
 * this worker's BODY and the cache NAME, `install` re-runs, `activate` deletes
 * the old cache, and the installed app retires its stale "/" copy by itself.
 * Nothing here needs a human version bump anymore; do not reintroduce one.
 */
const SHELL_VERSION = "__SHELL_VERSION__";
// Served: the hex the server injected. Raw file (a plain static server): a
// constant, which is exactly the old behaviour — never a crash.
const CACHE = "longrun-shell-" + (/^[0-9a-f]{8,}$/.test(SHELL_VERSION) ? SHELL_VERSION : "static");
const SHELL = ["/", "/orbit",
               // Cache-bust (2026-12-13): the served index.html links the stylesheets with
               // `?v=<build>`, so the precached copy carries the SAME query — otherwise the
               // offline fallback keyed on the plain URL never matched the requested one and
               // the page lost its CSS offline. `__SHELL_VERSION__` is server-filled, like
               // the cache name above.
               "/assets/app.css?v=__SHELL_VERSION__",
               "/assets/app/01-core.js", "/assets/app/02-chat-todos.js",
               "/assets/app/03-pwa.js", "/assets/app/04-toolcards.js",
               "/assets/app/05-transcript.js", "/assets/app/06-composer.js",
               "/assets/app/07-voice.js", "/assets/app/08-slash-send.js",
               "/assets/app/09-sessions.js", "/assets/app/10-session-actions.js",
               "/assets/app/11-context-costs.js", "/assets/app/12-settings.js",
               "/assets/app/13-plan-goal.js", "/assets/app/14-models-approvals.js",
               "/assets/app/15-feed.js", "/assets/app/16-tools-panels.js",
               "/assets/app/17-settings-window.js", "/assets/app/18-inspector.js",
               "/assets/app/19-knowledge-docs.js", "/assets/app/20-git.js",
               "/assets/app/21-diff-markdown.js", "/assets/app/22-terminal-memory.js",
               "/assets/app/23-layout-boot.js",
               "/assets/app/24-graph3d.js",
               "/assets/dragsort.js",
               // M4: the orbit deck is modular now — cache its assets so the
               // installed app keeps the same offline parity "/orbit" had when
               // the page was a single inline file.
               "/assets/orbit/orbit.css", "/assets/orbit/01-api.js",
               "/assets/orbit/02-popovers.js", "/assets/orbit/03-agents.js",
               "/assets/orbit/04-org.js", "/assets/orbit/05-constellation.js",
               "/assets/orbit/06-jobs.js", "/assets/orbit/07-routines.js",
               "/assets/orbit/08-feed.js", "/assets/orbit/09-app.js",
               "/assets/icon-192.png",
               "/assets/icon-512.png", "/assets/apple-touch-icon.png",
               "/assets/icon-maskable-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(
    // `cache: "reload"` — the install must store what the server serves NOW, not
    // a heuristically fresh HTTP copy from before the deploy.
    caches.open(CACHE).then((c) => Promise.all(
      SHELL.map((u) => c.add(new Request(u, { cache: "reload" })))
    )).catch(() => {})
  );
});

self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)));
  })());
});

// 2026-12-13 (operator, phone + tablet: "the app looks old ... is it an old cache?"):
// the worker still never self-activates — the live-page guarantee is unchanged — but
// the PAGE may ask it to, and only when it is safe (no turn in flight). Without this a
// new worker sat in `waiting` forever whenever the installed app was only BACKGROUNDED
// (the old client never closes on Android), and the app kept painting the previous
// shell. Measured live on the phone: waiting:true, caches {longrun-shell-304b5e2771a3
// (old, serving the page), longrun-shell-a0d45e296e7a (new)}. See 03-pwa.js `_healWaiting`.
self.addEventListener("message", (e) => {
  if (e.data && e.data.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  let url;
  try { url = new URL(req.url); } catch (_) { return; }
  // Never touch non-GET, cross-origin, the API (SSE/data must be live), or the
  // worker itself: those go straight to the network, unintercepted.
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname === "/sw.js") return;
  // Network-first for the shell; fall back to the cached copy when offline.
  e.respondWith((async () => {
    try {
      // 2026-12-26 (freeze incident): the network fetch is BOUNDED. A server
      // that accepts the connection and then stalls (single-GIL saturation, a
      // restart window) left this await pending forever, and with it the
      // document navigation itself — an already-installed client sat on a
      // "loading" page that never painted and never errored, while the data
      // sat intact on disk. The abort lands in the same catch as a network
      // failure, so a stall degrades to the cached shell like being offline.
      const _ctl = new AbortController();
      const _timer = setTimeout(() => _ctl.abort(), 10000);
      let res;
      try {
        res = await fetch(req, { signal: _ctl.signal });
      } finally {
        clearTimeout(_timer);
      }
      if (res && res.ok && (url.pathname === "/" || url.pathname === "/index.html"
                            || url.pathname === "/orbit")) {
        const c = await caches.open(CACHE);
        // `waitUntil` owns the write: a detached `c.put` is aborted when the
        // worker is stopped right after the response, so the cached copy can stay
        // frozen at an older deploy even though every launch was live (measured:
        // a week). Keeping the event alive is what makes the copy follow the shell.
        e.waitUntil(c.put(url.pathname, res.clone()).catch(() => {}));
      }
      return res;
    } catch (_) {
      const hit = await caches.match(req);
      if (hit) return hit;
      // ONLY a navigation may fall back to the cached shell. Answering a failed
      // script/style with that HTML made the browser refuse it as `text/html`
      // (MIME) and left the app half-booted; a real network error is honest and
      // lets the page be retried.
      if (req.mode === "navigate") return (await caches.match("/")) || Response.error();
      return Response.error();
    }
  })());
});
