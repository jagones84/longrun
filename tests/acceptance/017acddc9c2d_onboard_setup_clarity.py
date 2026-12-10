#!/usr/bin/env python3
"""017acddc9c2d — onboarding is CLEAR and GUIDED: the user never edits a config by hand.

Operator: *"se i config sono gitignored come fa l'user a scriverli? … cosa deve
davvero compilare? lo può fare dalla webui? … rendila state of the art per usabilità"*.
Three clarity gaps were fixed and this pin holds them:

* the README's config story was not stated in ONE place (it now lives, integrated,
  in "Secrets and local settings" — not a second quick-start section);
* there was no `config/README.md` mapping every file (shipped vs yours);
* the first-run panel asked ONLY for the server token, so a fresh install with a
  token but no model left the user on an empty screen. It now advances to a second
  step that names the ONE remaining act (add a provider key) and jumps to Keys.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/017acddc9c2d_onboard_setup_clarity.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


def _read_spa(root):
    """index.html plus its referenced assets, as one source string."""
    with open(os.path.join(root, "webui", "index.html"), encoding="utf-8") as f:
        html = f.read()
    out = [html]
    for rel in re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', html):
        if not (rel.endswith(".css") or "/assets/app/" in rel):
            continue
        p = os.path.join(root, "webui", rel.lstrip("/"))
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                out.append("<script>\n%s\n</script>" % f.read())
    return "\n".join(out)


README = read("README.md")
UI = _read_spa(REPO)
CONFIG_README = os.path.join(REPO, "config", "README.md")

# ---- A: the config story is stated ONCE, integrated (no second quick-start) ---
check("A1 there is no SECOND quick-start section — the story is integrated",
      "## Set up in two minutes" not in README
      and "## Quick start: Windows" in README
      and "### Secrets and local settings" in README)
check("A2 the Secrets section says the WebUI writes the user's files",
      "You never edit a config file by hand" in README
      and "the WebUI writes what it needs" in README
      and "created" in README)
check("A3 it names the three things to set (token, provider key, model)",
      "LONGRUN_TOKEN" in README and "OPENROUTER_API_KEY" in README
      and "the chat picker" in README)
check("A4 the README links the per-file config map",
      "config/README.md" in README)
check("A5 the feature table carries the self-hosted / provider-neutral identity",
      "Self-hosted AI agent harness" in README and "provider-neutral" in README)
check("A6 no machine-specific absolute path leaked into the README",
      os.path.expanduser("~") not in README and "Z:\\" not in README)

# ---- B: config/README.md maps every file (shipped vs yours) -------------------
check("B1 config/README.md exists", os.path.isfile(CONFIG_README), CONFIG_README)
CR = read("config", "README.md") if os.path.isfile(CONFIG_README) else ""
check("B2 it separates shipped defaults from the user's files",
      "Shipped defaults" in CR and ("Your files" in CR or "yours" in CR.lower()))
check("B3 it names the shipped catalogue file(s)",
      "providers.yaml" in CR and "routing.yaml" in CR)
check("B4 it names the gitignored user files",
      ".env" in CR and "providers.local.yaml" in CR and "mcp_clients.local" in CR)
check("B5 it says the user files are CREATED for them, not written by hand",
      "creates them" in CR and "don't copy" in CR)

# ---- C: the first-run panel GUIDES step 2 (was token-only) --------------------
check("C1 the modal has both a step 1 and a step 2",
      'id="firstRunStep1"' in UI and 'id="firstRunStep2"' in UI)
check("C2 step 2 names the provider key and Keys",
      "OPENROUTER_API_KEY" in UI and "firstRunStep2" in UI and "Keys" in UI)
check("C3 step 2 offers a one-click jump to Settings ▸ Keys",
      'id="firstRunKeys"' in UI and 'data-call="openSettings"' in UI
      and "[\"keys\"]" in UI)
check("C4 the JS advances to step 2 after the token is saved",
      "showStep2" in UI and "firstRunStep2" in UI
      and 'step2.hidden = false' in UI)
check("C5 the step-2 copy says nothing is edited by hand",
      "Nothing is edited by hand" in UI or "never hand-edited" in UI)
# Keep the 5f025f158dc3 contract intact: the security step and its wiring must survive.
check("C6 the first-run security step is unchanged (5f025f158dc3 B1/B2)",
      "firstRunSetup" in UI and "First-run security setup" in UI
      and "firstRunSave" in UI and "sf_setup_skipped" in UI)

# ---- D: the wizard can never deref a missing element (no browser in the gate) -
# A static pin does not execute the DOM, so guard the ONE runtime risk of this
# change deterministically: every id the function looks up must exist in the page.
JS = read("webui", "assets", "app", "03-pwa.js")
HTML = read("webui", "index.html")
_b = re.search(r"function _firstRunOpen\(\)\s*\{.*?\n\}", JS, re.S)
_body = _b.group(0) if _b else ""
_ids = sorted(set(re.findall(r'\$\("([A-Za-z0-9_]+)"\)', _body)))
_missing = [i for i in _ids if ('id="%s"' % i) not in HTML]
check("D1 every element id the first-run wizard looks up exists in index.html",
      bool(_ids) and not _missing, "missing=%s ids=%s" % (_missing, _ids))
check("D2 the wizard wires both step-2 buttons",
      "firstRunLater" in _ids and "firstRunKeys" in _ids)
check("D3 both step blocks are addressable",
      "firstRunStep1" in _ids and "firstRunStep2" in _ids)

print("\n---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
