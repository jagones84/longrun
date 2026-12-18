#!/usr/bin/env python3
"""1bf1d54d87a3 — three WebUI defects the operator reported on 2026-12-17.

  A  attaching a file leaves the keyboard focus OUT of the message box. The composer
     is `disabled` while the upload/index runs, so `addAttachment`'s `focus()` was a
     silent no-op and the caret stayed on the hidden file input. The release must
     hand the caret back.
  B  the review's reading bar painted a wide TEXT button ("✓ Mark Viewed & Next")
     that clipped inside the narrow rail. The control is an ICON; its wording is a
     hover/focus label.
  C  the settings "Marketplace categories" card was fourteen identically-titled
     boxes (every row said "area") whose explanation lived in a hover title. A row
     card titles itself with its own value, and every card shows its description.

A and C execute the REAL functions under Node; B is a source+CSS contract.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TR = os.path.join(REPO, "webui", "assets", "app", "05-transcript.js")
ST = os.path.join(REPO, "webui", "assets", "app", "12-settings.js")
GIT = os.path.join(REPO, "webui", "assets", "app", "20-git.js")
CSS = os.path.join(REPO, "webui", "assets", "app.css")
SETTINGS = os.path.join(REPO, "src", "longrun", "core", "settings.py")

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def node_bin():
    node = shutil.which("node")
    if node is None:
        installed = sorted(os.listdir(os.path.expanduser("~/.nvm/versions/node"))) \
            if os.path.isdir(os.path.expanduser("~/.nvm/versions/node")) else []
        node = os.path.join(os.path.expanduser("~/.nvm/versions/node"),
                            installed[-1], "bin", "node") if installed else "node"
    return node


def run_js(script):
    p = subprocess.run([node_bin()], input=script, text=True, capture_output=True,
                       timeout=30)
    if p.returncode != 0:
        raise AssertionError(p.stderr[-2000:])
    return json.loads(p.stdout.strip().splitlines()[-1])


tr = open(TR, encoding="utf-8").read()
st = open(ST, encoding="utf-8").read()
git_js = open(GIT, encoding="utf-8").read()
css = open(CSS, encoding="utf-8").read()

# ---------------------------------------------------------------- A: focus back
m = re.search(r"function _syncAttachmentBusyUI\(\) \{[\s\S]*?\n\}", tr)
check("A0 _syncAttachmentBusyUI is extractable", m is not None)
if m:
    harness = """
let sessionId = "s1";
let busyCount = 1;
const _attachmentPending = () => busyCount > 0;
const inp = {disabled: false, dataset: {readyPlaceholder: "type"},
             focus() { focused += 1; },
             setAttribute(k, v) { this[k] = v; },
             getAttribute(k) { return this[k]; }};
let focused = 0;
const nodes = {inp};
const $ = id => nodes[id];
function refreshSendBtn() {}
""" + m.group(0) + """
busyCount = 1; inp.disabled = true;  _syncAttachmentBusyUI();   // upload finishes
busyCount = 0;                       _syncAttachmentBusyUI();   // and is released
console.log(JSON.stringify({disabled: inp.disabled, focused: focused}));
"""
    got = run_js(harness)
    check("A1 the composer is re-enabled when the upload releases",
          got["disabled"] is False, got)
    check("A2 releasing the busy state focuses the message box", got["focused"] >= 1, got)
    check("A3 the focus is handed back in the SAME function that disables it",
          "if (wasDisabled && !busy && inp) inp.focus();" in tr)

# ------------------------------------------------------- B: icon + hover label
bar = re.search(r'<div class="gitrv-read"[\s\S]*?</div>\';', git_js)
bar_html = bar.group(0) if bar else ""
check("B0 the reading bar is extractable", bool(bar_html))
check("B1 the 'mark viewed' control carries an ICON, not a bare text label",
      '_gitIcon("viewnext")' in bar_html and "gitrv-next" in bar_html, bar_html[:200])
check("B2 its wording is still rendered, inside a hover-label span (not deleted)",
      '<span class="gitrv-tip">Mark Viewed &amp; Next</span>' in git_js)
check("B3 the hover label is hidden by default and shown on hover/focus",
      re.search(r"\.gitsc \.gitrv-tip \{[^}]*display: none", css) is not None
      and ".gitsc .gitrv-next:hover .gitrv-tip" in css
      and ".gitsc .gitrv-next:focus-visible .gitrv-tip" in css)
check("B4 the wide text button no longer claims a full row on a narrow panel",
      ".gitsc .gitrv-next { flex: 1 1 100%" not in css)
check("B5 the checklist 'mark all' verb is an icon with the same hover label",
      '_gitIcon(counts.total && counts.done === counts.total ? "viewnone" : "viewall")'
      in git_js and "gitrv-allbtn" in git_js)
check("B6 the two new glyphs are declared, not blank",
      "viewall:" in git_js and "viewnone:" in git_js)

# ------------------------------------------- C: row cards title themselves
check("C0 _setRowEl is extractable",
      re.search(r"function _setRowEl\(f, row\) \{[\s\S]*?\n\}", st) is not None)
if re.search(r"function _setRowEl\(f, row\) \{[\s\S]*?\n\}", st):
    # A DOM stub good enough for the one thing the function touches: the row's
    # title must follow the row's OWN value, not the generic item_label.
    harness = """
function mkEl(tag) {
  return {tag, className: "", value: "", textContent: "", style: {},
          dataset: {}, children: [], attrs: {},
          classList: {_s: new Set(), toggle(k, on) { on ? this._s.add(k) : this._s.delete(k); }},
          appendChild(c) { this.children.push(c); return c; },
          setAttribute(k, v) { this.attrs[k] = v; },
          addEventListener() {},
          querySelector(sel) {
            const m = /data-path="([^"]+)"/.exec(sel);
            if (!m) return null;
            for (const c of this.children) {
              const hit = c.querySelector ? c.querySelector(sel) : null;
              if (hit) return hit;
            }
            return this.dataset.path === m[1] ? this : null;
          }};
}
const document = {createElement: mkEl};
function _setFieldEl(f, val) {
  const w = mkEl("div"); w.dataset.path = f.path; w.value = val == null ? "" : String(val);
  return w;
}
""" + re.search(r"function _setRowEl\(f, row\) \{[\s\S]*?\n\}", st).group(0) + """
const f = {item_label: "area", item: [{path: "name"}, {path: "keywords"}]};
const a = _setRowEl(f, {name: "AI & ML", keywords: ["llm"]});
const b = _setRowEl(f, {});
const head = c => c.children.filter(x => x.className === "set-row-hd")[0];
const ttl = c => head(c).children[0].textContent;
console.log(JSON.stringify({named: ttl(a), unnamed: ttl(b)}));
"""
    got = run_js(harness)
    check("C1 a row card is titled by its OWN value", got["named"] == "AI & ML", got)
    check("C2 an empty new row says it is new, not a second 'area'",
          got["unnamed"] == "new area", got)

check("C3 every settings card shows its description, not only the Models panel",
      '((sec.panel === "models" && secHelp)' not in st and "(secHelp\n" in st
      or "data-sec-desc" in st and 'sec.panel === "models" && secHelp' not in st)
check("C4 the Marketplace categories card explains what it is FOR",
      "The shelves the Marketplace files an entry under" in open(SETTINGS, encoding="utf-8").read())
check("C5 its field labels are words, not bare keys",
      '"area name"' in open(SETTINGS, encoding="utf-8").read()
      and '"keywords \u2014 one per line"' in open(SETTINGS, encoding="utf-8").read())

print("\n---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
