import hashlib
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

from longrun.model import prompt as P  # noqa: E402

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    sess = {"id": "architect", "messages": [], "workspace": ROOT}

    # --- A: the SAME conversation must render the SAME prompt, byte for byte ---
    # Why this is the pin and not a nicety (operator, 2026-12-05: *"se il contesto non e'
    # cambiato il system prompt rimane, appena ti dico ciao non e' che leggi solo ciao"*):
    # he is right. The provider keeps the system prompt in its prefix (KV) cache and
    # reuses it — but ONLY up to the first byte that differs. One timestamp, one
    # counter, one pid inside the rendered prompt invalidates the cache and the
    # operator pays the whole 57k-character prompt again on every single turn.
    # Nothing protected that property before this test.
    a = P.render_sections(sess, ws=sess["workspace"])
    b = P.render_sections(sess, ws=sess["workspace"])
    check("A1 two renders of one session are byte-identical", a == b,
          "%d vs %d char" % (len(a), len(b)))
    check("A2 the sha matches",
          hashlib.sha256(a.encode()).hexdigest() == hashlib.sha256(b.encode()).hexdigest())

    # --- B: nothing time- or process-dependent may leak into the prompt ---------
    # A rendered clock, an epoch, a pid or a uuid changes on EVERY call, so the cache
    # can never hit. Each is pinned separately so a failure names the culprit.
    drift = {
        "an ISO timestamp": r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}",
        "a clock time": r"\b\d{2}:\d{2}:\d{2}\b",
        "an epoch second": r"\b17\d{9}\b",
        "a pid": r"\bpid=?\d{3,}",
        "a uuid": r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}",
    }
    for what, pat in drift.items():
        hits = re.findall(pat, a, re.I)
        check("B: no " + what, not hits, ("found " + str(hits[:3])) if hits else "")

    # --- C: the prompt still carries what it MUST (stability must not be bought
    #        by emptying it) ------------------------------------------------------
    check("C1 it is not empty", len(a) > 10000, "%d char" % len(a))
    check("C2 it names the tool registry", "Tool" in a or "tool" in a)
    check("C3 it carries the security policy", "Prompt injection" in a)
    check("C4 it carries the standing rules", "Operating discipline" in a)

    print()
    if _fails:
        print("ee252cba0047: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("ee252cba0047: all checks PASS (%d char, sha %s)" % (
        len(a), hashlib.sha256(a.encode()).hexdigest()[:12]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
