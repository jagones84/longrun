import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), "src"))

from longrun.agent.agent import _looks_like_promise, _PROMISE_RE  # noqa: E402

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    # The announcements the operator actually SAW closed as "work complete".
    # 2026-12-05, screenshots: "Ora espando i verbi e chiudo il buco strutturale"
    # was labelled done after 19 rounds with zero further tool calls, and
    # "Guardo il punto esatto e la chiudo" was labelled done after 14.
    must_fire = [
        "La corsa e' questa, ed e' precisa. Guardo il punto esatto e la chiudo.",
        "Ora espando i verbi e chiudo il buco strutturale: un verbo all'inizio.",
        "Guardo i due punti esatti.",
        "Leggo il file.",
        "Vedo cosa c'e'.",
        "Applico il fix.",
        "Sistemo entrambi.",
        "Correggo il test.",
        "Basta diagnosi. Eseguo.",
        "Ora applico la correzione al file.",
        "I'll read the file first.",
    ]
    # A REAL answer must never be nudge-baited: the guard costs a turn.
    must_not_fire = [
        "Ho corretto il file e i test passano: 9c7ebb92450e 14/14 PASS.",
        "Il file conteneva un bug alla riga 42; l'ho corretto.",
        "Fatto: 3 file, commit abc1234, merge def5678.",
        "Si.",
        "No: non l'ho ancora provata sulla codebase.",
        "",
    ]

    for t in must_fire:
        check("FIRES  " + (t[:56] or "<empty>"), _looks_like_promise(t))
    for t in must_not_fire:
        check("QUIET  " + (t[:56] or "<empty>"), not _looks_like_promise(t))

    # The length cap is the guard that keeps a long RESULTS report from firing: a
    # real delivery is long, an announcement is short. Pin the boundary itself.
    long_ok = "Ho finito. " + ("dettaglio verificato. " * 40)
    check("QUIET  a long report is never a promise", not _looks_like_promise(long_ok),
          "%d chars" % len(long_ok))
    check("FIRES  a short verb-first line is", _looks_like_promise("Guardo."))

    check("the verb group is a single alternation", "(?:guardo|" in _PROMISE_RE.pattern
          or "guardo|" in _PROMISE_RE.pattern)

    print()
    if _fails:
        print("5969ecb3fa1e: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("5969ecb3fa1e: all %d checks PASS" % (len(must_fire) + len(must_not_fire) + 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
