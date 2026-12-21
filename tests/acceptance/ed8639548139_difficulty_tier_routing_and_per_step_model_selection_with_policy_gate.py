#!/usr/bin/env python3
"""ed8639548139 — difficulty tier routing and per step model selection with policy gate

WHY: the per-concept audit (llm-cost-routing, rows 1-2) found routing chose a
model by ROLE only, plan/difficulty.py rated difficulty but spent it on
best-of-N, model_cascade only escalated reactively, and no per-step
(fast/reasoning/vision) selection passed a policy gate before routing.
Measured on the base tree: routing has no difficulty-tier or per-step entry
point at all, so a cheap task and a hard task start on the same model.

Pins:
  A  difficulty rating reuses plan/difficulty.estimate (same level/score)
  B  rating -> config tier -> cheapest capable model for the role
  C  unconfigured / disabled difficulty routing == legacy role behaviour
  D  per-step kinds (fast/reasoning/vision) route through the same owner;
     vision resolves its configured vision model
  E  governance.decide is the pre-route policy gate: forbidden/waiting
     blocks the route, ready honours it (caller and config policy)
  F  the cascade stays the reactive fallback (its decide() is untouched)
  G  existing routing API (role_model / pick / model_chain) unchanged

Deterministic: no model, no network, no server. Fixture config is passed
in-memory or saved to a redirected routing.local.yaml.

Run: python3 tests/acceptance/ed8639548139_difficulty_tier_routing_and_per_step_model_selection_with_policy_gate.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-pc-routing-")
os.environ["LONGRUN_ROUTING_LOCAL"] = os.path.join(TMP, "routing.local.yaml")
os.environ["LONGRUN_ROUTING_CFG"] = os.path.join(TMP, "routing.yaml")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import model_cascade as mc  # noqa: E402
from longrun.harness.checks import governance as gv  # noqa: E402
from longrun.model import routing  # noqa: E402
from longrun.plan import difficulty as df  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


FIXTURE = {
    "roles": {
        "chat": {"model": "fake:role-chat"},
        "agent": {"model": "fake:role-agent"},
        "vision": {"model": "fake:vision-model"},
    },
    "default_fallbacks": [],
    "difficulty_routing": {
        "enabled": True,
        "tiers": {
            "easy": {"model": "fake:cheap"},
            "medium": {"model": "fake:mid",
                       "roles": {"chat": "fake:mid-chat",
                                 "agent": "fake:mid-agent"}},
            "hard": {"chat": "fake:strong-chat", "agent": "fake:strong-agent"},
        },
    },
}
EASY = {}
MEDIUM = {"open_nodes": 3}                                  # 0.45
HARD = {"open_nodes": 3, "prev_error": True, "prev_no_progress": True}  # 0.85

# --- A: rating is the existing estimator, not a second one -------------------
for sig in (EASY, MEDIUM, HARD):
    got = routing.rate_difficulty(sig, config=FIXTURE)
    want = df.estimate(sig)
    check("A rating matches difficulty.estimate for %r" % (sig,),
          got["level"] == want["level"] and got["score"] == want["score"],
          (got, want))
got = routing.rate_difficulty(text="word " * 130, config=FIXTURE)
check("A text derives msg_words for the estimator",
      got["score"] == df.estimate({"msg_words": 130})["score"], got)
custom = dict(FIXTURE, difficulty_routing=dict(
    FIXTURE["difficulty_routing"],
    difficulty={"medium_at": 0.10, "hard_at": 0.20}))
check("A thresholds come from config, forwarded to the estimator",
      routing.rate_difficulty({"open_nodes": 1}, config=custom)["level"] == "medium")

# --- B: rating -> tier -> model for the role ---------------------------------
r = routing.route_for_difficulty("chat", EASY, config=FIXTURE)
check("B easy chat starts on the cheap tier model",
      r["model"] == "fake:cheap" and r["level"] == "easy"
      and r["source"] == "difficulty-tier", r)
r = routing.route_for_difficulty("chat", MEDIUM, config=FIXTURE)
check("B medium chat takes the per-role medium tier model",
      r["model"] == "fake:mid-chat" and r["level"] == "medium", r)
r = routing.route_for_difficulty("agent", MEDIUM, config=FIXTURE)
check("B medium agent takes its own per-role medium tier model",
      r["model"] == "fake:mid-agent", r)
r = routing.route_for_difficulty("agent", HARD, config=FIXTURE)
check("B hard agent takes the strong tier model",
      r["model"] == "fake:strong-agent" and r["level"] == "hard", r)
check("B model_for_difficulty is the string convenience form",
      routing.model_for_difficulty("chat", HARD, config=FIXTURE) == "fake:strong-chat")
pat = dict(FIXTURE, difficulty_routing={"enabled": True, "tiers": {
    "easy": {"pattern": "qwen"}, "medium": {"pattern": "qwen"},
    "hard": {"pattern": "qwen"}}})
routing._roster = lambda: [{"alias": "qwen-big", "loaded": True, "failed": False}]
check("B a tier pattern resolves against the roster like pick()",
      routing.model_for_difficulty("chat", EASY, config=pat) == "qwen-big")
routing._roster = lambda: []

# --- C: unconfigured / disabled == legacy role behaviour ---------------------
legacy = {"roles": FIXTURE["roles"], "default_fallbacks": []}
r = routing.route_for_difficulty("chat", HARD, config=legacy)
check("C no difficulty_routing section: legacy role model, hard or not",
      r["model"] == "fake:role-chat" and r["enabled"] is False
      and r["source"] == "role", r)
disabled = dict(FIXTURE, difficulty_routing=dict(
    FIXTURE["difficulty_routing"], enabled=False))
r = routing.route_for_difficulty("agent", HARD, config=disabled)
check("C disabled difficulty routing: legacy role model",
      r["model"] == "fake:role-agent" and r["enabled"] is False, r)
routing.save_config(legacy)
check("C saved legacy config: model_for_difficulty == role_model",
      routing.model_for_difficulty("chat", HARD) == routing.role_model("chat")
      == "fake:role-chat")
routing.save_config(FIXTURE)
check("C saved fixture config routes by difficulty without code changes",
      routing.model_for_difficulty("chat", EASY) == "fake:cheap")

# --- C2: the disabled/absent path IS the legacy composition (pick) -----------
# With a caller-supplied config the legacy path must honour role fallbacks,
# default_fallbacks and the role pattern exactly as pick() does — not a
# hand-rolled subset that only knows the explicit model and the pattern.
routing._roster = lambda: [{"alias": "qwen-big", "loaded": True, "failed": False}]
pat_only = {"roles": {"chat": {"pattern": "qwen"}}, "default_fallbacks": []}
check("C2 legacy path resolves a bare role pattern like pick()",
      routing.model_for_difficulty("chat", HARD, config=pat_only)
      == routing.pick("chat", config=pat_only) == "qwen-big")
role_fb = {"roles": {"chat": {"pattern": "no-such-model", "fallbacks": ["qwen"]}},
           "default_fallbacks": []}
check("C2 legacy path honours ROLE fallbacks like pick()",
      routing.model_for_difficulty("chat", HARD, config=role_fb)
      == routing.pick("chat", config=role_fb) == "qwen-big")
default_fb = {"roles": {"chat": {"pattern": "no-such-model"}},
              "default_fallbacks": ["qwen"]}
check("C2 legacy path honours DEFAULT fallbacks like pick()",
      routing.model_for_difficulty("chat", HARD, config=default_fb)
      == routing.pick("chat", config=default_fb) == "qwen-big")
disabled_fb = dict(role_fb, difficulty_routing={"enabled": False, "tiers": {}})
check("C2 disabled difficulty routing honours fallbacks too",
      routing.model_for_difficulty("chat", HARD, config=disabled_fb) == "qwen-big")
routing._roster = lambda: []

# --- D: per-step selection through the same owner ----------------------------
s = routing.route_step("fast", signals=EASY, config=FIXTURE)
check("D fast step routes as the chat role on the easy tier",
      s["model"] == "fake:cheap" and s["role"] == "chat"
      and s["decision"] == "ready" and s["blocked"] is False, s)
s = routing.route_step("reasoning", signals=HARD, config=FIXTURE)
check("D reasoning step routes as the agent role on the hard tier",
      s["model"] == "fake:strong-agent" and s["role"] == "agent", s)
s = routing.route_step("vision", signals=HARD, config=FIXTURE)
check("D vision step resolves the configured vision model (vision.py path)",
      s["model"] == "fake:vision-model" and s["kind"] == "vision", s)
kinds = dict(FIXTURE, step_kinds={"fast": {"role": "agent"}})
s = routing.route_step("fast", signals=EASY, config=kinds)
check("D step-kind -> role mapping is config-driven",
      s["role"] == "agent" and s["model"] == "fake:cheap", s)

# --- E: governance.decide is the pre-route policy gate -----------------------
deny_ont = {"route_step": {"forbids": ["model-locked"]}}
s = routing.route_step("fast", signals=EASY, config=FIXTURE,
                       ontology=deny_ont, state={"flags": ["model-locked"]})
check("E a forbidden gate decision blocks the route",
      s["blocked"] is True and s["model"] is None
      and s["decision"] == "forbidden", s)
wait_ont = {"route_step": {"requires": ["budget-approved"]},
            "recoverable": ["budget-approved"]}
s = routing.route_step("fast", signals=EASY, config=FIXTURE,
                       ontology=wait_ont, state={"done": []})
check("E a waiting gate decision blocks the route (not ready != honoured)",
      s["blocked"] is True and s["model"] is None
      and s["decision"] == "waiting", s)
ok_ont = {"route_step": {"requires": ["budget-approved"]}}
s = routing.route_step("fast", signals=EASY, config=FIXTURE, ontology=ok_ont,
                       state={"done": ["budget-approved"]})
check("E a ready gate decision honours the route",
      s["blocked"] is False and s["model"] == "fake:cheap"
      and s["decision"] == "ready", s)
check("E the gate really is governance.decide (same verdict shape)",
      gv.decide({"action": "route_step"}, deny_ont,
                {"flags": ["model-locked"]})["decision"] == "forbidden")
cfg_policy = dict(FIXTURE, step_policy={
    "ontology": {"route_step": {"grant_required": "route-grant"}},
    "state": {"grants": []}})
s = routing.route_step("fast", signals=EASY, config=cfg_policy)
check("E a config-supplied policy gate blocks without a caller ontology",
      s["blocked"] is True and s["model"] is None
      and s["decision"] == "forbidden", s)

# --- F: cascade untouched: still reactive escalation on evidence -------------
plan = mc.plan({"enabled": True, "small": "s1", "large": "l1",
                "interactive": True,
                "escalate": {"failure_streak": 2, "same_obs": 2,
                             "invalid_streak": 2, "wall_seconds": 0}})
d = mc.decide({"current": "s1", "failure_streak": 2}, plan)
check("F cascade still escalates reactively from the starting model",
      d["escalate"] is True and d["model"] == "l1", d)
d = mc.decide({"current": "s1", "failure_streak": 0}, plan)
check("F cascade still stays on the starting model without evidence",
      d["escalate"] is False and d["model"] == "s1", d)

# --- G: existing API unchanged ----------------------------------------------
check("G role_model / model_chain keep their legacy shape",
      routing.role_model("chat") == "fake:role-chat"
      and routing.model_chain("chat")[0] == "fake:role-chat")
check("G routing.update round-trips the difficulty routing config",
      routing.update({"difficulty_routing": FIXTURE["difficulty_routing"]})
      and routing.load_config()["difficulty_routing"]["tiers"]["easy"]["model"]
      == "fake:cheap")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
