#!/usr/bin/env python3
"""58939bb796b6: a binary doc that extracts to NO text (an image-only PNG, a scanned
PDF) must still be RECORDED in the index, or the background codebase indexer
re-extracts it (docling layout + OCR — ~40 MB of unreleased RSS per pass) on
EVERY rebuild, forever.

Live defect (2026-12-02): `codeindex.build` did `if text is None: continue`, so
a no-text file never got a `files` row; the mtime/size short-circuit could never
match and the docling OCR pipeline ran on it every ~10 s while `longrun` climbed
to 25 GB RSS (+202 MB/min). The pin: after a build, the no-text file IS in
`files`; a SECOND build does NOT re-run extraction on it.
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1489-")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import codeindex as ci  # noqa: E402
from longrun.memory import docio  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ws = os.path.join(TMP, "ws")
os.makedirs(ws)
with open(os.path.join(ws, "hello.py"), "w", encoding="utf-8") as f:
    f.write("def hello_world():\n    return 42\n")
# A binary document the walker hands to docio (default ignore drops images,
# but a .pdf is walked and goes through docling + OCR).
pdf = os.path.join(ws, "scanned.pdf")
with open(pdf, "wb") as f:
    f.write(b"%PDF-1.4\n" + b"0" * 64)

calls = {"n": 0}
_real_extract = docio.extract


def fake_extract(path, max_kb=25600):
    """Deterministic stand-in for docling+OCR on an image with no text."""
    calls["n"] += 1
    return {"text": None, "engine": "no text (image has no OCR text)",
            "ok": False, "chars": 0, "pages": 1, "pages_with_text": 0,
            "pages_empty": 1, "avg_chars_per_page": 0.0, "extracted_pages": [],
            "quality": 0.0, "recommend_visual": True}


docio.extract = fake_extract
try:
    res1 = ci.build(ws)
    after_first = calls["n"]
    check("1a extraction ran on the document during the first build", after_first >= 1, after_first)

    db = ci._connect(ws)
    ci._init(db)
    row = db.execute("SELECT path, size, hash FROM files WHERE path=?", (pdf,)).fetchone()
    db.close()
    check("1b the no-text file IS recorded in the index", row is not None,
          dict(row) if row else None)
    check("1c it carries a size so the mtime/size short-circuit can match",
          row is not None and row["size"] == os.path.getsize(pdf))

    res2 = ci.build(ws)
    after_second = calls["n"]
    check("2a a second build does NOT re-extract the no-text file",
          after_second == after_first, "first=%d second=%d" % (after_first, after_second))
    check("2b the file count is stable across builds",
          res1.get("files") == res2.get("files"),
          "%s vs %s" % (res1.get("files"), res2.get("files")))

    db = ci._connect(ws)
    ci._init(db)
    hello_chunks = db.execute("SELECT count(*) c FROM chunks WHERE path=?",
                              (os.path.join(ws, "hello.py"),)).fetchone()["c"]
    db.close()
    check("3a the text file is still indexed normally", hello_chunks >= 1, hello_chunks)
finally:
    docio.extract = _real_extract

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
