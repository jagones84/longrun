#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the per-turn skill trigger must not surface NOISE as if it were a match.) — pins wording/structure/call-shape in memory; drift reddens it with the behaviour intact
"""d4f7a2b19c83 — the per-turn skill trigger must not surface NOISE as if it were a match.

Operator (2026-12-12): *"Poi vedo che non usi da solo le skill che hai. Audit di
come mai."* — the audit found the trigger worked, but had NO floor, so on a message
that matched no skill it still printed three rows:

    "Spiegamalo piu scematico e concisi i fix ma comprensibile"
      -> hotfix (6.203), large-codebase-review (6.203), android-native-dev (4.896)

None of those could apply, and the block spent three of the turn's scarce lines on
them. The ACTUAL fitting skill never appeared either: the query is Italian and the
skill text English, and the semantic backend was COLD (`semantic.ready()` False) —
measured, not assumed.

Measured distribution on the real library (447 skills, semantic cold):
    genuine requests   15.1 - 36.0   (dgx spark 36.0 / battery gate 30.1 / restart 22.3)
    pure noise tail     4.9 -  6.2
A floor of 12 separates them with room on both sides; it is CONFIG
(`skills.trigger_floor`) so it is tunable without a code change.

This test ships its OWN three-skill fixture and points `LONGRUN_SKILLS_DIR` at it:
`skills/` is gitignored, so a fresh worktree only carries `skills/core/` and a test
written against the real library would fail there for the WRONG reason.

Contract locked here:
  A  a message that matches no skill yields NO block (no noise, no cost);
  B  a genuine request still yields its skill (the floor did not silence it);
  C  the floor is configuration with a safe default, and an explicit floor overrides it;
  D  the block is ranked best-first and STOPS at the first sub-floor row.

No model, no network, no server.

Run: python3 tests/acceptance/d4f7a2b19c83_skill_trigger_floor_drops_noise.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ---- a THREE-skill fixture, so the ranker has a known, tiny corpus ----------
_TMP = tempfile.mkdtemp(prefix="sf-trigger-")
os.environ["LONGRUN_SKILLS_DIR"] = os.path.join(_TMP, "skills")
os.environ.setdefault("LONGRUN_CONFIG_DIR", os.path.join(_TMP, "cfg"))

_FIXTURE = {
    "match": ("dgx-spark-setup",
              "Install and connect a DGX Spark box on the local network; covers "
              "the static IP, the ssh key and the first model load."),
    "other": ("tomato-gardening",
              "Water, prune and stake tomato plants; covers soil, sun and harvest."),
    "third": ("invoice-pdf",
              "Render invoices to PDF with the company letterhead and the tax total."),
}
for _slug, (_name, _desc) in _FIXTURE.items():
    _d = os.path.join(os.environ["LONGRUN_SKILLS_DIR"], "fixture", _name)
    os.makedirs(_d, exist_ok=True)
    with open(os.path.join(_d, "SKILL.md"), "w", encoding="utf-8") as _f:
        _f.write("---\nname: %s\ndescription: %s\n---\n\n# %s\n\n%s\n"
                 % (_name, _desc, _name, _desc))

sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.memory import skills  # noqa: E402
from longrun.tools import registry  # noqa: E402

results = []


def check(name, cond, extra=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(extra)[:300]) if extra else ""))


def _names(block):
    return [ln.split("`")[1] for ln in (block or "").splitlines() if ln.startswith("- `")]


_MATCH = "how do I connect a dgx spark box"

# ---- the fixture is really installed (otherwise every assert is vacuous) ----
check("A0 the fixture library is loaded (not an empty worktree)",
      len(skills.list_skills()) >= 3, [s["name"] for s in skills.list_skills()])

# ---- A: no match, no block -------------------------------------------------
check("A1 a message that matches no skill produces NO block",
      skills.matching_skills_block("zzzz qqqq wwww") == "")
check("A2 the operator's unmatched Italian message no longer surfaces noise",
      _names(skills.matching_skills_block(
          "Spiegamalo piu scematico e concisi i fix ma comprensibile")) == [],
      _names(skills.matching_skills_block(
          "Spiegamalo piu scematico e concisi i fix ma comprensibile")))

# ---- B: a genuine request still surfaces its skill -------------------------
check("B1 a genuine request still yields its skill (the floor did not silence it)",
      "dgx-spark-setup" in _names(skills.matching_skills_block(_MATCH)),
      _names(skills.matching_skills_block(_MATCH)))
check("B2 an unrelated skill is not dragged in by that request",
      "tomato-gardening" not in _names(skills.matching_skills_block(_MATCH)),
      _names(skills.matching_skills_block(_MATCH)))

# ---- C: the floor is configuration, with a safe default --------------------
_src = open(os.path.join(REPO, "src", "longrun", "memory", "skills.py"),
            encoding="utf-8").read()
check("C1 the floor comes from config, not a bare literal in the loop",
      "trigger_floor" in _src and "def _score_floor" in _src)
# 2026-12-13 (bughunt): C2 used to assert only `isinstance(..., float)`, which the
# exception FALLBACK satisfied — so it stayed green while `_score_floor` read an
# undefined `load_config()` and ALWAYS returned 12.0, making `skills.trigger_floor`
# unreachable. The pin now drives the CONFIG path: a scoped config must win, so a
# moved/broken loader that silently falls back to the default is a FAIL.
with registry.scoped_config({"skills": {"trigger_floor": 77.0}}):
    _configured = skills._score_floor()
check("C2 the floor is READ FROM CONFIG (a broken loader cannot silently fall back)",
      isinstance(skills._score_floor(), float) and _configured == 77.0, _configured)
check("C3 an explicit floor overrides the config (a caller can force 0)",
      # A term the fixture DOES share ("dgx") with a huge explicit floor drops it,
      # while floor=0 keeps it — the floor is a caller argument, not a constant.
      _names(skills.matching_skills_block(_MATCH, limit=10, floor=1e9)) == []
      and _names(skills.matching_skills_block(_MATCH, limit=10, floor=0)) != [])

# ---- D: ranked, and the tail cannot come back ------------------------------
_raw = skills.search_skills(_MATCH, limit=10) or []
_scores = [h["score"] for h in _raw]
check("D1 scores are ranked best-first", _scores == sorted(_scores, reverse=True), _scores)
_rows = _names(skills.matching_skills_block(_MATCH, limit=10))
_by = {h["name"]: h["score"] for h in _raw}
check("D2 every surfaced row clears the floor (no tail row after a good one)",
      all(float(_by[n]) >= skills._score_floor() for n in _rows if n in _by),
      [(n, _by.get(n)) for n in _rows])
check("D3 a caller's explicit floor is respected exactly",
      _names(skills.matching_skills_block(_MATCH, limit=10, floor=1e9)) == [],
      _names(skills.matching_skills_block(_MATCH, limit=10, floor=1e9)))

shutil.rmtree(_TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
