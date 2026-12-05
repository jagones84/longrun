import io

P = "tests/acceptance/v1623_mobile_rows_and_compact_changelog.py"
text = io.open(P, encoding="utf-8").read()

# v1623 B6 pinned the FIRST changelog pass, where the count was built inline:
#     (isStable ? "  ·  stable" : "   (" + (rel.items || []).length + ")")
# That line was REPLACED by evo(changelog-wrap-and-collapse), which introduced `_n`
# and the `empty` label (a bare `(0)` on an empty release read like a defect). The
# pin must follow the code, not the other way round.
old = '''    check("B6 the other releases show their item count", "(\\" + (rel.items || []).length + \\")" in cl)'''
new = '''    check("B6 a collapsed release shows its item count or 'empty'",
          '(_n ? "   (" + _n + ")" : "   ·  empty")' in cl)'''

if old in text:
    text = text.replace(old, new)
    io.open(P, "w", encoding="utf-8").write(text)
    print("B6 aggiornato al codice attuale (_n + empty)")
else:
    print("NON TROVATO — righe reali con 'item count':")
    for i, l in enumerate(text.split("\n"), 1):
        if "item count" in l:
            print("  %d: %r" % (i, l))
