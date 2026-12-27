#!/usr/bin/env python3
"""new_test — allocate a UNIQUE, content-derived ID for a new acceptance test.

WHY THIS EXISTS (2026-12-07, operator: "i numeri dei test vXXX sporcano perche'
sono sequenziali ... non ce piu' sto casino"). A sequential `vNNNN` is allocated
by READING `tests/acceptance/` and taking max+1. That is a race with no possible
winner: two agents in two worktrees each read a directory that does not contain
the other's file yet, so both take the SAME number. Measured that day: two
different tests were both named `30050f9555b8` by two sessions minutes apart.

An ID derived from CONTENT cannot have that failure. The name of the test is
stable, so the ID is a pure function of it — a 12-hex short hash, the same shape
as a short commit id. Two agents writing DIFFERENT tests get different IDs by
construction; the same test twice is refused instead of silently overwriting.

  python3 scripts/new_test.py "the slug I am locking down"
      -> tests/acceptance/<12hex>_<normalised_slug>.py  (created, never overwritten)
  python3 scripts/new_test.py --print "the slug"
      -> just the id and the file name

Atomicity: the file is created with O_CREAT|O_EXCL, so even two processes that
somehow computed the same name cannot both win — the loser gets an error and a
message naming the collision, never a clobbered test.
"""
import hashlib
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACCDIR = os.path.join(REPO, "tests", "acceptance")
ID_LEN = 12


def _slug(text):
    """The normalised file-name fragment: lowercase words joined by underscores."""
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")
    return s or "test"


def test_id(text):
    """The 12-hex ID of one test slug — a pure function, never a counter."""
    return hashlib.sha256(_slug(text).encode("utf-8")).hexdigest()[:ID_LEN]


def test_filename(text):
    """`<id>_<slug>.py` — the ONE name shape the battery discovers."""
    return "%s_%s.py" % (test_id(text), _slug(text))


def allocate(text, accdir=None):
    """Create the test file atomically and return its path. Never overwrites."""
    accdir = accdir or ACCDIR
    path = os.path.join(accdir, test_filename(text))
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise SystemExit(
            "refusing to overwrite %s — a test with that slug already exists "
            "(the ID is derived from the slug, so this is the SAME test). "
            "Pick a different slug, or edit the existing file." % path)
    try:
        os.write(fd, _stub(text).encode("utf-8"))
    finally:
        os.close(fd)
    return path


def _stub(text):
    slug = _slug(text)
    return (
        '#!/usr/bin/env python3\n'
        '"""%s — %s\n'
        '\n'
        'WHY: <the measurement that shows the defect>.\n'
        '\n'
        'Run: python3 tests/acceptance/%s\n'
        '"""\n'
        'import os\n'
        'import sys\n'
        '\n'
        'REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n'
        'RESULTS = []\n'
        '\n'
        '\n'
        'def check(name, ok, detail=""):\n'
        '    RESULTS.append(bool(ok))\n'
        '    print(("PASS " if ok else "FAIL ") + name\n'
        '          + ((" :: " + str(detail)) if detail and not ok else ""))\n'
        '\n'
        '\n'
        'print("\\n%%d/%%d PASS" %% (sum(RESULTS), len(RESULTS)))\n'
        'sys.exit(0 if all(RESULTS) else 1)\n'
        % (test_id(text), str(text or "").strip() or slug, test_filename(text))
    )


def main(argv):
    if "--help" in argv[1:] or "-h" in argv[1:]:
        print(__doc__.strip())
        return 0
    args = [a for a in argv[1:] if a != "--print"]
    if not args:
        print(__doc__.strip())
        return 2
    text = " ".join(args)
    if "--print" in argv[1:]:
        print(test_filename(text))
        return 0
    path = allocate(text)
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
