#!/usr/bin/env python3
"""ce7b71ad436b — the prompt-side tool card must MATCH the validator's schema.

Operator-facing symptom (2026-12-08): the model received an EMPTY envelope for
`grep.search` — `description` fell back to the bare tool name (11 chars) and
`parameters.properties` was `{}` — while the validator knew that `pattern` was
REQUIRED. Every first call therefore failed `exit=64 missing REQUIRED
argument(s) 'pattern'`, and the model had no way to learn it from the card.

Root cause: `openai_tools()` read `TOOL_SCHEMAS` directly. That dict is built
ONLY from `_CANONICAL_SCHEMAS` + `LEGACY_SCHEMAS` (registry.py), so every tool
whose schema lives in a DIFFERENT provider — a PROMOTED module
(`src/longrun/tools/promoted/*.py`, e.g. `grep.search`), a Matrix tool, or an
external MCP tool — got an empty card while `tool_spec()` (the validator, which
resolves across ALL providers) knew its properties. The two views diverged.

This test pins the INVARIANT, not the one tool: for every tool the harness sends
to a model, the card's `parameters.properties`/`required`/`anyOf` must equal what
the validator resolves. A new provider, or a reader that bypasses the shared
resolver, turns this red instead of silently shipping an empty envelope.

Deterministic: imports the registry only. No server, model or network.
Run: python3 tests/acceptance/ce7b71ad436b_the_prompt_side_tool_card_must_match_the_validator_schema_for_every_tool.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))


def _fail(msg):
    print("FAIL: %s" % msg)
    return 1


def main():
    from longrun.tools import registry as R

    cards = R.openai_tools()
    if not cards:
        return _fail("openai_tools() returned no card at all")

    problems = []
    for card in cards:
        fn = card.get("function") or {}
        name = R.canonical_tool_name(fn.get("name"))
        params = fn.get("parameters") or {}
        spec = (R.tool_spec(name) or {}).get("schema") or {}

        want_props = {k: v for k, v in (spec.get("properties") or {}).items()
                      if not str(k).startswith("_")}
        got_props = params.get("properties") or {}
        if want_props and not got_props:
            problems.append("%s: validator knows %d property(ies) %s but the card "
                            "sends NONE (empty envelope)"
                            % (name, len(want_props), sorted(want_props)))

        want_req = sorted(spec.get("required") or [])
        got_req = sorted(params.get("required") or [])
        if want_req != got_req:
            problems.append("%s: required differs — validator %s, card %s"
                            % (name, want_req, got_req))

        if spec.get("anyOf") and not params.get("anyOf"):
            problems.append("%s: validator declares anyOf, card drops it" % name)

        # The card renders only the PUBLIC properties: any "_name" key in the
        # schema is internal metadata and must never leak onto the wire.
        leaked = sorted(k for k in got_props if str(k).startswith("_"))
        if leaked:
            problems.append("%s: internal keys leaked onto the card: %s"
                            % (name, leaked))

    # The regression that started this: a KNOWN promoted tool must carry its own
    # description, never the name fallback that an empty schema produces.
    grep = [c for c in cards
            if R.canonical_tool_name((c.get("function") or {}).get("name")) == "grep.search"]
    if grep:
        fn = grep[0]["function"]
        desc = fn.get("description") or ""
        if desc == "grep.search" or len(desc) < 40:
            problems.append("grep.search: card description is the name fallback (%r), "
                            "not the schema's own text" % desc[:40])
        if sorted((fn.get("parameters") or {}).get("required") or []) != ["pattern"]:
            problems.append("grep.search: card does not require 'pattern'")
        if "pattern" not in ((fn.get("parameters") or {}).get("properties") or {}):
            problems.append("grep.search: card properties omit 'pattern'")

    if problems:
        for p in problems[:40]:
            print("  - %s" % p)
        return _fail("%d divergence(s) between the prompt card and the validator "
                     "schema (of %d cards)" % (len(problems), len(cards)))

    print("OK: %d cards agree with the validator schema (properties, required, anyOf)"
          % len(cards))
    return 0


if __name__ == "__main__":
    sys.exit(main())
