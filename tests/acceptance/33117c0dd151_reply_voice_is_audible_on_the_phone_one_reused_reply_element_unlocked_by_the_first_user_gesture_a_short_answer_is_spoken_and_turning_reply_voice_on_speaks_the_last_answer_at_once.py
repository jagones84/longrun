#!/usr/bin/env python3
"""33117c0dd151 — reply voice is AUDIBLE, on the phone too.

2026-12-19 (operator, phone: "Non sento nulla non viene riprodotta la risposta in
audio"). The stale-catalogue fix removed ONE silence (the early return) but the reply
was still inaudible for two other reasons, both proven from the operator's own tests:

  1. `_speakLastAnswer` refused any answer of 20 characters or fewer. The operator asked
     for a short reply ("Ciao rispondi solo ciao Giò") and got "ciao Giò" — never spoken.
  2. Turning reply voice ON said so in words but played NOTHING, so the operator could
     not tell whether it worked and heard nothing until a LATER turn ended.
  3. On a phone a programmatic play() that no gesture introduced is refused. The reply
     arrives on the SSE `done` (no gesture of its own), and a fresh `new Audio()` per
     reply never earned the right to play.

This pin holds the FIXED properties:
  A) the reply audio is ONE element, reused, and UNLOCKED by the first user gesture;
  B) `_speakLastAnswer` speaks any NON-EMPTY answer (the `> 20` gate is gone);
  C) turning the toggle ON speaks the LAST answer AT ONCE, before the ON notice.

Run: python tests/acceptance/33117c0dd151_reply_voice_is_audible_on_the_phone_one_reused_reply_element_unlocked_by_the_first_user_gesture_a_short_answer_is_spoken_and_turning_reply_voice_on_speaks_the_last_answer_at_once.py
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


def _brace_block(src, start_regex):
    """The `{ ... }` block that begins at the match of `start_regex`, or ""."""
    m = re.search(start_regex, src)
    if not m:
        return ""
    i = src.find("{", m.end() - 1)
    if i < 0:
        return ""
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
last = _body(ui, "_speakLastAnswer")


# ---- A. ONE reused reply element, unlocked by the first gesture ----------
check("A0 _ttsAudio() exists (the ONE reply element)", _body(ui, "_ttsAudio") != "")
check("A1 _speakText reuses it instead of a fresh element",
      "const a = _ttsAudio();" in speak and "= new Audio(" not in speak, speak[:200])
check("A2 the element is created once and cached",
      "if (!_ttsEl)" in _body(ui, "_ttsAudio"))
check("A3 _ttsUnlock() exists and plays a silent clip inside a gesture",
      _body(ui, "_ttsUnlock") != "" and "data:audio/wav;base64," in ui)
check("A4 the unlock is bound to the FIRST pointerdown",
      re.search(r'addEventListener\(\s*"pointerdown"\s*,\s*_ttsUnlock\s*,\s*\{\s*once\s*:\s*true\s*\}', ui) is not None)
check("A5 the unlock is one-shot",
      "if (_ttsUnlocked) return;" in _body(ui, "_ttsUnlock"))


# ---- B. a short answer is still spoken -----------------------------------
check("B0 _speakLastAnswer is present", bool(last))
# The deleted gate was the CODE LINE `if (txt.length > 20) …`, so match the code
# form only: the fix comment quotes the old threshold verbatim, and a bare
# substring test would read that comment as a surviving gate.
check("B1 the 20-character gate is GONE",
      re.search(r"if\s*\(\s*txt\.length\s*>\s*20\s*\)", last) is None, last[:200])
check("B2 it speaks any non-empty answer",
      re.search(r"if\s*\(\s*txt\s*\)\s*_speakText\(txt\)", last) is not None)


# ---- C. turning the toggle ON speaks the last answer at once -------------
toggle = _brace_block(ui, r"_sb\.onclick\s*=\s*async\s*\(\)\s*=>\s*\{")
check("C0 the speak toggle handler is awaited (async)", bool(toggle))
_i_speak = toggle.find("_speakLastAnswer()")
_i_notice = toggle.find("reply voice ON")
check("C1 turning it ON speaks the last answer",
      _i_speak != -1, toggle[:120])
check("C2 it speaks BEFORE the ON notice (so the notice is not read aloud)",
      _i_speak != -1 and _i_notice != -1 and _i_speak < _i_notice,
      "speak=%s notice=%s" % (_i_speak, _i_notice))

print("\n33117c0dd151: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
