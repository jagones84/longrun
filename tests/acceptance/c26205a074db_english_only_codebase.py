import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


# Words that do NOT exist in English. Deliberately narrow: a broad list matches
# `in`, `per`, `con`, `come` (English has all four) and would report a clean file as
# dirty — measured while writing this: a loose pattern flagged 17 correct lines.
ITALIAN = re.compile(
    r"\b(della|delle|degli|dello|questo|questa|questi|queste|sono|viene|vengono|"
    r"fatto|fatta|adesso|allora|senza|invece|quindi|perche|perché|perchè|piu|più|"
    r"gia|già|anche|dove|quando|prima|dopo|sempre|tutto|tutti|tutta|niente|"
    r"molto|poco|essere|avere|fare|dire|andare|venire|potere|dovere|volere|sapere|"
    r"vedere|sentire|scrivere|leggere|mettere|togliere|sbagliato|corretto|"
    r"scrittura|guardia|epoca|dettatura|messaggio|risultato|tentativo|segnalazione|"
    r"correzione|comportamento|difetto|gemello|sparisce|riappare|inviata|chiuso|"
    r"aperto|finche|finché|percio|perciò|puo|può|deve|devono|vanno)\b",
    re.I)


def italian_prose(line):
    """True when a COMMENT line is Italian prose rather than an operator citation.

    A quoted phrase is the operator's own words and MUST stay verbatim: translating
    a bug report would destroy the evidence. So the rule is not 'no Italian' but
    'no Italian OF MY OWN'.
    """
    st = line.strip()
    if not (st.startswith("#") or st.startswith("//")
            or st.startswith("/*") or st.startswith("*")):
        return False
    if "operator" in st.lower():
        return False
    # a quotation mark on the line means the Italian is a cited phrase
    if '"' in st or "'" in st:
        return False
    words = set(w.lower() for w in ITALIAN.findall(st))
    return len(words) >= 2


def scan():
    bad = []
    for root, dirs, names in os.walk(os.path.join(ROOT, "src", "longrun")):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for n in names:
            if n.endswith(".py"):
                p = os.path.join(root, n)
                for i, line in enumerate(open(p, encoding="utf-8"), 1):
                    if italian_prose(line):
                        bad.append((os.path.relpath(p, ROOT), i, line.strip()[:90]))
    p = os.path.join(ROOT, "webui", "index.html")
    for i, line in enumerate(open(p, encoding="utf-8"), 1):
        if italian_prose(line):
            bad.append(("webui/index.html", i, line.strip()[:90]))
    return bad


def main():
    # 2026-12-05 (operator): 'non dovrei scrivere in italiano nella codebase, solo
    # inglese'. The rule is about the CODE, not the chat: citations of the operator
    # stay verbatim (they are evidence), everything I write is English.
    bad = scan()
    check("A1 no Italian prose of MINE in src/longrun or webui",
          not bad,
          "%d line(s): %s" % (len(bad), bad[:3]) if bad else "0 line(s)")

    # The detector must still SEE Italian when it is there, or a green result means
    # the test is broken rather than the code clean.
    check("B1 the detector catches a real Italian comment",
          italian_prose("    # questo messaggio viene scritto nella chat"))
    check("B2 it ignores an English comment",
          not italian_prose("    # this message is written into the transcript"))
    check("B3 it ignores a quoted citation even in Italian",
          not italian_prose('    # operator: "il messaggio rimane nella chat"'))
    check("B4 it ignores a non-comment line",
          not italian_prose('    x = "questo messaggio viene scritto"'))

    print()
    if _fails:
        print("c26205a074db: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("c26205a074db: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
