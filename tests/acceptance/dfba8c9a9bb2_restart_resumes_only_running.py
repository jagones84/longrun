# PIN-LANE: quarantine (text-freeze) — source-text contract (restart resumes only running) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

from longrun.core import restart  # noqa: E402

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    # 2026-12-05 (operator): 'quando faccio restart del sistema ti parte un messaggio
    # a te ma non funziona proprio cosi: lo start deve mandare un messaggio solo a chi
    # era in RAM durante il run, non a chiunque'. The behaviour was already correct;
    # NOTHING pinned it, so a future edit could fan the continuation out to every
    # session and no test would notice. These pins hold the contract.

    # A: the ticket names EXACTLY ONE session.
    src = open(os.path.join(ROOT, "src", "longrun", "core", "restart.py"),
               encoding="utf-8").read()
    check("A1 the ticket carries a single session_id",
          'ticket.get("session_id")' in src or 'ticket["session_id"]' in src)
    check("A2 there is no loop over sessions in the resume path",
          "for sid in" not in src.split("def resume_after_restart")[1].split("def ")[0],
          "a loop would fan the continuation out to many sessions")
    check("A3 the resume reads the ONE id",
          'sid = ticket["session_id"]' in src)

    # B: the inflight recovery is bounded and only touches sessions that were RUNNING.
    inf = open(os.path.join(ROOT, "src", "longrun", "core", "inflight.py"),
               encoding="utf-8").read()
    check("B1 recover takes a cap", "max_sessions" in inf)
    check("B2 it iterates the SNAPSHOT, not the session store",
          "for sid in sorted(rec)" in inf,
          "iterating the store would resume sessions that were idle")
    check("B3 a deliberate stop suppresses the resume", "_consume_stop" in inf)

    # C: the functions are importable and expose the contract (behavioural smoke).
    check("C1 resume_after_restart is importable", callable(restart.resume_after_restart))
    check("C2 consume_resume_ticket is importable", callable(restart.consume_resume_ticket))

    # D: with NO ticket the resume does nothing (the common case).
    try:
        rep = restart.resume_after_restart(data_dir="/tmp/lr-no-such-dir", spawn_turn=False)
        check("D1 no ticket means no resume", rep.get("resumed") is False, str(rep))
    except Exception as e:  # noqa: BLE001
        check("D1 no ticket means no resume", False, "raised %s" % e)

    print()
    if _fails:
        print("dfba8c9a9bb2: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("dfba8c9a9bb2: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
