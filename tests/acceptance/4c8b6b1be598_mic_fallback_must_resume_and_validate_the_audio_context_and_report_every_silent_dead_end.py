#!/usr/bin/env python3
"""4c8b6b1be598 — the whisper fallback must RESUME its AudioContext and REPORT a dead mic.

THE CASE (2026-12-09, operator: "il microfono non funziona, ne inglese ne italiano").
The server is green: `voice_stt` transcribes an Italian and an English sentence at
lang=''/'it'/'en' (probe_voice_e2e.py). So the defect is client-side, and it is this:

`micToggle` -> no Web Speech API (or a recogniser error) -> `_sttFallback(why)`. That
function AWAITS `getUserMedia` before constructing the AudioContext, so the user gesture
is already gone and a browser is free to create the context SUSPENDED. A suspended
context never calls `onaudioprocess`: ZERO frames. The silence counter never grows, the
silence timer never fires, `_sttFallbackStop` is never reached — and nothing is said.
The ring lights up, the operator speaks, and nothing at all happens. Measured by running
the REAL `_sttFallback` source in node against a fake suspended context:

    ctxState=suspended -> frames=0 voiceHelp=0 who=0 stopCalls=0   (NOTHING REPORTED)
    ctxState=running   -> frames=30 stopCalls=6

`_liveStart` already resumes and validates its context (test a1983ec7c099); the fallback
never got the same treatment. The test drives the REAL function, not a grep: it runs the
extracted source against a fake AudioContext and counts what the operator would see.

Run: python tests/acceptance/4c8b6b1be598_mic_fallback_must_resume_and_validate_the_audio_context_and_report_every_silent_dead_end.py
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


fallback = _between("async function _sttFallback(why)", "let _sttSilence = 0, _sttTimer = null;")
stop = _between("function _sttFallbackStopCapture()", "async function micToggle()")

check("A1 _sttFallback was found", bool(fallback), len(fallback))
check("A2 _sttFallbackStop was found", bool(stop), len(stop))

# =====================================================================
# B. DRIVE THE REAL FUNCTION against a fake AudioContext.
#    Three scenarios, in the terms the operator experiences them.
# =====================================================================
DRIVER = r"""
const fs = require("fs");
const fnSrc = fs.readFileSync(process.argv[2], "utf8");
const stopSrc = fs.readFileSync(process.argv[3], "utf8");
/* The module's own top-level `const` declarations, extracted from the REAL
   source by the python half (2026-12-19): the prelude used to duplicate them by
   hand, so `_STT_SILENCE_FRAMES` arrived in 07-voice.js and the pin died with a
   ReferenceError — a red pin everybody learned to argue away. Reading them back
   means a new constant cannot break the driver again. */
const constSrc = fs.readFileSync(process.argv[4], "utf8");
/* Headroom past the module's own stop threshold: the loop must OVERSHOOT it so
   `_sttFallbackStop` is actually reached, never merely approached. */
const _STARTUP_SLACK_FRAMES = 20;

/* `canResume:false` models the browser that refuses to resume without a gesture:
   the context stays suspended and NO frame is ever delivered. */
function scenario(canResume, deliverFrames) {
  const log = { help: [], who: [], frames: 0, stopCalls: 0, timers: [], procs: [],
                resumeCalls: 0, ctx: null, sttFrames: -1 };
  const prelude = `
    let _sttRec = null, _sttSilence = 0, _sttTimer = null, _micPath = "";
    function _micPaint() {}
    function voiceHelp(r) { __log.help.push(String(r)); }
    function who(a, m) { __log.who.push(String(m)); }
    const $ = () => ({ classList: { add() {}, remove() {} }, value: "", placeholder: "",
                       dispatchEvent() {} });
    const navigator = { mediaDevices: { getUserMedia: async () =>
      ({ getTracks: () => [{ stop() {} }] }) } };
    class FakeCtx {
      constructor() { this.state = "suspended"; this.sampleRate = 48000; __log.ctx = this; }
      createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
      createScriptProcessor() {
        const p = { onaudioprocess: null, connect() {}, disconnect() {} };
        __log.procs.push(p); return p;
      }
      createGain() { return { gain: { value: 1 }, connect() {}, disconnect() {} }; }
      close() {}
      resume() { __log.resumeCalls++; if (__canResume) this.state = "running";
                 return Promise.resolve(); }
    }
    const window = { AudioContext: FakeCtx };
    const AudioContext = FakeCtx;
    function setInterval(f, ms) { __log.timers.push(f); return 1; }
    /* The capture teardown calls clearInterval exactly once: that is the observable
       proof the capture STOPPED itself, without stubbing the real stop function (a
       later declaration of the same name would be shadowed by the real one). */
    function clearInterval() { __log.stopCalls++; }
    function _encodeWav() { return new Blob([new ArrayBuffer(44)], { type: "audio/wav" }); }
    function authQS() { return ""; }
    function authHeaders() { return {}; }
    function _sttLangHeader() { return ""; }
    async function fetch() { return { ok: true, json: async () => ({ text: "x" }) }; }
    const _sendEpoch = 0;
  `;
  /* The module's own constants are evaluated AFTER the stubs exist and INSIDE the
     same function scope as the code under test, so the frame count this loop reads
     and the threshold the code compares against can never disagree. A constant
     that cannot be resolved lands as -1 and FAILS check B0c instead of quietly
     looping a hardcoded 40 times over a capture that would never stop. */
  const body = prelude + "\n" + constSrc +
    "\n__log.sttFrames = (typeof _STT_SILENCE_FRAMES === \"number\") ?\n" +
    "  _STT_SILENCE_FRAMES : -1;" +
    "\n" + fnSrc + "\n" + stopSrc +
    "\nreturn _sttFallback('probe');";
  const f = new Function("__log", "__canResume", body);
  return f(log, canResume).then(() => {
    const proc = log.procs[0];
    /* A suspended context delivers ZERO frames. A running one delivers them, and
       silence (peak 0) grows the silence counter exactly as a quiet room would. */
    /* A suspended context delivers ZERO frames; only a RUNNING one does. */
    const live = deliverFrames && log.ctx && log.ctx.state === "running";
    const _loops = log.sttFrames > 0 ? log.sttFrames + _STARTUP_SLACK_FRAMES : 0;
    for (let k = 0; k < _loops; k++) {
      if (live && proc && proc.onaudioprocess) {
        proc.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(4096) } });
        log.frames++;
      }
      log.timers.forEach((t) => t());
    }
    return log;
  });
}

(async () => {
  const out = {};
  /* 1. the context refuses to resume: the operator must be TOLD, not left waiting. */
  out.cannotResume = await scenario(false, false);
  /* 2. the context resumes: capture must actually run and the mic must stop itself. */
  out.resumed = await scenario(true, true);
  console.log(JSON.stringify(out));
})();
"""


def _module_consts(text):
    """The module's top-level `const X = ...;` declarations, verbatim.

    A declaration is read to its REAL end — tracking strings and bracket depth — so
    a multi-line literal or a `data:` URL carrying a `;` inside the string is copied
    whole instead of being cut at the first semicolon on the line.
    """
    out = []
    i = 0
    text = "\n" + text      # a declaration on line 1 must count too
    while True:
        # a declaration starts at column 0 of its own line
        i = text.find("\nconst ", i)
        if i < 0:
            break
        i += 1
        j, depth, quote = i, 0, ""
        while j < len(text):
            ch = text[j]
            if quote:
                if ch == "\\":
                    j += 1
                elif ch == quote:
                    quote = ""
            elif ch in "'\"`":
                quote = ch
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == ";" and depth == 0:
                j += 1
                break
            j += 1
        out.append(text[i:j])
        i = j
    return "\n".join(out)


def run_scenarios():
    d = tempfile.mkdtemp(prefix="sf-voice-")
    drv = os.path.join(d, "drv.js")
    fns = os.path.join(d, "fn.js")
    stp = os.path.join(d, "stop.js")
    cns = os.path.join(d, "consts.js")
    with open(drv, "w", encoding="utf-8") as f:
        f.write(DRIVER)
    # Import the module's own constants, names outside the trimmed region
    # included: the driver must judge the code, not a copy that fell behind.
    with open(fns, "w", encoding="utf-8") as f:
        f.write(fallback)
    with open(stp, "w", encoding="utf-8") as f:
        f.write(stop)
    with open(cns, "w", encoding="utf-8") as f:
        f.write(_module_consts(src))
    r = subprocess.run(["node", drv, fns, stp, cns],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return None, (r.stderr or "")[:600]
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]), ""
    except Exception as e:
        return None, "%s :: %s" % (e, (r.stdout or "")[:200])


res, err = run_scenarios()
check("B0 the real _sttFallback runs in node", res is not None, err)
if res:
    check("B0b the suspended context really stayed suspended",
          res["cannotResume"]["ctx"]["state"] == "suspended",
          res["cannotResume"]["ctx"]["state"])
    # The driver's loop bound is READ from this constant, so an unresolvable one
    # must FAIL here rather than silently looping a hardcoded count over a capture
    # that would never stop.
    check("B0c the module's own _STT_SILENCE_FRAMES was resolved",
          res["resumed"].get("sttFrames", -1) > 0,
          res["resumed"].get("sttFrames"))
if res:
    nr = res["cannotResume"]
    rs = res["resumed"]

    # --- the resume itself: the fix that makes the mic work at all -------------
    check("B1 the fallback ASKS the context to resume", nr["resumeCalls"] >= 1,
          "resumeCalls=%d" % nr["resumeCalls"])
    check("B2 a context that stays suspended is VALIDATED, not assumed",
          "state" in fallback and "running" in fallback,
          "no ctx.state check in _sttFallback")
    # --- no silent dead end: the operator is told WHY --------------------------
    reported = nr["help"] + nr["who"]
    check("B3 a context that never runs is REPORTED (no silent no-op)",
          len(reported) >= 1, "voiceHelp=%d who=%d" % (len(nr["help"]), len(nr["who"])))
    check("B4 the report names the audio context, not a generic failure",
          any("audio" in m.lower() or "context" in m.lower() or "microphone" in m.lower()
              for m in reported), reported[:1])
    # --- and when it DOES run, capture must work -------------------------------
    check("B5 with a resumed context the frames really flow", rs["frames"] > 0,
          "frames=%d" % rs["frames"])
    check("B6 the capture stops itself (a capped capture, not an endless one)",
          rs["stopCalls"] >= 1, "stopCalls=%d" % rs["stopCalls"])

# =====================================================================
# C. the other silent dead end: a clip too short to transcribe
# =====================================================================
i = stop.find("if (total < rate * 0.2)")
short = stop[i:(i + 400)] if i >= 0 else ""
check("C1 a too-short clip does not return silently",
      bool(short) and "return;" in short and ("who(" in short or "voiceHelp(" in short),
      short.strip()[:110])

# =====================================================================
# D. the live path keeps its own protection (no regression)
# =====================================================================
check("D1 _liveStart still resumes its context", "ctx.resume()" in src)
check("D2 the encoder is still defined once", src.count("function _encodeWav") == 1,
      src.count("function _encodeWav"))

# =====================================================================
# E. the whole module still parses
# =====================================================================
r = subprocess.run(["node", "--check", VOICE], capture_output=True, text=True)
check("E1 07-voice.js parses", r.returncode == 0, (r.stderr or "")[:300])

print()
passed = sum(1 for x in RESULTS if x)
print("4c8b6b1be598: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
