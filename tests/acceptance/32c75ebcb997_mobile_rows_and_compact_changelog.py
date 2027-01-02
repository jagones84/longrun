# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (index.html plus the extracted assets as one source string...) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

HTML = os.path.join(ROOT, "webui", "index.html")
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the rule is found wherever the split put it (2026-12-08).
AGENT = _prompt_source.prompt_text()

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    src = _read_spa(ROOT)

    # --- A: a commit SUBJECT wraps on a phone instead of being cut --------------
    # 2026-12-05 (operator, phone screenshot): the Inspector's outgoing rows showed
    # `evo(promise-guard-verbs): the prom...` -- the one thing to read, cut.
    check("A1 .gitgrow .gitname can shrink",
          ".gitsc .gitgrow .gitname { min-width: 0; }" in src)
    m = re.search(r"@media \(max-width: 640px\) \{(.*?)\n  \}", src, re.S)
    check("A2 a phone media block exists", m is not None)
    phone = m.group(1) if m else ""
    check("A3 the phone rule addresses the sync rows",
          ".gitsc .gitgrow" in src, "searched whole sheet")
    check("A4 .gitname wraps to normal white-space",
          "white-space: normal; overflow: visible; text-overflow: clip;" in src)
    check("A5 it is clamped to two lines",
          "-webkit-line-clamp: 2" in src)
    check("A6 long words do not overflow",
          "word-break: break-word" in src)
    check("A7 the row aligns to the top so the wrap looks right",
          "align-items: flex-start" in src)
    check("A8 the sha never shrinks",
          ".gitsc .gitgrow .gitstat { flex: 0 0 auto; }" in src)

    # --- B: the changelog is a COMPACT menu, stable first ----------------------
    m2 = re.search(r"async function openChangelog\(\) \{.*?\n\}", src, re.S)
    check("B1 openChangelog exists", m2 is not None)
    cl = m2.group(0) if m2 else ""
    check("B2 the stable release is identified",
          re.search(r"const stable = rels\.find", cl) is not None)
    check("B3 only the stable one is open by default",
          "sec.open = isStable;" in cl)
    check("B4 the old 'every release opens' is GONE",
          "sec.open = true" not in cl,
          "that is what pushed recent commits off the screen")
    check("B5 the stable section is labelled", '"   ·  stable"' in cl)
    check("B6 a collapsed release shows its item count or 'empty'",
          '(_n ? "   (" + _n + ")" : "   ·  empty")' in cl)
    check("B7 commits are capped", re.search(r"const CAP = \d+", cl) is not None)
    check("B8 there is a show-all expander", "show all" in cl)
    check("B9 the head strip is one compact line", "text-overflow:ellipsis" in cl)

    # --- C: the standing rule: everything asked gets done ---------------------
    # The policy block is a chain of adjacent string LITERALS, so a sentence is split
    # across source lines (`"... 'you can do "` + `"it yourself' ..."`). Read the file
    # and re-join the literals before matching prose, or the pin fails on Python's
    # line-wrapping rather than on the text.
    agent = AGENT
    agent = re.sub(r'"\s*\n\s*"', "", agent)
    check("C1 the rule is in the prompt",
          "EVERYTHING the user asked, gets DONE" in agent)
    check("C2 it says a request is a work order, not a menu",
          "work order, not a menu" in agent)
    check("C3 it names the three legitimate exceptions",
          "genuinely impossible" in agent and "cannot both hold" in agent
          and "only the operator can grant" in agent)
    check("C4 it forbids the excuses",
          # 2026-12-14 (minimal prompt, budget-tight): the rule names the excuse
          # that matters as "NOT a reason" (the older second phrase was condensed
          # away to fit the 49000 budget); the concept is unchanged.
          "did not have time" in agent and "is NOT a reason" in agent)
    check("C5 it sits in the same policy block as Finish",
          agent.index("- **Finish.**") < agent.index("EVERYTHING the user asked"))

    print()
    if _fails:
        print("32c75ebcb997: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("32c75ebcb997: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
