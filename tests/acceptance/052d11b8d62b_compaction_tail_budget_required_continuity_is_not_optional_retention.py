#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=184b4bebd937e9e3dca83cd56578b7f24a9ecd2aca81c8eb7fb49cd64d4195ff checks=39 justification: pin strengthened for final-review fixes: non-dict tail rows charged+flagged (unreadable-tail-rows) and tool role/kind aliases (tool_calls/function/tool_result/function_call); behavioural expectations added, no check weakened
"""052d11b8d62b — compaction tail budget: required continuity is not optional retention

Source: Unified Harness Protocol, "Context Compaction: Triggers, Tail Budgets,
and History Boundaries" (Dec-2026 frontier sweep, 2027-01-01 auto-scheduled
harness update) and the Hermes lean-tail failure it cites (54,818 protected
tail tokens against a 10,000-token budget). Longrun's hybrid tail
(`core/httpapi._hybrid_tail`) expands the verbatim window to a token floor
bounded by the window cap, but reports one tail number: required and
optional tokens are not separated, so an oversized optional tail is
indistinguishable from a continuity exception.
`harness/checks/compaction_tail_budget.py` is the pure, report-only half,
reached through `python3 forge.py compaction-tail-budget <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `audit` is `bounded` when optional history fits its ceiling and the
     required anchor fits the budget;
  3. a required last-user anchor over budget is a visible
     `continuity-exception`, never `unbounded-optional`;
  4. optional history over budget x factor is `unbounded-optional`;
  5. a missing last-user anchor or a split tool pair is `broken-continuity`;
  6. no tail / no budget is `insufficient-data` (never a silent green);
  7. `advise` maps a harness profile onto the protections it lacks;
  8. the CLI route exists.

Anti-vacuity: `audit` is exercised on an empty record and on non-dict input.
Deterministic: no server, no model, no sandbox.
Run: python3 tests/acceptance/052d11b8d62b_compaction_tail_budget_required_continuity_is_not_optional_retention.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-196-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import compaction_tail_budget as CTB  # noqa: E402

RESULTS = []


def check(name, cond):
    RESULTS.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


def msg(role, tokens, **kw):
    d = {"role": role, "tokens": tokens}
    d.update(kw)
    return d


def rec(messages, budget=10000, **kw):
    d = {"messages": messages, "tail_budget_tokens": budget}
    d.update(kw)
    return d


check("format", CTB.FORMAT == "longrun-compaction-tail-budget/1")

bounded = CTB.audit(rec([msg("assistant", 2000), msg("user", 3000)]))
check("bounded verdict", bounded["verdict"] == "bounded")
check("bounded carries format", bounded["format"] == CTB.FORMAT)
check("bounded splits tokens",
      bounded["required_tokens"] == 3000 and bounded["optional_tokens"] == 2000)

anchor = CTB.audit(rec([msg("assistant", 2000), msg("user", 28000)]))
check("continuity-exception verdict", anchor["verdict"] == "continuity-exception")
check("continuity names required over budget",
      any(f["kind"] == "required-over-budget" for f in anchor["findings"]))

optional = CTB.audit(rec([msg("assistant", 28000), msg("user", 3000)]))
check("unbounded-optional verdict", optional["verdict"] == "unbounded-optional")
check("optional names over-ceiling",
      any(f["kind"] == "optional-over-ceiling" for f in optional["findings"]))
check("optional ceiling is budget x 1.5", optional["optional_ceiling_tokens"] == 15000)

custom = CTB.audit(rec([msg("assistant", 16000), msg("user", 1000)],
                       optional_ceiling_factor=2.0))
check("custom factor raises ceiling", custom["verdict"] == "bounded"
      and custom["optional_ceiling_tokens"] == 20000)

no_anchor = CTB.audit(rec([msg("assistant", 2000)]))
check("missing anchor is broken-continuity", no_anchor["verdict"] == "broken-continuity")

split = CTB.audit(rec([{"role": "tool", "tokens": 500, "call_id": "c1"},
                       msg("user", 100)]))
check("split tool pair is broken-continuity", split["verdict"] == "broken-continuity")
check("split tool pair named",
      any(f["kind"] == "broken-tool-pair" for f in split["findings"]))

paired = CTB.audit(rec([{"role": "tool_call", "tokens": 100, "call_id": "c1"},
                        {"role": "tool", "tokens": 500, "call_id": "c1"},
                        msg("user", 100)]))
check("intact tool pair is bounded", paired["verdict"] == "bounded")

explicit = CTB.audit(rec([msg("assistant", 28000, required=True), msg("user", 1000)]))
check("caller required flag cannot launder optional history",
      explicit["verdict"] == "unbounded-optional")
orphan_call = CTB.audit(rec([{"role": "tool_call", "tokens": 100, "call_id": "c9"}, msg("user", 100)]))
check("orphan tool call is broken-continuity", orphan_call["verdict"] == "broken-continuity")
group = CTB.audit(rec([msg("user", 1000), {"role": "tool_call", "tokens": 20000, "call_id": "c2"}, {"role": "tool", "tokens": 100, "call_id": "c2"}]))
check("anchor tool group over budget is continuity-exception", group["verdict"] == "continuity-exception")
nonstring = CTB.audit(rec([{"role": "user", "content": ["x" * 4000]}]))
check("non-string content counts tokens", nonstring["required_tokens"] > 0)

check("no tail is insufficient-data", CTB.audit({})["verdict"] == "insufficient-data")
check("no budget is insufficient-data",
      CTB.audit({"messages": [msg("user", 100)]})["verdict"] == "insufficient-data")
check("non-dict is insufficient-data", CTB.audit(None)["verdict"] == "insufficient-data")
# Finding 6: a bare list carries no budget, so insufficient-data alone does
# NOT prove list-as-tail parsing. Prove it structurally: rows counted and
# the finding is no-tail-budget, not no-tail.
bare_list = CTB.audit([msg("user", 100)])
check("bare list is the tail (rows counted, budget missing)",
      bare_list["verdict"] == "insufficient-data"
      and bare_list.get("tail_tokens") == 100
      and any(f["kind"] == "no-tail-budget" for f in bare_list["findings"])
      and not any(f["kind"] == "no-tail" for f in bare_list["findings"]))

bare = CTB.audit({"tail_budget_tokens": 10000,
                  "messages": [msg("user", 100)]})
check("bare list with budget audits", bare["verdict"] == "bounded")

# Finding 2: every audit path returns the same schema keys.
_schema = {"format", "verdict", "tail_budget_tokens", "optional_ceiling_tokens",
           "required_tokens", "optional_tokens", "tail_tokens", "findings"}
for _label, _rec in (("no-tail", {}), ("no-budget", {"messages": [msg("user", 100)]}),
                     ("bounded", rec([msg("user", 100)]))):
    check("schema keys on %s path" % _label, _schema <= set(CTB.audit(_rec)))

# Finding 3: anonymous tool rows are flagged, never silently ignored.
anon = CTB.audit(rec([{"role": "tool_call", "tokens": 100}, msg("user", 100)]))
check("anonymous tool call is broken-continuity",
      anon["verdict"] == "broken-continuity"
      and any(f["kind"] == "broken-tool-pair" for f in anon["findings"]))
anon_res = CTB.audit(rec([{"role": "tool", "tokens": 100}, msg("user", 100)]))
check("anonymous tool result is broken-continuity",
      anon_res["verdict"] == "broken-continuity")
id_pair = CTB.audit(rec([{"role": "tool_call", "tokens": 100, "id": "c3"},
                         {"role": "tool", "tokens": 100, "id": "c3"},
                         msg("user", 100)]))
check("tool pair via id field is bounded", id_pair["verdict"] == "bounded")

# Final-review warning: non-dict rows are charged + flagged, never dropped
# silently into a false bounded verdict.
nondict = CTB.audit(rec([msg("user", 100), "x" * 4000]))
check("non-dict tail row is broken-continuity",
      nondict["verdict"] == "broken-continuity"
      and any(f["kind"] == "unreadable-tail-rows" for f in nondict["findings"]))
check("non-dict tail row tokens are charged",
      nondict["optional_tokens"] > 0 and nondict["tail_tokens"] > 100)
# Tool-role aliases: function/tool_result variants pair atomically.
alias = CTB.audit(rec([{"role": "tool_calls", "tokens": 100, "call_id": "c4"},
                       {"role": "function", "tokens": 100, "call_id": "c4"},
                       msg("user", 100)]))
check("tool alias pair is bounded", alias["verdict"] == "bounded")

adv = CTB.advise({})
check("advise flags empty profile", adv["verdict"] == "missing-protections"
      and len(adv["gaps"]) == 5)
full = CTB.advise({"separates_required_from_optional": True,
                   "has_optional_ceiling": True,
                   "preserves_last_user_anchor": True,
                   "keeps_tool_pairs_atomic": True,
                   "reports_continuity_exceptions": True})
check("advise passes full profile", full["verdict"] == "bounded" and not full["gaps"])
check("advise non-dict flags gaps", CTB.advise(None)["verdict"] == "missing-protections")
# Finding 5: findings and gaps are separate list objects.
_adv = CTB.advise({})
check("advise findings/gaps do not alias", _adv["findings"] is not _adv["gaps"]
      and _adv["findings"] == _adv["gaps"])

import subprocess  # noqa: E402
import json  # noqa: E402
# Finding 7: bounded subprocess (timeout) and no leaked temp file (finally).
fn = None
try:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(rec([msg("assistant", 28000), msg("user", 3000)]), fh)
        fn = fh.name
    r = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"),
                        "compaction-tail-budget", "audit", fn],
                       capture_output=True, text=True, cwd=REPO, timeout=120)
    check("cli audit exits 0", r.returncode == 0)
    check("cli audit reports unbounded-optional", "unbounded-optional" in r.stdout)
    # Finding 4: a bare JSON list through the CLI must not raise AttributeError.
    with open(fn, "w") as fh:
        json.dump([msg("user", 100)], fh)
    r2 = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"),
                         "compaction-tail-budget", "audit", fn],
                        capture_output=True, text=True, cwd=REPO, timeout=120)
    check("cli bare-list doc does not raise", r2.returncode == 0
          and "insufficient-data" in r2.stdout)
finally:
    if fn and os.path.exists(fn):
        os.unlink(fn)

with open(os.path.join(REPO, "src/longrun/core/forge.py")) as fh:
    forge_src = fh.read()
check("cli route registered", "compaction-tail-budget" in forge_src
      and "cmd_compaction_tail_budget" in forge_src)

failed = [n for n, ok in RESULTS if not ok]
print("\n%d/%d PASS" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
