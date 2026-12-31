#!/usr/bin/env python3
"""Skill staleness — what a skill still claims that the harness no longer has.

Source: arXiv:2611.22525, "When Agent Skills Go Stale: Runtime Behavior and
Selective Maintenance in Evolving Environments" (round 109). Its measured point:
after an environment change a previously beneficial skill can cost more than 10
percentage points of success or nearly 40% of execution cost, and SKILL SUCCESS
CAN STAY FLAT WHILE THE SAVINGS VANISH. Its repair is "selective maintenance":
replay checks from successful executions without model calls, find where the
observed state conflicts with the skill's state, repair that content, validate.

Longrun ships skills as markdown (`skills/**/SKILL.md`) that name tools in
backticks and point at repository paths. When a tool is renamed or a file moves,
the skill keeps instructing the model to call something that no longer exists —
silently, because the model then improvises. `retire_unused_skills` only ages a
skill out by usage; nothing checks that what it SAYS still resolves.

  audit(text)    stale tool references and dead paths, with line numbers;
  maintain(dir)  the audit over a skill tree (read-only);
  repair(text, mapping)  exact, caller-supplied renames, returning the diff.

No model call, no guessing: an unknown name is reported, never silently
"fixed".
"""
from __future__ import annotations

import difflib
import os
import re

FORMAT = "longrun-skill-maintenance/1"
# Bound is a ReDoS guard, not a path-length limit: 120 blinded the audit to
# dead absolute paths in long-path worktrees (20261229-2352, >120 chars).
_TOKEN = re.compile(r"`([^`\n]{1,512})`")
_TOOLISH = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_PATHISH = re.compile(r"^(?:\.?/)?(?:[\w.@+-]+/)+[\w.@+*-]+$")
# Only paths anchored to the harness checkout are auditable. A skill that says
# `design/game-brief.md` is naming an artifact in the USER's workspace, which may
# legitimately not exist yet — reporting it would make every authoring skill
# "stale" (measured: 74 of 82 on the shipped tree before this filter).
_REPO_PREFIX = ("src/", "config/", "skills/", ".agent/")


def _names():
    try:
        from longrun.tools import registry
        return set(registry.tool_names())
    except Exception:  # noqa: BLE001
        return set()


def audit(text, repo=None, names=None, repo_root=None):
    """Findings for one skill text: stale tool references and dead paths."""
    repo = repo_root or repo or os.getcwd()
    names = set(names) if names is not None else _names()
    out = []
    _lines = str(text or "").splitlines()
    for i, line in enumerate(_lines, 1):
        for tok in _TOKEN.findall(line):
            tok = tok.strip()
            if _TOOLISH.match(tok):
                ns = tok.split(".", 1)[0] + "."
                near = sorted(n for n in names if n.startswith(ns))
                if not near:
                    continue
                if tok in names:
                    continue
                # 2026-12-13 (31b63c922371): `commands.*` is TWO namespaces. A game
                # project's `project.yaml` has its own `commands:` mapping (runner
                # keys like `commands.test`/`commands.smoke`), and the gamedev
                # skills name those keys — not Longrun tools. A token framed as a
                # CONFIG KEY (the line or the next one says where the key lives,
                # or that it may be set/unset) is not a tool call. Scoped to the
                # `commands.` namespace only: Longrun commands live in
                # data/commands.yaml, never project.yaml, so a real stale
                # `commands.*` tool ref cannot hide behind this rule.
                if ns == "commands.":
                    _ctx = line + "\n" + (_lines[i] if i < len(_lines) else "")
                    if re.search(r"project\.yaml|unset|when set|if set|wrapper|executable",
                                 _ctx, re.I):
                        continue
                # Two high-precision signals that this token is a TOOL reference
                # and not a config key (`team.size`, `docs.density`): a close
                # catalog neighbour (a typo/rename), or an explicit tool word on
                # the same line. Anything else stays out of the report.
                close = difflib.get_close_matches(tok, near, n=4, cutoff=0.8)
                low = line.lower()
                if not close and "tool" not in low and "action" not in low:
                    continue
                out.append({"kind": "tool", "value": tok, "line": i,
                            "reason": "no such tool in the catalog",
                            "candidates": (close or near)[:4]})
                continue
            if _PATHISH.match(tok) and not tok.endswith("/"):
                if tok.startswith(("http", "~")):
                    continue
                # 31b63c922371: a TEMPLATED / elision path is a PATTERN, not a real file.
                # The tracked `repo-orientation` skill forbids absolute paths by
                # NAMING their shape (``~/...``, ``/home/...``) and names a glob
                # example (`skills/*/*/SKILL.md`); flagging those made it report
                # "stale" forever (measured 2026-12-02). Mirrors the rules doctor's
                # d1ec75a9d611 exclusion of glob / placeholder markers.
                if any(ch in tok for ch in "<>*") or "..." in tok:
                    continue
                # 2026-12-05: a path the SAME LINE declares gitignored/local (the
                # tracked repo-orientation skill names `config/providers.local.yaml`
                # as an example of a file that is NEVER in a clone) is a documented
                # absence, not staleness — flagging it made the audit report stale
                # forever in every clean checkout (measured in the worktree).
                if re.search(r"gitignored|never in a clone|local override|\.local\.",
                             line, re.I) and tok.endswith((".local.yaml", ".local.yml",
                                                           ".local.json")):
                    continue
                # 2026-12-11: only a path INSIDE the checkout is the repo's to judge.
                # An absolute path outside it — `/tmp/...` scratch, an `/api/...`
                # HTTP route a skill names, another project — is not staleness this
                # audit can decide: `os.path.exists` on the host even makes the
                # verdict machine-dependent. The chrome-cdp skill named its
                # endpoints and turned the shipped tree red (31b63c922371 check D).
                if os.path.isabs(tok):
                    full = os.path.normpath(tok)
                    try:
                        if os.path.commonpath([os.path.abspath(full),
                                               os.path.abspath(repo)]) != os.path.abspath(repo):
                            continue
                    except ValueError:  # different drive (Windows) — not this repo
                        continue
                elif tok.startswith(_REPO_PREFIX):
                    full = os.path.join(repo, tok)
                else:
                    continue
                if not os.path.exists(full):
                    out.append({"kind": "path", "value": tok, "line": i,
                                "reason": "path does not exist"})
    return {"format": FORMAT, "findings": out, "stale": bool(out)}


def maintain(root, repo=None, names=None):
    """Audit every `SKILL.md` under `root` (read-only)."""
    repo = repo or os.getcwd()
    names = set(names) if names is not None else _names()
    skills, stale = [], []
    for base, dirs, files in os.walk(str(root)):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__"))
        if "SKILL.md" not in files:
            continue
        path = os.path.join(base, "SKILL.md")
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        res = audit(text, repo=repo, names=names)
        name = os.path.basename(base)
        skills.append({"skill": name, "path": path,
                       "findings": len(res["findings"])})
        if res["stale"]:
            stale.append({"skill": name, "path": path, "findings": res["findings"]})
    return {"format": FORMAT, "skills": skills, "stale": stale,
            "counts": {"skills": len(skills), "stale": len(stale)}}


def repair(text, mapping):
    """Apply exact `{old: new}` renames; return the new text and the changes."""
    out = str(text or "")
    changes = []
    for old, new in (mapping or {}).items():
        if not old or old == new:
            continue
        n = out.count(str(old))
        if n:
            out = out.replace(str(old), str(new))
            changes.append({"from": old, "to": new, "count": n})
    return {"format": FORMAT, "text": out, "changes": changes}
