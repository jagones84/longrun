#!/usr/bin/env python3
"""3203876b9031 — the WebUI inline <script> must actually PARSE.

`d4e47fcad01a_webui_script_balance` pins BRACKET balance; it cannot see a TEMPLATE-LITERAL
structural break. Measured 2026-12-02: a stray backtick inside a backtick-delimited
template (`title="… the \`evolve\` tool …"` inside the `policyCard` template in
`webui/index.html`) CLOSED the string early, so the whole SPA script failed to parse
— the page showed NO sessions and stale panels — while the bracket count stayed even
and `d4e47fcad01a` was green. This parses every inline script AND every WebUI ES module (`webui/assets/*.js` and
`webui/assets/app/*.js`) with `node --check` (a real JS parser), and skips cleanly where node
is absent so a headless host is not a false RED.

Deterministic, no network, no server. Run: python3 tests/acceptance/3203876b9031_webui_inline_js_parses.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HTML = os.path.join(REPO, "webui", "index.html")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


try:
    with open(HTML, encoding="utf-8") as f:
        html = f.read()
except OSError as e:
    check("A webui/index.html is readable", False, e)
    print("\n---\nv1507: 0/1 PASS")
    sys.exit(1)

blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
check("A the page carries at least one inline script", len(blocks) >= 1, len(blocks))

node = shutil.which("node") or shutil.which("nodejs")
if not node:
    print("SKIP: node/nodejs not found — the inline JS was NOT parsed on this host")
    print("\n---\nv1507: %d/%d PASS (skipped parse)" % (sum(results), len(results)))
    sys.exit(0 if all(results) else 1)

bad = 0
for i, body in enumerate(blocks):
    if not body.strip():
        continue
    tmp = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8")
    tmp.write(body)
    tmp.close()
    try:
        p = subprocess.run([node, "--check", tmp.name], capture_output=True, text=True)
    finally:
        os.unlink(tmp.name)
    if p.returncode != 0:
        bad += 1
        check("B inline script #%d parses" % i, False, (p.stderr or "").strip())

# 2026-12-06 (M2): the SPA script is split into ordered modules under
# webui/assets/app/ — each must parse under the same guard as the inline blocks.
# (M3): they are ES modules now, so the check runs with a .mjs suffix (module goal).
# 2026-12-27: the TOP-LEVEL modules under webui/assets/ (editor.js, viewer.js, market.js,
# filetypes.js, fsfind.js, dragsort.js, filtersort.js, console.js) were NOT parsed here, so
# a stray backtick inside editor.js's STYLE template literal shipped a DEAD editor dock
# (SyntaxError: Unexpected identifier 'zoom') with this pin green. Parse every directly
# lying-in module too — same guard, same clean skip when node is absent.
def _parse_modules(d):
    broken = 0
    if not os.path.isdir(d):
        return broken
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".js"):
            continue
        tmp = tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8")
        with open(os.path.join(d, fn), encoding="utf-8") as f:
            tmp.write(f.read())
        tmp.close()
        try:
            p = subprocess.run([node, "--check", tmp.name], capture_output=True, text=True)
        finally:
            os.unlink(tmp.name)
        if p.returncode != 0:
            broken += 1
        check("B module %s parses" % os.path.relpath(os.path.join(d, fn), REPO),
              p.returncode == 0, (p.stderr or "").strip())
    return broken


bad += _parse_modules(os.path.join(REPO, "webui", "assets"))
bad += _parse_modules(os.path.join(REPO, "webui", "assets", "app"))

check("B every inline script parses", bad == 0, "%d broken block(s)" % bad)

print("\n---\nv1507: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
