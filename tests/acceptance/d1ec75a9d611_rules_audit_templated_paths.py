#!/usr/bin/env python3
"""d1ec75a9d611 (RED) — the rules doctor must not flag a TEMPLATED path as stale.

`memory.rules.audit()` warns `rules.stale_path` when a rule names an absolute path
that does not exist. Its `_AUDIT_PATH` regex starts a candidate at any `~`/`/`, so
for a rule that documents a TEMPLATED path — `<repo>/AGENTS.md`, or
`…/skills/<category>/<name>/SKILL.md` — it matches the `/`+tail AFTER the `>`, i.e.
`/AGENTS.md` / `/SKILL.md`, and reports a stale path that never existed. Live
evidence 2026-12-01: 3 such false warnings right now (2 in the operator's
Global_rules.md, 1 in the project Project_rules.md — all `<…>` templates).

The doctor is "conservative on purpose" (a false stale costs more than a missed
one), so the fix is to NOT start a candidate right after a placeholder-closer `>`.

Contract:
  A) a templated path (`<repo>/AGENTS.md`, `…/<a>/<b>/SKILL.md`, `/home/<u>/x.md`)
     yields NO stale_path;
  B) a genuinely missing absolute path is STILL reported (no new false negative);
  C) an existing absolute path is not reported.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/d1ec75a9d611_rules_audit_templated_paths.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1364-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_MEMORY_DIR"] = os.path.join(TMP, "memory")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import rules as R  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# A real file that EXISTS (for C) and one that does NOT (for B).
EXISTS = os.path.join(TMP, "present.md")
with open(EXISTS, "w", encoding="utf-8") as f:
    f.write("ok\n")
MISSING = os.path.join(TMP, "ghost-dir", "nope.md")   # does not exist

RULES = "\n".join([
    "- The global layer is the harness default `<repo>/AGENTS.md`.",
    "- A skill lives at `/home/jagones/Repositories/MyRepos/longrun/skills/<category>/<name>/SKILL.md`.",
    "- A per-user note may live at `/home/<user>/notes.md`.",
    "- Audit: `grep -l '^origin: longrun' skills/*/*/SKILL.md`.",
    "- A real one: `%s` must exist." % EXISTS,
    "- A genuinely missing one: `%s` is pointed at." % MISSING,
])


def _patched(ws=None):
    return {"workspace": ws or TMP,
            "global": {"text": RULES, "files": [os.path.join(TMP, "rules.md")], "path": ""},
            "project": {"text": "", "files": [], "path": ""}}


with open(os.path.join(TMP, "rules.md"), "w", encoding="utf-8") as f:
    f.write(RULES)

_orig = R.collect
R.collect = _patched
try:
    out = R.audit()
finally:
    R.collect = _orig

stale = [f for f in out.get("findings") or [] if f.get("code") == "rules.stale_path"]
evs = [f.get("evidence") for f in stale]

check("A1 `<repo>/AGENTS.md` is NOT flagged stale", "/AGENTS.md" not in evs, "ev=%s" % evs)
check("A2 `…/<category>/<name>/SKILL.md` is NOT flagged stale",
      "/SKILL.md" not in evs, "ev=%s" % evs)
check("A3 `/home/<user>/notes.md` is NOT flagged stale", "/notes.md" not in evs,
      "ev=%s" % evs)
check("A4 a GLOB path `skills/*/*/SKILL.md` is NOT flagged stale",
      "/SKILL.md" not in evs, "ev=%s" % evs)
check("B1 a genuinely MISSING absolute path IS still reported",
      MISSING in evs, "ev=%s" % evs)
check("C1 an EXISTING absolute path is not reported", EXISTS not in evs, "ev=%s" % evs)

passed = sum(1 for r in results if r)
print("\nv1364: %d/%d" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
