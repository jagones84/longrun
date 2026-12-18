/* JAG-279: voice input. Web Speech API — browser-native, NO server dependency
   and no whisper install. It needs a SECURE CONTEXT (https or localhost) and a
   microphone + permission; over a plain-HTTP LAN origin the browser blocks it,
   so instead of failing silently we explain exactly how to enable it. */

// M3: cross-module imports
import { $, TOKEN, sessionId } from './01-core.js';
import { authHeaders, authQS, who } from './03-pwa.js';
import { api, send } from './08-slash-send.js';
import { graph } from './13-plan-goal.js';
import { runningSessions } from './15-feed.js';
import { esc } from './19-knowledge-docs.js';

let _rec = null, _recOn = false;
/* 2026-12-09 (operator: "il microfono non funziona, ne inglese ne italiano"). WHICH
   capture path is live is now part of the mic's OWN state. The operator reported "the
   mic does nothing" twice and the cause differed each time (no Web Speech API, a
   refused upload, a wrong language), so a silent no-op is the defect this prevents:
   the button carries the live engine in `data-path` and says it in its tooltip. */
let _micPath = "";          // "" | "browser" | "whisper"
function _micPaint() {
  const b = $("micBtn");
  if (!b) return;
  if (_micPath) b.dataset.path = _micPath; else delete b.dataset.path;
  const label = _micPath === "browser" ? "browser recognizer"
              : _micPath === "whisper" ? "local whisper (server)" : "not started";
  b.title = "voice input (Alt+X) — " + label +
            "; needs a microphone + permission; stops after 8s of silence";
}
/* 2026-12-09 (operator: "se parlo inglese usa l'inglese, se parlo italiano l'italiano").
   2026-12-10 (operator: auto-detect does NOT work — remove it): `auto` sent NOTHING
   and let whisper guess, which is wrong on short clips (2s usually falls back to
   English), and the browser recognizer has NO auto-detect at all, so `auto` could
   never work on that path either. ONE language control for BOTH capture paths,
   values `it`/`en` only, defaulting to the browser locale. Whisper always gets an
   explicit language. Remembered per browser. */
function _sttLang() {
  try {
    const v = localStorage.getItem("lr.sttLang");
    if (v === "it" || v === "en") return v;
  } catch (e) {}
  try {
    return String(navigator.language || "").toLowerCase().startsWith("it") ? "it" : "en";
  } catch (e) { return "en"; }
}
/* The X-STT-Lang value: always explicit now (no auto to send as ""). */
function _sttLangHeader() { return _sttLang(); }
/* The tag for the browser recognizer: explicit, from the same control. */
function _sttRecLang() {
  return _sttLang() === "it" ? "it-IT" : "en-US";
}
// JAG-416: after this much silence with no new speech, the mic closes by itself.
// 2026-12-18 (operator: mic cuts off before a spoken comment is finished): 3 s is
// too short for a natural pause between sentences — 8 s lets a thought finish.
const VOICE_SILENCE_MS = 8000;
// 2026-12-18: the whisper fallback counts 100 ms frames — derive its stop threshold
// from the same constant so the two paths cannot drift apart again.
const _STT_SILENCE_FRAMES = Math.round(VOICE_SILENCE_MS / 100);
/* JAG-417: voice must START, not be explained. The Web Speech API exists only in
   a SECURE CONTEXT and this UI is normally opened over plain HTTP on the LAN, so
   the 🎙 was dead unless the operator read a wall of instructions. The server
   already speaks TLS on port+1 (httpapi._start_tls), so derive that origin here
   and carry the API token + the open session with it:
     - the HTTPS page writes `lr_voice_https=1` — i.e. only AFTER the browser has
       ACCEPTED the self-signed certificate. With that flag an http visit upgrades
       by itself on boot, so voice really is the default;
     - without the flag nothing navigates on its own: an unaccepted certificate
       would show the browser interstitial, and THAT is the blocked page this must
       never cause. The mic click probes TLS first and falls back to the help.
   The microphone belongs to the machine running the browser (Windows desktop,
   phone) — the DGX serves bytes and needs none — so one code path serves both. */
function voiceTlsOrigin() {
  if (window.isSecureContext) return null;
  try {
    const u = new URL(location.href);
    if (/^(localhost|127\.0\.0\.1|\[::1\])$/i.test(u.hostname)) return null;
    const p = u.port ? (Number(u.port) + 1) : 443;
    return "https://" + u.hostname + ":" + p;
  } catch (e) { return null; }
}
function voiceSecureUrl(extra) {
  const base = voiceTlsOrigin();
  if (!base) return null;
  const qs = [];
  if (typeof TOKEN !== "undefined" && TOKEN) qs.push("token=" + encodeURIComponent(TOKEN));
  if (typeof sessionId !== "undefined" && sessionId) qs.push("session=" + encodeURIComponent(sessionId));
  if (extra) qs.push(extra);
  return base + "/" + (qs.length ? "?" + qs.join("&") : "");
}
/* True when this origin already TRUSTS the TLS certificate: a no-cors fetch
   resolves on any HTTP status but rejects on the handshake, which is the only
   question asked here. */
function voiceHttpsReachable() {
  const base = voiceTlsOrigin();
  if (!base) return Promise.resolve(false);
  return fetch(base + "/api/status", {mode: "no-cors", cache: "no-store"})
    .then(() => true).catch(() => false);
}
function voiceUpgrade() {
  if (window.isSecureContext) {
    try { localStorage.setItem("lr_voice_https", "1"); } catch (e) {}
    return;
  }
  if (!(window.SpeechRecognition || window.webkitSpeechRecognition)) return;
  let proven = false;
  try { proven = localStorage.getItem("lr_voice_https") === "1"; } catch (e) {}
  if (!proven) return;
  voiceHttpsReachable().then(ok => { if (ok) location.replace(voiceSecureUrl("voice=1")); });
}
function voiceHelp(reason) {
  const secure = !!window.isSecureContext;
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const rows = [];
  if (reason) rows.push("<b>⚠ " + esc(reason) + "</b>");
  rows.push("<b>How other IDEs do it:</b> most do not record audio themselves — they lean on the " +
    "<b>operating system dictation</b>. On <b>Windows</b> press <b>Win + H</b> (Voice Typing); on " +
    "<b>macOS</b> press <b>Fn Fn</b>. It types into whatever field is focused — this message box included — " +
    "with no browser permission at all. Browser-based tools instead use the <b>Web Speech API</b>, which " +
    "browsers only expose on <b>HTTPS</b> or <b>localhost</b>: that is the only reason the 🎙 mic is blocked here.");
  if (!secure) {
    const _go = voiceSecureUrl("voice=1");
    if (_go) rows.push('<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:4px 0">' +
      '<button id="voiceGoSecure" style="padding:8px 14px;border-radius:9px;border:1px solid var(--acc);' +
      'background:rgba(124,140,255,.2);color:var(--txt);cursor:pointer;font:inherit;font-weight:600">' +
      'Open the secure version →</button><span style="color:var(--dim)">one click: accept the certificate ' +
      'once and 🎙 starts there</span></div>');
    /* 2026-12-09: state the REAL reason, not a vague one. On a plain-HTTP page the
       browser does not merely refuse the permission — it hides
       `navigator.mediaDevices` entirely (MDN: "in insecure contexts, navigator.mediaDevices
       is undefined"), so NO page on this origin can capture audio, this one included.
       That is why the only honest route is the secure origin, offered as one click. */
    rows.push("This page is served over plain HTTP (<code>" + esc(location.origin) +
      "</code>). On a plain-HTTP page the browser hides <code>navigator.mediaDevices</code> " +
      "entirely, so no page on this origin can capture audio — a browser rule, not a server bug.");
    const _tlsPort = (location.port ? (Number(location.port) + 1) : 443);
    rows.push("<b>Option A — automatic HTTPS (recommended):</b> the server also listens over TLS " +
      "(self-signed, generated automatically). Open <code>https://" + esc(location.hostname) + ":" + _tlsPort +
      "/</code> once, accept the certificate warning, and the 🎙 mic works — no tunnel, no flag.");
    rows.push("<b>Option B — Windows, one click (localhost tunnel):</b> run <code>scripts\\open-ui-voice.bat</code> " +
      "(or <code>scripts\\open-ui-voice.ps1</code>) — it opens a localhost tunnel to the server and the browser, " +
      "so the origin becomes secure. Manual equivalent:<br>" +
      "<code>ssh -L 8790:localhost:8790 dgx</code><br>then open <code>http://localhost:8790</code>.");
    rows.push("<b>Option C — Chrome/Edge flag:</b> open <code>chrome://flags/#unsafely-treat-insecure-origin-as-secure</code>, add <code>" +
      esc(location.origin) + "</code>, set <b>Enabled</b>, then relaunch the browser.");
  } else if (!SR) {
    /* 2026-12-09: this used to say "use Chrome or Edge" — but the local whisper
       recorder needs NO browser STT, so voice works here too. Telling the operator to
       change browser when a working path exists is the dead end this branch removes. */
    rows.push("This browser has no <b>Web Speech API</b> (Firefox, or a Chrome build without it). " +
      "Voice still works: the mic records locally and <b>whisper on the server</b> transcribes it — " +
      "no browser speech service is involved. Click the 🎙.");
  }
  if (secure && SR) {
    rows.push("When you click the mic, the browser asks for permission the first time. Grant it from the address-bar padlock icon (→ Microphone → Allow). It needs a real microphone on the machine running the browser.");
    rows.push("Press <b>Alt+X</b> to start/stop. The mic closes by itself after <b>8 s of silence</b>; the text lands in the message bar for you to review and send.");
  }
  rows.push('<span class="remaining">On a host with no microphone (e.g. the DGX server itself) voice is unavailable — open the UI on the machine that has the mic.</span>');
  $("voiceHelpBody").innerHTML = rows.map(r => '<div style="margin:3px 0">' + r + "</div>").join("");
  const _goBtn = $("voiceGoSecure");
  if (_goBtn) _goBtn.onclick = () => { const u = voiceSecureUrl("voice=1"); if (u) location.assign(u); };
  $("voiceBackdrop").hidden = false; $("voiceHelp").hidden = false;
}
function closeVoiceHelp() { $("voiceBackdrop").hidden = true; $("voiceHelp").hidden = true; }
/* JAG-416: stop the recognizer (called on toggle, on the silence timer, and on end). */
let _recSilence = null;
function _recSilenceStop() {
  if (_recSilence) { clearTimeout(_recSilence); _recSilence = null; }
  if (_recOn && _rec) { try { _rec.stop(); } catch (e) {} }
}
/* 2026-12-05 (operator, THIRD report of the same bug: *"il Send deve annullare la
   trascrizione in atto e immediatamente in tempo zero cancellare"*).

   There are THREE capture paths in this file, not one:
     1. `_rec` — the browser SpeechRecognizer (`micToggle`), which keeps firing
        `onresult` while the operator speaks;
     2. `_sttRec` — the whisper fallback recorder (`_sttFallbackStart`), which keeps
        buffering audio until `_sttFallbackStop` runs;
     3. `_live` — the live voice mode, which is a continuous loop by design.
   The epoch counter added earlier made a LATE transcript get discarded, but left all
   three RUNNING: the operator kept talking into a box whose message had already been
   sent, and the next callback filled it again. Discarding the result of a recording
   you never stopped is not a fix.

   So sending now ABORTS dictation — synchronously, all three paths, before the turn
   opens. This is the ONE door: adding a fourth capture path later means adding it
   here, which is why the function names its paths instead of looping over a registry
   that does not exist. */
function _abortDictation() {
  // (1) the browser recognizer
  try { _recSilenceStop(); } catch (e) {}
  try { if (_rec) { _rec.onresult = null; _rec.onerror = null; _rec.abort(); } } catch (e) {}
  try { _rec = null; } catch (e) {}
  try { _recOn = false; } catch (e) {}
  const _mic = $("micBtn"); if (_mic) _mic.classList.remove("rec");
  try { _micPath = ""; _micPaint(); } catch (e) {}
  // (2) the whisper fallback recorder — CAPTURE-ONLY teardown. Calling the full
  // `_sttFallbackStop` would POST the buffered audio of a message that has ALREADY
  // been sent and then write the transcript back: the exact bug this fixes. The
  // capture-only half stops the mic and returns the buffer, which we drop.
  try { _sttFallbackStopCapture(); } catch (e) {}
  // (3) live voice mode — the continuous loop
  try { if (_liveOn) _liveStop(); } catch (e) {}
}
/* 2026-12-04: LOCAL speech-to-text. Records mono PCM with getUserMedia, wraps it in a
   WAV container in the browser, and POSTs it to /api/voice/stt, which runs the whisper
   binary ON THIS MACHINE. No Google service, no network STT, works on Chrome/Linux where
   the Web Speech API answers `network`. Used only as a fallback: the browser recognizer
   still wins when it works, because it streams interim words while you speak. */
let _sttRec = null;
/* 2026-12-05: this block used to carry its OWN copy of `_encodeWav`, written before the
   live-voice work existed. Merging it beside the live one gave the page TWO functions
   with the same name — the second silently wins, so which behaviour you got depended
   on declaration order. There is now exactly ONE encoder (the live-mode one, further
   down), and this fallback uses it. A duplicate definition is not a merge artefact to
   live with: it is a coin flip.
   The upload also had NO Authorization header — the same 401 that killed live mode:
   `/api/voice/stt` is token-gated, so the request was refused and the refusal read as
   a transcription error. Send the bearer. */
async function _sttFallback(why) {
  const mic = $("micBtn");
  if (_sttRec) { _sttFallbackStop(); return; }
  /* 2026-12-09: this path needs NO browser STT — which is exactly why a browser
     without the Web Speech API can still have a microphone. Say so on the button. */
  _micPath = "whisper"; _micPaint();
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    /* 2026-12-09 (operator: "il microfono non funziona, ne inglese ne italiano").
       MEASURED by running THIS function against a fake AudioContext: with the context
       SUSPENDED `onaudioprocess` never fires — 0 frames, so the silence counter never
       grows, the silence timer never trips, `_sttFallbackStop` is never reached and
       NOTHING is reported. The ring lights up and the operator speaks into a deaf
       microphone: the exact "nothing happens" symptom. `getUserMedia` is awaited
       above, so the click's user gesture is already spent and the browser is free to
       hand back a suspended context — the same trap `_liveStart` documents.
       Resume it, then PROVE it runs before promising anything. */
    if (ctx.state === "suspended") {
      try { await ctx.resume(); } catch (e) {}
    }
    if (ctx.state !== "running") {
      try { stream.getTracks().forEach((t) => t.stop()); } catch (e) {}
      try { ctx.close(); } catch (e) {}
      _micPath = ""; _micPaint();
      voiceHelp("Could not start the microphone: the audio context stayed " + ctx.state +
                ". Click the mic once more — the browser needs a click to start audio.");
      return;
    }
    const src = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    node.onaudioprocess = (e) => {
      chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
      let peak = 0;
      const d = e.inputBuffer.getChannelData(0);
      for (let i = 0; i < d.length; i++) peak = Math.max(peak, Math.abs(d[i]));
      if (peak > 0.002) { _sttSilence = 0; } else { _sttSilence = (_sttSilence || 0) + 1; }
    };
    src.connect(node);
    /* 2026-12-05: this is the SAME defect the live mode had — `node.connect(ctx.destination)`
       plays the microphone back through the speakers while it is being recorded, a real
       acoustic loop (and on a phone, a howl). The node still has to be part of the graph
       for the browser to pull it, so it feeds a zero-gain sink: silence out, frames in. */
    try {
      const fbSink = ctx.createGain();
      fbSink.gain.value = 0;
      node.connect(fbSink);
      fbSink.connect(ctx.destination);
    } catch (e) {}
    _sttRec = { stream, ctx, node, src, chunks };
    _sttSilence = 0;
    if (mic) mic.classList.add("rec");
    _sttTimer = setInterval(() => {
      if (_sttSilence > _STT_SILENCE_FRAMES) _sttFallbackStop();
    }, 100);
  } catch (e) {
    voiceHelp("Could not open the microphone: " + (e && e.message ? e.message : e));
  }
}
let _sttSilence = 0, _sttTimer = null;
/* 2026-12-05 (operator: "sono troppo veloce, il messaggio viene inviato correttamente
   ma rimane nella message box"). Transcription is ASYNC in both paths: the browser
   recognizer accumulates into `base` captured at start, and the whisper fallback
   awaits a fetch. Pressing Send in that window empties the box, and then the stale
   callback wrote its old text back — resurrecting a message that had ALREADY gone
   out. `_sendEpoch` is bumped by every Send; a callback that sees a different epoch
   knows the box it was describing no longer exists and must not restore it. */
let _sendEpoch = 0;
/* 2026-12-05: the CAPTURE half, split out of `_sttFallbackStop`. `_abortDictation`
   needs to STOP the microphone without transcribing what it heard — calling the full
   stop would POST the audio of a message that had already been sent and then write the
   result back, which is the very bug being fixed. One function owns the teardown;
   `_sttFallbackStop` keeps composing it with the transcription. */
function _sttFallbackStopCapture() {
  const r = _sttRec; if (!r) return null;
  _sttRec = null;
  if (_sttTimer) { clearInterval(_sttTimer); _sttTimer = null; }
  const mic = $("micBtn"); if (mic) mic.classList.remove("rec");
  try { r.node.disconnect(); r.src.disconnect(); } catch (e) {}
  try { r.stream.getTracks().forEach((t) => t.stop()); } catch (e) {}
  const rate = r.ctx.sampleRate;
  try { r.ctx.close(); } catch (e) {}
  return { r, rate };
}
async function _sttFallbackStop() {
  const _cap = _sttFallbackStopCapture();
  if (!_cap) return;
  const r = _cap.r, rate = _cap.rate;
  let total = 0; r.chunks.forEach((c) => { total += c.length; });
  const all = new Float32Array(total);
  let o = 0; r.chunks.forEach((c) => { all.set(c, o); o += c.length; });
  /* 2026-12-09: this early return was SILENT — a clip under 200 ms ended the whole
     capture with nothing in the box and nothing on screen, indistinguishable from a
     dead feature. Say how much was heard. */
  if (total < rate * 0.2) {
    who("ai", "🎙 heard " + Math.round(total / rate * 1000) +
              " ms — too short to transcribe. Hold the thought a moment longer.");
    return;
  }
  const blob = _encodeWav(all, rate);
  const inp = $("inp");
  const was = inp.value;
  const _ep = _sendEpoch;   // 2026-12-05: was a Send pressed while we transcribe?
  inp.placeholder = "transcribing…";
  try {
    const qs = authQS() ? "?" + authQS() : "";
    const res = await fetch("/api/voice/stt" + qs, {
      method: "POST",
      // 2026-12-05: WITHOUT the bearer this answered 401 and the error body read as a
      // transcription. 2026-12-09: the language comes from the ONE control, not from
      // `navigator.language` (2026-12-10: always explicit it/en — no auto).
      headers: Object.assign({ "Content-Type": "audio/wav", "X-STT-Lang": _sttLangHeader() },
                            authHeaders()),
      body: blob,
    });
    if (!res.ok) {
      voiceHelp("Local transcription refused (HTTP " + res.status + ")");
      return;
    }
    const j = await res.json();
    if (j && j.text) {
      /* 2026-12-05 (operator, SECOND report). My first attempt here was WRONG: it
         zeroed the `was` prefix but still wrote `j.text`, and `j.text` IS the sentence
         that had already been sent — the box refilled anyway. Changing the value does
         not change the behaviour: if a Send happened during the transcription, this
         text belongs to a message that is ALREADY in the transcript. So it is not
         rewritten, it is DISCARDED, and the operator is TOLD — text that vanishes
         silently is the twin defect of text that reappears. */
      if (_sendEpoch !== _ep) {
        voiceHelp("transcription discarded — the message was already sent");
        return;
      }
      const base = was ? was.replace(/\s*$/, " ") : "";
      inp.value = base + j.text;
      inp.dispatchEvent(new Event("input"));
    } else if (j && j.error) {
      voiceHelp("Local transcription failed: " + j.error);
    }
  } catch (e) {
    voiceHelp("Local transcription could not be reached.");
  } finally {
    inp.placeholder = "message…";
  }
}
async function micToggle() {
  const mic = $("micBtn");
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!window.isSecureContext) {
    /* 2026-12-09 (operator: "il microfono non funziona, ne inglese ne italiano").
       MEASURED in a real browser (chrome-devtools MCP): on `http://192.168.1.37:8790`
       the page reports isSecureContext=false and `navigator.mediaDevices` is
       UNDEFINED, while the SAME page on `https://192.168.1.37:8791` reports
       isSecureContext=true with getUserMedia present and the mic really starts.
       The old branch gated the navigation behind `voiceHttpsReachable()`, a no-cors
       fetch to the TLS port: it REJECTS on an untrusted handshake — which is exactly
       the state of the self-signed certificate BEFORE the operator has accepted it
       once. So the probe was false, the navigation never happened, and the click
       ended in a wall of prose. Console on that click: net::ERR_CERT_AUTHORITY_INVALID.
       A self-signed certificate is accepted by a TOP-LEVEL NAVIGATION (the browser
       shows its interstitial and the operator clicks through once); a background
       fetch can never accept it. So the navigation IS the acceptance step and must
       happen even when the probe fails. `voiceSecureUrl` carries the token and the
       session, so auth survives the origin change.
       The loop guard: if we already sent this tab to the secure origin and came back
       still insecure (the operator dismissed the interstitial), do NOT navigate again
       — explain instead, so the mic click can never bounce forever. */
    const _target = voiceSecureUrl("voice=1");
    let _tried = false;
    try { _tried = sessionStorage.getItem("lr.voiceNav") === _target; } catch (e) {}
    if (_target && !_tried) {
      try { sessionStorage.setItem("lr.voiceNav", _target); } catch (e) {}
      location.assign(_target);
      return;
    }
    voiceHelp(_tried
      ? "The secure version did not open — accept the certificate warning to use the mic."
      : "Voice input is blocked on an insecure origin.");
    return;
  }
  /* 2026-12-18 (operator: "non accetto questo stupido modello che traduce quando
     parlo … mantieni le due lingue ma usa un modello migliore"): the browser
     recognizer is the WEAK engine (Google's / the OS STT) and it used to win
     whenever it existed, while a large-v3-turbo on this GPU sat behind
     /api/voice/stt. Ask the server whether its whisper is really there and PREFER
     it; the recognizer stays the fallback when it is not. The it/en control is
     untouched: _sttLangHeader() is what the local upload sends. */
  /* the probe is a network round trip: a second click while it is in flight is the
     SAME intent, so it must not start a second capture. */
  if (_localProbing) return;
  _localProbing = true;
  let _loc = false;
  try { _loc = await _localSttPreferred(); } finally { _localProbing = false; }
  if (_loc) {
    if (_sttRec) { _sttFallbackStop(); return; }   // a local capture is running: stop it
    if (_recOn) { _recSilenceStop(); return; }
    who("ai", "🎙 using the LOCAL whisper model — language: " + _sttLang());
    // `_sttFallback` keeps its historical name (pins assert it); it is the PREFERRED
    // engine now, the reason string says which path was taken.
    _sttFallback("local-model-preferred");
    return;
  }
  if (!SR) {
    /* 2026-12-09: this used to print "The browser Speech API is not available." and
       RETURN — no voice at all, while the LOCAL whisper recorder sat one branch away
       and needs no browser STT. A dead end next to a working path is the defect. */
    who("ai", "🎙 this browser has no Web Speech API — using the LOCAL whisper recorder instead.");
    _sttFallback("no-web-speech-api");
    return;
  }
  if (_recOn) { _recSilenceStop(); return; }
  try {
    _rec = new SR();
    _micPath = "browser"; _micPaint();
    _rec.lang = _sttRecLang();
    _rec.continuous = true; _rec.interimResults = true;
    const inp = $("inp"); let base = inp.value ? inp.value.replace(/\s*$/, " ") : "";
    let _recEpoch = _sendEpoch;   // 2026-12-05: re-baseline if a Send happens mid-recognition
    // JAG-416: reset the silence timer on every result, so a natural pause closes the
    // mic and the transcript stays in the message bar for the user to review + send.
    const _bump = () => { if (_recSilence) clearTimeout(_recSilence); _recSilence = setTimeout(_recSilenceStop, VOICE_SILENCE_MS); };
    _rec.onresult = (ev) => {
      let fin = "", itr = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const r = ev.results[i];
        if (r.isFinal) fin += r[0].transcript; else itr += r[0].transcript;
      }
      // 2026-12-05 (operator, SECOND report). Re-basing `base` to empty is NOT
      // enough: `base + itr` still writes into the box, and if the Send happened
      // mid-dictation that text is already in the transcript. The fix is DON'T WRITE:
      // until the epoch comes back, every result of this listening session is dropped,
      // because the dictation ended together with the message the Send closed.
      // `return` BEFORE touching `inp.value`.
      if (_recEpoch !== _sendEpoch) { base = ""; _recEpoch = _sendEpoch; return; }
      base += fin;
      inp.value = base + itr;
      inp.dispatchEvent(new Event("input"));
      _bump();
    };
    _rec.onerror = (ev) => {
      _recOn = false; if (mic) mic.classList.remove("rec");
      if (_recSilence) { clearTimeout(_recSilence); _recSilence = null; }
      /* 2026-12-04 (operator: "risolvi sto problema devo usare il microfono"): the
         browser recognizer is Google's STT reached over the network. On Chrome/Linux
         it fails with `network`, `language-not-supported` or `service-not-allowed`
         and this handler used to IGNORE every code except the two permission ones —
         so the mic did nothing and said nothing. Any failure that is NOT a denied
         permission now falls back to recording the audio and transcribing it with
         the whisper binary on this machine, which needs no Google service at all. */
      if (ev.error === "not-allowed") {
        voiceHelp("Microphone permission was denied.");
        return;
      }
      if (ev.error === "audio-capture") {
        voiceHelp("No microphone was found on this device.");
        return;
      }
      _sttFallback(ev.error);
    };
    _rec.onend = () => { _recOn = false; if (mic) mic.classList.remove("rec"); if (_recSilence) { clearTimeout(_recSilence); _recSilence = null; } };
    _rec.start(); _recOn = true; if (mic) mic.classList.add("rec"); _bump();
  } catch (e) { _recOn = false; if (mic) mic.classList.remove("rec"); voiceHelp("Could not start voice input."); }
}
/* Does the SERVER have a usable local whisper? `/api/voice/status` already answers
   `stt.available` (bin + model on disk), so the UI asks instead of guessing. ONLY a
   definitive YES is remembered: a transient failure (server warming up, 401 before
   the token, a proxy error page) must not pin the operator to the weak browser
   recognizer for the rest of the page load — the next click asks again. */
let _localSttOk = null;
let _localSttProbe = null;      // the in-flight probe, shared by concurrent callers
let _localProbing = false;      // a probe is in flight: micToggle must not start twice
async function _localSttPreferred() {
  if (_localSttOk === true) return true;
  if (_localSttProbe) return _localSttProbe;
  _localSttProbe = (async () => {
    try {
      const qs = authQS() ? "?" + authQS() : "";
      const r = await fetch("/api/voice/status" + qs, { headers: authHeaders() });
      if (!r.ok) return false;                       // an ERROR is not "no whisper"
      const j = await r.json();
      if (j && j.stt && j.stt.available === true) { _localSttOk = true; return true; }
      return false;
    } catch (e) { return false; }                   // transient: retried on the next click
    finally { _localSttProbe = null; }
  })();
  return _localSttProbe;
}
$("micBtn").onclick = micToggle;

/* 2026-12-10 (operator: the it/en control belongs in the sidebar, above the ⋯, as
   an icon opening a lang menu): the composer select is GONE — the rail FOOT carries
   a globe (#langBtn) with it/en in its popover (#langMenu). Same ONE control for
   both paths, same `lr.sttLang` memory; only the surface moved. The button's name
   always carries the current value, the menu marks it with a ✓. */
function _langPaint() {
  const cur = _sttLang();
  const b = $("langBtn");
  if (b) {
    b.setAttribute("aria-label", "voice input language: " + cur + " — change");
    b.title = "voice input language: " + cur + " — click to change";
  }
  const m = $("langMenu");
  if (m) m.querySelectorAll("[data-lang]").forEach(o =>
    o.setAttribute("aria-checked", o.dataset.lang === cur ? "true" : "false"));
}
function _langSet(v) {
  if (v !== "it" && v !== "en") return;
  try { localStorage.setItem("lr.sttLang", v); } catch (e) {}
  _langPaint();
  who("ai", "🎙 voice language: " + v);
}
function _langToggle(e) {
  if (e) { try { e.stopPropagation(); } catch (_) {} }
  const m = $("langMenu"), b = $("langBtn");
  if (!m || !b) return;
  const open = m.hidden;
  try { $("moreMenu").hidden = true; $("moreBtn").setAttribute("aria-expanded", "false"); } catch (_) {}
  m.hidden = !open;
  b.setAttribute("aria-expanded", String(open));
  if (open && !m._langBound) {
    m._langBound = true;
    m.querySelectorAll("[data-lang]").forEach(o => {
      o.onclick = (ev) => {
        if (ev) { try { ev.stopPropagation(); } catch (_) {} }
        m.hidden = true; b.setAttribute("aria-expanded", "false");
        _langSet(o.dataset.lang);
      };
    });
  }
}
if ($("langBtn")) {
  _langPaint();
  $("langBtn").onclick = _langToggle;
  document.addEventListener("click", (e) => {
    const m = $("langMenu");
    if (m && !m.hidden && !(e.target.closest && e.target.closest("#langMenu"))
        && !(e.target.closest && e.target.closest("#langBtn"))) {
      m.hidden = true; const b = $("langBtn"); if (b) b.setAttribute("aria-expanded", "false");
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const m = $("langMenu");
    if (m && !m.hidden) { m.hidden = true; const b = $("langBtn"); if (b) b.setAttribute("aria-expanded", "false"); }
  });
}

/* 2026-12-05 (operator): speak the answer aloud, optionally. A toggle in the composer,
   OFF by default, remembered per browser. The voice lives on the SERVER, so this needs
   no Google service and no key. Every failure is silent: with no voice installed the
   button greys out and the chat keeps working exactly as before. */
let _speakOn = false;
try { _speakOn = localStorage.getItem("lr.speakReplies") === "1"; } catch (e) {}
let _speakInfo = null;
function _speakPaint() {
  const b = $("speakBtn");
  if (!b) return;
  b.setAttribute("aria-pressed", _speakOn ? "true" : "false");
  // A FILLED pill when ON — the same mark the mic uses while recording. Tinting the
  // icon alone was invisible on a dark bar, so the operator could not tell the state.
  b.classList.toggle("on", !!_speakOn);
  b.style.opacity = (_speakInfo && _speakInfo.enabled === false) ? ".45" : "";
  b.title = _speakOn
    ? "speaking replies aloud - click to stop"
    : ("speak replies aloud" +
       ((_speakInfo && _speakInfo.reason) ? " (" + _speakInfo.reason + ")" : ""));
}
async function _speakInit() {
  try {
    const qs = authQS() ? "?" + authQS() : "";
    const r = await fetch("/api/voice/replies/voices" + qs);
    _speakInfo = await r.json();
  } catch (e) { _speakInfo = { enabled: false, reason: "voice layer unreachable" }; }
  _speakPaint();
}
function _speakText(plain) {
  // 2026-12-05 (operator): in LIVE VOICE MODE every answer must be spoken, whether
  // or not the operator ever pressed the reply-voice toggle — the whole point of the
  // mode is a conversation, and an answer that stays silent also means there is
  // nothing for a barge-in to interrupt. `_liveOn` is therefore a second enable.
  if (!(_speakOn || _liveOn) || !plain) return;
  // 2026-12-19 (operator: "Fix the voice please" — replies were SILENT). The old code
  // returned here whenever the cached catalogue said `enabled === false`. That value
  // is read ONCE (at boot, and on a toggle) and never refreshed, so a page opened
  // before a voice pack was installed stayed mute FOREVER — the exact defect the
  // operator hit (the live page held "no voice pack installed" while the server was
  // already answering enabled:true). The SERVER is the source of truth and /say is
  // total (it answers ok:false, never raises), so a cached "no voice" must NEVER
  // silence a reply: re-ask in the background and attempt the speech anyway.
  if (!_speakInfo || _speakInfo.enabled !== true) _speakInit();
  const qs = authQS() ? "?" + authQS() : "";
  fetch("/api/voice/replies/say" + qs, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: plain.slice(0, 4000), voice: "" }),
  }).then((r) => r.json()).then((j) => {
    // The server refused, or nothing is installed: the _speakInit() above repaints
    // the catalogue so the button tells the truth. Never fail in silence.
    if (!j || !j.ok || !j.file) return;
    try {
      // 2026-12-05 (operator): "se riclicco il pulsante non voglio piu sentirti".
      // The old code created an Audio OBJECT that was never appended to the page, then
      // tried to stop it with `querySelectorAll("audio.lr-tts")` — which can never
      // match an element that is not in the DOM, so the stop was a no-op and the reply
      // kept talking. Keep a live handle instead and let it be the ONE thing stopped.
      // 2026-12-19 (operator, phone: "Non sento nulla non viene riprodotta la risposta
      // in audio"): ONE element, reused, and UNLOCKED by the first user gesture. A phone
      // grants an element already played inside a gesture the right to be played later
      // WITHOUT one; the reply arrives on the SSE `done` (no gesture of its own), so a
      // fresh `new Audio()` per reply never earned that right and stayed mute.
      _stopSpeaking();
      const a = _ttsAudio();
      a.src = "/api/voice/audio/" + encodeURIComponent(j.file) +
        (authQS() ? "?" + authQS() : "");
      _speaking = a;
      a.onended = a.onerror = () => { if (_speaking === a) _speaking = null; };
      // 2026-12-19: a browser that has not yet seen a user gesture REFUSES the first
      // programmatic play() (NotAllowedError). The old bare catch swallowed it, so the
      // reply looked silent for no visible reason and the operator had nothing to act
      // on. Surface it ONCE, with the fix, instead of failing in silence.
      a.play().catch((err) => {
        if (_speaking === a) _speaking = null;
        if (err && err.name === "NotAllowedError") {
          who("ai", "🔈 the browser blocked the spoken reply until you interact with the page once — tap the screen, then turn reply voice on again.");
        }
      });
    } catch (e) {}
  }).catch(() => {});
}

/* The ONE playing reply. Also the hook the barge-in uses: when the operator starts
   talking, this is what must fall silent IMMEDIATELY — before any network round trip. */
let _speaking = null;
/* 2026-12-19 (operator, phone: "Non sento nulla …"): replies use ONE element, created
   once and reused, so a single gesture can UNLOCK it for the whole session. A phone
   blocks a programmatic play() that no gesture introduced; it does NOT block an element
   the operator has already played inside a gesture. */
let _ttsEl = null;
let _ttsUnlocked = false;
function _ttsAudio() {
  if (!_ttsEl) {
    try { _ttsEl = new Audio(); _ttsEl.preload = "auto"; _ttsEl.className = "lr-tts"; }
    catch (e) { _ttsEl = null; }
  }
  return _ttsEl;
}
/* 0.05 s of 8-bit silence. Played inside the FIRST pointerdown — that play, made while
   the operator is touching the screen, is what grants the element the right to be
   played later without a gesture (the reply arrives on its own). */
const _SILENT_WAV = "data:audio/wav;base64,UklGRrQBAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YZABAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICA";
function _ttsUnlock() {
  if (_ttsUnlocked) return;
  _ttsUnlocked = true;
  const a = _ttsAudio();
  if (!a) return;
  try {
    a.src = _SILENT_WAV;
    a.play().then(() => { try { a.pause(); a.currentTime = 0; } catch (e) {} }).catch(() => {});
  } catch (e) {}
}
try { document.addEventListener("pointerdown", _ttsUnlock, { once: true }); } catch (e) {}
function _stopSpeaking() {
  const a = _speaking;
  _speaking = null;
  if (!a) return;
  try { a.pause(); } catch (e) {}
  try { a.currentTime = 0; } catch (e) {}
  try { a.src = ""; } catch (e) {}
}
/* The text worth reading aloud: the last AI bubble, minus code blocks (a shell
   snippet read out loud is noise) and minus the attribution header. */
function _speakLastAnswer() {
  if (!_speakOn && !_liveOn) return;
  let nodes = [];
  try { nodes = $("log").querySelectorAll(".msg.ai .bubble"); } catch (e) { return; }
  if (!nodes.length) return;
  const last = nodes[nodes.length - 1];
  let txt = "";
  try {
    const clone = last.cloneNode(true);
    clone.querySelectorAll("pre, code, .toolcard, .tcwhy, table").forEach((n) => n.remove());
    txt = (clone.textContent || "").replace(/\s+/g, " ").trim();
  } catch (e) { return; }
  // 2026-12-19 (operator asked "Ciao rispondi solo ciao Giò" and heard nothing): the old
  // `txt.length > 20` gate swallowed exactly the SHORT replies the operator asked to
  // hear. A short answer is still an answer — speak any non-empty text.
  if (txt) _speakText(txt);
}
/* ============================ LIVE VOICE MODE ============================
   2026-12-05 (operator): "se tengo premuto quel pulsante deve entrare in una modalita
   proprio di chat live ... appena io inizio a riparlare il mio comando va in steer da te
   e tu ti fermi e prendi la nuova richiesta, come due persone che stanno parlando".

   Design follows the four control loops of a production barge-in agent (semantic
   end-of-turn, adaptive barge-in, history truncation, filler):

     1) DETECT  — a local VAD on the mic stream (energy + zero-crossing). No Google, no
        server round trip: the browser can tell "he started talking" in ~30 ms.
     2) YIELD   — the instant speech is detected while the reply is playing, the audio
        stops IN THE BROWSER and the server is told to abort the turn. Stopping locally
        first is what makes it feel instant instead of network-latency slow.
     3) LISTEN  — the same VAD decides when the utterance ENDED (a silence gap).
     4) RESPOND — the captured utterance goes to whisper (already on this machine), the
        text is sent as a STEER when a turn is running, or as a new message otherwise.

   Everything degrades: no whisper, no mic, denied permission -> a line in the chat and
   the normal typed chat keeps working. Nothing here can block the app. */
let _liveOn = false;
let _live = null;           // { stream, ctx, src, node, chunks, speaking, quiet, startedAt }
const LIVE_SPEECH_RMS = 0.012;   // FALLBACK only: the floor of the auto-tuned gate
const LIVE_START_FRAMES = 2;     // consecutive speech frames that trigger barge-in
const LIVE_FLOOR_RMS = 0.0008;   // never gate below this (digital silence)
const LIVE_GATE_RATIO = 2.6;     // speech must beat the room noise by this factor
const LIVE_CALIB_MS = 1200;      // how long to listen to the room before deciding
const LIVE_END_MS = 550;         // silence that ends the utterance
/* 2026-12-05 (operator): "dura troppo tempo l'ascolto prima di chiudere ... passa
troppo tempo da quando finisco di parlare". 900 ms was the sound of a machine thinking.
Published turn-taking numbers: the average HUMAN gap between turns is ~200 ms, fast
transactional agents endpoint at 300-400 ms, and conversational/consultative ones at
500-700 ms to avoid cutting a speaker who is thinking. 550 ms sits at the fast end of
the conversational band: still long enough for an Italian sentence's natural comma
pause, short enough not to feel like a wait. Paired with the warm STT worker, the
whole stop-to-message path drops from ~5.5 s to well under a second. */
const LIVE_MAX_MS = 20000;       // hard cap on one utterance
const LIVE_MIN_MS = 350;         // ignore coughs and clicks
/* 2026-12-05 (operator: "una chat in cui io ti posso interrompere mentre parli").
   FULL DUPLEX with an ECHO GUARD. Our own voice leaves the speaker and re-enters the
   microphone, so the plain gate fires on OUR OWN TTS and the assistant interrupts
   itself — the "self barge-in" defect every speaker-based voice agent hits.
   `echoCancellation` is already on in getUserMedia but never removes the leak
   completely, so WHILE a reply plays the bar is raised: a real interruption has to
   beat the leak by this factor, for this many frames, and not inside the first
   moments after playback started (the attack of our own voice is loudest there).
   A headset makes LIVE_ECHO_MULT irrelevant; speakers make it the difference
   between a conversation and a machine that talks over itself. */
const LIVE_ECHO_MULT = 4.0;      // while speaking, speech must beat the leak by 4x
const LIVE_ECHO_FRAMES = 3;      // and hold it for 3 frames (a leak is steady)
const LIVE_ECHO_GRACE_MS = 220;  // our own first syllable is the loudest one

function _liveBtn() { return $("speakBtn"); }
function _livePaint() {
  const b = _liveBtn();
  if (!b) return;
  b.classList.toggle("live", !!_liveOn);
  b.classList.toggle("hearing", !!(_live && _live.speaking));
  b.title = _liveOn ? "live voice mode — speak any time; click to exit"
                    : "speak replies aloud — HOLD for live voice mode";
}

/* -- 1. the VAD --------------------------------------------------------- */
function _liveRms(buf) {
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  return Math.sqrt(sum / buf.length);
}

/* Float32 PCM -> a 16-bit mono WAV blob.
   2026-12-05: `_liveFinishUtterance` has ALWAYS called this and the function was
   never written — the call threw a TypeError one line before the upload, and the
   trailing `.catch()` swallowed it. Live mode captured the operator's voice, the
   ring went red, and nothing was ever transcribed or sent: the exact symptom the
   operator reported twice ("parlo, lampeggia, e non parte mai niente").
   44-byte RIFF header, little endian, clamp to [-1,1] before scaling so a hot mic
   cannot wrap around into a burst of noise. */
function _encodeWav(samples, rate) {
  const n = samples.length;
  const buf = new ArrayBuffer(44 + n * 2);
  const v = new DataView(buf);
  const str = (off, s) => { for (let i = 0; i < s.length; i++) v.setUint8(off + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE");
  str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true);   // PCM
  v.setUint16(22, 1, true);                                             // mono
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true);                                      // byte rate
  v.setUint16(32, 2, true); v.setUint16(34, 16, true);                  // align, bits
  str(36, "data"); v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buf], { type: "audio/wav" });
}

async function _liveStart() {
  if (_live) return;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    /* 2026-12-05 — THE BUG THE OPERATOR HIT, and it makes live mode look "not working"
       while every lamp is lit.
       `getUserMedia` is AWAITED above, and the whole function is entered from inside a
       `setTimeout` (the 550 ms hold). By the time the promise resolves the user gesture
       is gone, so a browser is free to create the AudioContext SUSPENDED — and a
       suspended context never calls `onaudioprocess`: not one frame, no VAD, no error,
       nothing. The mode is ON, the button is lit, and the microphone is never read.
       Resume explicitly and PROVE it is running before telling the operator anything. */
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    if (ctx.state === "suspended") {
      try { await ctx.resume(); } catch (e) {}
    }
    if (ctx.state !== "running") {
      // Say it, do not pretend. A silent dead mode is the worst possible outcome.
      try { stream.getTracks().forEach((t) => t.stop()); } catch (e) {}
      try { ctx.close(); } catch (e) {}
      who("ai", "⚠ live voice mode could not start: the audio context is " + ctx.state +
                " (the browser blocked audio without a fresh click). Click the speaker.");
      return;
    }
    const src = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const st = { stream: stream, ctx: ctx, src: src, node: node, chunks: [],
                 speaking: false, quiet: 0, startedAt: 0, speechRun: 0, frames: 0,
                 // 2026-12-05 (operator: "can you hear me" — no). The gate was a FIXED
                 // 0.012, but this microphone's speech peaks near 0.002, so NOTHING ever
                 // crossed it and live mode was deaf. Measure the room for a moment and
                 // set the gate from the actual noise floor instead of guessing.
                 noise: [], gate: LIVE_SPEECH_RMS, calibUntil: Date.now() + LIVE_CALIB_MS };
    node.onaudioprocess = (e) => _liveFrame(st, e);
    src.connect(node);
    /* 2026-12-05: DO NOT wire the microphone back into the speakers.
       `node.connect(ctx.destination)` made the operator's own voice come out of the
       laptop while the microphone was recording it again — a real acoustic loop that
       feeds the VAD its own output (and, on a phone, howls). A ScriptProcessorNode
       does need to be part of the graph to be pulled on some browsers, so it stays
       connected to a zero-gain sink: silence in the speaker, frames still flowing. */
    try {
      const sink = ctx.createGain();
      sink.gain.value = 0;
      node.connect(sink);
      sink.connect(ctx.destination);
    } catch (e) {
      // No sink available: a ScriptProcessor is still pulled by the graph on the
      // browsers that matter here, so leaving it connected to the source is enough.
    }
    _live = st;
    _liveOn = true;
    _livePaint();
    /* Prove the pipeline is ALIVE before promising a conversation. If no audio frame
       arrives within a second the mode is dead and the operator must be told, rather
       than left talking into a machine that shows a red button. */
    setTimeout(() => {
      if (_live !== st) return;                        // already left the mode
      if (st.frames > 0) return;                       // frames flow: all good
      who("ai", "⚠ live voice mode is ON but the microphone produced NO audio frames " +
                "for a second — the browser is not reading the device. Try again, or " +
                "pick another input in the system sound settings.");
      _livePaint();
    }, 1000);
    who("ai", "🎙 live voice mode ON — just talk. I stop the moment you start; " +
              "silence ends your turn.");
  } catch (e) {
    // No mic, or the operator denied it: say so once and leave the chat untouched.
    voiceHelp("Live mode needs the microphone: " + ((e && e.message) || e));
  }
}

function _liveStop() {
  _liveOn = false;
  const st = _live;
  _live = null;
  if (st) {
    try { st.node.disconnect(); st.src.disconnect(); } catch (e) {}
    try { st.stream.getTracks().forEach((t) => t.stop()); } catch (e) {}
    try { st.ctx.close(); } catch (e) {}
  }
  _livePaint();
}

/* -- 2. one audio frame: barge-in + end-of-utterance -------------------- */
function _liveFrame(st, e) {
  if (!_liveOn || _live !== st) return;
  st.frames = (st.frames || 0) + 1;      // proof of life, checked by the start guard
  const buf = e.inputBuffer.getChannelData(0);
  const rms = _liveRms(buf);
  const now = Date.now();

  // 2026-12-05: CALIBRATE first. What the mic hears while the operator is silent IS the
  // noise floor; speech must beat it by a ratio, and the gate is clamped so a very quiet
  // room cannot make it so low that breathing triggers it.
  if (now < st.calibUntil) {
    st.noise.push(rms);
    return;
  }
  if (st.noise && st.noise.length) {
    const sorted = st.noise.slice().sort((a, b) => a - b);
    const p90 = sorted[Math.floor(sorted.length * 0.9)] || 0;
    st.gate = Math.max(LIVE_FLOOR_RMS, Math.min(LIVE_SPEECH_RMS, p90 * LIVE_GATE_RATIO));
    st.noise = null;
  }
  let gate = st.gate || LIVE_SPEECH_RMS;

  /* ECHO GUARD (full duplex). While OUR voice is in the speaker it leaks back into
     the microphone; with the plain gate the assistant hears itself and cancels its
     own answer — "self barge-in", the defect that makes a voice agent unusable on a
     laptop without a headset. WebRTC echoCancellation is already requested, but it
     is best-effort and device-dependent, so we measure instead of trusting it.
     Only the BARGE-IN decision is raised: CAPTURING the operator keeps the normal
     gate, so a real interruption is still recorded in full even when it barely
     beats our own leak.
     The grace window matters because the ATTACK of our own voice is the loudest
     part of the leak — right after play() the cancel path has not converged, and
     judging there guarantees a false interruption on every answer. */
  const nowSpeaking = !!_speaking;
  if (nowSpeaking) {
    if (!st.playStartedAt) st.playStartedAt = now;
    if (now - st.playStartedAt < LIVE_ECHO_GRACE_MS) {
      gate = Infinity;              // our own attack is not the operator
      st.speechRun = 0;
    } else {
      gate = (st.gate || LIVE_SPEECH_RMS) * LIVE_ECHO_MULT;
    }
  } else if (st.playStartedAt) {
    st.playStartedAt = 0;           // the answer ended: reopen the normal gate
  }

  // The reply is speaking and the operator starts talking: BARGE IN. Stop the audio in
  // this very frame (no round trip), then abort the server turn so it stops thinking.
  const need = nowSpeaking ? LIVE_ECHO_FRAMES : LIVE_START_FRAMES;
  if (rms > gate) {
    st.speechRun++;
  } else {
    st.speechRun = 0;
  }
  if (st.speechRun >= need && (_speaking || _liveTurnRunning())) {
    // STOP THE CLIENT FIRST, always: the speaker has to go silent in this frame, not
    // after a network round trip. Only then ask the server to stop thinking — and the
    // counter resets AFTER both, so `_stopSpeaking()` stays literally adjacent to the
    // abort (f383848a7aa7 D3 pins that ORDER, and the order IS the guarantee).
    _stopSpeaking();
    if (_liveTurnRunning()) {
      api("POST", "/api/chat/abort", { all: false, session: sessionId }).catch(() => {});
    }
    st.speechRun = 0;
  }

  // Collect only while the operator is actually in an utterance, so the buffer does
  // not grow forever and a 3-second think-pause is not recorded as speech.
  if (rms > (st.gate || LIVE_SPEECH_RMS) || st.speaking) {
    if (!st.speaking) { st.speaking = true; st.startedAt = now; st.chunks = []; }
    st.chunks.push(new Float32Array(buf));
    st.quiet = 0;
  } else if (st.speaking) {
    st.quiet += 1;
    // keep a little tail so the last phoneme is not clipped
    st.chunks.push(new Float32Array(buf));
    if (st.quiet * 4096 / st.ctx.sampleRate * 1000 >= LIVE_END_MS) _liveFinishUtterance(st);
  }
  const dur = now - st.startedAt;
  if (st.speaking && dur > LIVE_MAX_MS) _liveFinishUtterance(st);
  _livePaint();
}

function _liveTurnRunning() {
  try { return !!runningSessions[sessionId]; } catch (e) { return false; }
}

/* -- 3. the utterance ended: transcribe, then STEER or SEND -------------- */
function _liveFinishUtterance(st) {
  if (!st.speaking) return;
  st.speaking = false;
  const chunks = st.chunks; st.chunks = [];
  let total = 0; chunks.forEach((c) => { total += c.length; });
  const rate = st.ctx.sampleRate;
  const ms = total / rate * 1000;
  /* 2026-12-05 (operator: "parlo e non succede assolutamente niente"). Every early
     return in this function was SILENT: the VAD lit the button, the utterance was
     captured, and then a short clip, a quiet clip or a missed gate ended it with
     nothing in the chat at all — indistinguishable from a dead feature. Each exit
     now says WHY. A diagnostic line is worth more than a clean silent return. */
  if (ms < LIVE_MIN_MS) {
    who("ai", "🎙 heard " + Math.round(ms) + " ms — too short to transcribe (min " +
              LIVE_MIN_MS + " ms). Hold the thought a moment longer.");
    return;
  }
  let peak = 0;
  chunks.forEach((c) => { for (let i = 0; i < c.length; i++) peak = Math.max(peak, Math.abs(c[i])); });
  // 2026-12-05: `gate` was a `const` local to _liveFrame — out of scope here, so this
  // line threw. Read the gate the frame loop tuned, off the state object.
  if (peak < (st.gate || LIVE_SPEECH_RMS)) {
    who("ai", "🎙 the clip was too quiet (peak " + peak.toFixed(4) + " vs gate " +
              (st.gate || LIVE_SPEECH_RMS).toFixed(4) + ") — nothing was sent.");
    return;
  }
  const all = new Float32Array(total);
  let o = 0; chunks.forEach((c) => { all.set(c, o); o += c.length; });
  const blob = _encodeWav(all, rate);
  const qs = authQS() ? "?" + authQS() : "";
  // 2026-12-05 (operator: "parlo, lampeggia rosso, e non parte mai niente"): this fetch
  // sent ONLY Content-Type. The route is token-gated, so it answered 401; the .then()
  // then threw on `j.text` of an error body and the trailing .catch() swallowed it.
  // The operator's speech was transcribed for nobody: the VAD worked, the audio was
  // captured, the upload was REJECTED. Send the bearer, and make failure VISIBLE.
  // 2026-12-05 (operator): "se parlo inglese deve usare l'inglese". Send the tag
  // explicitly (it/en from the ONE control) so an Italian phrase is not
  // transcribed as English-sounding text — whisper auto-detect falls back to
  // English on short phrases, so it is never relied on.
  const _lang = _sttLangHeader();
  fetch("/api/voice/stt" + qs, {
    method: "POST",
    headers: Object.assign({ "Content-Type": "audio/wav", "X-STT-Lang": _lang },
                          authHeaders()),
    body: blob,
  }).then((r) => {
    if (!r.ok) {
      who("ai", "⚠ transcription refused (HTTP " + r.status + ") — open the page with its token so voice can be sent");
      return null;
    }
    return r.json();
  }).then((j) => {
    if (!j) return;
    if (j.error) { who("ai", "⚠ transcription failed: " + j.error); return; }
    const text = (j && j.text || "").trim();
    if (!text) return;
    if (_liveTurnRunning()) {
      // The operator talked over a running answer: the new words STEER that turn, and
      // the queue shows them as a steer so the transcript matches what happened.
      // Deliberate exception to the box steer (which INTERRUPTS since 2026-12-09):
      // dictation appends to the answer being spoken over — interrupting on every
      // utterance would kill the turn the operator is talking to. Change only if
      // the operator asks for interrupt-on-speech.
      api("POST", "/api/chat/steer", { session: sessionId, message: text }).catch(() => {});
    } else {
      send(text);
    }
  }).catch(() => {});
}

if ($("speakBtn")) {
  /* 2026-12-05 (operator): a SHORT click toggles spoken replies; a HOLD (>=550 ms)
     enters LIVE VOICE MODE. Two gestures on one button, because the live mode has to
     live on the same control the operator already reaches for. */
  let _holdTimer = null, _wasHold = false;
  const _sb = $("speakBtn");
  _sb.addEventListener("pointerdown", (ev) => {
    if (ev.button && ev.button !== 0) return;
    _wasHold = false;
    _holdTimer = setTimeout(() => {
      _holdTimer = null;
      _wasHold = true;
      if (_liveOn) { _stopSpeaking(); _liveStop(); who("ai", "🎙 live voice mode OFF."); }
      else _liveStart();
    }, 550);
  });
  const _holdCancel = () => {
    if (_holdTimer) { clearTimeout(_holdTimer); _holdTimer = null; }
  };
  _sb.addEventListener("pointerup", _holdCancel);
  _sb.addEventListener("pointerleave", _holdCancel);
  _sb.addEventListener("pointercancel", _holdCancel);
  _sb.onclick = async () => {
    if (_wasHold) { _wasHold = false; return; }
    // In live mode a click LEAVES the mode (and silences whatever is speaking).
    if (_liveOn) {
      _stopSpeaking();
      _liveStop();
      who("ai", "🎙 live voice mode OFF.");
      return;
    }
    // Clicking while a reply is ALREADY speaking means "stop, I am interrupting you":
    // the first click silences the voice and leaves the toggle ON. A second click
    // (nothing playing) turns the feature OFF. The old code tried to stop an Audio
    // object that was never in the DOM, so this click did nothing at all.
    if (_speaking) {
      _stopSpeaking();
      _speakPaint();
      return;
    }
    _speakOn = !_speakOn;
    try { localStorage.setItem("lr.speakReplies", _speakOn ? "1" : "0"); } catch (e) {}
    if (!_speakOn) _stopSpeaking();
    _speakPaint();
    // Say it in words too: the colour alone was not enough to tell ON from OFF.
    if (_speakOn) {
      // 2026-12-19 (operator: "Fix the voice please"): ask the server BEFORE telling
      // the operator there is no voice. The cached value could be stale — a pack
      // installed AFTER this page opened — which made the toggle report "no voice
      // installed" while the server was already ready, so the operator believed the
      // feature was broken. Refresh first, then say the truth.
      await _speakInit();
      if (!_speakInfo || _speakInfo.enabled !== true) {
        who("ai", "🔇 reply voice is ON, but no voice is installed on the server" +
            ((_speakInfo && _speakInfo.reason) ? " (" + _speakInfo.reason + ")" : "") +
            " — the chat still works; put a voice pack in ~/.longrun/data/models.");
      } else {
        // 2026-12-19 (operator: "non viene riprodotta la risposta in audio"). Turning the
        // toggle ON speaks the LAST answer AT ONCE, inside this very click — the operator
        // hears the voice the moment they enable it, instead of waiting for a turn that
        // may never come; and because the play happens inside a gesture every browser
        // allows it. Speak BEFORE the notice, so the notice is not what gets read aloud.
        _speakLastAnswer();
        who("ai", "🔊 reply voice ON — the next answers will be spoken aloud" +
            ((_speakInfo.voices && _speakInfo.voices.length) ?
             " with " + _speakInfo.voices.length + " voice(s) available." : "."));
      }
    }
  };
  _speakPaint();
  _speakInit();
}

// M3: module exports
export { _micPath, _micPaint, _sttLang, _sttLangHeader, _sttRecLang, _rec, _recOn, VOICE_SILENCE_MS, voiceTlsOrigin, voiceSecureUrl, voiceHttpsReachable, voiceUpgrade, voiceHelp, closeVoiceHelp, _recSilence, _recSilenceStop, _abortDictation, _sttRec, _sttFallback, _sttSilence, _sttTimer, _sendEpoch, _sttFallbackStopCapture, _sttFallbackStop, micToggle, _speakOn, _speakInfo, _speakPaint, _speakInit, _speakText, _speaking, _stopSpeaking, _speakLastAnswer, _liveOn, _live, LIVE_SPEECH_RMS, LIVE_START_FRAMES, LIVE_FLOOR_RMS, LIVE_GATE_RATIO, LIVE_CALIB_MS, LIVE_END_MS, LIVE_MAX_MS, LIVE_MIN_MS, LIVE_ECHO_MULT, LIVE_ECHO_FRAMES, LIVE_ECHO_GRACE_MS, _liveBtn, _livePaint, _liveRms, _encodeWav, _liveStart, _liveStop, _liveFrame, _liveTurnRunning, _liveFinishUtterance, _bumpSendEpoch};

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _bumpSendEpoch() { return _sendEpoch++; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { closeVoiceHelp });
