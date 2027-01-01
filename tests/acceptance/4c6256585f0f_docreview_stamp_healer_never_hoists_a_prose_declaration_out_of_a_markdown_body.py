#!/usr/bin/env python3
"""4c6256585f0f — the stamp healer never hoists a prose declaration out of a Markdown body.

Autodebug 20270101-0205: `doc_review.py stamp` on docs/ARCHITECTURE.md put a
literal `<!DOCTYPE html>` on line 1 and ate the code spans documenting it
(`prolog (`` / ``)`), because `_stamp_after_prolog()` searched the WHOLE file
for a declaration with no check that the file IS an HTML/XML document.

  A  stamping an .md that documents `<!DOCTYPE html>` / `<?xml …?>` in its
     body leaves line 1 (the stamp) and every prose literal intact;
  B  an SVG whose stamp sits above its XML declaration is still healed;
  C  an HTML page whose stamp sits above its DOCTYPE is still healed.

Deterministic: temp git checkout, no model, no server, no network.
Run: python3 tests/acceptance/4c6256585f0f_docreview_stamp_healer_never_hoists_a_prose_declaration_out_of_a_markdown_body.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import atexit  # noqa: E402

TMP = tempfile.mkdtemp(prefix="sf-doc-stamp-md-guard-")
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

# The measured corruption shape: stamp on line 1, prose deep in the body
# documenting the prolog heal with literal declarations in code spans.
MD = ("<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n"
      "# Longrun Architecture\n"
      "\n"
      "The stamp follows the prolog (`<?xml version=\"1.0\"?>` / `<!DOCTYPE html>`): "
      "`_prolog_end`/`_stamp_after_prolog` in `docreview.py`.\n"
      "A second mention: `<!DOCTYPE html>` again, in prose.\n")

SVG_BROKEN = ('<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n'
              '<?xml version="1.0" encoding="UTF-8"?>\n'
              '<svg xmlns="http://www.w3.org/2000/svg"><text>old</text></svg>\n')

HTML_BROKEN = ('<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n'
               '<!DOCTYPE html>\n'
               '<html><body><p>page</p></body></html>\n')

FILES = ("docs/diagrams/architecture.svg", "docs/diagrams/page.html",
         "docs/ARCHITECTURE.md")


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


def _register(commit, tag):
    reg = os.path.join(TMP, "docs", "reviews.jsonl")
    with open(reg, "a", encoding="utf-8") as f:
        for rel in FILES:
            f.write('{"ts": %s, "date": "2026-01-01", "file": "%s", "from_commit": "", '
                    '"to_commit": "%s", "outcome": "verified", '
                    '"note": "pin %s", "by": "pin"}\n' % (tag, rel, commit, tag))


_write("config/docs.yaml", DOCS_YAML)
_write("docs/diagrams/architecture.svg", SVG_BROKEN)
_write("docs/diagrams/page.html", HTML_BROKEN)
_write("docs/ARCHITECTURE.md", MD)
_git("init", "-q")
_git("add", "-A")
_git("commit", "-qm", "seed: broken svg/html placements, md documenting prolog literals")
C1 = _git("rev-parse", "--short", "HEAD")

from longrun.core import docreview  # noqa: E402

_register(C1, "1.0")
docreview.stamp_set(TMP, C1, "2026-01-02")

# ---- A) Markdown: line 1 and the prose literals survive the re-stamp -------
md = _read("docs/ARCHITECTURE.md")
lines = md.splitlines()
check("A1 Markdown line 1 is still the stamp (no hoisted declaration)",
      lines and lines[0].startswith("<!-- arch-stamp:") and ("commit=%s" % C1) in lines[0],
      lines[:3])
check("A2 the `<!DOCTYPE html>` prose literals are intact (both mentions)",
      md.count("<!DOCTYPE html>") == 2, md.count("<!DOCTYPE html>"))
check("A3 the `<?xml …?>` prose literal is intact",
      '<?xml version="1.0"?>' in md, md[:400])
check("A4 the documenting sentence kept its code spans",
      "`_prolog_end`/`_stamp_after_prolog`" in md
      and "(`<?xml" in md and "/ `<!DOCTYPE html>`)" in md, md[:500])
check("A5 exactly one arch-stamp in the Markdown",
      md.count("arch-stamp: commit=") == 1, md.count("arch-stamp: commit="))

# ---- B) SVG: a stamp above the declaration is still healed -----------------
svg = _read("docs/diagrams/architecture.svg")
check("B1 the SVG declaration is restored to the top",
      svg.startswith("<?xml"), svg[:160])
try:
    ET.fromstring(svg)
    ok_svg = True
except ET.ParseError as exc:
    ok_svg = exc
check("B2 the healed SVG parses as XML", ok_svg is True, ok_svg)

# ---- C) HTML: a stamp above the DOCTYPE is still healed --------------------
html = _read("docs/diagrams/page.html")
check("C1 the HTML doctype is restored to the top, stamp right after it",
      html.startswith("<!DOCTYPE html>\n<!-- arch-stamp:"), html[:160])

# ---- D) the gate itself: extension kinds + decl-at-offset-0 ----------------
check("D1 .md/.txt/extensionless never carry a hoistable declaration",
      not docreview._may_carry_decl("a/b.md", MD)
      and not docreview._may_carry_decl("a/b.txt", MD)
      and not docreview._may_carry_decl("a/b", MD))
check("D2 .SVG/.HTML/.xhtml/.xml (any case) may carry one",
      docreview._may_carry_decl("a/b.SVG", MD)
      and docreview._may_carry_decl("a/b.HTML", MD)
      and docreview._may_carry_decl("a/b.xhtml", MD)
      and docreview._may_carry_decl("a/b.xml", MD))
check("D3 text opening with a declaration at offset 0 may carry one",
      docreview._may_carry_decl("a/b", '<!DOCTYPE html>\n<html/>\n')
      and docreview._may_carry_decl("", '\ufeff<?xml version="1.0"?>\n<svg/>\n'))

print("---")
print("docreview-md-guard-pin: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
