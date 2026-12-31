#!/usr/bin/env python3
"""d6eaf763c578 - a Source Control file row is ONE line at every width.

WHY (operator, phone screenshot 2026-12-31): the Changes list ate the panel - each
changed file cost THREE lines (name, the directory on its own line, then the diff
stat plus two oversized square buttons), and the commit box opened with a placeholder
that wrapped onto three lines. The same anatomy existed in the Review checklist
header (subject over dir) and the 'not on the remote' hint wrapped as a paragraph.

The 2026-12-10 phone rule (e93979c984c6) stacked .gitdir under .gitname to stop a
row pushing past a 360px panel. The row stays ONE line now: both halves ellipsize
(their title keeps the whole path), the two row verbs drop to the 24x24 a11y floor
(39b4919681df) instead of inheriting #inspector button.ghost's 28px box, and the
hint is one clamped line. ~72px per file becomes ~24px, no datum removed.

Run: python3 tests/acceptance/d6eaf763c578_source_control_file_rows_are_one_compact_line_at_every_width.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


CSS = _read("webui/assets/app.css")
GIT = _read("webui/assets/app/20-git.js")

# --- A. the row is one line at EVERY width -----------------------------------
row = re.search(r"\n  \.gitsc \.gitrow \{([^}]*)\}", CSS)
check("A1 the base file row never wraps",
      row is not None and "flex-wrap: nowrap" in row.group(1),
      row.group(1)[:160] if row else "rule not found")

_m700 = CSS[CSS.find("@media (max-width: 700px) {"):]
_m700 = _m700[:_m700.find("\n  }")]
check("A2 the phone block no longer stacks the row",
      ".gitsc .gitrow { flex-wrap: wrap" not in _m700, _m700[:400])
check("A3 the phone block no longer gives the directory its own line",
      ".gitsc .gitdir { flex: 1 1 100%" not in _m700, _m700[:400])
check("A4 on a phone the directory ellipsizes INLINE after the name",
      ".gitsc .gitname { flex: 0 1 auto; }" in _m700
      and ".gitsc .gitdir { flex: 1 2 auto; }" in _m700, _m700[:400])
check("A4b the empty spacer yields to the path on a phone",
      ".gitsc .gitrow .u-f1 { display: none; }" in _m700, _m700[:400])
check("A4c a ROOT file (no directory span) still parks its stat at the edge",
      ".gitsc .gitrow .gitstat { margin-left: auto; }" in _m700, _m700[:400])

d = re.search(r"\n  \.gitsc \.gitdir \{([^}]*)\}", CSS)
check("A5 the directory truncates instead of overflowing",
      d is not None and "text-overflow: ellipsis" in d.group(1)
      and "min-width: 0" in d.group(1) and "white-space: nowrap" in d.group(1),
      d.group(1)[:160] if d else "rule not found")

n = re.search(r"\n  \.gitsc \.gitname \{([^}]*)\}", CSS)
check("A6 the file name can give width back to the row",
      n is not None and "ellipsis" in n.group(1) and "min-width: 0" in n.group(1),
      n.group(1)[:160] if n else "rule not found")

# --- B. the two row verbs are 24x24 (the a11y floor), not 28px boxes ---------
verb = re.search(r"#inspector \.gitsc \.gitrow \.gita \{([^}]*)\}", CSS)
check("B1 the row verbs pin a 24x24 box inside the inspector",
      verb is not None and "width: 24px" in verb.group(1)
      and "height: 24px" in verb.group(1),
      verb.group(1)[:200] if verb else "rule not found")
check("B2 the verb box drops the ghost padding (a glyph, not a boxed button)",
      verb is not None and "padding: 0" in verb.group(1)
      and "justify-content: center" in verb.group(1),
      verb.group(1)[:200] if verb else "rule not found")
check("B3 the row still ships both verbs (stage/unstage + discard)",
      'data-git-stage="1"' in GIT and 'data-git-discard="1"' in GIT
      and 'data-git-unstage="1"' in GIT)

# --- C. the commit box no longer opens with a paragraph ----------------------
ta = re.search(r"\n  \.gitsc \.git-cbox textarea \{([^}]*)\}", CSS)
mh = re.search(r"min-height:\s*(\d+)px", ta.group(1)) if ta else None
check("C1 the commit textarea is one line tall before it grows (<=36px)",
      mh is not None and int(mh.group(1)) <= 36,
      ta.group(1)[:160] if ta else "rule not found")
check("C2 the placeholder no longer repeats the Ctrl+Enter shortcut + branch",
      "Ctrl+Enter to commit on" not in GIT)
check("C3 the shortcut still lives on the Commit button (no datum lost)",
      'class="git-kbd"' in GIT and "Ctrl+Enter" in GIT)
check("C4 the textarea declares rows=1 (a textarea defaults to TWO rows tall)",
      '<textarea rows="1" data-git-msg=' in GIT)
check("C5 the commit box GROWS with its message via the composer's own grower",
      "import { _growField } from './23-layout-boot.js'" in GIT
      and "_growField(ta, 160)" in GIT)
check("C6 the whole branch is still announced (aria-label, not a tooltip)",
      '_attr("commit message on " + branch)' in GIT)
check("C7 a RESTORED draft is grown too (a re-render sets value, never fires input)",
      "ta.value = _gitDraft(repo);" in GIT
      and GIT.count("_growField(ta, 160)") >= 2)

# --- D. the 'not on the remote' hint is ONE clamped line --------------------
hint = re.search(r"\n  \.gitsc \.remaining\.githint \{([^}]*)\}", CSS)
check("D1 the unpublished hint clamps to one line",
      hint is not None and "white-space: nowrap" in hint.group(1)
      and "text-overflow: ellipsis" in hint.group(1),
      hint.group(1)[:160] if hint else "rule not found")
check("D2 the hint keeps its whole sentence in title",
      'class="remaining githint" title=' in GIT)

# --- E. the same row anatomy in the Review checklist header ----------------
check("E1 the review header no longer stacks subject over directory",
      ".gitsc .gitrv-subj { flex: 1 1 100%" not in CSS
      and ".gitsc .gitrv-dir { flex: 1 1 100%" not in CSS)
check("E2 the review header keeps subject + directory inline",
      ".gitsc .gitrv-subj { flex: 0 1 auto" in CSS
      and ".gitsc .gitrv-dir { flex: 0 2 auto" in CSS)

# --- F. the review file row is the changed-file row's twin (no wrap) --------
f = re.search(r"\n  \.gitsc \.gitrv-f \{([^}]*)\}", CSS)
check("F1 the review file row does not wrap either",
      f is not None and "flex-wrap: wrap" not in f.group(1)
      and "display: flex" in f.group(1) and "min-width: 0" in f.group(1),
      f.group(1)[:200] if f else "rule not found")

# --- G. the nested list gutter is not 18px of air ---------------------------
gb = re.search(r"\n  \.gitsc \.gfld-b \{([^}]*)\}", CSS)
pad = re.search(r"padding:\s*2px 0 4px (\d+)px", gb.group(1)) if gb else None
check("G1 the nested Changes list keeps a tight gutter (<=12px)",
      pad is not None and int(pad.group(1)) <= 12,
      gb.group(1)[:160] if gb else "rule not found")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
