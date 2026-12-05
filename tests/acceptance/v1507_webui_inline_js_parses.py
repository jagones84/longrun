#!/usr/bin/env python3
"""v1507 — the WebUI inline <script> must actually PARSE.

`v504_webui_script_balance` pins BRACKET balance; it cannot see a TEMPLATE-LITERAL
structural break. Measured 2026-12-02: a stray backtick inside a backtick-delimited
template (`title="… the \`evolve\` tool …"` inside the `policyCard` template in
`webui/index.html`) CLOSED the string early, so the whole SPA script failed to parse
— the page showed NO sessions and stale panels — while the bracket count stayed even
and `v504` was green. This parses every inline script with `node --check` (a real JS
parser), and skips cleanly where node is absent so a headless host is not a false RED.

Deterministic, no network, no server. Run: python3 tests/acceptance/v1507_webui_inline_js_parses.py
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

# 2026-12-06: the main SPA script lives in webui/assets/app.js (extraction);
# it must parse under the same guard as the inline blocks it was moved out of.
app_js = os.path.join(REPO, "webui", "assets", "app.js")
if os.path.exists(app_js):
    p = subprocess.run([node, "--check", app_js], capture_output=True, text=True)
    if p.returncode != 0:
        bad += 1
    check("B external assets/app.js parses", p.returncode == 0, (p.stderr or "").strip())

check("B every inline script parses", bad == 0, "%d broken block(s)" % bad)

print("\n---\nv1507: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
