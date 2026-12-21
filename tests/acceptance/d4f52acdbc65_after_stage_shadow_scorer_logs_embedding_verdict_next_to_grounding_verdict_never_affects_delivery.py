#!/usr/bin/env python3
"""d4f52acdbc65 — after-stage shadow scorer logs embedding verdict next to grounding verdict, never affects delivery

WHY: the Jev shadow pilot (operator-approved 2026-12-21, shadow-only): the
after-stage grounding verdict is a deterministic lexical checker; the pilot
asks whether a small LOCAL decision model — embedding cosine between each
claim and the retrieved hits, using the sentence-transformer longrun's
memory already loads (`all-MiniLM-L6-v2`, local files only, no download, no
network, no paid API) — agrees with it. The shadow verdict is LOGGED next
to the governance record and must NEVER change the decision, the blocking
or the delivered answer (research basis: generative verifiers beat score
heads on hard verification, so no promotion without evidence).

Contract:
  S) the shadow module exists, declares its format/model/threshold, and
     scores claims per-claim (max cosine over hits) with the answer score
     = supported share at answer_grounding.GROUNDED_THRESHOLD;
  C) config gating mirrors after_stage_mode: cfg dict -> env
     LONGRUN_AFTER_STAGE_SHADOW -> tools.yaml runtime.after_stage_shadow
     -> default "on"; unknown value falls back to "on";
  N) NEVER affects delivery: with the shadow DISAGREEING with the lexical
     grounding, log-only delivery is byte-identical and block mode blocks
     or not exactly as the grounding verdict alone decides;
  F) fail-open: a shadow scorer that raises leaves the answer and the
     grounding decision untouched, the failure is only recorded;
  O) shadow off -> no shadow field on the record at all;
  R) the REAL local model (when loadable from the local cache) separates
     a supported claim from a fabricated one on the golden set's first
     case: supported cosine above the threshold, fabricated below.

Run: python3 tests/acceptance/d4f52acdbc65_after_stage_shadow_scorer_logs_embedding_verdict_next_to_grounding_verdict_never_affects_delivery.py
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


try:
    from longrun.harness import after_stage as AS
    from longrun.harness import after_stage_shadow as SH
    from longrun.harness import answer_grounding as AG
    check("S0 shadow module importable", True)
except Exception as exc:
    check("S0 shadow module importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

check("S1 format declared", getattr(SH, "FORMAT", None) == "longrun-after-stage-shadow/1",
      getattr(SH, "FORMAT", None))
check("S2 model is the local MiniLM longrun already loads",
      getattr(SH, "MODEL_ID", None) == "all-MiniLM-L6-v2", getattr(SH, "MODEL_ID", None))
check("S3 support threshold between fabricated and supported cosines",
      0.30 <= getattr(SH, "SUPPORT_THRESHOLD", 0) <= 0.40, getattr(SH, "SUPPORT_THRESHOLD", None))


def _fake_embed(texts):
    """Deterministic stand-in embedder: Paris claims near the Paris hit."""
    vecs = []
    for t in texts:
        low = str(t).lower()
        if "paris" in low:
            vecs.append([1.0, 0.0])
        elif "dolphin" in low:
            vecs.append([0.0, 1.0])
        else:
            vecs.append([0.7, 0.7])
    return vecs


HITS = [{"id": "h1", "content": "Paris is the capital of France."}]
ANS = "Paris is the capital of France. Dolphins decide the routing."

got = SH.score(ANS, HITS, embed_fn=_fake_embed)
check("S4 per-claim scores present, one per claim",
      len(got.get("claims") or []) == 2, got)
check("S5 supported claim flagged supported, fabricated not",
      [c.get("supported") for c in got.get("claims") or []] == [True, False], got.get("claims"))
check("S6 answer score is the supported share",
      got.get("score") == 0.5 and got.get("supported") == 1 and got.get("total") == 2, got)
check("S7 answer grounded flag reuses GROUNDED_THRESHOLD",
      got.get("grounded") is False and got.get("threshold") == AG.GROUNDED_THRESHOLD, got)
check("S8 latency recorded", isinstance(got.get("latency_ms"), (int, float)), got.get("latency_ms"))

# --- C: config gating -------------------------------------------------------
check("C1 default is on", AS.resolve_shadow() == "on", AS.resolve_shadow())
check("C2 explicit cfg off wins", AS.resolve_shadow({"after_stage_shadow": "off"}) == "off")
check("C3 unknown cfg falls back to on",
      AS.resolve_shadow({"after_stage_shadow": "shred"}) == "on")
_old = os.environ.get("LONGRUN_AFTER_STAGE_SHADOW")
os.environ["LONGRUN_AFTER_STAGE_SHADOW"] = "off"
try:
    check("C4 env overrides default", AS.resolve_shadow() == "off", AS.resolve_shadow())
finally:
    if _old is None:
        os.environ.pop("LONGRUN_AFTER_STAGE_SHADOW", None)
    else:
        os.environ["LONGRUN_AFTER_STAGE_SHADOW"] = _old
try:
    from longrun.plan import keepgoing as _kg
    check("C5 tools.yaml runtime carries after_stage_shadow=on",
          (_kg.cfg() or {}).get("after_stage_shadow") == "on", (_kg.cfg() or {}).get("after_stage_shadow"))
except Exception as exc:
    check("C5 tools.yaml runtime carries after_stage_shadow=on", False, exc)

# --- N: never affects delivery ----------------------------------------------
def _shadow_ungrounded(answer, hits):
    return {"format": SH.FORMAT, "score": 0.0, "grounded": False,
            "supported": 0, "total": 1, "claims": [], "latency_ms": 0.1,
            "model": SH.MODEL_ID, "threshold": AG.GROUNDED_THRESHOLD}


def _shadow_grounded(answer, hits):
    return {"format": SH.FORMAT, "score": 1.0, "grounded": True,
            "supported": 1, "total": 1, "claims": [], "latency_ms": 0.1,
            "model": SH.MODEL_ID, "threshold": AG.GROUNDED_THRESHOLD}


GROUNDING_HITS = [{"id": "h1", "content": "Paris is the capital of France and Berlin is the capital of Germany."}]
GROUNDED_ANS = "Paris is the capital of France. Berlin is the capital of Germany."
UNGROUNDED_ANS = "The moon is made of green cheese. Jupiter is a small village in France."

out, rec = AS.evaluate(GROUNDED_ANS, GROUNDING_HITS, mode="log-only", shadow_fn=_shadow_ungrounded)
check("N1 shadow present next to grounding on the record",
      isinstance(rec.get("shadow"), dict) and rec["shadow"].get("grounded") is False, rec)
check("N2 log-only delivery byte-identical despite shadow disagreement",
      out == GROUNDED_ANS and rec.get("decision") == "ready", (out, rec.get("decision")))
out, rec = AS.evaluate(GROUNDED_ANS, GROUNDING_HITS, mode="block", shadow_fn=_shadow_ungrounded)
check("N3 block mode does NOT block a grounded answer on shadow's word",
      out == GROUNDED_ANS and rec.get("decision") == "ready", (out, rec.get("decision")))
out, rec = AS.evaluate(UNGROUNDED_ANS, GROUNDING_HITS, mode="block", shadow_fn=_shadow_grounded)
check("N4 block mode still blocks an ungrounded answer despite shadow approval",
      out != UNGROUNDED_ANS and rec.get("decision") == "forbidden", (out, rec.get("decision")))

# --- F: fail-open -------------------------------------------------------------
def _shadow_boom(answer, hits):
    raise RuntimeError("embedder exploded")


out, rec = AS.evaluate(GROUNDED_ANS, GROUNDING_HITS, mode="log-only", shadow_fn=_shadow_boom)
check("F1 shadow exception fails open: answer + decision untouched",
      out == GROUNDED_ANS and rec.get("decision") == "ready", (out, rec.get("decision")))
check("F2 shadow failure is recorded, not hidden",
      isinstance(rec.get("shadow"), dict) and "error" in rec["shadow"], rec.get("shadow"))

# --- O: off -------------------------------------------------------------------
out, rec = AS.evaluate(GROUNDED_ANS, GROUNDING_HITS, mode="log-only",
                       cfg={"after_stage_shadow": "off"}, shadow_fn=_shadow_grounded)
check("O1 shadow off -> no shadow field", "shadow" not in rec, rec)

# --- R: real local model on the golden set ------------------------------------
try:
    with open(os.path.join(REPO, "eval", "golden_answers.json"), encoding="utf-8") as fh:
        _doc = json.load(fh)
    _case = _doc["cases"][0]
    _hits = [{"id": "s", "content": _case["source"]}]
    _ref = SH.score(_case["reference_answer"], _hits)
    _fab = SH.score("The harness runs on a quantum mainframe orbiting Mars. "
                    "Its routing is decided by a committee of dolphins.", _hits)
    check("R1 real model grounds the reference answer",
          _ref.get("grounded") is True, _ref)
    check("R2 real model rejects the fabricated answer",
          _fab.get("grounded") is False and _fab.get("score") == 0.0, _fab)
except Exception as exc:
    print("SKIP R real-model checks (local embedder unavailable): %s" % exc)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
