"""Dead persisted editor tabs must be pruned on restore, not retried forever.

Bug (2026-12-26 screenshot): a saved tab path that no longer exists
(`not a file: .../docs/UPDATING.md` from api_v02 fs_read) stayed in
localStorage forever. restoreTabs() re-opened it on every boot/session
switch, each attempt toasted + setStatus, no tab was created, and the
dead path was never persisted away.

Contract:
  * restoreTabs() opens saved paths in restore mode and collects those
    whose read fails with "not a file";
  * those dead paths are pruned from localStorage (persistTabs()) so
    the next boot does not retry them;
  * restore shows NO toast and at most ONE status line for the whole
    prune (no per-path spam);
  * a CLICKED open() keeps its toast + status (operator-initiated opens
    must never die silently);
  * when every restored tab was dead, the empty state honestly names
    the missing file instead of a bare "no file open".

Deterministic: static contract on webui/assets/editor.js + node --check.
"""
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EDITOR = os.path.join(REPO, "webui", "assets", "editor.js")

fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ((" -- " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(label)


with open(EDITOR, encoding="utf-8") as f:
    ed = f.read()


def fn_body(src, sig):
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("\nfunction ", i + 1)
    k = src.find("\nasync function ", i + 1)
    ends = [x for x in (j, k) if x > i]
    return src[i:min(ends) if ends else len(src)]


open_body = fn_body(ed, "async function open(path, opts)")
restore_body = fn_body(ed, "async function restoreTabs()")
check("open() found", bool(open_body))
check("restoreTabs() found", bool(restore_body))

# --- clicked open keeps its loud failure -----------------------------------
check("clicked open() still toasts on error",
      'window.toast("cannot open " + path' in open_body)
check("clicked open() still setStatus on error",
      "setStatus(msg)" in open_body)

# --- restore mode exists and is silent --------------------------------------
check("open() knows restore mode (opts.restore)",
      bool(re.search(r"opts\s*&&\s*opts\.restore|opts\.restore\b", open_body)))
check("restoreTabs() marks restore mode for open() (state._restoringTabs)",
      "_restoringTabs" in restore_body and "_restoringTabs" in open_body)
check("restoreTabs() keeps the literal open(p, { reveal: false }) call (C4 pin)",
      "open(p, { reveal: false })" in restore_body)
check("restoreTabs() never toasts", "window.toast" not in restore_body and ".toast(" not in restore_body)

# --- prune dead paths from localStorage --------------------------------------
check("restoreTabs() tests for 'not a file' failures",
      "not a file" in restore_body)
check("restoreTabs() persists after pruning (persistTabs())",
      "persistTabs()" in restore_body)

# --- at most one status line for the whole restore ---------------------------
check("restoreTabs() sets status at most once",
      restore_body.count("setStatus(") <= 1,
      "found %d setStatus calls" % restore_body.count("setStatus("))
check("restoreTabs() single status names the missing tab(s)",
      bool(re.search(r"missing|removed|no longer", restore_body)))

# --- honest empty state when everything restored was dead --------------------
check("restoreTabs() makes the empty state honest (ed-empty/missing)",
      ("ed-empty" in restore_body or "emptyEl" in restore_body))

# --- editor.js still parses ---------------------------------------------------
node = shutil.which("node") or shutil.which("nodejs")
if node:
    p = subprocess.run([node, "--check", EDITOR], capture_output=True, text=True)
    check("editor.js parses (node --check)", p.returncode == 0, p.stderr.strip()[:300])
else:
    print("SKIP node --check (no node on this host)")

print("FAILURES: %d" % len(fails))
sys.exit(1 if fails else 0)
