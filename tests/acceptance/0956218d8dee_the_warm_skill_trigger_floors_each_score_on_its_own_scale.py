#!/usr/bin/env python3
"""0956218d8dee — the warm skill trigger must floor each score on its OWN scale.

WHY (measured): the per-turn skill trigger (`skills.matching_skills_block`) grew a
LEXICAL floor (`skills.trigger_floor`, default 12, `_score_floor`) so an unmatched
message yields no block (pin d4f7a2b19c83, calibrated on the COLD/lexical ranker:
genuine 15-36 vs the noise tail 4.9-6.2). But when the semantic backend is WARM —
which is the LIVE SERVICE, where `memory.warm_async` loads the embedding model at
boot so `semantic.ready()` is True — `search_skills` returns a NORMALIZED blend in
[0,1] (`0.65*lexn + 0.35*cos`). Comparing that blend to the lexical floor (12)
broke out of the loop on the FIRST row, so `matching_skills_block` returned "" for
EVERY message: the trigger was dead in production, and the operator's original
complaint ("autonomamente le skill non le usano") could never be fixed while the
service ran warm.

This test forces the hybrid path deterministically (no model, no network) by
stubbing `memory.semantic`'s ready/scores, and locks the contract:
  A  WARM: a genuine lexical match still surfaces (the floor is LEXICAL);
  B  WARM: a PARAPHRASE with no lexical overlap but a high cosine surfaces;
  C  WARM: a message with no real match yields NO block (the noise stays dropped);
  D  the hybrid rows expose the RAW `lexical` score the floor gates;
  E  COLD: the lexical path's behaviour is unchanged.

Run: python3 tests/acceptance/0956218d8dee_the_warm_skill_trigger_floors_each_score_on_its_own_scale.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ---- a THREE-skill fixture, so the ranker has a known, tiny corpus ----------
_TMP = tempfile.mkdtemp(prefix="sf-warm-trigger-")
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
from longrun.memory import semantic  # noqa: E402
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
_PARA = "getting a compute node working for ml"   # no lexical overlap with the fixture
_NOISE = "zzzz qqqq wwww"


def _fake_scores(texts, query, namespace="default"):
    """Cosine stub: the dgx skill is similar for MATCH/PARA, noise otherwise."""
    q = str(query).strip()
    hi = 0.82 if q == _MATCH else (0.71 if q == _PARA else 0.0)
    return [(hi if "dgx" in str(t).lower() else 0.05) for t in texts]


_real_ready, _real_scores = semantic.ready, semantic.scores
semantic.ready = lambda: True
semantic.scores = _fake_scores

try:
    # ---- fixture really loaded (otherwise every assert is vacuous) ----------
    check("A0 the fixture library is loaded (not an empty worktree)",
          len(skills.list_skills()) >= 3, [s["name"] for s in skills.list_skills()])

    # ---- D: the hybrid path ran and exposes the RAW lexical score ----------
    _raw = skills.search_skills(_MATCH, limit=5) or []
    check("D1 the hybrid path ran (rows carry a cosine)",
          bool(_raw) and _raw[0].get("semantic") is not None, str(_raw[:1]))
    check("D2 a blend score is in [0,1] and BELOW the lexical floor "
          "(the scale mismatch the fix resolves)",
          bool(_raw) and all(0.0 <= h["score"] <= 1.0 for h in _raw)
          and max(h["score"] for h in _raw) < skills._score_floor(),
          [h["score"] for h in _raw])
    _dgx = [h for h in _raw if h["name"] == "dgx-spark-setup"]
    check("D3 the match row carries its raw LEXICAL score",
          bool(_dgx) and float(_dgx[0].get("lexical") or 0.0) > 0.0, str(_dgx[:1]))

    # ---- A: the lexical match still surfaces on the warm path --------------
    check("A1 WARM: a genuine lexical match still surfaces",
          "dgx-spark-setup" in _names(skills.matching_skills_block(_MATCH)),
          _names(skills.matching_skills_block(_MATCH)))
    check("A2 WARM: an unrelated skill is not dragged in",
          "tomato-gardening" not in _names(skills.matching_skills_block(_MATCH)),
          _names(skills.matching_skills_block(_MATCH)))

    # ---- B: a paraphrase (no lexical overlap) surfaces on semantics --------
    _para_lex = [h.get("lexical") for h in (skills.search_skills(_PARA, limit=5) or [])
                 if h["name"] == "dgx-spark-setup"]
    check("B0 the paraphrase really has no lexical hit for the match skill",
          _para_lex == [0.0], _para_lex)
    check("B1 WARM: a paraphrase with no lexical overlap surfaces on its cosine",
          "dgx-spark-setup" in _names(skills.matching_skills_block(_PARA)),
          _names(skills.matching_skills_block(_PARA)))

    # ---- C: no real match -> no block --------------------------------------
    check("C1 WARM: a message with no real match produces NO block",
          skills.matching_skills_block(_NOISE) == "")
    check("C2 WARM: the operator's unmatched Italian message stays empty",
          _names(skills.matching_skills_block(
              "Spiegamalo piu scematico e concisi i fix ma comprensibile")) == [],
          _names(skills.matching_skills_block(
              "Spiegamalo piu scematico e concisi i fix ma comprensibile")))

    # ---- E: the COLD/lexical path is unchanged -----------------------------
    semantic.ready = lambda: False
    check("E1 COLD: the lexical path still surfaces the match",
          "dgx-spark-setup" in _names(skills.matching_skills_block(_MATCH)),
          _names(skills.matching_skills_block(_MATCH)))
    check("E2 COLD: a no-match message still yields no block",
          skills.matching_skills_block(_NOISE) == "")
    _cold = skills.search_skills(_MATCH, limit=5) or []
    check("E3 COLD: rows carry no cosine (pure lexical, score is the floor's scale)",
          bool(_cold) and all("semantic" not in h for h in _cold), str(_cold[:1]))
finally:
    semantic.ready, semantic.scores = _real_ready, _real_scores

shutil.rmtree(_TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
