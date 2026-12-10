#!/usr/bin/env python3
"""bc9e689fbeb7 — skill bundle metadata and scripts layout

Harmonized from forcedotcom/sf-skills (SKILL.md + scripts/ + references/ +
assets/, metadata frontmatter) and langbot-app/LangBot (skills/ as source of
truth). Longrun skills were prompt-only: list_skills/get_skill ignored the
bundle, so a deterministic helper script had no home.

Pins: parse_skill_meta(), skill_bundle(), list_skills/get_skill bundle flags.
Deterministic: no model, no network.
Run: python3 tests/acceptance/bc9e689fbeb7_skill_bundle_metadata_and_scripts_layout.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def _repo(start):
    p = start
    while True:
        if os.path.isdir(os.path.join(p, "src", "longrun")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            raise SystemExit("repository root not found from %s" % start)
        p = parent


REPO = _repo(HERE)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import skills  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A: metadata -----------------------------------------------------------
FM = ("---\nname: demo\nversion: \"1.2\"\n"
      "relatedSkills: [\"a\", \"b\"]\n"
      "cliTools:\n  - tool: [\"sf\"]\n---\n\nBody.\n")
meta = skills.parse_skill_meta(FM) if hasattr(skills, "parse_skill_meta") else None
check("A1 parse_skill_meta reads version", isinstance(meta, dict) and meta.get("version") == "1.2", meta)
check("A2 parse_skill_meta reads related skills",
      isinstance(meta, dict) and meta.get("related_skills") == ["a", "b"], meta)
check("A3 parse_skill_meta reads cli tools",
      isinstance(meta, dict) and "sf" in (meta.get("cli_tools") or []), meta)
plain = skills.parse_skill_meta("# T\n\nBody.\n") if hasattr(skills, "parse_skill_meta") else {}
check("A4 missing frontmatter is empty defaults",
      plain.get("version") == "" and plain.get("related_skills") == [] and plain.get("cli_tools") == [],
      plain)

# ---- B: bundle -------------------------------------------------------------
tmp = tempfile.mkdtemp(prefix="skillbundle-")
try:
    sd = os.path.join(tmp, "demo")
    os.makedirs(os.path.join(sd, "scripts"))
    os.makedirs(os.path.join(sd, "references"))
    with open(os.path.join(sd, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("# Demo\n\nUse when testing.\n")
    with open(os.path.join(sd, "scripts", "run.py"), "w", encoding="utf-8") as f:
        f.write("print('hi')\n")
    b = skills.skill_bundle(sd) if hasattr(skills, "skill_bundle") else {}
    check("B1 scripts dir detected", b.get("has_scripts") is True, b)
    check("B2 references dir detected", b.get("has_references") is True, b)
    check("B3 missing assets dir is False", b.get("has_assets") is False, b)
    check("B4 script file listed", "run.py" in (b.get("files") or {}).get("scripts", []), b)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---- C: live tree carries flags --------------------------------------------
try:
    items = skills.list_skills(reload=True)
    check("C1 list_skills returns list", isinstance(items, list))
    ok_keys = all(isinstance(s, dict) and "metadata" in s and "has_scripts" in s for s in items)
    check("C2 entries carry metadata + bundle flags", ok_keys)
    g = skills.get_skill("repo-orientation")
    check("C3 get_skill repo-orientation resolves", isinstance(g, dict) and g.get("ok") is True)
    check("C4 get_skill carries skill_dir + bundle",
          isinstance(g, dict) and os.path.isdir(g.get("skill_dir") or "") and isinstance(g.get("bundle"), dict),
          (g or {}).get("skill_dir"))
except Exception as e:  # noqa: BLE001
    check("C1 list_skills returns list", False, e)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
