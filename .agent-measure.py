import sys
sys.path.insert(0, "src")
from longrun.agent.agent import _looks_like_promise

cases = [
    ("La corsa e' questa, ed e' precisa. Guardo il punto esatto e la chiudo.", True),
    ("Basta diagnosi. Eseguo.", True),
    ("Guardo i due punti esatti.", True),
    ("Leggo il file.", True),
    ("Vedo cosa c'e'.", True),
    ("Applico il fix.", True),
    ("Sistemo entrambi.", True),
    ("Correggo il test.", True),
    ("Ora espando i verbi e chiudo il buco strutturale.", True),
    ("Ho corretto il file e i test passano: v1621 14/14 PASS.", False),
    ("Il file conteneva un bug alla riga 42; l'ho corretto.", False),
    ("Si.", False),
    ("No: non l'ho ancora provata sulla codebase.", False),
    ("Fatto: 3 file, commit abc1234, merge def5678.", False),
]

bad = 0
for text, want in cases:
    got = _looks_like_promise(text)
    if got != want:
        bad += 1
    print(("OK  " if got == want else "MISS"),
          "want=%-5s got=%-5s" % (want, got), text[:64])

print()
print("RESULT: %d/%d correct" % (len(cases) - bad, len(cases)))
sys.exit(0 if bad == 0 else 1)
