#!/usr/bin/env python3
"""c4b1d90e7a52 — a skill's glyph follows its NAME, on every surface that paints one.

Operator report (composer, this worktree): typing `/caveman` and `/plan` painted the
SAME puzzle glyph, and a real skill pill painted a COLOUR emoji while the `/` menu
painted a drawn one — two surfaces, one concept, two different pictures.

Why it is a defect and not taste:
  * `craft-floor` bans colour emoji in product chrome; a chip is chrome, and an emoji
    carries its own palette so it ignores `graphite`/`sepia`/`sakura` alike;
  * the pill is the ONLY feedback that the token resolved to a skill at all, so two
    different skills painting one glyph is a lost signal, not decoration;
  * two render paths (chip in `23-layout-boot.js`, rows in `16-tools-panels.js`)
    deriving the glyph separately is the same source-of-truth bug that let the
    tooltip diverge from the command (SL-3).

Contract:
  A) ONE resolver `skillGlyph(name)` lives beside the vocabulary in `01-core.js`, is
     exported, is a pure function of the name (no Math.random in a render path) and
     answers ONLY with `uiIcon(...)` — it can never paint an emoji;
  B) both paint sites call it — the composer chip and BOTH skill menus (plugin member
     rows and the `/skills` menu); neither keeps a hardcoded `uiIcon("puzzle")`;
  C) evaluation: distinct names get distinct glyphs, the same name is STABLE across
     calls, and a name with no keyword still resolves to a REAL svg;
  D) the astral ratchet is not raised: neither file gains a colour emoji versus HEAD.

Deterministic: static contract over webui/ + one `node` eval of the extracted
resolver. No server, no model, no network.
Run: python3 tests/acceptance/c4b1d90e7a52_skill_chip_glyph_follows_the_name.py
"""
import io
import json
import os
import re
import shutil
import subprocess
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CORE_REL = "webui/assets/app/01-core.js"
BOOT_REL = "webui/assets/app/23-layout-boot.js"
PANELS_REL = "webui/assets/app/16-tools-panels.js"
TARGETS = (CORE_REL, BOOT_REL, PANELS_REL)


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


def _block(src, marker):
    """The complete text of the declaration that STARTS at `marker`.

    Delimiter-matched from the FIRST opener that follows the marker — `{` for a
    function body or an object (`UI_ICON`, whose values are long svg strings full of
    `>` and `"`), `[` for an array literal (`_SKILL_FALLBACK`). Matching on `{`
    alone captured an ARRAY marker up to the body of the NEXT function, which made
    the probe declare that function twice (`SyntaxError: Identifier ... already
    declared` — a bug in this test, not in the resolver). A marker that opens no
    delimiter (a bare call) returns just that line.
    """
    i = src.find(marker)
    if i < 0:
        return ""
    bra, brk = src.find("{", i), src.find("[", i)
    openers = [(p, ch) for p, ch in ((bra, "{"), (brk, "[")) if p >= 0]
    if not openers:
        k = src.find("\n", i)
        return src[i:k if k >= 0 else len(src)]
    j, o = min(openers)
    closer = "}" if o == "{" else "]"
    depth = 0
    for p in range(j, len(src)):
        c = src[p]
        if c == o:
            depth += 1
        elif c == closer:
            depth -= 1
            if depth == 0:
                return src[i:p + 1]
    return ""


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


core = _read(CORE_REL)
boot = _read(BOOT_REL)
panels = _read(PANELS_REL)

GLYPH_FN = _block(core, "function skillGlyph")
VOCAB = _block(core, "const UI_ICON")

# ---------------- A: ONE resolver, beside the vocabulary ----------------
check("A1 skillGlyph lives in 01-core.js beside uiIcon/iconHTML",
      "function skillGlyph(name) {" in core,
      "not found in 01-core.js")
check("A2 it is imported by BOTH paint sites (named export, not a global guess)",
      re.search(r"import \{[^}]*\bskillGlyph\b[^}]*\} from './01-core.js'", boot) is not None
      and re.search(r"import \{[^}]*\bskillGlyph\b[^}]*\} from './01-core.js'", panels) is not None)
check("A3 it is declared in the module's export list and on window (classic assets)",
      "uiIcon, skillGlyph," in core and "window.skillGlyph = skillGlyph;" in core)
check("A4 it is a PURE function of the name — no random, no Date, no fetch",
      bool(GLYPH_FN) and "Math.random" not in GLYPH_FN
      and "Date." not in GLYPH_FN and "fetch(" not in GLYPH_FN)
check("A5 it answers ONLY through uiIcon() — an emoji is not an answer",
      GLYPH_FN.count("uiIcon(") >= 2,
      "%d uiIcon() call(s)" % GLYPH_FN.count("uiIcon("))

# ---------------- B: both paint sites use it ----------------
check("B1 the composer chip resolves the glyph from the skill NAME",
      'if (names[t]) push(skillGlyph(names[t]), names[t],' in boot)
check("B2 the `/skills` menu row resolves the glyph from the skill NAME",
      "hits.forEach(s => addRow(\"/\" + s.name, s.title || s.description || \"\", skillGlyph(s.name)" in panels)
check("B3 the plugin MEMBER skill rows resolve the glyph from the skill NAME",
      "addRow(\"/\" + s.name, (s.title || s.description || \"\") + (_missing ? \" \u00b7 missing\" : \"\"),\n          skillGlyph(s.name)" in panels)
check("B4 no skill paint site still hardcodes uiIcon(\"puzzle\") for a skill",
      panels.count('uiIcon("puzzle")') == 0,
      "%d left in 16-tools-panels.js" % panels.count('uiIcon("puzzle")'))

# ---------------- C: evaluation of the real resolver ----------------
node = shutil.which("node")
if not node:
    check("C0 node available for the eval", False, "node not on PATH")
else:
    tmp = tempfile.mkdtemp(prefix="skillglyph-")
    harness = os.path.join(tmp, "probe.js")
    parts = [_block(core, m) for m in
             ("const UI_ICON", "const _ICON_EMOJI", "function uiIcon",
              "const _SKILL_GLYPHS", "const _SKILL_FALLBACK", "function skillGlyph")]
    missing = [m for m, p in zip(
        ("UI_ICON", "_ICON_EMOJI", "uiIcon", "_SKILL_GLYPHS", "_SKILL_FALLBACK", "skillGlyph"),
        parts) if not p]
    with io.open(harness, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n" + "\n".join([
            "const out = {",
            "  caveman: skillGlyph('caveman'), plan: skillGlyph('plan'),",
            "  caveman2: skillGlyph('caveman'), upper: skillGlyph('CAVEMAN'),",
            "  unknown: skillGlyph('zzz-nothing-matches'),",
            "  unknown2: skillGlyph('zzz-nothing-matches'),",
            "  empty: skillGlyph(''), nil: skillGlyph(null),",
            "  keys: Object.keys(UI_ICON), svgs: Object.values(UI_ICON),",
            "}; console.log(JSON.stringify(out));",
        ]))
    r = subprocess.run([node, harness], capture_output=True, text=True)
    ok = r.returncode == 0
    out = {}
    if ok:
        try:
            out = json.loads(r.stdout.strip())
        except Exception as e:  # noqa: BLE001 - the failure IS the report
            ok = False
            r = type(r)(r.args, r.returncode, r.stdout, "unparseable probe output: %r (%s)" % (r.stdout[:200], e))
    check("C0 the extracted resolver runs under node", ok,
          ("missing block(s): %s" % missing if missing else (r.stderr or "")[-300:]))
    if out:
        def svg(v):
            return isinstance(v, str) and v.startswith("<svg") and v.endswith("</svg>")

        check("C1 two different skills get two DIFFERENT glyphs (the reported bug)",
              out["caveman"] != out["plan"], "caveman == plan")
        check("C2 every answer is a REAL drawn svg, never an emoji or empty",
              all(svg(out[k]) for k in ("caveman", "plan", "unknown", "empty", "nil")))
        check("C3 the same name is STABLE across calls (a render path cannot flicker)",
              out["caveman"] == out["caveman2"] and out["unknown"] == out["unknown2"])
        check("C4 case does not change the glyph", out["upper"] == out["caveman"])
        check("C5 it answers from the EXISTING vocabulary — no orphan key",
              all(v in out["svgs"] for v in (out["caveman"], out["plan"], out["unknown"])),
              "an answer is not one of UI_ICON's svgs")
        named = set(re.findall(r'\["([a-z0-9]+)", "([a-z0-9]+)"\]',
                              _block(core, "const _SKILL_GLYPHS")))
        orphan = sorted(g for _, g in named if g not in out["keys"])
        check("C6 every glyph NAME in the mapping exists in UI_ICON (no typo'd glyph)",
              bool(named) and not orphan,
              "%d pair(s), orphan: %s" % (len(named), orphan))
    shutil.rmtree(tmp, ignore_errors=True)

# ---------------- D: the astral ratchet is not raised ----------------
for rel in TARGETS:
    try:
        head = subprocess.run(["git", "-C", REPO, "show", "HEAD:" + rel],
                              capture_output=True, text=True)
        before = head.stdout if head.returncode == 0 else ""
    except Exception:  # noqa: BLE001 - no git = nothing to compare
        before = ""
    n_now = sum(1 for ch in _read(rel) if ord(ch) >= 0x1F000)
    n_before = sum(1 for ch in before if ord(ch) >= 0x1F000)
    check("D1 %s gains no colour emoji versus HEAD" % os.path.basename(rel),
          n_now <= n_before, "%d now vs %d at HEAD" % (n_now, n_before))

print("---")
if all(results):
    print("PASS %d/%d" % (sum(results), len(results)))
    raise SystemExit(0)
print("FAIL %d/%d" % (len(results) - sum(results), len(results)))
raise SystemExit(1)
