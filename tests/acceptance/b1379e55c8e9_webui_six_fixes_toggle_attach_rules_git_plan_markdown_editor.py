#!/usr/bin/env python3
"""b1379e55c8e9 — webui six fixes toggle attach rules git plan markdown editor

WHY: Operator points (2026-12-16):
1) Agent name click only expanded ROLE.md brief, never collapsed it.
2) Composer attachments carried over on session switch (drafts did not).
3) Session rules save collapsed the section; same pattern audited elsewhere.
4) Source Control must be default on top of RH panel.
5) Plan panel meta (done word, AXX ids, evidence, rewind) must be hover-only.
6) Markdown render must be GFM state-of-art (VS Code preview parity) with
   code-block copy; editor top bar was missing copy/download/reveal for the
   active tab (context menus already had them — no duplication).

Run: python3 tests/acceptance/b1379e55c8e9_webui_six_fixes_toggle_attach_rules_git_plan_markdown_editor.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


agents = _read("webui/assets/orbit/03-agents.js")
transcript = _read("webui/assets/app/05-transcript.js")
sessions = _read("webui/assets/app/09-sessions.js")
rules = _read("webui/assets/app/11-context-costs.js")
models = _read("webui/assets/app/14-models-approvals.js")
insp = _read("webui/assets/app/18-inspector.js")
editor = _read("webui/assets/editor.js")
css = _read("webui/assets/app.css")
html = _read("webui/index.html")

# 1) Toggle
check("openPrompt toggles (second click collapses)",
      "this.togglePrompt(a.session);" in agents
      and "if (this.open !== a.session) this.togglePrompt" not in agents)
check("togglePrompt closes when already open",
      "if (this.open === sid){ this.open = null;" in agents)

# 2) Per-session attachments
check("attachments stored per session + swap on switch",
      "_attachmentsBySession" in transcript and "function _attachSwap" in transcript)
check("selectSession swaps attachments like drafts",
      "_attachSwap(_fromSid, s.id)" in sessions)

# 3) Rules stay open after save
check("loadRulesPanel preserves open details across rebuild",
      "_prevOpen" in rules and "d.open = true" in rules)
check("session role row starts open",
      '!!(role && role.text), true' in rules)

# 4) Source Control on top by default
check("index.html has single git section at top of insp-list",
      html.count('data-insp="git"') == 1
      and html.index('data-insp="git"') < html.index('data-insp="approvals"'))
check("inspector default order puts git first",
      'INSP_DEFAULT_ORDER = ["git"' in insp)

# 5) Plan compact hover-only
check("plan rows carry hover title with status+reason",
      'title="${_attr(_hover)}"' in models and "_hover" in models)
check("plan meta is hover-only in CSS",
      # the hover rule now lives INSIDE the ONE .task .tmeta block (2026-12-16)
      "opacity: 0; transition: opacity .12s; }" in css.split(".task .tmeta {")[1].split("}")[0] + "}"
      and ".task:hover .tmeta" in css and ".task:focus-within .tmeta" in css)

# 6) Markdown GFM + code copy
check("markdown CSS covers tables/task-lists/code/blockquote",
      ".md table" in css and ".md input[type=" in css and ".md pre" in css
      and ".md blockquote" in css)
check("editor render adds code-block copy button",
      'btn.className = "ghost code-copy"' in editor and "copy code block" in editor)

# 6a) Editor top bar: copy/download/reveal for active tab, no duplication
check("editor top bar has copy/download/reveal wired to existing functions",
      "ed-copypath" in editor and "ed-download" in editor and "ed-reveal" in editor
      and "copyPath(t.path)" in editor and "downloadPath(t.path)" in editor
      and "revealInTree(t.path)" in editor)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
