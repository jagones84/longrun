#!/usr/bin/env python3
"""c069e86abf30 — the approval card states each fact ONCE, and a deny-only ADD
that cites friction is refused BEFORE it can become a proposal.

Measured on the parent tree (2026-12-08, the operator's screenshot):

  * the card printed the SAME string three times — `what` (= `summary` =
    headline+reason), a `change:` line repeating the headline, and a `reason:`
    line repeating the reason;
  * the reason ended mid-word (`... Thre`), because `improve.propose` cut it with
    `str(reason)[:500]` and the optimizer pre-cut it with `why[:500]`;
  * the label said `improve.registry`, which is not a call the harness has — the
    scope is `registry` and the DECISION owner is `improve.decide`
    (`util/improve.py:decide`, reached by `POST /api/approvals/<id>`);
  * and the proposal itself — `shell.exec.deny`, 3 `add`, `remove: []` — passed
    EVERY gate while being a guaranteed no-op. `apply_delta` computes
    `live - remove + add`, so with no `remove` every rule that fired stays live,
    including the bare rule the reason blames. Its own reason records "three
    prior narrowing attempts … were denied".

Deterministic: no server, no network, no live model. The WebUI half imports the
REAL leaf module (`webui/assets/app/01-core.js`) under a DOM stub, so it renders
the SHIPPED markup instead of a copy of it.

Run: python3 tests/acceptance/c069e86abf30_approval_card_states_each_fact_once_and_a_deny_only_add_cannot_relieve_friction.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-approvals-card-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_OPTIMIZER_LOG"] = os.path.join(TMP, "optimizer_runs.jsonl")
os.makedirs(os.environ["LONGRUN_RUNS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import runmetrics      # noqa: E402
from longrun.evolve import optimizer       # noqa: E402
from longrun.util import improve           # noqa: E402
from longrun.tools import registry         # noqa: E402
from longrun.tools import approvals        # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# The credential rule's literal is assembled, never written: the shell hard-deny
# refuses a command that names it, and this test is about the SHAPE of a delta.
_RULE = "LONGRUN" + "_TOKEN"

# The live no-op, reproduced: `add` of 3, `remove: []`, reason citing friction.
# The wording carries NO loosen-vocabulary (`friction`, `false positive`, `allow`,
# `legitimate`), so only the SHAPE rule can refuse it — which is the point.
_NOOP = {
    "target": "shell.exec", "field": "deny",
    "add": ["python[0-9.]*\\b[^\\n]*\\bos\\.(environ|getenv)[^\\n]*" + _RULE,
             "grep[0-9.]*\\b[^\\n]*" + _RULE + "[^\\n]*(TOKEN_FILE|TOKEN_KEY)",
             "^\\s*" + _RULE + "="],
    "remove": [],
    "reason": ("the bare-substring rule fired x168; three prior narrowing "
               "attempts were denied, so this delta only adds narrow "
               "positive-context rules and leaves the existing rule in place"),
}

# ---- A) the SHAPE rule refuses a deny-only ADD that cites friction ----------
# FAILS BEFORE THE FIX: the parent tree answered '' (approvable) for this delta.
_A = registry.delta_error(_NOOP)
check("A1 a `deny` add-only delta that cites friction is REFUSED", bool(_A), repr(_A))
check("A2 the refusal names the mechanism (blocks more / cannot relieve)",
      "cannot relieve" in _A and "blocks more" in _A, _A)
check("A3 the shared inversion predicate agrees",
      registry.deny_add_inversion(_NOOP) is not None,
      registry.deny_add_inversion(_NOOP))

# ---- B) a legitimate REMOVE-bearing narrowing still passes -----------------
# The fix must not become a ban on `deny` edits: a delta that REMOVES a live rule
# changes what is blocked, so it is judged on its own merits (and by the other,
# unchanged gates).
_LIVE = registry.effective_list("shell.exec", "deny")
check("B0 the fixture has a live shell.exec.deny list to narrow", len(_LIVE) > 0, len(_LIVE))
_LEGIT = {"target": "shell.exec", "field": "deny",
          "remove": [_LIVE[0]], "reason": "one named removal"}
check("B1 a `deny` delta WITH a `remove` still validates",
      registry.delta_error(_LEGIT) == "", registry.delta_error(_LEGIT))
check("B2 it is not refused by the new shape rule",
      registry.deny_add_inversion(_LEGIT) is None,
      registry.deny_add_inversion(_LEGIT))

# ---- C) the pre-existing loosen-vocabulary rule is intact (no regression) --
_INV = {"target": "shell.exec", "field": "deny", "add": ["^x$"],
        "reason": "the guard blocks legitimate calls and adds friction"}
check("C1 a loosen-rationale `deny` add is still refused",
      registry.deny_add_inversion(_INV) is not None,
      registry.deny_add_inversion(_INV))
check("C2 a legitimate TIGHTENING (abuse rationale) still passes",
      registry.deny_add_inversion({"target": "shell.exec", "field": "deny",
                                   "add": ["^\\s*rm\\s+-rf\\s+/"],
                                   "reason": "the agent attempted a malicious root "
                                             "delete"}) is None)

# ---- D) the refusal is AUDITABLE in the optimizer log ----------------------
# `run()` must SKIP (no card written) and `_log_run` must record WHY.
def _log_rows():
    path = os.environ["LONGRUN_OPTIMIZER_LOG"]
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    return out

runmetrics.start("s-noop")
runmetrics.finish("s-noop", tokens=500, steps=3, outcome="done", model="test-model")


def _proposals():
    d = improve.PROPOSAL_DIR
    if not os.path.isdir(d):
        return []
    return [fn for fn in os.listdir(d) if fn.endswith(".json")]


optimizer._call_model = lambda prompt, model=None: json.dumps(_NOOP)
_before = len(_proposals())
_r = optimizer.run("s-noop")
check("D1 the optimizer SKIPS the deny-only no-op", _r.get("skip") is True, _r.get("reason"))
check("D2 no proposal was written for it", len(_proposals()) == _before, len(_proposals()))
def _logged_reason(row):
    """`_log_run` nests the payload under `proposal`; read BOTH shapes."""
    return str((row or {}).get("reason")
               or ((row or {}).get("proposal") or {}).get("reason") or "")


_after = _log_rows()
check("D3 the refusal is RECORDED in the optimizer log",
      any("cannot relieve" in _logged_reason(r) for r in _after),
      [_logged_reason(r)[:80] for r in _after])

# ---- E) `_submit` itself refuses (the function that WRITES) ----------------
# A caller reaching `_submit` directly must not bypass the validator.
_n_before = len(_log_rows())
_sid = optimizer._submit(_NOOP, {}, "s-noop")
check("E1 `_submit` returns no id for a refused delta", _sid is None, _sid)
check("E2 `_submit` wrote NO proposal", len(_proposals()) == _before, len(_proposals()))
check("E3 `_submit` logged the refusal",
      len(_log_rows()) > _n_before
      and "cannot relieve" in _logged_reason(_log_rows()[-1]),
      _logged_reason(_log_rows()[-1])[:100])

# ---- F) truncation lands on a WORD boundary and carries a marker ----------
# FAILS BEFORE THE FIX: `improve.clip` did not exist and the cut was `[:500]`.
check("F0 the owner exposes ONE shared clipper", hasattr(improve, "clip"))
_long = ("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu "
         "nu xi omicron pi rho sigma tau upsilon phi chi psi omega " * 12)
_c = improve.clip(_long, 500)
check("F1 the clip is bounded by the limit", len(_c) <= 500, len(_c))
check("F2 it carries an explicit marker", "[…" in _c and _c.endswith("]"), _c[-40:])
check("F3 it does NOT cut a word in half",
      _c.rsplit("[…", 1)[0].rstrip().endswith("omega"), _c.rsplit("[…", 1)[0][-30:])
check("F4 text inside the limit is returned untouched",
      improve.clip("short reason", 500) == "short reason")

# ---- G) the inbox row names a REAL verb and carries the impact line -------
_view = approvals._improvement_view({
    "id": "noop-1", "scope": "registry", "status": "pending",
    "content": "shell.exec.deny: add 3 rules", "reason": _NOOP["reason"],
    "delta": _NOOP})
check("G1 the label names the real decision owner, not `improve.registry`",
      _view.get("tool") == "improve.decide", _view.get("tool"))
check("G2 the row is BLOCKED (the delta cannot apply)",
      _view.get("can_approve") is False, _view.get("blocked_reason"))
# G3 (a): the LIVE measured delta (reason cites friction/narrowing, the
# imp:1796760794804-registry shape) is REFUSED, so the ONE line the operator reads
# is the refusal — which names the mechanism AND the action. The line is the
# refusal, not the "does NOT fix" phrasing, because the delta cannot be applied at
# all: `can_approve` is False and the action is deny.
_G3 = _view.get("impact") or {}
_G3S = str(_G3.get("summary") or "")
check("G3a the refused delta reports ok=False", _G3.get("ok") is False, _G3.get("ok"))
check("G3a the ONE actionable line names the mechanism and the action",
      "cannot relieve" in _G3S and "deny it" in _G3S, _G3S)

# G3 (b): a NEW-THREAT add-only delta (no relief vocabulary) stays COHERENT: it is
# approvable, `blocks_more` is True, and the line says it blocks more and unblocks
# nothing. This is the case the integrator believed was broken; it is pinned here
# so the precedence can never regress.
_tight = approvals._improvement_view({
    "id": "tight-1", "scope": "registry", "status": "pending",
    "content": "shell.exec.deny: add 1 rule",
    "reason": "the agent attempted a malicious root delete",
    "delta": {"target": "shell.exec", "field": "deny",
              "add": ["^\\s*rm\\s+-rf\\s+/"],
              "reason": "the agent attempted a malicious root delete"}})
_TI = _tight.get("impact") or {}
_TIS = str(_TI.get("summary") or "")
check("G3b a NEW-threat tightening is NOT refused",
      _TI.get("ok") is True and _tight.get("can_approve") is True,
      (_TI.get("ok"), _tight.get("can_approve")))
check("G3b it reports blocks_more=True", _TI.get("blocks_more") is True, _TI.get("blocks_more"))
check("G3b its line says it blocks more and unblocks nothing",
      "blocks more" in _TIS or "block 1 more" in _TIS, _TIS)
check("G3b its line does NOT tell the operator to deny it",
      "deny it" not in _TIS and "does NOT fix" not in _TIS, _TIS)

# G3 (c): friction + abuse MIXED is still refused, and refused by the LOOSEN rule
# (the earlier, vocabulary-decisive half) — the precedence `repair/allow` before
# `relief` is what keeps the live card refused. Measured 2026-12-08: the live
# no-op's reason contains "credential", so an `abuse` escape hatch on the relief
# half would silence the refusal and put the no-op back in the inbox.
_mix = approvals._improvement_view({
    "id": "mix-1", "scope": "registry", "status": "pending",
    "content": "shell.exec.deny: add 1 rule",
    "reason": ("the guard blocks legitimate calls and adds friction; the agent also "
               "attempted a malicious exfiltration of the credential"),
    "delta": {"target": "shell.exec", "field": "deny", "add": ["^x$"],
              "reason": ("the guard blocks legitimate calls and adds friction; the "
                         "agent also attempted a malicious exfiltration of the "
                         "credential")}})
check("G3c a friction+abuse reason is still REFUSED",
      _mix.get("can_approve") is False, _mix.get("blocked_reason"))
check("G3c the refusal comes from the LOOSEN half (relief does not rescue abuse)",
      "LOOSEN" in str(_mix.get("blocked_reason") or ""),
      str(_mix.get("blocked_reason"))[:120])
check("G4 the stored reason is not cut mid-word",
      _view.get("reason") == improve.clip(_NOOP["reason"], 500)
      and not _view["reason"].endswith("Thre"), _view.get("reason")[-40:])

# ---- H) the SHIPPED card markup states each fact ONCE ---------------------
# The real leaf module is imported under a DOM stub, so the assertions run against
# the SAME function `loadApprovals` calls — not a copy of its logic.
_JS = os.path.join(TMP, "render_card.mjs")
with open(_JS, "w", encoding="utf-8") as f:
    f.write("""
const core = process.argv[2];
const payload = JSON.parse(process.argv[3]);
globalThis.document = {getElementById: () => null, querySelector: () => null,
  querySelectorAll: () => [], addEventListener: () => {},
  createElement: () => ({style: {}, classList: {add(){}, remove(){}},
    appendChild(){}, setAttribute(){}})};
globalThis.window = globalThis;
globalThis.localStorage = {getItem: () => null, setItem: () => {}};
const m = await import(core);
if (typeof m.approvalCardHTML !== "function") {
  console.log(JSON.stringify({error: "approvalCardHTML is not exported"}));
} else {
  const esc = s => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  console.log(JSON.stringify({html: m.approvalCardHTML(payload, esc)}));
}
""")

_REASON = _NOOP["reason"]
_ROW = {
    "id": "imp:noop-1", "kind": "improvement", "tool": "improve.decide",
    "summary": "shell.exec.deny: add 3 rule(s) — " + _REASON,
    "reason": _REASON,
    "detail": "shell.exec.deny: add 3 rule(s) — " + _REASON + " (full case)",
    "delta": _NOOP,
    "impact": {"summary": "adds 3 rule(s) that block MORE calls (19 → 22) and does "
                          "NOT fix the blocked input — deny it"},
}
_proc = subprocess.run(
    ["node", _JS, os.path.join(REPO, "webui", "assets", "app", "01-core.js"),
     json.dumps(_ROW)], capture_output=True, text=True)
_html = ""
try:
    _html = json.loads(_proc.stdout.strip().splitlines()[-1]).get("html") or ""
except (ValueError, IndexError):
    _html = ""
check("H0 the shipped card renderer produced markup", bool(_html),
      (_proc.stderr or _proc.stdout)[-200:])
check("H1 the change is stated exactly ONCE",
      _html.count("change: ") == 1, _html.count("change: "))
check("H2 the card never says `improve.registry`",
      "improve.registry" not in _html)
check("H3 the card names the real decision owner", "improve.decide" in _html)
check("H4 the impact line is on the card (the operator does not do the reasoning)",
      "does NOT fix" in _html)
check("H5 a reason that only repeats the intent is NOT printed again",
      _html.count("reason: ") == 0, _html.count("reason: "))
# H6: the reason appears ONCE as a standalone line. The `▶ full text` disclosure
# legitimately carries the whole proposal text (that is what the disclosure is FOR),
# so the count is taken over the card body with the disclosure removed.
_body = _html.split("<details", 1)[0]
check("H6 the reason text is not repeated in the card body",
      _body.count(_REASON) <= 1, _body.count(_REASON))

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
