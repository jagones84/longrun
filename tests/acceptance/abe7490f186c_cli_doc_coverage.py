#!/usr/bin/env python3
"""abe7490f186c — the command reference documents every CORE CLI command.

`docs/CLI.md` is a ~900-line curated reference, and `AGENTS.md`'s read order points at it,
so an external agent is *sent* here. It deliberately delegates the per-paper groups to
`forge harness` (one family, one generated index) — that part is right and this pin must
not undo it. But nothing checked the **core** commands, and on 2026-11-22 exactly one was
missing: `setup`, a round-106 tool that runs locally rather than against the server.

This pin asserts the doc mentions every core subcommand the parser defines. Rounds are
excluded on purpose: they are one documented family, not 147 rows.

Anti-vacuity: a fabricated name is proven to be reported as missing, and floors guard both
sides (the parser's core set, and the doc's mentions).

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/abe7490f186c_cli_doc_coverage.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1277-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def missing_from(text, names):
    """The helper, separately callable so a stub can prove it still bites."""
    return sorted(n for n in names
                  if not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(n), text))


def dead_verbs(text, known):
    """The `forge.py <verb>` mentions in the doc the parser does NOT define.

    The reverse of `missing_from`: abe7490f186c was born from a command MISSING from the
    reference; a command DELETED from the parser and still documented is the same
    defect seen from the other side — an external agent, sent to this reference,
    would type a verb that no longer exists. Separately callable so a stub proves
    it still bites.
    """
    return sorted({m for m in re.findall(r"forge\.py\s+([a-z][a-z0-9_-]+)", text)
                   if m not in known})


doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
names = set(sub.choices)
rounds = {n for n in names
          if n == "skills"
          or (getattr(sub.choices[n].get_default("fn"), "__doc__", "") or "").strip().startswith("Round ")}
core = sorted(names - rounds)

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: a command absent from the doc is reported",
      missing_from("no relevant words here", ("zeta",)) == ["zeta"])
check("self-test: a documented command is not reported",
      missing_from("run zeta now", ("zeta",)) == [])

# ---- 1. floors --------------------------------------------------------------
check("the parser exposes a core command surface (>=40)", len(core) >= 40, "core=%d" % len(core))
check("the doc mentions a substantial surface (>=40)", len(names) - len(missing_from(doc, names)) >= 40)

# ---- 2. the requirement -----------------------------------------------------
missing = missing_from(doc, core)
check("every CORE command is documented in docs/CLI.md (%d)" % len(core),
      not missing, "missing=%s" % missing)

# ---- 3. the delegation this pin must NOT undo -------------------------------
check("the doc still delegates the round groups to `forge harness`",
      "forge.py harness" in doc, )
# 2026-12-29: the doc now lists every parser (954d4068 documented all round
# groups in the table), so "unlisted > 100" no longer holds. The RULE the pin
# protects is that the REQUIREMENT covers only CORE commands — a round group is
# never required to be listed individually (it may be, as documentation, but a
# missing round group must not fail the pin).
check("the round groups are NOT required to be listed individually",
      len(rounds) > 100 and not (rounds & set(core)),
      "rounds=%d core=%d" % (len(rounds), len(core)))

# ---- 4. the doc is genuinely in the read path -------------------------------
_agents = open(os.path.join(REPO, "AGENTS.md"), encoding="utf-8").read()
check("AGENTS.md still points at docs/CLI.md", "docs/CLI.md" in _agents)

# ---- 5. reverse drift: no TRACKED doc names a dead `forge.py` verb -----------
# The mirror of section 2. A command DELETED from the parser but still documented
# sends an external agent (the docs are its read path) to a dead verb. Scanned over
# every tracked doc (README, AGENTS.md, CONTRIBUTING, GLOSSARY, docs/*) — not only
# docs/CLI.md — skipping dot-dirs (.agent/.git are not shipped). `harness` and
# `docsguard` are real parser commands, checked like any other.
def tracked_docs():
    """The shipped doc surface: top-level `*.md` plus `docs/**/*.md`.

    Scoped on purpose — a full tree walk would sweep `skills/`, `src/`, `tests/` and
    `.agent/` (gitignored), where `forge.py` mentions are historical, not the shipped
    reference an external agent is handed.
    """
    out = [os.path.join(REPO, f) for f in os.listdir(REPO) if f.endswith(".md")]
    for root, dirs, files in os.walk(os.path.join(REPO, "docs")):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        out += [os.path.join(root, f) for f in files if f.endswith(".md")]
    return sorted(set(out))


check("self-test: a documented verb the parser lacks is reported",
      dead_verbs("run forge.py zeta now", names) == ["zeta"])
check("self-test: a real verb is not reported as dead",
      dead_verbs("run forge.py chat now", names) == [])
_docs = tracked_docs()
_dead = {}
for _p in _docs:
    try:
        _t = open(_p, encoding="utf-8").read()
    except OSError:
        continue
    for _v in dead_verbs(_t, names):
        _dead.setdefault(os.path.relpath(_p, REPO), set()).add(_v)
check("no tracked doc names a dead `forge.py` verb (%d docs)" % len(_docs),
      not _dead, "stale=%s" % {k: sorted(v) for k, v in _dead.items()})

# ---- 6. reverse drift, SUB-ACTION level (v1374) -----------------------------
# Section 5 catches a dead VERB. The same defect exists one level down: the doc
# listed `tools policy` / `tools runtime|verifier|…` — sub-actions REMOVED from the
# parser on 2026-11-17 (the CLI can no longer write policy) yet still documented, so
# an operator typing them got an argparse error. A `forge.py <verb> <tok2>` mention
# is checked ONLY when the verb HAS a sub-action enum (else tok2 is a free argument
# like a session id) and tok2 is a bare word.
def dead_subactions(text, subparsers):
    """`verb tok2` where the verb has an enum and tok2 is not one of its choices."""
    out = set()
    for verb, tok2 in re.findall(
            r"forge\.py\s+([a-z][a-z0-9_-]+)\s+([A-Za-z][A-Za-z0-9_-]*)", text):
        node = subparsers.choices.get(verb)
        choices = None
        for a in getattr(node, "_actions", []) if node is not None else []:
            # the sub-action is the positional with `choices` (dest usually "action")
            if not getattr(a, "option_strings", None) and getattr(a, "choices", None):
                choices = a.choices
                break
        if choices and tok2 not in choices:
            out.add("%s %s" % (verb, tok2))
    return sorted(out)


check("self-test: a dead sub-action is reported",
      dead_subactions("run forge.py tools zeta now", sub) == ["tools zeta"])
check("self-test: a live sub-action is not reported",
      dead_subactions("run forge.py tools ls now", sub) == [])
_subdead = {}
for _p in _docs:
    try:
        _t = open(_p, encoding="utf-8").read()
    except OSError:
        continue
    for _s in dead_subactions(_t, sub):
        _subdead.setdefault(os.path.relpath(_p, REPO), set()).add(_s)
check("no tracked doc names a dead `forge.py` SUB-ACTION (%d docs)" % len(_docs),
      not _subdead, "stale=%s" % {k: sorted(v) for k, v in _subdead.items()})

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
