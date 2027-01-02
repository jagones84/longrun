#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a delegation is ONE tool row; the brief opens on click, like every tool.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""599a3c26c04d — a delegation is ONE tool row; the brief opens on click, like every tool.

2026-12-03 (operator, screenshot): *"the dispatch tool shall not show all of that. only
clicking on it as other tools will show. make subagents delegations correct as modern
harness (the visualization part of the tool)"*. `_toolUI` put the WHOLE `aim` into the card's
row label, so one dispatch wrapped into a wall of ~2.5 KB of text in the transcript — and the
card could not be read as a row at all.

Locked here:
  * the row label is `Delegated to <AGENT> · <first line ≤ 64ch>` — one line, never the aim;
  * `.tc-name` is ellipsised anyway, so NO tool label can ever wrap a row (a web query, a
    long path) — the row anatomy is one line for every tool;
  * the FULL brief stays in the card body, behind the same click as any other tool, and it
    is shown as text (`to: A52 · job J70` + `brief:`), not as one escaped JSON line;
  * `subagent` takes the same shape (its brief is `aim` too).
Deterministic, no browser. Run: python3 tests/acceptance/599a3c26c04d_dispatch_row_is_one_line.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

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

UI = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def between(src, start, end):
    a = src.find(start)
    if a < 0:
        return ""
    b = src.find(end, a + len(start))
    return src[a:] if b < 0 else src[a:b]


TOOLUI = between(UI, "function _toolUI(tool, args)", "/* The row label:")
ARGS = between(UI, "function _toolArgsText(tool, args)", "function _toolUI(")

# --- A: the label is a summary, never the brief --------------------------------
check("A1 the dispatch row no longer interpolates the whole aim",
      """+ (a.aim ? ' "' + a.aim + '"' : "")""" not in UI, "")
check("A2 the label names the target + the brief's FIRST LINE, capped at 64",
      'String(a.aim || a.goal || "").split("\\n")[0].trim()' in TOOLUI
      and "_b.length > 64" in TOOLUI
      and '_b.slice(0, 63).trimEnd() + "\\u2026"' in TOOLUI
      and '" to " + _who' in TOOLUI, "")
check("A3 a subagent takes the same shape (its brief is `aim` too)",
      't === "dispatch" || t === "subagent"' in TOOLUI
      and '(t === "dispatch" ? "Delegated" : "Subagent")' in TOOLUI, "")

# --- B: no tool label can wrap a row ------------------------------------------
check("B1 `.tc-name` is one line, ellipsised (the row anatomy for EVERY tool)",
      ".toolcard .tc-name { font-weight: 400; color: var(--txt); font-size: 12px;" in UI
      and "min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }"
      in UI, "")

# --- C: the full brief lives in the body, readable ----------------------------
check("C1 the body of a delegation is text, not one escaped JSON line",
      "function _toolArgsText(tool, args)" in ARGS
      and 'rows.push("to: " + to + (a.job ? "  \\u00b7  job " + a.job : ""));' in ARGS
      and 'rows.push("brief:\\n" + brief);' in ARGS, ARGS[:160])
check("C2 both card paths (first paint and the result) use it",
      "_toolArgsText(name, args)" in UI and "_toolArgsText(tool, data.args)" in UI
      and 'a.textContent = "input: " + (typeof args === "string"' not in UI
      and 'argsEl.textContent = "input: " + (typeof data.args === "string"' not in UI, "")

# --- D: EXECUTED (a real 2.5 KB aim, a short aim, a subagent, a plain tool) ---
if shutil.which("node"):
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
const TOOL_SVG = new Proxy({}, { get: () => "<svg/>" });
eval(grab("_argsObj"));
eval(grab("_baseName"));
eval(grab("_toolArgsText"));
eval(grab("_toolUI"));
const brief = "SELF-EVOLUTION PARALLEL TEST (branch A). Repo: <repo>"
  + " (HEAD a67d28b3, checkout PULITO".padEnd(2400, " x") + "\nSECOND LINE THAT MUST NOT SHOW";
const long = _toolUI("dispatch", { agent: "A52", aim: brief, job: "J70" });
const short = _toolUI("dispatch", { agent: "A51", aim: "Fix the flaky test." });
const sub = _toolUI("subagent", { name: "coder-1", aim: "Read the spec\nthen write it" });
const body = _toolArgsText("dispatch", { agent: "A52", aim: brief, job: "J70" });
const plain = _toolArgsText("fs.read", { path: "src/x.py" });
console.log(JSON.stringify({
  longLabel: long.label,
  longLen: long.label.length,
  longHasNewline: /\n/.test(long.label),
  longHasBrief: long.label.indexOf("SELF-EVOLUTION PARALLEL TEST (branch A)") >= 0,
  longSecondLine: long.label.indexOf("SECOND LINE") >= 0,
  shortLabel: short.label,
  subLabel: sub.label,
  bodyKeepsBrief: body.indexOf(brief) >= 0,
  bodyHead: body.slice(0, 60),
  plain: plain,
}));
"""
    tmp = tempfile.mkdtemp(prefix="v1500_")
    jsfile = os.path.join(tmp, "row.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, _spa_tmp(REPO)],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("D1 a 2.5 KB aim gives a ONE-LINE row that names the agent and the brief",
          bool(J) and J.get("longLabel", "").startswith("Delegated to A52 \u00b7 SELF-EVOLUTION")
          and J.get("longHasNewline") is False and J.get("longLen", 999) <= 90
          and J.get("longSecondLine") is False,
          str(J.get("longLabel"))[:120] or (p.stderr or "")[:200])
    check("D2 the row still carries the brief's identifying first line",
          J.get("longHasBrief") is True, str(J.get("longLabel"))[:120])
    check("D3 a short aim stays whole; a subagent uses its own verb",
          J.get("shortLabel") == "Delegated to A51 \u00b7 Fix the flaky test."
          and J.get("subLabel") == "Subagent to coder-1 \u00b7 Read the spec",
          str(J.get("shortLabel")) + " | " + str(J.get("subLabel")))
    check("D4 the FULL brief is in the body, behind the click (nothing dropped)",
          J.get("bodyKeepsBrief") is True
          and str(J.get("bodyHead", "")).startswith(
              "to: A52  \u00b7  job J70\n\nbrief:\nSELF-EVOLUTION"),
          str(J.get("bodyHead")))
    check("D5 every other tool keeps its plain input line",
          J.get("plain") == 'input: {"path":"src/x.py"}', str(J.get("plain")))
else:
    print("SKIP D: node is not installed (the row label cannot be executed here)")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
