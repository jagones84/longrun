#!/usr/bin/env python3
"""The PROMPT PROSE as one string — the ONE place a pin asks for it.

WHY THIS EXISTS (2026-12-08). Commit `996b9986` moved the harness's static prompt
prose out of `src/longrun/agent/agent.py` into a new `src/longrun/agent/prompts.py`
(agent.py -589 lines, prompts.py +595 lines, names re-exported at agent.py:63).
About twenty acceptance tests pin that prose by opening the FILE and searching it
for a verbatim sentence:

    src = open(os.path.join(ROOT, "src/longrun/agent/agent.py")).read()
    check("A1 the SAY-WHY rule exists", "**Say WHY, not only WHAT.**" in flat)

After the split the RULE is still in the prompt the model receives, but the TEST can
no longer see it: it measured WHICH FILE holds the text instead of WHETHER the text
is in the prompt. Measured at HEAD `f88edfee`: 18 of those pins exited rc=1 while
every one of the sentences they look for was present in `prompts.py`.

The pin's real claim is "this rule is in the prompt the model receives". That is a
claim about CONTENT, and it must not depend on where the content lives. So a pin
asks HERE instead of opening a path, and this module answers with the concatenation
of BOTH files — the core (`agent.py`) and the prose (`prompts.py`) that it
re-exports. Splitting or re-joining those two files again cannot blind a pin; only
DELETING a sentence can, which is exactly what the pin is for.

WHY THE FILES AND NOT A REAL IMPORT (`longrun.agent.prompts`). Both files are read
as TEXT on purpose: these pins assert on the SOURCE the maintainer edits (indentation
and literal layout included — several collapse adjacent literals with
`re.sub(r'"\\s*\\n\\s*"', "", src)` before matching). Importing the module would hand
back the assembled STRING, not the source, and the existing normalisation would stop
working. Reading files also keeps the pins hermetic: no import of the agent package,
no side effect, no config, no network — the test process stays the only thing that
runs.

Public API (keep it this small):
    prompt_text()        the concatenation of agent.py + prompts.py, raw
    prompt_flat()        the same, with adjacent literals collapsed
    prompt_file()        the path of the prose file (`prompts.py`)
    PROMPT_SOURCES       the two source paths, in read order
"""
import os
import re

#: `<repo>/src/...` — this file is `tests/acceptance/_prompt_source.py`, so the
#: repository root is three levels up. Resolved from __file__, never from cwd: a
#: pin must behave the same whether the battery runs it from the repo root or a
#: worktree root.
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: The two files that together carry the prompt prose. `agent.py` keeps the logic
#: and re-exports; `prompts.py` holds the static text (2026-12-08 split). Read in
#: this order — core first — so a pin that slices from `RULES_POLICY = (` still
#: finds the terminator it searches for.
PROMPT_SOURCES = (
    os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
    os.path.join(REPO, "src", "longrun", "agent", "prompts.py"),
    # 2026-12-08: the git/evolve workflow is the mandatory `gitevolve` skill (injected
    # VERBATIM into the prompt). A prose pin asks "is this rule in the prompt the model
    # receives"; with the text relocated into the skill, the source list must include it
    # so a pin cannot go blind to a sentence that MOVED (same principle as the split).
    os.path.join(REPO, "skills", "core", "gitevolve", "SKILL.md"),
)

#: The prose file on its own (a pin that wants ONLY the text can start here).
PROSE_FILE = PROMPT_SOURCES[1]

#: The normalisation the existing pins already apply: `"a"\n    "b"` -> `"ab"`.
FLAT_RE = re.compile(r'"\s*\n\s*"')


def prompt_text():
    """The prompt prose as ONE string: `agent.py` then `prompts.py`, verbatim.

    A pin that used to read `agent.py` alone can swap its `open(...).read()` for
    this call and keep every assertion byte-identical: the concatenation is a
    SUPERSET of what it used to see, so a sentence that was found before is still
    found, and a sentence that moved into `prompts.py` is found again.
    """
    return "".join(_read(path) for path in PROMPT_SOURCES
                   if os.path.exists(path))


def prompt_flat():
    """`prompt_text()` with adjacent string literals collapsed (the pins' normalisation)."""
    return FLAT_RE.sub("", prompt_text())


def prompt_file():
    """Path of the file that holds the static prose (`prompts.py`)."""
    return PROSE_FILE


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()
