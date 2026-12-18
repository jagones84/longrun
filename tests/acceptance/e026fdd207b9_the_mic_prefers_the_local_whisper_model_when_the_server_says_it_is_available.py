#!/usr/bin/env python3
"""e026fdd207b9 — the mic must use the LOCAL whisper model, not the browser one.

THE CASE (operator, 2026-12-18): "non accetto questo stupido modello che traduce
quando parlo ... mantieni le due lingue italiano e inglese come prima ma usa un
modello migliore". `micToggle()` preferred the browser SpeechRecognition (Google's
/ the OS's STT) whenever it existed and reached the LOCAL whisper only on an error —
so the operator's microphone ran on the WEAK model while a large-v3-turbo on this
GPU sat one branch away. Both paths already take their language from the ONE it/en
control (`_sttLangHeader` / `_sttRecLang`), so switching the engine changes nothing
about the languages.

THE FIX: ask `/api/voice/status` (it already reports `stt.available`) and prefer the
local recorder when the server says whisper is there; the browser recognizer stays
the fallback when it is not.

This test DRIVES the real micToggle in node with a secure window that HAS
SpeechRecognition, twice: status says available -> the local recorder is used and the
browser recognizer is NOT started; status says unavailable -> the browser recognizer
is started as before.

Run: python3 tests/acceptance/e026fdd207b9_the_mic_prefers_the_local_whisper_model_when_the_server_says_it_is_available.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VOICE = os.path.join(REPO, "webui", "assets", "app", "07-voice.js")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


src = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""


def _between(start, end):
    i = src.find(start)
    if i < 0:
        return ""
    j = src.find(end, i + len(start))
    return src[i:(j if j >= 0 else len(src))]


mic = _between("async function micToggle()", '$("micBtn").onclick = micToggle;')

check("A1 the local-whisper preference lives beside micToggle", bool(mic), len(mic))
check("A2 it reads the server's own STT status route", "/api/voice/status" in mic)
check("A3 it judges the route's stt.available answer", "available" in mic)
check("A4 the preferred path is the LOCAL recorder", "_sttFallback(" in mic)
check("A5 the browser recognizer is still constructed somewhere (the fallback)",
      "_rec = new SR()" in mic)

# ---- B) drive the REAL micToggle in node --------------------------------------
DRIVER = r"""
const fs = require("fs");
const micSrc = fs.readFileSync(process.argv[2], "utf8");

function scenario(available) {
  const log = { fallback: [], rec: 0, who: [] };
  const prelude = `
    let _micPath = "", _recOn = false, _rec = null, _sendEpoch = 0;
    const VOICE_SILENCE_MS = 8000;
    function _micPaint() {}
    function _recSilenceStop() {}
    function _sttLang() { return "it"; }
    function _sttLangHeader() { return "it"; }
    function _sttRecLang() { return "it-IT"; }
    function voiceHelp(r) { __log.who.push("help:" + String(r)); }
    function who(a, m) { __log.who.push(String(m)); }
    function _sttFallback(w) { __log.fallback.push(String(w)); }
    function authQS() { return "token=t"; }
    function authHeaders() { return { Authorization: "Bearer t" }; }
    function $(id) { return { classList: { add() {}, remove() {} }, value: "",
                              placeholder: "", dispatchEvent() {},
                              dataset: {}, setAttribute() {} }; }
    function SysRec() { __log.rec += 1; this.start = () => {}; this.stop = () => {}; }
    const window = { isSecureContext: true, SpeechRecognition: SysRec };
    const sessionStorage = { getItem() { return null; }, setItem() {} };
    const location = { href: "https://h:8791/", assign() {}, replace() {} };
    const fetch = (u) => Promise.resolve({
      ok: true,
      json: () => Promise.resolve({ stt: { available: __available } }),
    });
  `;
  const f = new Function("__log", "__available",
                         prelude + micSrc + "\nreturn micToggle();");
  return f(log, available).then(() => log);
}

(async () => {
  console.log(JSON.stringify({ on: await scenario(true), off: await scenario(false) }));
})();
"""


def run_scenarios():
    d = tempfile.mkdtemp(prefix="sf-mic-whisper-")
    drv = os.path.join(d, "drv.js")
    m = os.path.join(d, "mic.js")
    for p, s in ((drv, DRIVER), (m, mic)):
        with open(p, "w", encoding="utf-8") as f:
            f.write(s)
    r = subprocess.run(["node", drv, m], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return None, (r.stderr or "")[:600]
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]), ""
    except Exception as e:
        return None, "%s :: %s" % (e, (r.stdout or "")[:300])


out, err = run_scenarios()
check("B0 the real micToggle runs in node", out is not None, err)
if out:
    on, off = out["on"], out["off"]
    check("B1 status available -> the LOCAL whisper recorder is used",
          len(on["fallback"]) >= 1, on["fallback"])
    check("B2 with the local model preferred the browser recognizer is NOT started",
          on["rec"] == 0, on["rec"])
    check("B3 the language tag still comes from the ONE it/en control",
          "function _sttRecLang()" in src and "lr.sttLang" in src)
    check("B4 status unavailable -> the browser recognizer is started as before",
          off["rec"] == 1, off["rec"])
    check("B5 and the local recorder is not silently invoked then",
          len(off["fallback"]) == 0, off["fallback"])

# ---- C) the it/en control still reaches BOTH paths ----------------------------
check("C1 the whisper upload still sends the control's language",
      "_sttLangHeader()" in _between("async function _sttFallbackStop()",
                                      "$(\"micBtn\").onclick"))
check("C2 the browser recognizer still asks the same control",
      "_sttRecLang()" in mic)

print()
print("e026fdd207b9: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if RESULTS and all(RESULTS) else 1)
