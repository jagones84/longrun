import io

P = "tests/acceptance/v1621_stt_send_race.py"
lines = io.open(P, encoding="utf-8").read().split("\n")

# Locate the stale block by content, not by a guessed indent: the source uses a
# different leading whitespace than the surrounding block, which is exactly why
# three fs.edit attempts with an assumed indent all missed.
start = next(i for i, l in enumerate(lines) if "B4 the fallback drops the stale prefix" in l)
end = next(i for i, l in enumerate(lines) if "B5 the stale path uses an empty base" in l)
end = end + 1  # the B5 assertion is on the following line

new = [
    "    # 2026-12-05 (SECONDA segnalazione dell'operatore). Questo blocco pinnava il mio",
    "    # PRIMO tentativo, che era SBAGLIATO: azzerava il prefisso (`base = _stale ? \"\" : ...`)",
    "    # ma eseguiva comunque `inp.value = base + j.text`, e `j.text` E' la frase gia'",
    "    # inviata — il box si riempiva lo stesso. La correzione vera e' un `return` PRIMA",
    "    # della scrittura; `v1625_stt_send_race_behaviour.py` la pinna sul flusso.",
    "    check(\"B4 the fallback compares the send epoch before writing\",",
    "          \"if (_sendEpoch !== _ep) {\" in fb)",
    "    _stale_branch = fb.split(\"if (_sendEpoch !== _ep)\")[-1].split(\"inp.value\")[0]",
    "    check(\"B5 the write is unreachable on a stale epoch (return)\",",
    "          \"return;\" in _stale_branch)",
]

print("righe %d..%d sostituite" % (start + 1, end + 1))
print("PRIMA:")
for l in lines[start:end + 1]:
    print("  " + l)

lines[start:end + 1] = new

print("DOPO:")
for l in lines[start:start + len(new)]:
    print("  " + l)

io.open(P, "w", encoding="utf-8").write("\n".join(lines))
print("scritto")
