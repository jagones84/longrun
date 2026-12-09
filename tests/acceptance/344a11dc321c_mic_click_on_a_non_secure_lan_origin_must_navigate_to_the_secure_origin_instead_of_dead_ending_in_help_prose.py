#!/usr/bin/env python3
"""344a11dc321c — the mic click on a non-secure LAN origin must OPEN the secure origin.

THE CASE (measured 2026-12-09 in a REAL browser, chrome-devtools MCP, isolated Chrome).
The operator opens the WebUI as `http://192.168.1.37:8790` (a LAN address, NOT
localhost). On that origin the browser reports:

    isSecureContext = false
    navigator.mediaDevices = UNDEFINED      (MDN: hidden in insecure contexts)
    navigator.mediaDevices.getUserMedia = UNDEFINED

So no page on that origin can capture audio. The server ALSO serves TLS on the next
port (`https://192.168.1.37:8791`, self-signed CN=longrun), where the SAME page reports
`isSecureContext=true` and `getUserMedia` PRESENT — measured, and clicking the mic there
really starts it (`_micPath="browser"`).

`micToggle` on the insecure origin does this:

    if (await voiceHttpsReachable()) { location.assign(voiceSecureUrl("voice=1")); return; }
    voiceHelp("Voice input is blocked on an insecure origin.");

`voiceHttpsReachable()` is a `no-cors` fetch to the TLS port; it REJECTS on an untrusted
handshake, which is exactly the state of a self-signed certificate BEFORE the operator
accepts it once. So the probe is false, the navigation never happens, and the operator
gets a wall of prose — the "nothing works, neither language" report. Measured console on
that click: `net::ERR_CERT_AUTHORITY_INVALID`.

THE FIX. A self-signed certificate is accepted by a top-level NAVIGATION (the browser
shows its interstitial once and the operator clicks through); it is NOT accepted by a
background fetch. So the mic click must NAVIGATE to the secure origin even when the probe
fails — that navigation IS the acceptance step — carrying the token and the session
(`voiceSecureUrl` already appends both). The prose stays as the explanation, but it is no
longer the only thing that happens.

This test DRIVES the real `micToggle` source in node: a fake insecure `window`, a fake
`fetch` that REJECTS (untrusted cert), and a fake `location`. It asserts the navigation
happens and that it preserves the token and session.

Run: python tests/acceptance/344a11dc321c_mic_click_on_a_non_secure_lan_origin_must_navigate_to_the_secure_origin_instead_of_dead_ending_in_help_prose.py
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


mic = _between("async function micToggle()", "$(\"micBtn\").onclick = micToggle;")
tls = _between("function voiceTlsOrigin()", "function voiceUpgrade()")

check("A1 micToggle was found", bool(mic), len(mic))
check("A2 the TLS-origin helpers were found", bool(tls), len(tls))

# =====================================================================
# B. DRIVE THE REAL micToggle on an INSECURE origin whose TLS probe FAILS.
# =====================================================================
DRIVER = r"""
const fs = require("fs");
const micSrc = fs.readFileSync(process.argv[2], "utf8");
const tlsSrc = fs.readFileSync(process.argv[3], "utf8");

/* `probeOk` decides what voiceHttpsReachable() answers. `false` models the
   self-signed certificate the operator has not accepted yet: the background
   no-cors fetch rejects, so the probe is false. */
function scenario(probeOk) {
  const log = { navigated: [], help: [], who: [], assign: [] };
  const prelude = `
    let _micPath = "", _recOn = false, _rec = null, _sendEpoch = 0;
    const VOICE_SILENCE_MS = 3000;
    function _micPaint() {}
    function _recSilenceStop() {}
    function voiceHelp(r) { __log.help.push(String(r)); }
    function who(a, m) { __log.who.push(String(m)); }
    function _sttFallback(w) { __log.who.push("fallback:" + w); }
    function _sttRecLang() { return "en-US"; }
    function $(id) { return { classList: { add() {}, remove() {} }, value: "",
                              placeholder: "", dispatchEvent() {} }; }
    const TOKEN = "tok-abc";
    const sessionId = "sess-1";
    const window = { isSecureContext: false, SpeechRecognition: null,
                     webkitSpeechRecognition: null };
    const location = {
      href: "http://192.168.1.37:8790/",
      hostname: "192.168.1.37",
      port: "8790",
      origin: "http://192.168.1.37:8790",
      assign(u) { __log.assign.push(String(u)); },
      replace(u) { __log.assign.push(String(u)); },
    };
    const fetch = () => __probeOk
      ? Promise.resolve({ ok: true })
      : Promise.reject(new TypeError("Failed to fetch"));
  `;
  const f = new Function("__log", "__probeOk",
                         prelude + tlsSrc + "\n" + micSrc + "\nreturn micToggle();");
  return f(log, probeOk).then(() => log);
}

(async () => {
  const out = {};
  out.untrusted = await scenario(false);   // self-signed, not accepted yet
  out.trusted = await scenario(true);      // certificate already accepted
  console.log(JSON.stringify(out));
})();
"""


def run_scenarios():
    d = tempfile.mkdtemp(prefix="sf-voice-origin-")
    drv = os.path.join(d, "drv.js")
    m = os.path.join(d, "mic.js")
    t = os.path.join(d, "tls.js")
    for p, s in ((drv, DRIVER), (m, mic), (t, tls)):
        with open(p, "w", encoding="utf-8") as f:
            f.write(s)
    r = subprocess.run(["node", drv, m, t], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return None, (r.stderr or "")[:700]
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]), ""
    except Exception as e:
        return None, "%s :: %s" % (e, (r.stdout or "")[:200])


res, err = run_scenarios()
check("B0 the real micToggle runs in node", res is not None, err)
if res:
    nr = res["untrusted"]
    tr = res["trusted"]

    # --- the defect: on an untrusted certificate the click must STILL go secure ----
    check("B1 an untrusted certificate still NAVIGATES to the secure origin",
          len(nr["assign"]) >= 1,
          "assign=%s help=%s" % (nr["assign"], nr["help"][:1]))
    if nr["assign"]:
        u = nr["assign"][0]
        check("B2 it goes to the https origin on port+1",
              u.startswith("https://192.168.1.37:8791/"), u)
        check("B3 it carries the token (auth survives the upgrade)",
              "token=tok-abc" in u, u)
        check("B4 it carries the session",
              "session=sess-1" in u, u)
        check("B5 it asks the secure page to start the mic",
              "voice=1" in u, u)
    # --- and the prose is no longer the ONLY outcome ------------------------------
    check("B6 the navigation happens BEFORE any help prose is shown",
          len(nr["assign"]) >= 1 and len(nr["help"]) == 0,
          "assign=%d help=%d" % (len(nr["assign"]), len(nr["help"])))

    # --- the already-trusted path keeps working -----------------------------------
    check("B7 a trusted certificate still navigates",
          len(tr["assign"]) >= 1, "assign=%s" % tr["assign"])
    if tr["assign"]:
        check("B8 the trusted path also carries token + session + voice=1",
              "token=tok-abc" in tr["assign"][0]
              and "session=sess-1" in tr["assign"][0]
              and "voice=1" in tr["assign"][0], tr["assign"][0])

# =====================================================================
# C. the secure URL builder really carries token + session (source contract)
# =====================================================================
check("C1 voiceSecureUrl appends the token", 'qs.push("token="' in src)
check("C2 voiceSecureUrl appends the session", 'qs.push("session="' in src)
check("C3 the TLS origin is host + (port+1)",
      "Number(u.port) + 1" in src)

# =====================================================================
# D. the module still parses
# =====================================================================
r = subprocess.run(["node", "--check", VOICE], capture_output=True, text=True)
check("D1 07-voice.js parses", r.returncode == 0, (r.stderr or "")[:300])

print()
passed = sum(1 for x in RESULTS if x)
print("344a11dc321c: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
