#!/usr/bin/env python3
"""8c4f2b71d9ae — the `arch-stamp` comment never sits above the XML declaration.

Operator (2026-12-31, phone screenshot), measured at HEAD a850952d:
`docs/diagrams/architecture.svg` began

    <!-- arch-stamp: commit=a850952d date=2026-12-31 -->
    <?xml version="1.0" encoding="UTF-8"?>

so the browser refused the file outright — "error on line 2 at column 6: XML
declaration allowed only at the start of the document" — and the diagram was
UNRENDERABLE, not merely stale. The stamp is now re-applied on every merge
commit (`evolve.merge` lands a re-stamp), so it broke again after every merge.

The cause is the stamp writer's placement rule: `docreview.stamp_set` healed a
stampless file after `<!DOCTYPE html>` but had no `<?xml …?>` case, and a plain
in-place re-stamp kept whatever bad placement the file already had.

  A  a stampless SVG with an XML prolog gets the comment AFTER the declaration,
     and the document still parses as XML (ElementTree) with the stamp in it;
  B  an SVG whose stamp sits ABOVE the declaration is healed by the next
     re-stamp — the placement is corrected, not only refused;
  C  the HTML `<!DOCTYPE html>` placement is unchanged (still after the doctype);
  D  a Markdown document (no prolog) still gets the comment at the very top;
  E  the shipped `docs/diagrams/architecture.svg` parses as XML at this commit —
     the regression can never be released again.

Deterministic: temp git checkout, no model, no server, no network.
Run: python3 tests/acceptance/8c4f2b71d9ae_the_arch_stamp_comment_never_precedes_the_xml_declaration.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import atexit  # noqa: E402

TMP = tempfile.mkdtemp(prefix="sf-doc-stamp-order-")
atexit.register(shutil.rmtree, TMP, True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not ok) else ""))


DOCS_YAML = """arch_staleness:
  threshold_commits: 20
  files:
    - docs/diagrams/architecture.svg
    - docs/diagrams/page.html
    - docs/ARCHITECTURE.md
doc_review:
  threshold_commits: 10
  register: docs/reviews.jsonl
  files:
    - docs/diagrams/architecture.svg
    - docs/diagrams/page.html
    - docs/ARCHITECTURE.md
"""
# an SVG delivered WITHOUT a stamp, with the XML prolog a real renderer emits
SVG_FRESH = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<svg xmlns="http://www.w3.org/2000/svg"><text>old</text></svg>\n')
# the broken shape measured at HEAD: the comment landed above the declaration
SVG_BROKEN = ('<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n'
              '<?xml version="1.0" encoding="UTF-8"?>\n'
              '<svg xmlns="http://www.w3.org/2000/svg"><text>old</text></svg>\n')
HTML = ('<!DOCTYPE html>\n'
        '<html><body><p>a page with no stamp</p></body></html>\n')
MD = '# Architecture\n\nProse an agent reads.\n'
ONE_LINE_SVG = '<?xml version="1.0" encoding="UTF-8"?><svg xmlns="http://www.w3.org/2000/svg"/>'
MULTILINE_SVG = ('<?xml version="1.0"\n'
                 '     encoding="UTF-8"\n'
                 '     standalone="yes"?>\n'
                 '<svg xmlns="http://www.w3.org/2000/svg"><text>wrapped</text></svg>\n')
BOM_SVG = ('\ufeff<?xml version="1.0" encoding="UTF-8"?>\n'
           '<svg xmlns="http://www.w3.org/2000/svg"><text>bom</text></svg>\n')
LOWERCASE_HTML = '<!doctype html>\n<html><body><p>lowercase doctype</p></body></html>\n'
LATE_STAMP_SVG = ('<!-- note: arch-stamp is documented here, not repeated -->\n'
                  '<!-- filler 1 -->\n'
                  '<!-- filler 2 -->\n'
                  '<!-- filler 3 -->\n'
                  '<!-- arch-stamp: commit=bbbb222 date=2026-01-01 -->\n'
                  '<?xml version="1.0" encoding="UTF-8"?>\n'
                  '<svg xmlns="http://www.w3.org/2000/svg"><text>late</text></svg>\n')


def _write(rel, text):
    path = os.path.join(TMP, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _read(rel):
    with open(os.path.join(TMP, rel), encoding="utf-8") as f:
        return f.read()


def _git(*args):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t"] + list(args),
                          cwd=TMP, capture_output=True, text=True).stdout.strip()


for rel, text in (("config/docs.yaml", DOCS_YAML),
                  ("docs/diagrams/architecture.svg", SVG_FRESH),
                  ("docs/diagrams/page.html", HTML),
                  ("docs/ARCHITECTURE.md", MD)):
    _write(rel, text)
_git("init", "-q")
_git("add", "-A")
_git("commit", "-qm", "seed")
C1 = _git("rev-parse", "--short", "HEAD")

from longrun.core import docreview   # noqa: E402

# every file needs its review entry before a stamp may advance — that rule is
# pinned by 1a0855271b59; here it is satisfied so we can measure ONLY placement.
reg = os.path.join(TMP, "docs", "reviews.jsonl")
os.makedirs(os.path.dirname(reg), exist_ok=True)
with open(reg, "w", encoding="utf-8") as f:
    for rel in ("docs/diagrams/architecture.svg", "docs/diagrams/page.html",
                "docs/ARCHITECTURE.md"):
        f.write('{"ts": 1.0, "date": "2026-01-01", "file": "%s", "from_commit": "", '
                '"to_commit": "%s", "outcome": "verified", "note": "pin", "by": "pin"}\n'
                % (rel, C1))

# ---- A) a stampless SVG: the comment goes AFTER the XML declaration ---------
docreview.stamp_set(TMP, C1, "2026-01-02")
svg = _read("docs/diagrams/architecture.svg")
lines = svg.splitlines()
check("A1 the comment is NOT the first line of the SVG",
      lines and not lines[0].startswith("<!-- arch-stamp"), lines[:2])
check("A2 the document opens with the XML declaration",
      svg.startswith("<?xml"), lines[:2])
try:
    root = ET.fromstring(svg)
    parsed = root.tag.endswith("svg")
except ET.ParseError as exc:
    parsed = False
    root = exc
check("A3 the stamped SVG parses as XML (Chrome would render it)", parsed, root)
check("A4 the new commit is in the stamp and it sits inside the document",
      ("commit=%s" % C1) in svg and "arch-stamp" in svg, svg[:200])

# ---- B) a stamp above the declaration is HEALED by the next re-stamp --------
_write("docs/diagrams/architecture.svg", SVG_BROKEN)
_git("add", "-A")
_git("commit", "-qm", "the broken placement, as committed at HEAD a850952d")
C2 = _git("rev-parse", "--short", "HEAD")
with open(reg, "a", encoding="utf-8") as f:
    f.write('{"ts": 2.0, "date": "2026-01-02", "file": "docs/diagrams/architecture.svg", '
            '"from_commit": "", "to_commit": "%s", "outcome": "verified", '
            '"note": "pin", "by": "pin"}\n' % C2)
broken = _read("docs/diagrams/architecture.svg")
try:
    ET.fromstring(broken)
    was_broken = False
except ET.ParseError:
    was_broken = True
check("B0 the fixture really is unrenderable before the fix", was_broken)
docreview.stamp_set(TMP, C2, "2026-01-02")
healed = _read("docs/diagrams/architecture.svg")
check("B1 the re-stamp MOVES the comment below the declaration",
      healed.startswith("<?xml") and ("commit=%s" % C2) in healed, healed[:200])
try:
    ET.fromstring(healed)
    ok_xml = True
except ET.ParseError as exc:
    ok_xml = exc
check("B2 the healed SVG parses as XML", ok_xml is True, ok_xml)
check("B3 the stamp is still a single line (no double stamp from the move)",
      healed.count("arch-stamp") == 1, healed.count("arch-stamp"))

# ---- C) the HTML doctype placement is unchanged -----------------------------
html = _read("docs/diagrams/page.html")
check("C1 the comment follows `<!DOCTYPE html>`",
      html.startswith("<!DOCTYPE html>\n<!-- arch-stamp:"), html[:120])

# ---- D) a Markdown document still gets the stamp at the very top ------------
check("D1 Markdown (no prolog) carries the stamp on its first line",
      _read("docs/ARCHITECTURE.md").startswith("<!-- arch-stamp:"),
      _read("docs/ARCHITECTURE.md")[:80])

# ---- F) the shapes the first cut of _prolog_end got wrong ---------------
# F1: a prolog file with NO newline (the CRITICAL: returning 0 put the comment
#     back ABOVE the declaration — the very bug this pin exists for).
_write("docs/diagrams/architecture.svg", ONE_LINE_SVG)
_write("docs/ARCHITECTURE.md", MD)
_git("add", "-A")
_git("commit", "-qm", "one-line svg, no newline")
C3 = _git("rev-parse", "--short", "HEAD")
with open(reg, "a", encoding="utf-8") as f:
    for rel in ("docs/diagrams/architecture.svg", "docs/ARCHITECTURE.md"):
        f.write('{"ts": 3.0, "date": "2026-01-03", "file": "%s", "from_commit": "", '
                '"to_commit": "%s", "outcome": "verified", "note": "pin", "by": "pin"}\n'
                % (rel, C3))
docreview.stamp_set(TMP, C3, "2026-01-03")
one = _read("docs/diagrams/architecture.svg")
check("F1 a one-line SVG keeps the declaration first (never stamped at offset 0)",
      one.startswith("<?xml"), one[:120])
check("F2 the one-line SVG still carries the new stamp",
      ("commit=%s" % C3) in one and one.count("arch-stamp") == 1, one[:200])
try:
    ET.fromstring(one)
    ok_one = True
except ET.ParseError as exc:
    ok_one = exc
check("F3 the one-line SVG parses as XML", ok_one is True, ok_one)

# F4: a MULTI-LINE XML declaration — the comment must not land inside it.
_write("docs/diagrams/architecture.svg", MULTILINE_SVG)
_git("add", "-A")
_git("commit", "-qm", "multi-line xml declaration")
C4 = _git("rev-parse", "--short", "HEAD")
with open(reg, "a", encoding="utf-8") as f:
    f.write('{"ts": 4.0, "date": "2026-01-04", "file": "docs/diagrams/architecture.svg", '
            '"from_commit": "", "to_commit": "%s", "outcome": "verified", '
            '"note": "pin", "by": "pin"}\n' % C4)
docreview.stamp_set(TMP, C4, "2026-01-04")
multi = _read("docs/diagrams/architecture.svg")
_ml = multi.splitlines()
_decl_line = next((k for k, ln in enumerate(_ml) if "?>" in ln), -1)
_stamp_line = next((k for k, ln in enumerate(_ml) if ln.lstrip().startswith("<!-- arch-stamp")), -1)
check("F4 the comment follows the WHOLE multi-line declaration",
      _decl_line != -1 and _stamp_line == _decl_line + 1, _ml[:5])
try:
    ET.fromstring(multi)
    ok_multi = True
except ET.ParseError as exc:
    ok_multi = exc
check("F5 the multi-line-declaration SVG parses as XML", ok_multi is True, ok_multi)

# F6: a leading UTF-8 BOM — a BOM file is still a prolog file.
_write("docs/diagrams/architecture.svg", BOM_SVG)
_git("add", "-A")
_git("commit", "-qm", "bom svg")
C5 = _git("rev-parse", "--short", "HEAD")
with open(reg, "a", encoding="utf-8") as f:
    f.write('{"ts": 5.0, "date": "2026-01-05", "file": "docs/diagrams/architecture.svg", '
            '"from_commit": "", "to_commit": "%s", "outcome": "verified", '
            '"note": "pin", "by": "pin"}\n' % C5)
docreview.stamp_set(TMP, C5, "2026-01-05")
bom = _read("docs/diagrams/architecture.svg")
check("F6 a BOM file is stamped AFTER its declaration, not at offset 0",
      bom.lstrip("\ufeff").startswith("<?xml") and "arch-stamp" in bom,
      bom[:120])
try:
    ET.fromstring(bom.lstrip("\ufeff"))
    ok_bom = True
except ET.ParseError as exc:
    ok_bom = exc
check("F7 the BOM SVG parses as XML", ok_bom is True, ok_bom)

# F8: a LOWERCASE doctype is still a prolog.
_write("docs/diagrams/page.html", LOWERCASE_HTML)
_git("add", "-A")
_git("commit", "-qm", "lowercase doctype")
C6 = _git("rev-parse", "--short", "HEAD")
with open(reg, "a", encoding="utf-8") as f:
    f.write('{"ts": 6.0, "date": "2026-01-06", "file": "docs/diagrams/page.html", '
            '"from_commit": "", "to_commit": "%s", "outcome": "verified", '
            '"note": "pin", "by": "pin"}\n' % C6)
docreview.stamp_set(TMP, C6, "2026-01-06")
low_html = _read("docs/diagrams/page.html")
check("F8 a lowercase <!doctype> keeps the comment below it",
      low_html.splitlines()[0].lower().startswith("<!doctype")
      and low_html.splitlines()[1].lstrip().startswith("<!-- arch-stamp"),
      low_html[:140])

# F9: healing finds a LATE stamp (not just one in the first 3 lines) and never
#     mistakes a prose mention of `arch-stamp` for the stamp comment itself.
_write("docs/diagrams/architecture.svg", LATE_STAMP_SVG)
_git("add", "-A")
_git("commit", "-qm", "late stamp below a prose mention")
C7 = _git("rev-parse", "--short", "HEAD")
with open(reg, "a", encoding="utf-8") as f:
    f.write('{"ts": 7.0, "date": "2026-01-07", "file": "docs/diagrams/architecture.svg", '
            '"from_commit": "", "to_commit": "%s", "outcome": "verified", '
            '"note": "pin", "by": "pin"}\n' % C7)
docreview.stamp_set(TMP, C7, "2026-01-07")
late = _read("docs/diagrams/architecture.svg")
check("F9 the declaration is back at the very top after healing a late stamp",
      late.startswith("<?xml"), late[:160])
check("F10 a prose mention of arch-stamp is not treated as the stamp",
      "arch-stamp is documented here" in late and late.count("arch-stamp") == 2,
      late[:300])
try:
    ET.fromstring(late)
    ok_late = True
except ET.ParseError as exc:
    ok_late = exc
check("F11 the healed late-stamp SVG parses as XML", ok_late is True, ok_late)

# ---- E) EVERY shipped diagram parses and carries a legal stamp ------------
diag_dir = os.path.join(REPO, "docs", "diagrams")
diags = sorted(f for f in os.listdir(diag_dir)
               if f.endswith((".svg", ".html"))) if os.path.isdir(diag_dir) else []
check("E0 docs/diagrams ships diagrams to check", bool(diags), diag_dir)
for name in diags:
    path = os.path.join(diag_dir, name)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    head = text[:1] == "\ufeff" and text[1:] or text
    first = head.splitlines()[0].strip() if head.splitlines() else ""
    check("E1 %s: the stamp does not precede the declaration" % name,
          not first.startswith("<!-- arch-stamp"), first[:80])
    if name.endswith(".svg"):
        try:
            ET.fromstring(head)
            ok_d = True
            why_d = ""
        except ET.ParseError as exc:
            ok_d = False
            why_d = str(exc)
        check("E2 %s: parses as XML (the diagram renders)" % name, ok_d, why_d)
    check("E3 %s: carries exactly one arch-stamp" % name,
          text.count("arch-stamp: commit=") == 1, text.count("arch-stamp: commit="))

print("---")
ok_count = sum(results)
print("doc-stamp-order-pin: %d/%d PASS" % (ok_count, len(results)))
sys.exit(0 if ok_count == len(results) else 1)
