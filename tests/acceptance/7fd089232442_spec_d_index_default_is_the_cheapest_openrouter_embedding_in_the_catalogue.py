#!/usr/bin/env python3
"""7fd089232442 — spec D point 10a: the codebase-index default embedding model
is the CHEAPEST OpenRouter embedding already in the repo catalogue.

Measured at HEAD 400391c8: config/index.yaml + indexcfg.DEFAULT_CONFIG shipped
`openrouter:google/gemini-embedding-001` at $0.025/Mtok (config/embedding.yaml),
while the same catalogue already offers `openrouter:openai/text-embedding-3-small`
at $0.02/Mtok. The spec asks for a cheaper OpenRouter default for indexing,
using ONLY model ids already present in the repo — no invented ids.

Run: python3 tests/acceptance/7fd089232442_spec_d_index_default_is_the_cheapest_openrouter_embedding_in_the_catalogue.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.memory import embedcfg, indexcfg  # noqa: E402
from longrun.util.dataio import load_yaml  # noqa: E402

with open(os.path.join(REPO, "config", "index.yaml"), encoding="utf-8") as f:
    shipped = (load_yaml(f.read(), default={}) or {}).get("embed_model")

check("A1 config/index.yaml embed_model == indexcfg.DEFAULT_CONFIG (one truth)",
      shipped == indexcfg.DEFAULT_CONFIG.get("embed_model"),
      (shipped, indexcfg.DEFAULT_CONFIG.get("embed_model")))

entry = embedcfg.find(shipped or "")
check("A2 the shipped default exists in the embedding catalogue", entry is not None, shipped)
if entry:
    check("A3 the shipped default is an OpenRouter ref",
          entry.get("provider") == "openrouter" and str(shipped).startswith("openrouter:"),
          entry)
    or_paid = [m for m in embedcfg.all_models()
               if m.get("provider") == "openrouter" and float(m.get("price_per_mtok") or 0) > 0]
    cheapest = min(float(m["price_per_mtok"]) for m in or_paid)
    check("A4 the shipped default is the cheapest paid OpenRouter embedding in the catalogue",
          float(entry["price_per_mtok"]) == cheapest,
          "default=%s $%s vs cheapest $%s" % (shipped, entry["price_per_mtok"], cheapest))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
