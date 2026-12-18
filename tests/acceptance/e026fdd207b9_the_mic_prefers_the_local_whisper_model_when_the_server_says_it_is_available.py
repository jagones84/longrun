#!/usr/bin/env python3
"""e026fdd207b9 — the mic must use the LOCAL whisper model, not the browser one.

THE CASE (operator, 2026-12-18): "non accetto questo stupido modello che traduce
quando parlo ... mantieni le due lingue italiano e inglese come prima ma usa un
modello migliore". `micToggle()` preferred the browser SpeechRecognition (Google's /
the OS STT) whenever it existed and reached the LOCAL whisper only on an error — so
the operator's microphone ran on the WEAK model while a large-v3-turbo on this GPU
sat one branch away. Both paths already take their language from the ONE it/en
control (`_sttLangHeader` / `_sttRecLang`), so switching the engine changes nothing
about the languages.

This test DRIVES the real micToggle in node on a secure window that HAS
SpeechRecognition:
  * status says `stt.available` -> the local recorder is used, the recognizer is NOT
    started, and the language the local path will upload is the control's;
  * status says unavailable -> the browser recognizer is started as before;
  * the probe FAILS (rejected fetch) -> the recognizer is used, and the next click
    asks again (a transient error must not pin the weak engine for the page load);
  * a second click while the probe is in flight does not start a second capture.

Run: python3 tests/acceptance/e026fdd207b9_the_mic_prefers_the_local_whisper_model_when_the_server_says_it_is_available.py
"""
import json
import os
import re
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
# A check must judge CODE, not prose: the block that explains the preference is a
# comment right next to the code and would satisfy any substring test on its own.
code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
code = re.sub(r"(?<!:)//[^\n]*", "", code)


def _between(text, start, end):
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(end, i + len(start))
    return text[i:(j if j >= 0 else len(text))]


MIC = 'async function micToggle()'
END = '$("micBtn").onclick = micToggle;'
mic = _between(code, MIC, END)
probe = _between(code, "async function _localSttPreferred()", END)

check("A0 both micToggle and the preference probe were found (fail fast on a rename)",
      bool(mic) and bool(probe) and END in code, (len(mic), len(probe)))
check("A1 the probe reads the server's own STT status route",
      "/api/voice/status" in probe)
check("A2 it judges the route's stt.available answer", "stt.available" in probe)
check("A3 a non-2xx answer is not treated as 'no whisper'", "r.ok" in probe)
check("A4 the preferred path enters the LOCAL recorder",
      "_sttFallback(\"local-model-preferred\")" in mic)
check("A5 only a DEFINITIVE yes is cached (no permanent negative cache)",
      "_localSttOk = true" in probe and "_localSttOk = false" not in probe,
      "_localSttOk = false" in probe)
check("A6 an in-flight probe is shared, and a second click cannot double-start",
      "_localSttProbe" in probe and "_localProbing" in mic)

# ---- B) drive the REAL micToggle in node --------------------------------------
DRIVER = r"""
const fs = require("fs");
const micSrc = fs.readFileSync(process.argv[2], "utf8");
const probeSrc = fs.readFileSync(process.argv[3], "utf8");

/* mode: "on" (status available) | "off" (status unavailable) | "err" (fetch rejects) */
function scenario(mode) {
  const log = { fallback: [], rec: 0, statusCalls: 0, help: [], who: [], started: [] };
  const prelude = `
    let _micPath = "", _recOn = false, _rec = null, _sendEpoch = 0;
    let _sttRec = null, _sttSilence = 0, _sttTimer = null;
    const VOICE_SILENCE_MS = 8000;
    function _micPaint() {}
    function _recSilenceStop() {}
    function _sttLang() { return "it"; }
    function _sttLangHeader() { return "it"; }
    function _sttRecLang() { return "it-IT"; }
    function voiceHelp(r) { __log.help.push(String(r)); }
    function who(a, m) { __log.who.push(String(m)); }
    function _sttFallback(w) { __log.fallback.push(String(w));
      __log.started.push({ why: String(w), lang: _sttLangHeader() }); }
    function _sttFallbackStop() { __log.fallback.push("STOP"); }
    function authQS() { return "token=t"; }
    function authHeaders() { return { Authorization: "Bearer t" }; }
    function $(id) { return { classList: { add() {}, remove() {} }, value: "",
                              placeholder: "", dispatchEvent() {},
                              dataset: {}, setAttribute() {} }; }
    function SysRec() { __log.rec += 1; this.start = () => {}; this.stop = () => {}; }
    const window = { isSecureContext: true, SpeechRecognition: SysRec };
    const sessionStorage = { getItem() { return null; }, setItem() {} };
    const location = { href: "https://h:8791/", assign() {}, replace() {} };
    const fetch = (u) => {
      __log.statusCalls += 1;
      if (__mode === "err") return Promise.reject(new TypeError("Failed to fetch"));
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ stt: { available: __mode === "on" } }),
      });
    };
  `;
  const f = new Function("__log", "__mode",
                         prelude + micSrc + "\n" + probeSrc + "\nreturn micToggle();");
  return f(log, mode).then(() => log);
}

(async () => {
  const out = {};
  out.on = await scenario("on");
  out.off = await scenario("off");
  out.err = await scenario("err");
  console.log(JSON.stringify(out));
})();
"""


def run_scenarios():
    with tempfile.TemporaryDirectory(prefix="sf-mic-whisper-") as d:
        drv = os.path.join(d, "drv.js")
        m = os.path.join(d, "mic.js")
        p = os.path.join(d, "probe.js")
        for path, text in ((drv, DRIVER), (m, mic), (p, probe)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        r = subprocess.run(["node", drv, m, p], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return None, (r.stderr or "")[:600]
        try:
            return json.loads(r.stdout.strip().splitlines()[-1]), ""
        except Exception as e:
            return None, "%s :: %s" % (e, (r.stdout or "")[:300])


out, err = run_scenarios()
check("B0 the real micToggle + probe run in node", out is not None, err)
if out:
    on, off, errs = out["on"], out["off"], out["err"]
    check("B1 status available -> the LOCAL whisper recorder is used",
          len(on["fallback"]) >= 1, on["fallback"])
    check("B2 with the local model preferred the browser recognizer is NOT started",
          on["rec"] == 0, on["rec"])
    check("B3 the local path carries the control's language (it)",
          bool(on["started"]) and on["started"][0]["lang"] == "it", on["started"])
    check("B4 status unavailable -> the browser recognizer is started as before",
          off["rec"] == 1, off["rec"])
    check("B5 and the local recorder is not invoked then",
          len(off["fallback"]) == 0, off["fallback"])
    check("B6 a FAILED probe falls back to the recognizer instead of dead-ending",
          errs["rec"] == 1, errs["rec"])
    check("B7 the failed probe asked the server exactly once (not a retry storm)",
          errs["statusCalls"] == 1, errs["statusCalls"])

# ---- C) the it/en control still reaches BOTH paths ----------------------------
STOPFN = _between(code, "async function _sttFallbackStop()", END)
check("C1 the whisper upload still sends the control's language",
      "_sttLangHeader()" in STOPFN)
check("C2 the browser recognizer still asks the same control",
      "_sttRecLang()" in mic)
check("C3 the it/en control itself is untouched (it/en only, no auto)",
      "lr.sttLang" in src and '=== "it"' in src and '=== "en"' in src)

print()
print("e026fdd207b9: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if RESULTS and all(RESULTS) else 1)
