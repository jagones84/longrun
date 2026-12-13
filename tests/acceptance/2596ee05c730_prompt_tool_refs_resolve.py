#!/usr/bin/env python3
"""2596ee05c730 — every TOOL a prompt or a schema names must exist in the registry.

Measured 2026-12-06: the system prompt and the `shell.exec` schema both told the
model "list a dir or find files: `fs.list` / `glob.list`", and `_NATIVE_PRIORITY`
listed `fs.list` too — but `fs.list` is NOT a tool (the lister is `glob.list`).
A prompt that names a tool the registry does not have sends the model into an
"unknown tool" turn (94f33e0cc176 pinned the same dead name). This pins the general rule
so the class cannot come back.

For every backticked `ns.tool` token in:
  * the built-in prompt blocks (`*_POLICY`, `*_PROMPT`, CAPABILITY_RULE, prompt-map),
  * every registry tool-schema description,
the token must be a real registry tool, OR a known naming exception (a file name a
field path, a harness ACTION name, an MCP wire name). Plus `_NATIVE_PRIORITY` must
carry no dead tool.

Run: python tests/acceptance/2596ee05c730_prompt_tool_refs_resolve.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A          # noqa: E402
from longrun.model import prompt as P          # noqa: E402
from longrun.tools import registry as R        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail else ""))


# ---- collect the sources ----------------------------------------------------
sources = {}
for n in dir(A):
    if n.endswith("POLICY") or n.endswith("PROMPT"):
        v = getattr(A, n)
        if isinstance(v, str):
            sources["agent." + n] = v
sources["prompt.CAPABILITY_RULE"] = P.CAPABILITY_RULE
sources["prompt.prompt_map"] = P.prompt_map_text()
for k, sch in (R.TOOL_SCHEMAS or {}).items():
    d = (sch or {}).get("description")
    if isinstance(d, str) and d:
        sources["schema:" + k] = d

# ---- the naming exceptions (NOT tools by design) ----------------------------
_FILE_SUFFIXES = (".md", ".yaml", ".yml", ".json", ".py", ".txt", ".sh",
                  ".html", ".css", ".js")
_PREFIXES = ("self.info.", "pmcp__", "config.", "runtime.", "agent.", "sessions.")
# `agent.*`/`sessions.*` ARE tools, but the namespace is also used for ids/fields in
# prose; keep them OUT of the allow-by-prefix and let the registry decide, so a real
# `agent.list` is validated while `agent.foo` (a field) is not silently excused.
_PREFIXES = ("self.info.", "pmcp__", "config.", "runtime.")
# harness ACTION names and envelope verbs — emitted as `action`, never registry tools.
_ACTIONS = {
    "todo.write", "todo.update", "todo.replan", "subagent", "batch", "dispatch",
    "goal", "finish", "plan_step", "complete_plan_step", "add_task", "complete_task",
    "note", "human.ask", "agent.prompt_set",
}

_TOK = re.compile(r"`([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)`")

names = set(R.tool_names())
#: the real tool NAMESPACES (first segment of a dotted tool) + bare tool names, so a
#: token like `roles.update` (an EVENT) or `spec.md` (a file) is not a candidate while
#: `fs.list` (namespace `fs` exists, tool does not) IS.
_namespaces = {n.split(".")[0] for n in names if "." in n}


def _is_exception(tok):
    if tok in _ACTIONS:
        return True
    if tok.endswith(_FILE_SUFFIXES):
        return True
    if any(tok.startswith(p) for p in _PREFIXES):
        return True
    # a real tool field path inside a real namespace, e.g. `self.info.llm`
    head, _, rest = tok.partition(".")
    if head + "." + rest.split(".")[0] in names:   # `self.info` is a tool
        return True
    return False


unknown = {}
for src_name, text in sources.items():
    for tok in set(_TOK.findall(text)):
        if tok.split(".")[0] not in _namespaces:
            continue   # event / file / config key, not a tool reference
        if tok in names or _is_exception(tok):
            continue
        unknown.setdefault(tok, set()).add(src_name)

check("A1 every prompt/schema tool reference resolves to a real registry tool",
      not unknown,
      "; ".join("%s <- %s" % (k, ",".join(sorted(v))) for k, v in sorted(unknown.items())))

# the specific dead name stays gone
check("A2 the phantom `fs.list` is gone everywhere",
      "fs.list" not in A.SYSTEM_PROMPT
      and "fs.list" not in ((R.TOOL_SCHEMAS.get("shell.exec") or {}).get("description") or ""))

# ---- the native allowlist carries no dead tool ------------------------------
dead = [n for n in R._NATIVE_PRIORITY if n not in names]
check("B1 `_NATIVE_PRIORITY` names only real tools", not dead, dead)

# ---- sanity: the check is not vacuous ---------------------------------------
check("C1 the scan actually saw tool references",
      len([t for t in _TOK.findall("\n".join(sources.values())) if t in names]) > 20)

print()
passed = sum(1 for r in RESULTS if r)
print("2596ee05c730: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
