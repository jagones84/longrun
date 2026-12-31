#!/usr/bin/env python3
"""5a79b046cf43 — delegation coherence: reset is new-topic only, dispatch never sleeps, job notice and cards name delivery mode

WHY: architect session reset A74 mid-run (J172->J173) while the worktree held
uncommitted edits; the dispatch contract says DETACHED yet the architect
sleep-polled job.get; the chat showed "Delegated" with no job/session/mode and
no steer-vs-queued-vs-sent distinction (operator 2026-12-11 screenshots).

Run: python3 tests/acceptance/5a79b046cf43_delegation_coherence_reset_is_new_topic_only_dispatch_never_sleeps_job_notice_and_cards_name_delivery_mode.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel)) as f:
        return f.read()


reg = read("src/longrun/tools/registry.py")
check("A1 sessions.reset description names new-topic-only + stop-first",
      # 2026-12-29: the wording was compressed to "RESET BEFORE DELEGATE" +
      # "Reuse: a NEW topic on an existing peer" (registry ~2222) and the
      # stop-first hint lives in the `sessions.stop` entry (~2490).
      "NEW topic" in reg and "sessions.stop" in reg,
      "registry sessions.reset")

t = read("src/longrun/tools/tools.py")
check("A2 reset result warns stop-first for same-topic work",
      "sessions.stop" in t and "NEW topic only" in t,
      "tools reset stdout")

agent = read("src/longrun/agent/agent.py")
inbox = read("src/longrun/util/inbox.py")
check("A3 retired dispatch answers use-agentcall + detached delivery still named",
      # 2026-12-12 (evo/retire-dispatch): the harness runs no delegation; the
      # retired branch names the replacement. The detached contract (queued /
      # steer vs turn, never sleep/poll) lives in inbox + the agentcall prompt.
      "dispatch is retired: use the `agentcall` tool" in agent
      and "busy" in inbox and "steer" in inbox
      and "never `sleep`/poll `job.get`" in inbox
      and "`job.wait` (bounded, one call" in inbox,
      "agent retired dispatch")

prompts = read("src/longrun/agent/prompts.py")
check("A4 prompt hygiene: same-topic never reset, agentcall/subagent/send/goal distinct",
      "sessions.peek" in prompts and "never `sleep`/poll" in prompts
      and "`agentcall.launch` = teammate" in prompts and "`subagent` = child" in prompts
      and "`send` = message" in prompts and "`goal` = objective" in prompts,
      "prompts hygiene")

jobs = read("src/longrun/orchestrate/jobs.py")
check("A5 job notice names delivery rule",
      "queued/steered into your running turn" in jobs,
      "jobs notice delivery")

cards = read("webui/assets/app/04-toolcards.js")
check("A6 cards show dispatch job/session + reset/stop/send modes",
      "Reset session" in cards and "transcript kept" in cards
      and "steer if busy, new turn if idle" in cards and "Delegated" in cards,
      "toolcards labels")

feed = read("webui/assets/app/15-feed.js")
check("A7 feed renders job.finished with steer-vs-turn wording",
      'job.finished' in feed and "queued/steered into the running turn" in feed,
      "feed job.finished")

graph = read("src/longrun/tools/promoted/graph.py")
check("A9 graph.dispatch hygiene: same-topic never reset, detached delivery",
      # 2026-12-29: the description now says RESET BEFORE DELEGATE +
      # "queued/steered if busy, new turn if idle — never sleep/poll job.get".
      "RESET BEFORE DELEGATE" in graph and "queued/steered if busy" in graph
      and "never sleep/poll job.get" in graph,
      "graph.dispatch description")

check("A10 graph cards name graph/job/mode",
      "Graph run" in cards and "Graph start" in cards and "Graph plan" in cards,
      "graph card labels")

arch = read("src/longrun/agent/role_seeds_data/architect.md")
check("A8 architect seed lists dispatch/subagent/send/goal + reset-vs-stop",
      # 2026-12-29: the seed now says `sessions.peek` then RESET BEFORE DELEGATE
      # and `goal` = the durable objective, not the brief.
      "`sessions.peek`" in arch and "RESET BEFORE DELEGATE" in arch
      and "`goal` = the durable objective" in arch,
      "architect seed")


print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
