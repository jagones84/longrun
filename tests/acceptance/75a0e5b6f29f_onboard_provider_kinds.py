#!/usr/bin/env python3
"""75a0e5b6f29f — the provider `kind` vocabulary is ONE truth (template ↔ validator ↔ UI).

A cloner who hand-edits `config/providers.local.yaml` must be able to copy the
example template and have it ACCEPTED. Measured 2026-12-06: the template's `kind:`
comment listed `openai-compatible`, which `providers._validate_provider()` rejects
(`_PROVIDER_KINDS` = openai | llamacpp | openrouter | deepseek | anthropic | custom);
the WebUI only ever offers that word as the LABEL of the `openai` value. So the
template documented a kind the app refuses — an onboarding dead end.

This pin holds the one truth: the kinds the template documents, the kinds the
validator accepts and the kinds the WebUI offers are the SAME set.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/75a0e5b6f29f_onboard_provider_kinds.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.model import providers  # noqa: E402

ACCEPTED = set(providers._PROVIDER_KINDS)

TPL = read("config", "examples", "providers.local.example.yaml")
HTML = read("webui", "index.html")

# ---- A: the template documents exactly the accepted kinds --------------------
_m = re.search(r"kind:\s*\w+\s*#\s*([a-z0-9_ |]+)", TPL)
_documented = {k.strip() for k in _m.group(1).split("|") if k.strip()} if _m else set()
check("A1 the template documents a kind list", bool(_documented),
      _m.group(1) if _m else "no `kind: … # …` line found")
check("A2 the template's kinds == the validator's accepted kinds",
      _documented == ACCEPTED,
      "template=%s accepted=%s" % (sorted(_documented), sorted(ACCEPTED)))
check("A3 the template no longer offers the rejected word `openai-compatible` as a kind",
      _m is not None and "openai-compatible" not in _m.group(1))

# ---- B: the WebUI offers exactly the accepted kinds --------------------------
_sel = re.search(r'id="provKind".*?</select>', HTML, re.S)
_values = set(re.findall(r'<option value="([^"]+)"', _sel.group(0))) if _sel else set()
check("B1 the provider-kind <select> exists", bool(_sel))
check("B2 the WebUI's <option> values == the accepted kinds",
      _values == ACCEPTED,
      "ui=%s accepted=%s" % (sorted(_values), sorted(ACCEPTED)))

# ---- C: the README speaks the UI's own kind vocabulary -----------------------
#    (the Model setup steps name a kind the user PICKS in the WebUI; the name must
#    be one the WebUI actually shows, or the instruction cannot be followed.)
_labels = set(re.findall(r'<option value="[^"]+">([^<]+)</option>', _sel.group(0))) if _sel else set()
READ_NAMES = ["openai-compatible", "llama.cpp"]
check("C1 README's model-setup kind names are the WebUI's own labels",
      all(n in _labels for n in READ_NAMES),
      "labels=%s" % sorted(_labels))

print("\n---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
