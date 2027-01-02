/* JAG-499: an installed PWA bakes the manifest's `start_url` token into its minted
 * icon (JAG-390). Once the server token rotates, that icon writes its DEAD token back
 * into localStorage on EVERY launch, so every /api call 401s and the panels render
 * empty ("the app looks like an old version"). Never let a URL token destroy a working
 * stored token: adopt it only when it authenticates, else fall back to the stored one,
 * and drop both only when the server actually REJECTED them (an unreachable server
 * decides nothing). */

// M3: cross-module imports
import { $, TOKEN, sessionId, setSessionId, setTOKEN, _linkJobsIn, _jobNotice} from './01-core.js';
import { _activeNodeId, _activeScope, _alignChatNodeTop, _turnGroupAppend, _turnGroupAppendWithTurn, _turnGroupClose, _logAppend, _whoLink, _setActiveNodeId, _setActiveScope} from './02-chat-todos.js';
import { _historyReplaySession, _turnStart, _turnAnchor, ensureAnswer } from './04-toolcards.js';
import { copyText, toast } from './06-composer.js';
import { api, send } from './08-slash-send.js';
import { _forceExpandActive, _setForceExpandActive} from './09-sessions.js';
import { loadHistory } from './10-session-actions.js';
import { runningSessions } from './15-feed.js';
import { uiAsk } from './16-tools-panels.js';
import { esc } from './19-knowledge-docs.js';
import { PREVIEW_MARK_G, _carryPreviewRequest, _chatSearchScheduleRefresh, renderAnswerBubble } from './21-diff-markdown.js';
import { _scheduleJump } from './23-layout-boot.js';

async function tokenState(t) {
  if (!t) return "none";
  // 2026-11-14: bounded — a phone that opened the installed PWA before its network
  // (Tailscale/LAN) is up must not sit on a hanging probe before the app boots.
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 4000);
  try {
    const r = await fetch("/api/status", { headers: {"Authorization": "Bearer " + t}, signal: ctl.signal });
    if (r.ok) return "ok";
    return (r.status === 401 || r.status === 403) ? "rejected" : "unknown";
  } catch (e) { return "unreachable"; }
  finally { clearTimeout(timer); }
}
function stripTokenParam() {
  try {
    const u = new URL(location.href);
    if (!u.searchParams.has("token")) return;
    u.searchParams.delete("token");
    history.replaceState(null, "", u.pathname + (u.search || "") + u.hash);
  } catch (e) {}
}
async function ensureToken() {
  let qt = null;
  try {
    const u = new URL(location.href);
    qt = u.searchParams.get("token");
    // JAG-296: deep-link from Orbit — `?session=<sid>&node=<nid>` opens the exact
    // agent session and jumps to the exact task section (same tab). Stash the node;
    // `loadHistory` applies it once the transcript is rebuilt.
    const sq = u.searchParams.get("session");
    if (sq) { setSessionId(sq); localStorage.setItem("sf_session", sessionId); _setForceExpandActive(true); }
    window._deepNode = u.searchParams.get("node") || null;
  } catch (e) {}
  const stored = localStorage.getItem("sf_token") || TOKEN || "";
  if (qt) {
    const qstate = await tokenState(qt);
    if (qstate === "ok") {
      setTOKEN(qt); localStorage.setItem("sf_token", qt); stripTokenParam(); return TOKEN;
    }
    const storedState = stored && stored !== qt ? await tokenState(stored) : qstate;
    if (stored && stored !== qt && storedState === "ok") {
      setTOKEN(stored); stripTokenParam(); return TOKEN;
    }
    if (qstate === "rejected" && storedState === "rejected") {
      setTOKEN(""); localStorage.removeItem("sf_token"); stripTokenParam();
    } else {
      if (qstate === "rejected") stripTokenParam();
      setTOKEN(stored && storedState !== "rejected" ? stored : qt);
      return TOKEN;
    }
  }
  if (TOKEN) {
    // 2026-11-14 (operator, from mobile): a STORED token used to be trusted blindly.
    // Once the server token rotated (or the PWA was installed with an old one) every
    // /api call 401ed while the auth card sat in the sessions drawer — closed by
    // default on a phone — so the app asked NOTHING and looked empty. Ask again —
    // but never DESTROY the saved credential: a 401 can also come from the proxy in
    // front of Longrun, and a cleared token turns a transient error into a lockout.
    if (await tokenState(TOKEN) !== "rejected") return TOKEN;
    const t = await askServerToken(TOKEN);
    if (t) { setTOKEN(t); localStorage.setItem("sf_token", TOKEN); }
    return TOKEN;   // cancelled: keep the saved one; the auth card explains the state
  }
  const ok = await fetch("/api/status", { headers: authHeaders() }).then(r => r.ok).catch(() => false);
  if (ok) { await firstRunSetup(); return TOKEN; }
  setTOKEN((await askServerToken("")) || "");
  if (TOKEN) localStorage.setItem("sf_token", TOKEN);
  else localStorage.removeItem("sf_token");
  return TOKEN;
}
/* The token ask on a browser with no working credential. It is the app's OWN modal
 * (the 2026-11-07 rule: no native prompt()/confirm() — the operator reported those
 * boxes, and on an installed mobile PWA they are easy to miss entirely). The typed
 * token is probed before it is stored; a rejected one keeps the dialog open with the
 * reason, an unreachable server keeps the token (the server state decides nothing).
 * Cancelling returns null: the caller decides whether to keep what it already had. */
async function askServerToken(previous) {
  let value = String(previous || "");
  let hint = "";
  for (;;) {
    const entered = await uiAsk({
      title: "Connect to Longrun",
      hint: hint || (value
        ? "The saved token was rejected. Paste the active server token — LONGRUN_TOKEN in the server's .env."
        : "Paste the Longrun server token — LONGRUN_TOKEN in the server's .env."),
      placeholder: "server token", okLabel: "connect", secret: true, value
    });
    if (entered == null) return null;
    const t = String(entered).trim();
    if (!t) { hint = "The token cannot be empty. Paste the server token."; continue; }
    const st = await tokenState(t);
    if (st === "ok") return t;
    if (st !== "rejected") return t;
    value = t;
    hint = "The server rejected that token. Paste the active server token.";
  }
}
function _firstRunClose() {
  const b = $("firstRunBackdrop"), d = $("firstRunSetup");
  if (b) b.hidden = true;
  if (d) d.hidden = true;
}
function _firstRunOpen() {
  return new Promise(resolve => {
    const b = $("firstRunBackdrop"), d = $("firstRunSetup");
    const input = $("firstRunToken"), save = $("firstRunSave"), skip = $("firstRunSkip");
    const step1 = $("firstRunStep1"), step2 = $("firstRunStep2"), title = $("firstRunTitle");
    const later = $("firstRunLater"), keys = $("firstRunKeys");
    if (!b || !d || !input || !save || !skip) return resolve();
    if (localStorage.getItem("sf_setup_skipped") === "1") return resolve();
    b.hidden = false; d.hidden = false; input.focus();
    const finish = () => { _firstRunClose(); resolve(); };
    // 2026-12-06: a fresh install has a token but NO model, so step 1 alone leaves
    // the user on an empty screen. Step 2 names the ONE remaining act (add a
    // provider key) and jumps straight to the panel that WRITES it for them.
    const showStep2 = () => {
      if (title) title.textContent = "One more step: a model to chat with";
      if (step1) step1.hidden = true;
      if (step2) step2.hidden = false;
      if (later) later.focus();
    };
    skip.onclick = () => { localStorage.setItem("sf_setup_skipped", "1"); showStep2(); };
    if (later) later.onclick = () => finish();
    if (keys) keys.onclick = () => finish();   // data-call opens Keys ▸ itself
    save.onclick = async () => {
      const token = input.value.trim();
      const msg = $("firstRunMsg");
      if (!token) { if (msg) msg.textContent = "Choose a non-empty token."; return; }
      save.disabled = true;
      try {
        const r = await fetch("/api/setup/token", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({token})
        });
        const data = await r.json();
        if (!r.ok || !data.ok) throw new Error(data.error || "cannot save token");
        setTOKEN(token);
        localStorage.setItem("sf_token", token);
        localStorage.removeItem("sf_setup_skipped");
        showStep2();
      } catch (e) {
        if (msg) msg.textContent = String(e.message || e);
        save.disabled = false;
      }
    };
    input.onkeydown = e => {
      if (e.key === "Enter") { e.preventDefault(); save.click(); }
    };
  });
}
async function firstRunSetup() {
  if (TOKEN || localStorage.getItem("sf_setup_skipped") === "1") return;
  try {
    const r = await fetch("/api/setup/status");
    const d = await r.json();
    if (r.ok && d.first_run) await _firstRunOpen();
  } catch (e) {}
}
function authQS() { return TOKEN ? "token=" + encodeURIComponent(TOKEN) : ""; }
function authHeaders() { return TOKEN ? {"Authorization": "Bearer " + TOKEN} : {}; }

/* JAG-390: make the WebUI installable as an app. The manifest is injected (not a
 * static <link>) so its `start_url` can carry the SAME token this tab was opened
 * with — the installed icon then opens an AUTHENTICATED shell, and the HTML route
 * stays token-gated (no security change). The service worker is public. */
/* 2026-11-24: the worker's cache NAME is injected by the server from the served
 * build, so a shell change retires an installed app's "/" copy with no hand-bump.
 * The page adds the two halves a worker cannot do alone:
 *   1. check for a new worker on resume instead of waiting for the browser's next
 *      navigation/24 h check; it waits until the current page closes, so a shell
 *      update never tears down an active conversation;
 *   2. recover from a launch that raced the tailnet and painted the CACHED shell:
 *      probe a tiny public URL until the server answers, then reload once.
 *      Measured on the phone: the old shell stayed on screen after the network
 *      was already back, which is the "not working PWA" the operator kept seeing. */
function _shellAlive() {
  return fetch("/sw.js", { cache: "no-store" }).then((r) => !!r && r.ok, () => false);
}
function _shellRecover(n) {
  let last = 0;
  try { last = +sessionStorage.getItem("lr_shell_reload_ts") || 0; } catch (_) {}
  if (Date.now() - last < 30000 || n > 60) return;   // bounded, at most one reload / 30 s
  setTimeout(function () {
    _shellAlive().then(function (ok) {
      if (!ok) return _shellRecover(n + 1);
      try { sessionStorage.setItem("lr_shell_reload_ts", String(Date.now())); } catch (_) {}
      location.reload();
    });
  }, 5000);
}
function setupPWA() {
  try {
    let l = document.querySelector('link[rel="manifest"]');
    if (!l) { l = document.createElement("link"); l.rel = "manifest"; document.head.appendChild(l); }
    l.href = "/manifest.webmanifest" + (TOKEN ? ("?token=" + encodeURIComponent(TOKEN)) : "");
  } catch (e) {}
  try {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then(function (reg) {
        let last = 0;
        const update = function () {
          if (Date.now() - last < 30000) return;
          last = Date.now();
          reg.update().then(function () { _healWaiting(reg); }).catch(function () {});
        };
        addEventListener("online", update);
        document.addEventListener("visibilitychange", function () { if (!document.hidden) update(); });
        update();
        // Boot: a worker may ALREADY be waiting from a previous session. Delay so the
        // feed has populated `runningSessions` — otherwise a turn that is live on the
        // server looks idle here and the reload would blank a running chat.
        setTimeout(function () { _healWaiting(reg); }, 8000);
      }).catch(function () {});
    }
  } catch (e) {}
  // A cached launch is a launch whose network fetch failed: keep probing.
  _shellAlive().then(function (ok) { if (!ok) _shellRecover(1); });
}

/* 2026-12-13 (operator, phone + tablet: "the app looks old ... is it an old cache?").
 * An installed PWA that is only BACKGROUNDED never releases its last client, so a
 * newer worker sat in `waiting` FOREVER and the app kept painting the previous shell.
 * Measured live on the phone: `waiting: true`, caches {longrun-shell-304b5e2771a3
 * (old, serving the page), longrun-shell-a0d45e296e7a (new)} — server build current.
 * The worker never self-activates (pin f549: an update must not tear down a live
 * conversation), so the page supplies the missing half: when a newer worker is WAITING
 * and NO turn is in flight, ask it to activate (sw.js `SKIP_WAITING`) and reload ONCE.
 * Gated on idle + visible + one reload / 30 s, so a streaming chat is never blanked. */
function _healWaiting(reg) {
  if (!reg || !reg.waiting || document.hidden) return;
  let busy = false;
  try { busy = Object.keys(runningSessions || {}).some(function (k) { return runningSessions[k]; }); } catch (_) {}
  if (busy) return;
  let last = 0;
  try { last = +sessionStorage.getItem("lr_sw_heal_ts") || 0; } catch (_) {}
  if (Date.now() - last < 30000) return;
  try { sessionStorage.setItem("lr_sw_heal_ts", String(Date.now())); } catch (_) {}
  try { reg.waiting.postMessage({ type: "SKIP_WAITING" }); } catch (_) {}
  setTimeout(function () { location.reload(); }, 200);
}

/* JAG-116: never yank the reader to the bottom mid-stream — auto-scroll only when
   already at the bottom; a floating arrow returns there on demand. */
let _stick = true;
function _nearBottom() { const l = $("log"); return !l || (l.scrollHeight - l.scrollTop - l.clientHeight) < 48; }
function updateJump() {
  const b = $("jumpBtn"), l = $("log"); if (!b || !l) return;
  // 2026-12-08: ALL geometry is READ before ANY write. The old order wrote
  // `b.style.bottom` (invalidating layout) and only THEN read `scrollHeight` and the
  // dot rail's per-message rects, so every call forced a synchronous layout of the
  // whole transcript — measured 65 ms on a 12k-node chat, once per scroll frame and
  // once per history rebuild. Same numbers, read-then-write, no forced reflow.
  //
  // 2026-11-01: anchor the control ABOVE the conversation, not at a constant `bottom`.
  // `bottom:96px` on a phone landed inside the composer and on top of send/stop
  // (measured 390x844: button y 714..748 inside composer y 655..761, send 287..321) —
  // exactly what the operator saw. The log's own bottom edge is the only reference that
  // follows the composer as it grows (attachments, queue, slash menu).
  const chat = $("chat");
  const gap = chat ? chat.getBoundingClientRect().bottom - l.getBoundingClientRect().bottom : 0;
  const sh = l.scrollHeight, ch = l.clientHeight, st = l.scrollTop;
  // _nearBottom() is (sh - st - ch) < 48; reuse the numbers just read.
  const show = (sh - ch > 80) && (sh - st - ch >= 48);
  _dotRailCur();   // reads the message rects, then toggles a class (paint only)
  if (chat) b.style.bottom = Math.round((gap > 0 ? gap : 0) + 14) + "px";
  b.hidden = !show;
}
function scroll() {
  // 2026-12-08: a history REBUILD appends ~130 items SYNCHRONOUSLY, and every who()/
  // toolCard() calls scroll() -> updateJump(). updateJump() reads geometry, so that was a
  // forced synchronous layout of the still-growing transcript once PER appended item —
  // Chrome's ForcedReflow insight measured **214 ms inside updateJump during loadHistory**
  // on the 768 KB chat. During replay there is nothing to scroll to yet (stick is off and
  // loadHistory fixes the final position at its end), so defer the measure to the ONE
  // coalesced frame after the build instead of one layout per item. The live path
  // (_historyReplaySession === null) is unchanged.
  if (_historyReplaySession === sessionId) { _scheduleJump(); return; }
  /* 2026-12-14: the live path settles instead of one write. A single
     `scrollTop = scrollHeight` lands SHORT because `content-visibility: auto`
     prices off-screen groups from `contain-intrinsic-size` estimates and the
     real height only grows over the next frames (see _jumpLogToBottom: 582 px
     short on reload) — the newest text arrived while #log sat off the bottom.
     _pinLogBottom runs ONE settle chain per burst (single-flight, capped at 60
     frames + 3 quiet) and the chain's trailing updateJump is the only measure,
     so a streaming burst pays no per-item layout: the 214 ms replay path above
     never reaches here, and the MutationObserver's _scheduleJump coalesces the
     arrow/dot-rail re-measure in the meantime. */
  if (_stick) { _pinLogBottom(); return; }
  updateJump();
}
function _jumpLogToBottom(done) {
  const log = $("log"); if (!log) return;
  const behavior = log.style.scrollBehavior;
  log.style.scrollBehavior = "auto";
  // 2026-12-08: `content-visibility: auto` on the transcript groups (app.css) makes an
  // OFF-SCREEN group's height an ESTIMATE (`contain-intrinsic-size`), so ONE write lands
  // SHORT and the content then GROWS as the browser measures the groups below the viewport
  // (measured on a reload: top 3821 of a real max 4403 — 582 px above the newest message).
  // Writing to the current max always LOOKS "at the bottom" (the difference is 0 right after
  // the write), so the probe is the HEIGHT: keep pinning while `scrollHeight` still changes,
  // plus 3 quiet frames, capped at 60 (~1 s). No model of the content, no per-item work.
  // 2026-12-17 (operator: "open it again and try to scroll the thread it does not work"):
  // the chain ran up to 60 frames writing `scrollTop = scrollHeight` every pass, so a reader
  // who scrolled away during the settle was dragged back (measured in Chrome: pin re-writing
  // 1481 four frames after the reader asked for 641). `_mine` is the position THIS chain
  // wrote; a smaller scrollTop with the height NOT shrinking is the reader, so the chain
  // yields at once and never re-arms stick.
  let n = 0, _quiet = 0, _h = -1, _mine = -1;
  const _pin = () => {
    if (_mine >= 0 && log.scrollTop < _mine - 1 && log.scrollHeight >= _h) {
      log.style.scrollBehavior = behavior;
      if (done) done(false);
      return;
    }
    log.scrollTop = log.scrollHeight;
    _mine = log.scrollTop;
    const _now = log.scrollHeight;
    _quiet = _now === _h ? _quiet + 1 : 0;
    _h = _now;
    if (_quiet < 3 && ++n < 60) { requestAnimationFrame(_pin); return; }
    log.style.scrollBehavior = behavior;
    updateJump();
    if (done) done();
  };
  _pin();
}
/* 2026-12-14: single-flight settle-pin. scroll() fires per appended item, so calling
   _jumpLogToBottom straight would spawn one rAF chain per item — a streaming burst
   would run dozens of chains, each reading scrollHeight per frame and calling
   updateJump at the end (the same per-item layout cost the replay path was fixed
   for). One running chain already keeps pinning while scrollHeight grows, stopping
   only after 3 quiet frames, so a call arriving mid-settle is a no-op and the next
   call after the chain ends starts a fresh one. Bounds the live path to ONE chain at
   a time with the existing cap (60 + 3 quiet) — no unbounded rAF storm. */
let _pinningBottom = false;
function _pinLogBottom() {
  if (_pinningBottom || !$("log")) return;
  _pinningBottom = true;
  _jumpLogToBottom(() => { _pinningBottom = false; });
}
/* JAG-267/JAG-459: only operator-authored prompts get dots. Messages assigned by
 * another agent (deleg) and turns nobody attributed (unatt) are not user prompts. */
function _userMsgs() {
  const log = $("log");
  return log ? [...log.querySelectorAll(".msg.user:not(.deleg):not(.unatt)")] : [];
}
function buildDotRail() {
  const rail = $("dotrail"); if (!rail) return;
  const msgs = _userMsgs();
  rail.innerHTML = "";
  rail.hidden = msgs.length < 2;
  // 1b0d30ec3a09/v883: a re-render is also a reason to re-measure the arrow.
  // 2026-12-08: it used to run updateJump() HERE and again on the next frame, so a
  // history rebuild paid TWO synchronous layouts of the fresh 12k-node transcript
  // (65 ms each). The scheduled call is the one that matters — it measures once the
  // frame paints — so the synchronous duplicate is gone.
  _scheduleJump();   // v883: the DOM changed — re-measure once this frame paints
  msgs.forEach((m, i) => {
    const b = document.createElement("button");
    b.type = "button";
    const el = m.querySelector(".bubble");
    const txt = ((el && el.textContent) || "").replace(/\s+/g, " ").trim();
    b.title = "you: " + txt.slice(0, 70) + (txt.length > 70 ? "…" : "");
    b.setAttribute("aria-label", "jump to your message " + (i + 1) + " of " + msgs.length);
    b.onclick = () => {
      _stick = false;
      const log = $("log");
      // JAG-463: a bookmark can live INSIDE a collapsed Turn.* / todo section. Open
      // every ancestor <details> first, then align — otherwise the alignment measures
      // a hidden box and the chat does not reach the user message at all.
      let _p = m.parentElement, _opened = false;
      while (_p && _p !== log) {
        if (_p.tagName === "DETAILS" && !_p.open) { _p.open = true; _opened = true; }
        _p = _p.parentElement;
      }
      if (log) {
        if (_opened) requestAnimationFrame(() => _alignChatNodeTop(log, m));
        else _alignChatNodeTop(log, m);
      }
      m.classList.add("dotflash");
      setTimeout(() => m.classList.remove("dotflash"), 900);
    };
    rail.appendChild(b);
  });
  _dotRailCur();
}
function _dotRailCur() {
  const rail = $("dotrail"); if (!rail || rail.hidden) return;
  const msgs = _userMsgs(), l = $("log");
  if (!msgs.length || !l) return;
  const top = l.getBoundingClientRect().top + 40;
  let idx = 0;
  msgs.forEach((m, i) => { if (m.getBoundingClientRect().top <= top) idx = i; });
  [...rail.children].forEach((b, i) => b.classList.toggle("cur", i === idx));
}
/* JAG-295-fix: this per-button copy is `copyBtn`, NOT `copyText`. A second
   `function copyText(text)` is declared later in this same script scope; due to
   hoisting it shadowed this one, so every `copyText(btn, text)` call copied the
   button element itself ("[object HTMLButtonElement]"). Distinct names. */
function copyBtn(btn, text) {
  const done = () => { btn.textContent = "✓"; setTimeout(() => btn.textContent = "⧉", 1200); };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else { fallbackCopy(text, done); }
}
function fallbackCopy(text, done) {
  const ta = document.createElement("textarea"); ta.value = text;
  ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); } catch {}
  document.body.removeChild(ta); done && done();
}
/* 2026-12-28 (operator TURN.3): a copy icon at the RIGHT end of every chat-thread
   item — harness messages, tool calls, expandable folds — copying ALL text relevant
   to that item. ONE builder for every renderer, reusing `copyBtn` above (the one
   clipboard path; never a second navigator.clipboard helper). `getText` is read at
   CLICK time, so a fold whose body fills in after render (tool output, streamed
   thought) copies its full current content, never a render-time snapshot or the
   truncated preview. The click is swallowed (preventDefault + stopPropagation):
   the button usually sits INSIDE a <summary>, and copying must never toggle the
   fold it sits in. */
function itemCopyBtn(getText, label) {
  const btn = document.createElement("button");
  btn.type = "button"; btn.className = "copy itemcopy"; btn.textContent = "⧉";
  btn.title = label || "copy this item";
  btn.setAttribute("aria-label", label || "copy this item");
  btn.onclick = (ev) => {
    ev.preventDefault(); ev.stopPropagation();
    copyBtn(btn, typeof getText === "function" ? String(getText() == null ? "" : getText()) : String(getText == null ? "" : getText));
  };
  return btn;
}
/* A folder path in the Rules panel: COPY it. The editor tree is rooted at the
   session workspace, so a folder outside it (e.g. `~/.longrun/config`) could never
   be revealed — the click did nothing. The text stays visible, the toast confirms. */
function copyRulesPath(path) {
  if (!path) return;
  const done = () => toast("folder path copied");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(path).then(done).catch(() => fallbackCopy(path, done));
  } else { fallbackCopy(path, done); }
}
/* ROUND 177 (operator): *"gli orari … elimina tutto. la data va messa sulla sinistra e
   solo degli user messages e risposte dell'agente, non delle fasi intermedie"*. ONE
   stamp, from the server ts, at the LEFT of a message header; the tool and thought rows
   carry no time at all (`_tsSpan` printed MM-DD HH:MM:SS on every row).
   2026-12-09 (operator: *"manca l'orario … c'e solo la data, no l'orario preciso nella
   timezone da cui si digita"*): the stamp was DATE-ONLY, so two turns of the same day
   were indistinguishable. It now carries the wall clock too, rendered by `toLocale*`
   with NO explicit timezone, i.e. the VIEWER's own zone — the one the operator is typing
   from. `title` keeps the full localized string (seconds, zone name) for the exact
   instant. The server ts stays seconds-since-epoch; only the rendering is local. */
function _dateSpan(ts) {
  if (typeof ts !== "number" || !isFinite(ts)) return "";
  const d = new Date(ts * 1000);
  const p = n => String(n).padStart(2, "0");
  const day = d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
  const clock = p(d.getHours()) + ":" + p(d.getMinutes());
  return '<span class="mts" title="' + esc(d.toString()) + '">' + day + " " + clock + "</span>";
}
/* A live answer is created BEFORE its ts exists (`ensureAnswer`), so the stamp is
   applied when the server finalizes the turn. No-op when it is already there. */
function _stampWho(el, ts) {
  const h = el && el.querySelector && el.querySelector(":scope > .who");
  if (!h || h.querySelector(".mts")) return;
  const s = _dateSpan(ts); if (s) h.insertAdjacentHTML("afterbegin", s);
}
/* 2026-01-01 (operator, Telegram: *"i cant accept messages sent by external or other
   agents with no identifications (they appear sent as YOU) but its not me"*).
   Attribution FAILS CLOSED: the label is decided from the source the server
   recorded, never from the ABSENCE of one. The operator's own door (the composer,
   the pending echo, a UI slash command) names itself OPERATOR_SRC; a foreign
   sender was already recorded as `sender`. A user turn with NEITHER reads
   `unattributed` — never the operator's YOU. */
const OPERATOR_SRC = "operator";
/* 2026-11-22 (operator): *"perché devi continuamente scrivere A54 · LONGRUN? a cosa serve?
   rimuovi quella cosa"* — TRAE stamps nothing above an answer. The assistant header is
   GONE: an answer is just its text. The OPERATOR's own turn keeps its "YOU" label (it is
   how the prompt is told apart). A DELEGATED turn keeps its sender + subjob attribution
   (a worker must never look like the operator asked it directly). The per-message copy
   button survives,
   revealed on hover, so the new line costs no vertical space when nobody is looking. */
function who(role, text, ts, sender, subjob, chapter, senderSession, rawText) {
  // 2026-12-09 (operator screenshot: a JOB-COMPLETION NOTICE rendered as HIS OWN
  // message). The harness already marks every synthetic turn with `HARNESS_MARK`
  // ("[harness] ", agent.py:979) — the SAME prefix the model is told to read as
  // harness context. A user-role message carrying it was NOT typed by the operator:
  // render it as a NOTICE line (the `.hnote` the model-fallback notice already
  // uses), never as a `YOU` bubble. ONE branch here covers BOTH the live feed and
  // the reload, because both paint user turns through this function.
  // 2026-12-12 (operator screenshot: a job notice arriving as a STEER still
  // rendered as YOU). The live steer path paints `who("user", "🎯 steer: " + t)`
  // BEFORE this function sees it, so the "[harness] " marker sits AFTER the
  // steer prefix and the branch above never fires. Match the marker on EITHER
  // side of the steer prefix: a steered machine notice is still a notice (kept
  // steer arrow + gear so the turn-takeover stays visible), never a YOU bubble.
  const _raw = String(text == null ? "" : text);
  const _STEER_PFX = "🎯 steer: ";
  const _HM = "[harness] ";
  const _steered = _raw.startsWith(_STEER_PFX);
  const _afterSteer = _steered ? _raw.slice(_STEER_PFX.length) : _raw;
  if (role === "user" && _afterSteer.startsWith(_HM)) {
    const body = _afterSteer.slice(_HM.length);
    // 2027-01-02 (operator: "raggruppa anche i round da inject"): a harness
    // delivery that STARTS a turn — it carries a recorded sender (remains,
    // internal, a peer) and is not a steer — opens its own Turn.N group,
    // exactly like an operator request. The ledger (threads._feed) already
    // opens a turn group for the same delivery; only this painter
    // dissented, so a resident session driven by injects (Janitor: 3
    // operator messages in 470) rendered as ONE flat wall with no group
    // headers. Sender-less harness rows (in-turn notices) and steers keep
    // the old behaviour: they nest, they never open a group.
    const _opensTurn = !!sender && !_steered;
    const _place = (el) => {
      if (!_opensTurn) { _logAppend(el); return; }
      _setActiveNodeId(null); _setActiveScope(null);
      _turnGroupClose(); _turnGroupAppend(el, chapter);
      if (rawText != null && _turnStart(el)) _turnGroupAppendWithTurn();
      buildDotRail();
    };
    // 2026-12-13 (operator: an AgentCall completion renders as three one-word
    // columns): a LONG job notice (the FINISHED/ENDED banner, ~500 chars + job
    // chips) was stuffed into `.hnote` — a one-line flex ROW — so every text
    // run and every J-chip became a squeezed flex item. Long notices get the
    // collapsible job card instead (one row per worker); one-liners keep the
    // hnote below, unchanged.
    try {
      const card = _jobNotice((_steered ? "🎯" : "") + "⚙ ", body);
      if (card) {
        const _sum = card.querySelector(".hnote-job-h");
        if (_sum) _sum.appendChild(itemCopyBtn(() => body, "copy this harness message"));
        _place(card); _linkJobsIn(card); scroll(); return card;
      }
    } catch (e) {}
    const n = document.createElement("div");
    n.className = "hnote";
    n.setAttribute("role", "status");
    const _hnoteText = (_steered ? "🎯" : "") + "⚙ " + body;
    n.textContent = _hnoteText;
    n.appendChild(itemCopyBtn(() => _hnoteText, "copy this harness message"));
    _place(n);
    _linkJobsIn(n);
    scroll();
    return n;
  }
  const d = document.createElement("div");
  // 2026-01-01: THREE attribution states, and only one of them is the operator.
  const _snd = sender ? String(sender) : "";
  // A DELEGATED turn (subjob) is someone else's work whatever its label says, so the
  // operator token alone never claims it — the operator token is the ONE value the
  // server side can also record on a manual operator turn once it stamps one.
  const _op = _snd === OPERATOR_SRC && !subjob;  // this door proved it was the operator
  const _aff = _snd && !_op ? _snd : "";        // a recorded FOREIGN sender
  const _unatt = role === "user" && !_snd;       // nobody recorded a source: fail closed
  d.className = "msg " + (role === "user" ? "user" : "ai")
    + (_aff ? " deleg" : "") + (_unatt ? " unatt" : "");
  // v1.6.3 (JAG-55): per-message copy button — the transcript is selectable too,
  // but this one-tap copy is what works reliably from a phone.
  // JAG-322: a DELEGATED turn is attributed to the sending agent + subjob id
  // ("A8 (Master) · J6.1") instead of "YOU" — a worker must never look like the
  // operator asked it directly.
  const _label = _aff ? (_aff + (subjob ? " · " + subjob : ""))
                      : (_op ? "YOU" : (_unatt ? "unattributed" : ""));
  d.innerHTML = `<div class="who${_label ? "" : " who-bare"}">` +
    _dateSpan(ts) +
    (_label ? '<span class="who-lbl">' + esc(_label) + "</span>" : "") +
    `<button class="copy" title="copy message">⧉</button></div><div class="bubble"></div>`;
  // 2026-11-16: ↻ re-runs THIS request. It sends the model-facing text (the stored
  // raw, attachments included) and keeps the clean text as the bubble, so a retry
  // never dumps the attachment preamble into the chat. Only a REAL request gets
  // the button: a UI notice ("copy failed") is not re-runnable.
  if (role === "user" && rawText != null) {
    const rb = document.createElement("button");
    rb.type = "button"; rb.className = "retry"; rb.textContent = "\u21bb";
    rb.title = "re-run this request";
    rb.onclick = (ev) => { ev.stopPropagation(); _retryTurn(rawText, text); };
    const _wh = d.querySelector(".who");
    if (_wh) _wh.insertBefore(rb, _wh.querySelector(".copy"));
  }
  const b = d.querySelector(".bubble");
  if (role === "user") { b.textContent = text; }
  else { b.dataset.raw = (text == null ? "" : String(text)); renderAnswerBubble(b); }
  // 2026-12-05: `dataset.raw` is the bubble's SOURCE OF TRUTH and may carry the
  // opt-in marker (`_carryPreviewRequest` puts it back on a stored reply, and the
  // renderer strips it only from the BODY). The copy button is for the operator, so
  // it copies what the operator can see: the marker comes off here, never on screen,
  // never in the clipboard.
  d.querySelector(".copy").onclick = () => copyBtn(d.querySelector(".copy"), (b.dataset.raw != null ? b.dataset.raw : b.textContent).replace(PREVIEW_MARK_G, ""));
  // JAG-465: a DELEGATED turn carries the dispatcher's session id — offer a link
  // back to the exact dispatch card in the sender's chat, so the two chats are
  // navigable in both directions instead of being two disconnected transcripts.
  if (_aff && senderSession) _whoLink(d, senderSession);
  // JAG-166/JAG-431g: user turns start a NEW turn group (top-level when a
  // task group is active); harness/agent output nests under the active todo node.
  // 2026-11-11: a user turn is a BOUNDARY — it closes the task scope too, so the
  // next event of the previous step cannot move that section BELOW the operator's
  // own message (which buried it mid-transcript: "my message is not in the chat").
  if (role === "user") {
    _setActiveNodeId(null); _setActiveScope(null);
    // 2026-12-28 (operator: steers to a running peer each rendered as their own
    // Turn.N with a 0.0s timer): a STEER is applied cooperatively INSIDE the
    // running turn at the next step boundary — it is never a turn boundary. It
    // nests in the current turn group and opens NO clock; only a real request
    // closes the previous turn and opens its own group.
    if (_steered) { _turnGroupAppend(d, chapter); }
    else {
      _turnGroupClose(); _turnGroupAppend(d, chapter);
      // 2026-11-16: a new turn header starts at a real request, not at a UI notice
      // (`rawText` is only set by the send path and by the history replay).
      // 2026-12-14: the Turn.N group IS the turn — one header per turn, carrying the
      // Worked-for timer in its own summary (see `_turnHeadPing` +
      // `_turnGroupAppendWithTurn`): every user message is its OWN turn with its own group.
      // 2026-12-16: `_turnStart` refuses to re-zero a turn that is already open (a
      // mid-turn bubble must not reset the clock), so only a REAL new turn pings —
      // otherwise the live header would rebind to the mid-turn bubble's own group.
      if (rawText != null && _turnStart(d)) _turnGroupAppendWithTurn();
    }
    buildDotRail();
  } else { _logAppend(d, chapter); }
  _chatSearchScheduleRefresh();
  scroll(); return d;
}
function _retryTurn(raw, display) {
  const txt = String(raw == null ? "" : raw).trim();
  if (!txt) return;
  if (sessionId && runningSessions[sessionId]) {
    toast("this turn is still running — stop it before retrying", "warn");
    return;
  }
  send(txt, String(display == null ? txt : display));
}

// M3: module exports
export { tokenState, stripTokenParam, ensureToken, askServerToken, _firstRunClose, _firstRunOpen, firstRunSetup, authQS, authHeaders, _shellAlive, _shellRecover, setupPWA, _stick, _nearBottom, updateJump, scroll, _jumpLogToBottom, _pinLogBottom, _userMsgs, buildDotRail, _dotRailCur, copyBtn, itemCopyBtn, fallbackCopy, copyRulesPath, _dateSpan, _stampWho, who, _retryTurn, _setStick, OPERATOR_SRC};

// M3: globals for inline handlers / classic assets
window.authHeaders = authHeaders;
window.fallbackCopy = fallbackCopy;
window.scroll = scroll;
window.who = who;

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setStick(v) { _stick = v; return v; }
