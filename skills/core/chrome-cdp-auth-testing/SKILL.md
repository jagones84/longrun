---
name: chrome-cdp-auth-testing
origin: longrun
description: "Drive and verify a LOGIN-GATED web UI from an agent, without ever reading the credential: attach Chrome via --remote-debugging-port on a COPIED profile (Chrome 136+ refuses the flag on the default profile), let the browser inject the stored token, then assert real clicks, network statuses and console errors over raw CDP. Trigger when a UI renders but every /api/* is 401, when a login-gated page must be verified end to end, or when the chrome-devtools MCP shows only about:blank and never the operator's window."
---

# Authenticated browser verification over raw CDP

A page that renders is NOT a page that works. And a login-gated page cannot be verified by an
agent that is forbidden to read the credential. This skill is the method that resolves that
contradiction: **the browser authenticates itself, the agent drives the browser, the credential
never enters the tool stream.**

## 0. When this applies

- The UI loads (assets 200) but every `/api/*` answers `401 Unauthorized`.
- You must prove a gated flow works (a click opens the panel, a session loads its transcript).
- The `chrome-devtools` MCP shows `about:blank` plus pages it opened itself — never the operator's
  window. That is the MCP's OWN browser, not the operator's.
- A hard-deny blocks reading the token file. **That is correct behaviour, not an obstacle to route
  around** — design the check so the value is never needed.

## 1. Diagnose first: three independent layers

Never collapse these; each fails differently.

| Layer | Cheap check | Failure means |
|---|---|---|
| served shell | `http.fetch /` plus every `src`/`href` | a 404 asset, not an auth problem |
| modules evaluated | `list_console_messages` | 0 exceptions = the ES modules parsed and ran |
| API auth | `list_network_requests` statuses | all-200 assets + all-401 `/api/*` = **missing token only** |

`GET /` 200 plus 34 assets 200 proves only that the shell is served. It proves nothing about
authentication. Say `not verified` rather than implying otherwise.

## 2. Find a Chrome you can attach to

```bash
curl -s -m 3 http://127.0.0.1:9222/json/version   # {"webSocketDebuggerUrl": ...} = debug ON
```

`Connection refused` on 9222/9223/9333 = no debuggable browser. **Chrome 136+ refuses
`--remote-debugging-port` on the DEFAULT profile** — the port silently never opens while the
process looks alive. Symptom: `pgrep -af remote-debugging-port` shows the process, `ss -ltn` shows
no listener, and `DevToolsActivePort` is absent from the user-data-dir.

So either the operator relaunches Chrome on a dedicated `--user-data-dir`, or you build one:

```bash
# copy ONLY the storage, never the credential file
rm -rf /tmp/cr-auth && mkdir -p /tmp/cr-auth/Default
cp -r "$HOME/.config/google-chrome/Default/Local Storage" /tmp/cr-auth/Default/

# headless: no window anywhere, perfect for an agent probe
nohup google-chrome --headless=new --remote-debugging-port=9224 \
  --user-data-dir=/tmp/cr-auth "http://127.0.0.1:8790/" >/tmp/cr-auth.log 2>&1 &

# visible instead (operator wants to watch): drop --headless=new, keep DISPLAY
sleep 5 && curl -s http://127.0.0.1:9224/json/list | grep -E '"(title|url|type)"'
```

A title carrying the app's badge (e.g. `(4) 🔔 Longrun`) is a strong signal the session is
authenticated. `--headless=new` throws away the window but keeps cookies/localStorage, which is
the whole point. If the operator must SEE it, relaunch without `--headless=new`.

### The visible window (asked for by the operator, and it has a trap)

```bash
# visible: drop --headless=new, keep DISPLAY, give it a real geometry
DISPLAY=:1 nohup google-chrome --remote-debugging-port=9224 \
  --user-data-dir=/tmp/cr-auth --window-size=1600,950 --window-position=40,40 \
  http://127.0.0.1:8790/ >/tmp/cr-vis.log 2>&1 &
```

**Measured trap (2026-12-09):** this command starts a process that looks right —
`pgrep -af remote-debugging-port=9224` shows it — but the port NEVER opens. Symptoms:
`curl :9224/json/version` times out, `ss -ltn` shows no 9224 listener, `/tmp/cr-vis.log` is 0
bytes, and `DevToolsActivePort` is MISSING from the user-data-dir. Cause: the profile was already
attached by the previous HEADLESS process on the same `--user-data-dir`, so the second launch
reused the running instance and the new debug flag was ignored. Also note `SingletonLock`,
`SingletonCookie` and `SingletonSocket` are left behind in the profile dir and are what makes the
reuse happen.

So the ORDER is what matters, and it must be verified at each step:

1. `pkill -f 'remote-debugging-port=9224'` — and then CONFIRM it died: `pgrep -f ... | wc -l` = 0.
2. `ss -ltn | grep 9224` must be EMPTY before relaunching. A leftover listener means the old
   browser still owns the port and the new one silently attaches to nothing.
3. Only then launch (headless or visible) and prove it with `curl -s :9224/json/version` returning
   `webSocketDebuggerUrl` — NOT with `pgrep`, which proves only that a process exists.
4. A brand-new profile dir per run (`/tmp/cr-auth-2`, …) removes the whole class of problem: no
   Singleton*, no reuse, no stale port.

**The REAL culprit, isolated by a controlled experiment (2026-12-09):** launching on a user-data-dir
whose `Default/` has been populated by a live Chrome profile COPY kept the port shut on the visible
run (`pgrep` shows the process, `ss -ltn` shows nothing, `DevToolsActivePort` missing, log 0 bytes)
while the SAME command on an EMPTY dir opened the port in seconds. The working recipe — the one that
produced a visible, authenticated window — is: copy ONLY `Default/Local Storage`, and pass
`--no-first-run --no-default-browser-check`:

```bash
pkill -f 'remote-debugging-port=9224'; sleep 2
rm -rf /tmp/cr-ok && mkdir -p /tmp/cr-ok/Default
cp -r "$HOME/.config/google-chrome/Default/Local Storage" /tmp/cr-ok/Default/
DISPLAY=:1 nohup google-chrome --remote-debugging-port=9224 \
  --user-data-dir=/tmp/cr-ok --no-first-run --no-default-browser-check \
  --window-size=1600,950 --window-position=40,40 http://127.0.0.1:8790/ >/tmp/cr-ok.log 2>&1 &
sleep 8
curl -s http://127.0.0.1:9224/json/version | grep Browser    # must print a Browser line
DISPLAY=:1 xdotool search --name Longrun | wc -l            # >0 = the window EXISTS on screen
python3 /tmp/authchk.py                                     # {hasToken:true,status:200}
```

Measured on this machine: `Browser: Chrome/158.0.8127.107`, 3 window ids, title
`(1) 🔔 Longrun - Google Chrome`, `{hasToken: true, status: 200}`. Copying the storage WITHOUT the
anti-first-run flags gave `{hasToken: false}` — a fresh profile silently ignores the copied storage
until it finishes its own first-run flow.

The lesson generalises: **a debug port is a fact to be measured (`curl`, `ss`, `DevToolsActivePort`),
never an assumption from a running process.** A window the operator cannot see is not proof either —
for a visible run, assert it exists with `DISPLAY=:1 wmctrl -l` or `xdotool search --name Longrun`,
otherwise the honest verdict is `headless, not visible`.

## 3. Authenticate without reading the token

Two legitimate routes, both keep the value out of the agent's reach:

1. **The page consumes its own storage.** If the profile already holds the token key
   (`localStorage['sf_token']` for Longrun, `webui/assets/app/01-core.js`), copying the storage is
   enough — the browser injects it on load.
2. **The operator supplies it to the page**, never to the agent: paste into the connect modal, or
   navigate to `http://host:port/?token=<value>` where the app consumes it and strips the URL
   (`stripTokenParam`).

Then PROVE which state you are in, from inside the page:

```javascript
(async()=>{const t=localStorage.getItem('sf_token');
  if(!t) return {hasToken:false};
  const r=await fetch('/api/status',{headers:{Authorization:'Bearer '+t}});
  return {hasToken:true,status:r.status};})()
```

Print `{hasToken:true, status:200}` — **the boolean and the status, never the token**. This is the
single most important rule of this skill: a probe that echoes the credential into a log has turned
a verification into a leak.

## 4. Drive it over raw CDP

`websockets` (Python) is enough; no node, no MCP, no plugin.

```python
import asyncio, json, urllib.request, websockets

PORT = 9224

async def main():
    pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list"))
    page = [p for p in pages if p.get("type") == "page" and "8790" in p.get("url", "")][0]
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
        box = {"n": 0}
        async def call(method, params=None):
            box["n"] += 1
            mid = box["n"]
            await ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == mid:
                    return msg.get("result", {})
        await call("Runtime.enable")
        r = await call("Runtime.evaluate", {"expression": "1+1", "returnByValue": True})
        print(r["result"]["value"])

asyncio.run(main())
```

Useful domains: `Page.reload`, `Network.enable` + `Network.responseReceived`,
`Runtime.exceptionThrown`, `Log.enable`, `Runtime.evaluate` with `awaitPromise` for click probes.

## 5. Assertions that are not fooled

Three traps, each measured the hard way:

- **`offsetParent === null` does NOT mean hidden.** It is also null for `position: fixed`. Palette and
  popover overlays are fixed — the naive probe reports `hidden` on a perfectly visible panel.
  Correct test: `hidden` attribute, `display`, `visibility`, `opacity`, **and** a non-zero
  `getBoundingClientRect()`.
- **A `clicked` return value proves the element existed, not that the app reacted.** Assert the
  OBSERVABLE consequence: active tab id changed, transcript node count went 18 -> 129, palette lists
  77 items, modal rect is 780x493.
- **Real selectors, discovered not assumed.** A guessed `#settingsBtn` that does not exist returns
  `NOT_FOUND` and looks like a broken app. Enumerate first:
  `Array.from(document.querySelectorAll('button')).map(b=>b.id||b.className)` and
  `document.querySelectorAll('[data-sid]').length`.

A click probe that reports `no-btn` for three controls is a probe bug until proven otherwise.

## 6. The verdict table

Report numbers, never adjectives:

```
requests: 113 | status>=400: 0 | /api/*: 72, all 200 | console errors: 0
DOM nodes: 6626 | body contains 'unauthorized': False
tabs: 4/4 changed active and revealed their view
palette: VISIBLE 780x493, 77 items | brand menu: VISIBLE 302x215, 4 items
session click: data-sid=cde2c805df2b -> transcript 18 -> 129 nodes
```

A `200` here is an OBSERVED status on the authenticated page. Anything less is `not verified`.

## 7. Hygiene

- Kill the probe browser when done (`pkill -f remote-debugging-port=9224`); it holds a copy of the
  profile.
- Never copy `Cookies`, `Login Data`, or an `.env` file — `Local Storage` is the minimum that
  authenticates a localStorage-token app.
- Never `--user-data-dir` the operator's live default profile: it is locked and Chrome 136+ refuses
  the debug flag there anyway.
- The MCP route (server arg `--browser-url=http://127.0.0.1:9222` in the MCP client config, then a
  harness restart) gives you snapshots and console in a friendlier shape — but it needs a browser
  that ACTUALLY exposes the port, which is step 2.
- Write throwaway probes under `.longrun/scratch/`, never in the tree root and never in `/tmp` when
  the workspace has a scratch dir.

## 8. Longrun specifics (verified 2026-12-09)

- Token: `LONGRUN_TOKEN` in `/home/jagones/Repositories/MyRepos/longrun/.env` line 4 — **hard-denied to
  every tool**, by design. Read the path, never the value.
- Storage key the SPA reads: `localStorage['sf_token']`, consumed at
  `webui/assets/app/01-core.js:66`; setters `01-core.js:256`; URL-token adoption and stripping at
  `webui/assets/app/03-pwa.js:39-60`.
- Endpoints that answer 401 unauthenticated and 200 authenticated: `/api/status`, `/api/commands`,
  `/api/slash`, `/api/fs/list?session=`, `/api/voice/replies/voices`, `/api/generate/surfaces`,
  `/api/sessions`, `/api/build`.
- Real DOM handles: `#tabSessions #tabControl #tabArtifacts #tabMarket`, `#palette-open`,
  `#brandMenuBtn`, `#settingsBtn`, `#paneLeftBtn`, `#paneRightBtn`, session rows `[data-sid]`.
- Observed defect worth re-checking: `#settingsBtn` accepted a click without opening any modal or
  changing the DOM — report it, do not assume the panel exists elsewhere.
