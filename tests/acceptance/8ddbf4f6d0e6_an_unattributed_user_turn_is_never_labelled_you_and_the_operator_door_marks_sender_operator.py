#!/usr/bin/env python3
"""8ddbf4f6d0e6 — an UNATTRIBUTED user turn is never painted as the operator's YOU.

2026-01-01 (operator order, Telegram): *"i cant accept messages sent by external or
other agents with no identifications (they appear sent as YOU) but its not me"*.
Measured: sessions/453ea227daa3.json message[0] carries NO `sender`, NO `sender_session`
and NO `[harness] ` mark, and `who()` labelled every `role === "user"` turn with an
empty sender as "YOU" — so a message the operator never typed was asserted to be his.

Locked here:
  A. the label is decided from the source the server recorded and FAILS CLOSED: a
     user turn with no recorded source reads `unattributed`, never `YOU`;
  B. `YOU` needs POSITIVE identification — the operator door (the composer, the
     queued/pending echo, a UI slash command, /restart) passes OPERATOR_SRC;
  C. the delegated `sender · subjob` attribution and the `[harness] ` notice branch
     keep their old shapes; an unattributed turn is not a dot-rail prompt;
  D. EXECUTED: the real `who()` (node, fake DOM) renders each of those cases — the
     live feed and the reload path both go through it.

Deterministic, no browser, no server. Run:
    python3 tests/acceptance/8ddbf4f6d0e6_an_unattributed_user_turn_is_never_labelled_you_and_the_operator_door_marks_sender_operator.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _app(name):
    with open(os.path.join(REPO, "webui", "assets", "app", name), encoding="utf-8") as f:
        return f.read()


def _css():
    with open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8") as f:
        return f.read()


def _who():
    t = _app("03-pwa.js")
    i = t.find("function who(")
    if i < 0:
        return ""
    d = 0
    for k in range(t.find("{", i), len(t)):
        if t[k] == "{":
            d += 1
        elif t[k] == "}":
            d -= 1
            if not d:
                return t[i:k + 1]
    return ""


# --- A: fail-closed label rule in the renderer ------------------------------
check("A1 the old unconditional YOU default is gone",
      ': (role === "user" ? "YOU" : "");' not in _who(), _who()[:200])
check("A2 an unidentified user turn gets the distinct unattributed label",
      '"unattributed"' in _who() and 'role === "user"' in _who(), _who()[:200])
check("A3 YOU needs POSITIVE identification from the operator door",
      "OPERATOR_SRC" in _who() and "_snd === OPERATOR_SRC" in _who()
      and '(_op ? "YOU"' in _who(), _who()[:200])
check("A4 the constant is defined and exported by 03-pwa.js",
      'const OPERATOR_SRC = "operator";' in _app("03-pwa.js")
      and "OPERATOR_SRC}" in _app("03-pwa.js").split("// M3: module exports")[1][:2000])
check("A6 a delegated turn (subjob) never claims the operator token",
      "_snd === OPERATOR_SRC && !subjob" in _who(), _who()[:200])
check("A5 an unattributed turn is NOT dressed as a delegated bubble",
      '(_aff ? " deleg" : "")' in _who() and '(_unatt ? " unatt" : "")' in _who(), _who()[:200])

# --- B: the operator door opts in (every path the operator TYPES in) --------
check("B1 the composer send marks its own bubble as the operator's",
      "null, OPERATOR_SRC," in _app("08-slash-send.js"),
      [ln for ln in _app("08-slash-send.js").splitlines() if "OPERATOR_SRC" in ln][:3])
check("B2 the pending/queued echo (repaint bridge) marks it too",
      'who("user", p.text, p.ts, OPERATOR_SRC)' in _app("05-transcript.js"),
      [ln for ln in _app("05-transcript.js").splitlines() if "OPERATOR_SRC" in ln][:3])
check("B3 a queued STEER the operator typed marks it too",
      '"🎯 steer: " + done.text' in _app("05-transcript.js")
      and any("done.text" in ln and "OPERATOR_SRC" in ln
              for ln in _app("05-transcript.js").splitlines()))
check("B4 the UI slash-command echo and the local steer echo mark it too",
      _app("08-slash-send.js").count("OPERATOR_SRC") >= 3,
      [ln for ln in _app("08-slash-send.js").splitlines() if "OPERATOR_SRC" in ln][:5])
check("B5 /restart's own row is the operator's (he typed the command)",
      "null, OPERATOR_SRC" in _app("14-models-approvals.js")
      and 'who("user", "/restart"' in _app("14-models-approvals.js"),
      [ln for ln in _app("14-models-approvals.js").splitlines() if "OPERATOR_SRC" in ln][:3])
check("B6 the three modules import OPERATOR_SRC from 03-pwa.js",
      all("OPERATOR_SRC" in m().split("from './03-pwa.js'")[0].splitlines()[-1]
          for m in (lambda: _app("05-transcript.js"), lambda: _app("08-slash-send.js"),
                    lambda: _app("14-models-approvals.js"))))

# --- C: the paths that may NOT claim the operator ---------------------------
check("C1 the live feed passes the RECORDED sender, never a hardcoded YOU",
      'who("user", clean, null, d.sender' in _app("15-feed.js")
      and 'who("user", "🎯 steer: " + t, null, d.sender' in _app("15-feed.js")
      and "OPERATOR_SRC" not in _app("15-feed.js"))
check("C2 the reload path passes the STORED sender (m.sender), never a hardcoded YOU",
      'who("user", _txt, m.ts, m.sender, m.subjob' in _app("10-session-actions.js")
      and 'who("user", m.content, m.ts, m.sender, m.subjob' in _app("10-session-actions.js")
      and "OPERATOR_SRC" not in _app("10-session-actions.js"))
check("C3 the stream steer of an own turn takes the payload's sender too",
      'who("user", "🎯 steer: " + _t, null, d.sender' in _app("08-slash-send.js"),
      [ln for ln in _app("08-slash-send.js").splitlines() if 'steer: " + _t' in ln][:3])
check("C4 the dot rail offers prompts only for operator turns (not .unatt)",
      ".msg.user:not(.deleg):not(.unatt)" in _app("03-pwa.js")
      and "only operator-authored prompts get dots" in _app("03-pwa.js"))
check("C5 an unattributed bubble loses the operator accent (CSS)",
      ".msg.user.unatt .who" in _css() and ".msg.user.unatt .bubble" in _css())
check("C6 the [harness] notice branch and the delegated label are intact",
      "_afterSteer.startsWith(_HM)" in _who() and "sender + (subjob" not in _who()
      and '(subjob ? " · " + subjob : "")' in _who())

def _unmarked_user_paints():
    """Every live who("user", …) call must name a recorded source: OPERATOR_SRC (the
    operator's own door) or the payload/stored sender (d.sender / m.sender). A call
    with neither is by definition the defect this branch removes."""
    import glob
    bad = []
    for p in sorted(glob.glob(os.path.join(REPO, "webui", "assets", "app", "*.js"))):
        with open(p, encoding="utf-8") as fh:
            for i, ln in enumerate(fh, 1):
                s = ln.strip()
                if 'who("user",' not in ln or s.startswith("//") or s.startswith("*"):
                    continue
                if not (("OPERATOR_SRC" in ln) or ("d.sender" in ln) or ("m.sender" in ln)):
                    bad.append("%s:%d %s" % (os.path.basename(p), i, s[:90]))
    return bad


check("C7 the WHOLE CLASS: no user bubble is painted without a recorded source",
      not _unmarked_user_paints(), _unmarked_user_paints()[:5])

# --- D: EXECUTED — the real who() on a fake DOM -----------------------------
def _run_who_cases():
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const m = src.match(/const OPERATOR_SRC = ("[^"]*");/);
if (!m) throw new Error("missing OPERATOR_SRC");
global.OPERATOR_SRC = JSON.parse(m[1]);   // who() resolves the sourced constant here
function fakeEl(sets) {
  return new Proxy(function () {}, {
    get(t, k) {
      if (k === "__sets") return sets;
      if (k === "dataset") return {};
      if (k === "textContent") return sets.textContent || "";
      return (...a) => fakeEl(sets);
    },
    set(t, k, v) { sets[k] = v; return true; },
  });
}
const created = [];
const appended = [];
global.document = { createElement: (t) => { const s = {}; created.push(s); return fakeEl(s); } };
global._logAppend = (n) => appended.push(n);
global._linkJobsIn = () => {};
global._whoLink = () => {};
global.itemCopyBtn = () => fakeEl({});
global.renderAnswerBubble = () => {};
global.copyBtn = () => {};
global._retryTurn = () => {};
global.scroll = () => {};
global.esc = (s) => String(s == null ? "" : s);
global._dateSpan = () => "";
global._setActiveNodeId = () => {};
global._setActiveScope = () => {};
global._turnGroupAppend = () => {};
global._turnGroupClose = () => {};
global._turnGroupAppendWithTurn = () => {};
global._turnStart = () => false;
global.buildDotRail = () => {};
global._chatSearchScheduleRefresh = () => {};
global._jobNotice = () => null;
global.PREVIEW_MARK_G = /x/g;
eval(grab("who"));
function label(node) {
  const sets = (node && node.__sets) || {};
  const html = String(sets.innerHTML || "");
  const mm = html.match(/class="who-lbl">([^<]*)</);
  return { lbl: mm ? mm[1] : "", cls: sets.className || "" };
}
const out = {};
out.unattributed = label(who("user", "text another agent wrote", 1));
out.operator = label(who("user", "text I typed", 1, OPERATOR_SRC));
out.delegated = label(who("user", "aim", 1, "A8 (Master)", "J6.1", null, "s-8"));
out.spoof = label(who("user", "aim", 1, OPERATOR_SRC, "J6.1"));
out.plainAi = label(who("ai", "answer", 1));
const note = who("user", "[harness] [tasks] job J1 FINISHED", 1);
out.harness = { cls: (note && note.__sets && note.__sets.className) || "",
               text: String((note && note.__sets && note.__sets.textContent) || "") };
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(js)
        jsfile = f.name
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "app", "03-pwa.js")],
                       capture_output=True, text=True, timeout=60)
    try:
        return json.loads(p.stdout.strip() or "{}")
    except ValueError:
        return {}


if shutil.which("node"):
    J = _run_who_cases()
    un = J.get("unattributed") or {}
    check("D1 an unidentified user turn renders `unattributed`, NOT `YOU`",
          un.get("lbl") == "unattributed", str(un.get("lbl")))
    check("D2 and it is marked .unatt, not .deleg",
          "unatt" in str(un.get("cls")) and "deleg" not in str(un.get("cls")), str(un.get("cls")))
    op = J.get("operator") or {}
    check("D3 the operator's own turn keeps the YOU label and no .deleg/.unatt",
          op.get("lbl") == "YOU" and "deleg" not in str(op.get("cls"))
          and "unatt" not in str(op.get("cls")), json.dumps(op)[:160])
    sp = J.get("spoof") or {}
    check("D7 a delegated turn carrying the operator token still reads as delegated",
          sp.get("lbl") == "operator · J6.1" and "deleg" in str(sp.get("cls"))
          and sp.get("lbl") != "YOU", json.dumps(sp)[:160])
    de = J.get("delegated") or {}
    check("D4 a delegated turn keeps `sender · subjob` and .deleg",
          de.get("lbl") == "A8 (Master) · J6.1" and "deleg" in str(de.get("cls")),
          json.dumps(de)[:160])
    ai = J.get("plainAi") or {}
    check("D5 an answer still carries NO label (header stays gone)",
          ai.get("lbl") == "", json.dumps(ai)[:120])
    hs = J.get("harness") or {}
    check("D6 a harness-marked user turn is still a .hnote notice, never YOU",
          hs.get("cls") == "hnote" and "job J1 FINISHED" in str(hs.get("text")),
          json.dumps(hs)[:160])
else:
    print("SKIP D: node not available")

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
