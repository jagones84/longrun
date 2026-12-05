import io

P = "tests/acceptance/v1621_stt_send_race.py"
text = io.open(P, encoding="utf-8").read()

old = '''          "if (_recEpoch !== _sendEpoch) { base = \\\"\\\"; _recEpoch = _sendEpoch; }" in src)'''
new = '''          "if (_recEpoch !== _sendEpoch) { base = \\\"\\\"; _recEpoch = _sendEpoch; return; }" in src)'''

if old in text:
    text = text.replace(old, new)
    io.open(P, "w", encoding="utf-8").write(text)
    print("C1 aggiornato: il pin ora include il `return`")
else:
    print("NON TROVATO — cerco la riga reale:")
    for i, l in enumerate(text.split("\n"), 1):
        if "_recEpoch !== _sendEpoch" in l:
            print("  %d: %r" % (i, l))
