#!/usr/bin/env python3
"""9dbe8e0e8374 — a stale reply-voice catalogue never silences a reply.

2026-12-19 (operator: "Fix the voice please"): the reply voice was SILENT. Root cause,
proven live on the operator tab: `_speakText` returned early whenever the CACHED voice
catalogue said `enabled === false`. That value is fetched ONCE (at boot, and on a
toggle) and never refreshed, so a page opened before a voice pack was installed stayed
mute FOREVER — while the server was already answering `enabled: true`. Two more silent
failures hid it: a genuine `Audio.play()` rejection (NotAllowedError) was swallowed by a
bare catch, and the ON-toggle reported "no voice installed" from the same stale cache.

This pin holds the FIXED property:
  A) `_speakText` NEVER aborts on a cached "no voice" — it re-asks the server
     (`_speakInit`) and still posts to the say route;
  B) a blocked autoplay is SURFACED to the operator, not swallowed;
  C) turning the toggle ON refreshes the catalogue BEFORE it speaks the verdict.

Run: python tests/acceptance/9dbe8e0e8374_a_stale_reply_voice_catalogue_never_silences_a_reply_and_a_blocked_autoplay_is_surfaced.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(root):
    """index.html plus the ordered /assets/app/*.js modules, as one source string."""
    with io.open(os.path.join(root, "webui", "index.html"), encoding="utf-8") as f:
        html = f.read()
    parts = [html]
    for rel in re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', html):
        if not (rel.endswith(".css") or "/assets/app/" in rel):
            continue
        p = os.path.join(root, "webui", rel.lstrip("/"))
        if os.path.exists(p):
            with io.open(p, encoding="utf-8") as f:
                c = f.read()
            wrap = "script" if rel.endswith(".js") else "style"
            parts.append("<%s>\n%s</%s>" % (wrap, c, wrap))
    return "\n".join(parts)


def _body(src, name):
    """The text of `function name(...) { ... }` (brace-balanced), or ""."""
    m = re.search(r"function\s+%s\s*\([^)]*\)\s*\{" % re.escape(name), src)
    if not m:
        return ""
    i = m.end() - 1
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    return ""


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO)
speak = _body(ui, "_speakText")


# ---- A. a cached "no voice" must never abort the speech -------------------
check("A0 _speakText is present", bool(speak))
check("A1 the stale-catalogue early-return is GONE",
      "!_speakInfo || _speakInfo.enabled === false) return" not in speak, speak[:160])
check("A2 it re-asks the server when the cache is not enabled",
      re.search(r"if\s*\(\s*!_speakInfo\s*\|\|\s*_speakInfo\.enabled\s*!==\s*true\s*\)\s*_speakInit\(\)", speak) is not None)
check("A3 it still POSTs to the say route",
      "/api/voice/replies/say" in speak and "POST" in speak)
check("A4 it only gates on the enable flags, not on the catalogue",
      re.search(r"if\s*\(\s*!\(_speakOn\s*\|\|\s*_liveOn\)\s*\|\|\s*!plain\s*\)\s*return", speak) is not None)


# ---- B. a blocked autoplay must be SURFACED ------------------------------
check("B1 the bare .play() catch is gone",
      "a.play().catch(() => {" not in speak)
check("B2 a blocked play() (NotAllowedError) is reported to the operator",
      "NotAllowedError" in speak and re.search(r"who\(\s*\"ai\"", speak) is not None)


# ---- C. the ON-toggle refreshes BEFORE it speaks the verdict ------------
# The toggle handler is an annotated async function; grab from `onclick = async`
# to the matching closing `};`.
m = re.search(r"_sb\.onclick\s*=\s*async\s*\(\)\s*=>\s*\{", ui)
toggle = ""
if m:
    depth = 0
    i = m.end() - 1
    for j in range(i, len(ui)):
        if ui[j] == "{":
            depth += 1
        elif ui[j] == "}":
            depth -= 1
            if depth == 0:
                toggle = ui[i:j + 1]
                break
check("C0 the speak toggle handler is awaited (async)", bool(toggle))
check("C1 it refreshes the catalogue before the verdict",
      bool(toggle) and toggle.find("await _speakInit()") != -1
      and toggle.find("await _speakInit()") < toggle.find("reply voice is ON, but no voice"))

print("\n9dbe8e0e8374: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
