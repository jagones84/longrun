#!/usr/bin/env python3
"""e4e67d606287 — shipped embedding default is cheap and powerful; provider errors visible.

Operator (2026-12-14): "problems with knowledge/embeddings … if to use
embedding mode use a cheap model please but powerful." Measured: the shipped
default `cohere:embed-multilingual-v3.0` left 176/176 knowledge chunks with
no vector (trial-key 429s fall back to bm25; Settings showed DEGRADED). Two
more defects hid the cause: `embed.embed_texts` let the local-router fallback
overwrite the provider's error, so every failure read as "no embeddings
endpoint answered".

Pins:
1. `config/index.yaml` AND `memory/indexcfg.py` default to
   `openrouter:google/gemini-embedding-001` ($0.025/1M, 3072d, multilingual).
   SUPERSEDED 2026-12-19 (spec point 10, operator order): the index default
   is now the CHEAPEST paid OpenRouter embedding in the catalogue,
   `openrouter:openai/text-embedding-3-small` ($0.02/1M); gemini-embedding-001
   stays in the catalogue (pin 2) for anyone who prefers it.
2. The catalogue entry carries the cheap price.
3. `embed_texts` preserves the provider error (`provider_error`).

Deterministic: source/config pins only (no network — the live probe runs in
the verification pass).

Run: python3 tests/acceptance/e4e67d606287_the_shipped_embedding_default_is_a_cheap_powerful_model_and_provider_errors_are_not_masked.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

FAILS = []


def check(label, cond, detail=""):
    if cond:
        print("PASS %s" % label)
    else:
        print("FAIL %s  %s" % (label, str(detail)[:300]))
        FAILS.append(label)


def src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


index_yaml = src("config/index.yaml")
check("config/index.yaml active model is the cheap powerful default",
      'embed_model: "openrouter:openai/text-embedding-3-small"' in index_yaml)
check("old cohere default gone from index.yaml",
      "cohere:embed-multilingual" not in index_yaml)

indexcfg_src = src("src/longrun/memory/indexcfg.py")
check("indexcfg shipped default matches",
      '"embed_model": "openrouter:openai/text-embedding-3-small"' in indexcfg_src)

catalogue = src("config/embedding.yaml")
check("catalogue carries the gemini entry at the cheap price",
      "openrouter:google/gemini-embedding-001" in catalogue
      and "price_per_mtok: 0.025" in catalogue)

embed_src = src("src/longrun/model/embed.py")
check("provider error is preserved, not masked by the fallback",
      "provider_error = last_error()" in embed_src
      and "reason = provider_error or last_error()" in embed_src)

check("no cohere model ships as the active default anywhere",
      '"embed_model": "cohere' not in indexcfg_src
      and "cohere:embed-multilingual" not in index_yaml)

print("\n%d checks, %d failed" % (7, len(FAILS)))
sys.exit(1 if FAILS else 0)
