#!/usr/bin/env python3
"""f1b9cfc1677c — the summarizer's <analysis> scratchpad never reaches a summary block, and the fold-cause card names the real merge kind.

WHY (measured live 2026-12-15, session muse-live-ui): the shipped summarizer
instruction (config/compaction.yaml) orders the model to write its reasoning in
an <analysis> block FIRST because "that block is stripped before this summary
is inserted" — but nothing stripped it: the persisted summary block opened with
848 chars of scratchpad. And the compaction card for that same fold read
"extractive merge of a short session" while stats said summary="llm":
`_fold_cause` wrote "extractive" unconditionally in its fallback branch.

What this pins:
  A  context_engine.strip_analysis_scratchpad removes a complete head block,
     cuts an unclosed head block, is a byte-identical no-op without a block,
     and never touches an <analysis> quoted after the first '## ' heading;
  B  httpapi._summarize_with_llm (stream stubbed) returns a summary with no
     scratchpad, and an analysis-only answer counts as NO answer (None, so the
     extractive fallback keeps working);
  C  context_engine.compact HEALS a legacy carried block (scratchpad removed,
     kind stays "carried") and returns a clean carried block byte-identical;
  D  _fold_cause names the merge kind it is given (llm / extractive / carried).

Run: python3 tests/acceptance/f1b9cfc1677c_summarizer_analysis_scratchpad_stripped_from_summary_blocks_and_fold_cause_names_the_real_merge_kind.py
"""
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-strip-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmp, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "config")
for _d in ("LONGRUN_DATA_DIR", "LONGRUN_SESSIONS_DIR", "LONGRUN_CONFIG_DIR"):
    os.makedirs(os.environ[_d], exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402  (first: httpapi imports server)
from longrun.core import httpapi  # noqa: E402
from longrun.model import context_engine as CE  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


S = CE.strip_analysis_scratchpad
BODY = ("## USER MESSAGES (verbatim)\n\"do the thing\"\n\n"
        "## DECISIONS AND REJECTED ALTERNATIVES\nnone\n")

# ---- A: the helper ----------------------------------------------------------
check("A1 a complete leading block is stripped, sections survive",
      S("<analysis>\nprivate reasoning\n</analysis>\n\n" + BODY) == BODY,
      repr(S("<analysis>\nprivate reasoning\n</analysis>\n\n" + BODY))[:200])
check("A2 an unclosed head block is cut, sections survive",
      S("<analysis>\nreasoning that never closes\n\n" + BODY) == BODY,
      repr(S("<analysis>\nreasoning that never closes\n\n" + BODY))[:200])
check("A3 no block -> byte-identical no-op",
      S(BODY) == BODY and S("") == "" and S("plain prose") == "plain prose")
check("A4 an <analysis> quoted AFTER the first heading is content, kept",
      S(BODY + "\n## DROPPED\nmentions <analysis> as a word\n")
      == BODY + "\n## DROPPED\nmentions <analysis> as a word\n",
      repr(S(BODY + "\n## DROPPED\nmentions <analysis> as a word\n"))[:200])

# ---- B: the LLM summarizer seam ----------------------------------------------
_orig = httpapi.stream_with_fallback


def _fake_factory(answer):
    def _fake(messages, model=None, role=None, on_think=None, timeout=None,
              max_tokens=None, usage=None, cancel=None, **_kw):
        return (answer, "", model or "m")
    return _fake


MSGS = [{"role": "user", "content": "please summarise our chat about widgets"},
        {"role": "assistant", "content": "widgets are great"}]
try:
    httpapi.stream_with_fallback = _fake_factory(
        "<analysis>\nsecret scratchpad\n</analysis>\n\n" + BODY)
    out = httpapi._summarize_with_llm(MSGS, model="test-model", session="sess-strip")
    check("B1 the summarizer output carries no scratchpad",
          out is not None and "<analysis>" not in out and "secret scratchpad" not in out
          and out.startswith("## USER MESSAGES"), repr(out)[:200])
    httpapi.stream_with_fallback = _fake_factory(
        "<analysis>\nonly reasoning, no summary at all\n</analysis>")
    out2 = httpapi._summarize_with_llm(MSGS, model="test-model", session="sess-strip")
    check("B2 an analysis-only answer counts as no answer (None)",
          out2 is None, repr(out2)[:200])
finally:
    httpapi.stream_with_fallback = _orig

# ---- C: carried-block healing --------------------------------------------------
LEGACY = ("Earlier conversation (summary):\n<analysis>\nold scratchpad\n"
          "</analysis>\n\n" + BODY)
CLEAN = "Earlier conversation (summary):\n" + BODY


def _carried(content):
    msgs = [{"role": "system", "content": content},
            {"role": "user", "content": "recent question"},
            {"role": "assistant", "content": "recent answer"}]
    out, stats = CE.compact(msgs, budget_tokens=10, keep_recent=2,
                            summarizer=None, force=True)
    return out, stats


out_c, st_c = _carried(LEGACY)
first = out_c[0].get("content") if out_c else ""
check("C1 a legacy carried block is healed (no scratchpad, kind=carried)",
      st_c.get("summary") == "carried" and "<analysis>" not in first
      and "old scratchpad" not in first and "## USER MESSAGES" in first,
      (st_c.get("summary"), first[:200]))
out_d, st_d = _carried(CLEAN)
check("C2 a clean carried block stays byte-identical (cooldown invariant)",
      st_d.get("summary") == "carried" and out_d[0].get("content") == CLEAN,
      (st_d.get("summary"), (out_d[0].get("content") or "")[:200]))

# ---- D: the fold cause names the kind ------------------------------------------
check("D1 llm kind is named, extractive is not claimed",
      "llm" in httpapi._fold_cause(False, False, 15000, 3, 3, "llm")
      and "extractive" not in httpapi._fold_cause(False, False, 15000, 3, 3, "llm"),
      httpapi._fold_cause(False, False, 15000, 3, 3, "llm"))
check("D2 extractive kind is named as extractive",
      "extractive" in httpapi._fold_cause(False, False, 15000, 3, 3, "extractive"),
      httpapi._fold_cause(False, False, 15000, 3, 3, "extractive"))
check("D3 carried kind gets its own label",
      "carried" in httpapi._fold_cause(False, False, 15000, 3, 3, "carried"),
      httpapi._fold_cause(False, False, 15000, 3, 3, "carried"))
check("D4 the no-shrink sentence itself is unchanged",
      "did not shrink the prompt" in httpapi._fold_cause(False, False, 15000, 3, 3, "llm"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
