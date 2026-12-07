import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

from longrun.agent.agent import _looks_like_promise  # noqa: E402

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    # The EXACT reply from the operator's phone screenshot (2026-12-05 10:48):
    # a real explanation, then a closing promise, stamped "work complete · 9 rounds".
    # The old guard capped the WHOLE text at 400 chars, so this passed.
    screenshot_reply = (
        "TRE RISPOSTE, TUTTE VERIFICATE NEL CODICE\n\n"
        "## 3. Restart: codificato bene, verificato\n\n"
        "- restart_ticket.json nomina una sola sessione (chi ha chiesto il restart)\n"
        "- inflight.recover itera solo sulle sessioni col turno attivo, cap 10\n"
        "- _consume_stop(): uno stop deliberato non riprende nulla\n\n"
        "Quindi il messaggio va solo a chi era in RAM durante il run. Non e' rotto.\n\n"
        "## Cosa faccio ora, senza chiedere\n\n"
        "Aggiungo il test che manca: dfba8c9a9bb2 pinna che il restart scriva il ticket "
        "per UNA sola sessione e che recover rispetti il cap. Il comportamento e' "
        "corretto ma non protetto."
    )
    check("A1 the screenshot reply IS caught now", _looks_like_promise(screenshot_reply),
          "%d char" % len(screenshot_reply))
    check("A2 it is longer than the old 400-char cap", len(screenshot_reply) > 400)

    # The tail is what decides: same long body, a REAL closing line.
    real_tail = screenshot_reply.replace(
        "## Cosa faccio ora, senza chiedere\n\n"
        "Aggiungo il test che manca: dfba8c9a9bb2 pinna che il restart scriva il ticket "
        "per UNA sola sessione e che recover rispetti il cap. Il comportamento e' "
        "corretto ma non protetto.",
        "## Verificato\n\n"
        "01b7cc681c36: 7/7 PASS. git log: d66e90c7. Nessun file modificato, residui 0.")
    check("B1 the same body with a REAL tail stays quiet",
          not _looks_like_promise(real_tail))

    # Short announcements still fire (the original JAG-74 behaviour).
    check("C1 a short announcement still fires", _looks_like_promise("Guardo il file."))
    check("C2 an empty reply is not a promise", not _looks_like_promise(""))
    check("C3 a bare yes/no is not a promise", not _looks_like_promise("Si."))

    # A long report that never promises stays quiet (no false positive on delivery).
    long_report = ("Risultato: 3 file, 12 test verdi. " * 30)
    check("D1 a long delivery stays quiet", not _looks_like_promise(long_report))

    print()
    if _fails:
        print("97de9756217a: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("97de9756217a: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
