#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (git notes record WHY a branch stays unmerged, and every agent can read them) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""018820505fbe — git notes record WHY a branch stays unmerged, and every agent can read them

WHY: the operator (2026-12-08) has three branches that are "unmerged" by ANCESTRY
while their work is already in the trunk. Deciding to leave them costs a judgement no
later agent can recover — so the decision must live IN the repository, readable by
tool, not in a chat. `git notes` is the right home: it attaches to an OBJECT, rewrites
no commit, is shared by every worktree of the repo, and `git log --notes=longrun` shows
it. This pins the tool family (`git.notes` read, `git.note_add` write).

Contract:
  A  `repogit.note_add` writes under `refs/notes/longrun` and REFUSES to overwrite an
     existing note unless `replace` is set (the answer carries the current note)
  B  EXECUTED: a note on a BRANCH resolves to the branch tip, is readable by the SAME
     name, is listed with no target (so a reason is found without knowing a sha), and
     survives as much as it is a note — no commit changed
  C  the tools exist as git actions: `notes` is a READ, `note_add` is a WRITE that asks
     for approval, both over the SAME repogit functions (never a second implementation)
  D  the Longrun git-workflow prompt tells every agent to READ the notes and WRITE one
     when it decides something a later agent must not re-derive

Deterministic, offline. Needs git (skipped, not failed, without it).
Run: python3 tests/acceptance/018820505fbe_git_notes_record_why_a_branch_stays_unmerged_and_every_agent_can_read_them.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPOGIT = open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"), encoding="utf-8").read()
REGISTRY = open(os.path.join(REPO, "src", "longrun", "tools", "registry.py"), encoding="utf-8").read()
import _prompt_source
TOOLS = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"), encoding="utf-8").read()
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the prose is found wherever the split put it (2026-12-08).
AGENT = _prompt_source.prompt_text()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- C. the tools exist, and they are the same repogit functions -----------------
check("C1 `notes` is a READ action of the git tool",
      '"branches", "tags", "worktrees", "unmerged",\n                                "notes", "note_add", "review",' in REGISTRY
      or '"notes", "note_add"' in REGISTRY)
check("C2 `notes` reads and `note_add` writes, both over repogit",
      'if verb == "notes":' in TOOLS and "return repogit.notes(root, args.get(\"target\") or None)" in TOOLS
      and 'if verb == "note_add":' in TOOLS
      and "return repogit.note_add(root, args.get(\"target\"), args.get(\"text\")," in TOOLS)
check("C3 `git.notes` is effect read; `git.note_add` is a write",
      '"git.notes": {"effect": "read", "idempotent": True' in REGISTRY
      and '"git.note_add": {"effect": "write", "idempotent": False' in REGISTRY)
check("C4 writing a note ASKS for approval",
      '"git.note_add": "writes a note onto a commit or branch' in REGISTRY)
check("C5 the notes-only ref is declared in ONE place",
      'NOTE_REF = "longrun"' in REPOGIT
      and '"refs/notes/" + NOTE_REF' in REPOGIT)

# --- D. the Longrun prompt orders agents to read and write notes ----------------
# 2026-12-08: the pin asked for "BEFORE touching it", but the prompt (measured on the
# assembled text) says "read BEFORE touching a branch" — the duty is the same, the object
# is spelled out. The literal moved, the rule did not: assert the shipped sentence.
check("D1 the git-workflow prompt names the tools and the read-before-touch duty",
      "git.notes" in AGENT and "git.note_add" in AGENT
      and "refs/notes/longrun" in AGENT and "BEFORE touching a branch" in AGENT)

# --- A/B. EXECUTED against a real repository ------------------------------------
if shutil.which("git"):
    tmp = tempfile.mkdtemp(prefix="v-notes-")
    try:
        def g(*a):
            return subprocess.run(["git"] + list(a), cwd=tmp, capture_output=True, text=True)

        g("init", "-q", "-b", "main")
        g("config", "user.email", "t@e.com")
        g("config", "user.name", "t")
        g("config", "commit.gpgsign", "false")
        with open(os.path.join(tmp, "f"), "w") as fh:
            fh.write("x\n")
        g("add", "f")
        g("commit", "-qm", "c0", "--no-gpg-sign")
        g("checkout", "-q", "-b", "evo/kept")
        with open(os.path.join(tmp, "g"), "w") as fh:
            fh.write("y\n")
        g("add", "g")
        g("commit", "-qm", "side", "--no-gpg-sign")
        g("checkout", "-q", "main")
        before = g("rev-parse", "HEAD").stdout.strip()

        sys.path.insert(0, os.path.join(REPO, "src"))
        from longrun.core import repogit

        note = ("KEEP unmerged: 9 of 774 added lines are OLDER VARIANTS of a hunk the "
                "trunk improved; zero lines of work are missing. Do NOT re-merge.")
        added = repogit.note_add(tmp, "evo/kept", note)
        check("A1 `note_add` writes onto the BRANCH and reports the ref",
              added.get("ok") is True and added.get("ref") == "refs/notes/longrun"
              and added.get("sha") == g("rev-parse", "evo/kept").stdout.strip(), str(added))

        refusal = repogit.note_add(tmp, "evo/kept", "a second, different note")
        check("A2 a second note is REFUSED and the current text is returned",
              refusal.get("ok") is False and refusal.get("exists") is True
              and refusal.get("note") == note, str(refusal))

        read = repogit.notes(tmp, "evo/kept")
        check("B1 the note is readable by the BRANCH name",
              read.get("ok") is True and read.get("note") == note, str(read))

        every = repogit.notes(tmp)
        row = next((r for r in (every.get("notes") or []) if r.get("sha") == added.get("sha")), None)
        check("B2 with no target it is LISTED with the branches that point at it "
              "(found without a sha)",
              row is not None and "evo/kept" in (row.get("branches") or []), str(every))

        check("B3 writing a note changes NO commit",
              g("rev-parse", "HEAD").stdout.strip() == before
              and g("rev-parse", "main").stdout.strip() == before)

        forced = repogit.note_add(tmp, "evo/kept", "rewritten", replace=True)
        check("B4 `replace:true` rewrites it",
              forced.get("ok") is True and repogit.notes(tmp, "evo/kept").get("note") == "rewritten")

        unknown = repogit.notes(tmp, "no-such-branch")
        check("B5 an unknown target is answered, never an exception",
              unknown.get("ok") is False and "unknown" in (unknown.get("error") or ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    print("SKIP git: not installed (the notes check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
