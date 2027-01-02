#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the `/` command menu: a real command registry, and `/skills` that RUNS.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0610be23463f — the `/` command menu: a real command registry, and `/skills` that RUNS.

Operator, verbatim: *"comando /skill non fa nulla non capisco. dovrebbe essere
'/skills' cliccando ok si apre il MENU delle skills (che non deve essere presente
la lista da subito digitando solo '/', funge da submenu opener della lista dei
comandi). rivedi in generale quella parte dei comandi se e al top di frontiera."*

The defect was a silent no-op: the `/skills` command called `openPanel("skills")`,
which resolves to `#inspector section[data-insp="skills"]` — a section that DOES
NOT EXIST (live: the rail holds approvals/cost/context/plan/rules/files/codebase/
terminal/feed). The real picker already existed and only the `+` menu reached it.

Contract:
  A) ONE registry for the `/` commands (id/aliases/icon/hint/insert/run), read by
     the menu, by the composer chips AND by the send-time interception;
  B) `/skills` (alias `/skill`) OPENS the skill picker — it is a UI action, not a
     message that reaches the model;
  C) a bare "/" opens the COMMAND menu only (the submenu opener); the skill
     catalogue appears once the query filters it;
  D) frontier ergonomics: Tab completes the highlighted row, and the skills rank
     exact > prefix > contains;
  E) a message that IS one UI command runs instead of being sent as prose — while
     a REAL skill with that name still wins (the server's own rule);
  F) the lies are gone: no second dispatch chain, no chip tooltip describing an
     action the command does not perform.
  G) SL-6: the skill catalogue is the SAME inline menu (no modal), and the server
     resolves a `/<name>` token ANYWHERE in the message, case-insensitively, so the
     skill the operator picked actually reaches the model.

Deterministic: source contracts only. No browser, no server, no model.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

UI = _read_spa(REPO)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A: ONE registry ---------------------------------------------------------
# a81b48468504: the backend catalogue is the owner; the frontend array is the first-paint
# fallback (`let`, replaced on boot). The BEHAVIOUR pinned here is unchanged.
check("A1 the registry is declared once, keyed by id, with the built-in commands",
      "let SLASH_COMMANDS = [" in UI
      and '{ id: "goal", aliases: [], icon: "◎", kind: "goal", insert: "/goal ",' in UI
      and '{ id: "skills", aliases: ["skill"], icon: uiIcon("puzzle"), kind: "menu", menu: "skills", insert: "/",' in UI
      and '{ id: "compact", aliases: [], icon: "🗜", kind: "ui", insert: "",' in UI)
check("A2 an id/alias index is built from that ONE table",
      "const SLASH_BY_ID = {};" in UI
      and "function _indexSlash() {" in UI
      and "(c.aliases || []).forEach(a => { SLASH_BY_ID[a] = c; });" in UI)
check("A3 the registry sits BEFORE send() (no boot-order/temporal-dead-zone miss)",
      UI.index("let SLASH_COMMANDS = [") < UI.index("function send(text, display, atts) {"))

# ---- B: /skills RUNS ---------------------------------------------------------
check("B1 /skills carries a real action: the ONE inline skill menu",
      "run: () => openSkillMenu() }," in UI and "function openSkillMenu()" in UI)
check("B2 /compact carries a real action too", "run: () => compactNow() }," in UI)
check("B3 the old no-op target is gone from the CODE (a comment may name it)",
      all('openPanel("skills")' not in ln.split("//")[0] for ln in UI.splitlines()),
      "openPanel(\"skills\") still executed")
check("B4 the second dispatch chain is gone (no per-command if/else)",
      'c.cmd === "skills"' not in UI and 'c.cmd === "compact"' not in UI and ".cmd.startsWith" not in UI)
check("B5 picking runs the command and rewrites the token from the SAME entry",
      # 2026-11-29 (9ff87ca8f2a6): picking a row now ALSO echoes the token in the thread
      # (`_echoUiCommand`) so a UI command is visible in the chat it was typed in;
      # the same-entry pick/complete contract is unchanged.
      '() => { _apply(c.insert === undefined ? "/" + c.id + " " : c.insert); '
      'if (c.run) { _echoUiCommand(c.id); c.run(); } },' in UI)
check("B6 an EMPTY insert is a value (it consumes the token), never an absent one",
      # regression found LIVE: `c.insert || "/"+c.id` swapped the empty insert of
      # /skills for "/skills ", so picking it left the token in the composer.
      "c.insert === undefined ?" in UI and 'insert: ""' in UI)

# ---- C: "/" is the command menu ----------------------------------------------
# 07d8a8e1e197 re-pointed this pin: the registry is now the UNION of the built-ins and the
# operator's own commands (data/commands.yaml), so an empty query still matches
# EVERY command — the assertion is the behaviour, not the literal it used to be.
check("C1 an EMPTY query matches every command (the submenu opener)",
      "function _slashCmdHits(q) {" in UI
      and "const all = SLASH_COMMANDS.concat(USER_COMMANDS);" in UI
      and "if (!q) return all.slice();" in UI)
check("C2 with no query the SKILL catalogue is not ranked at all",
      "_matched = _rankSkills(_skills, q);" in UI
      and "_matched = _slashSkillsOnly ? _skills.map(s => ({ s })) : [];" in UI)
check("C2b the catalogue is shown only when a command opened it in skills mode",
      # 2026-11-29 (9ff87ca8f2a6): `/plugins` is a submenu opener exactly like `/skills`,
      # so the command list is suppressed in BOTH (`_skillsMode || _pluginsMode`) —
      # otherwise `/plugins` fell through to the command menu when no plugin existed.
      "const cmds = (_skillsMode || _pluginsMode) ? [] : _slashCmdHits(q);" in UI)
check("C3 a non-empty query still searches the WHOLE catalogue (JAG-465 kept)",
      "const _SLASH_CAP = 60;" in UI and "const hits = _matched.slice(0, _SLASH_CAP).map(x => x.s);" in UI)

# ---- D: frontier ergonomics --------------------------------------------------
check("D1 Tab completes the highlighted row without running it",
      'if (e.key === "Tab") { e.preventDefault(); const it = _slashItems[_slashHi]; '
      'if (it && it.complete) it.complete(); return; }' in UI)
check("D2 every row carries a complete() (commands complete to /<id> )",
      "_slashItems.push({ el: li, pick: onPick, complete: onComplete || onPick });" in UI
      and '() => _apply("/" + c.id + " "), "↵"));' in UI)
check("D3 the skill rank is exact > prefix > contains",
      "if (name === query) return 5;" in UI and "if (name.startsWith(query)) return 4;" in UI
      and "if (name.includes(query)) return 3;" in UI)

# ---- E: a whole-message UI command runs instead of being sent ---------------
check("E1 send() intercepts a message that IS one UI command",
      # 2026-11-24: trailing whitespace is allowed (`/reset ` used to reach the model
      # as prose) and the action receives the session captured at send time.
      r'const _solo = raw.match(/^\/([A-Za-z0-9_.\-]+)\s*$/);' in UI
      and "if (_c && _c.run && !_ownSkill) {" in UI and "_c.run(_cmdSid); return;" in UI)
check("E2 a REAL skill with the same name still wins (the server's rule)",
      "const _ownSkill = (_skillsCache || []).some(s => String(s.name || \"\").toLowerCase() === _tok);" in UI)

# ---- F: the lies are gone ----------------------------------------------------
# 07d8a8e1e197: the chip lookup goes through _slashEntry so a USER command can carry a
# tooltip too; a built-in still wins its token (the user list is filtered against
# SLASH_BY_ID at load), so "one table, one tooltip" is unchanged.
# c4b1d90e7a52 (chip-skill-ui): the push() call's FOURTH argument is no longer the
# `accent` boolean — it is the chip's KIND (`goal|skill|plugin|cmd|unknown`), which
# selects the `.cmdchip.is-<kind>` modifier in app.css. The intent pinned here is
# unchanged and still enforced below: the chip resolves its icon/label/tooltip from
# the ONE registry through `_slashEntry`. Only the argument that changed type moved.
check("F1 the composer chips read the registry (ONE table, one tooltip)",
      "const _cmd = _slashEntry(t);" in UI
      and "function _slashEntry(tok) { return _USER_BY_ID[tok] || SLASH_BY_ID[tok]; }" in UI
      and "else if (_cmd) push(_cmd.icon, _cmd.id, _cmd.hint, \"cmd\");" in UI)
check("F2 the false chip tooltip is gone",
      "opens the Skills panel (pick from the / menu)" not in UI)
check("F3 the + menu prints the canonical spelling with the drawn icon",
      'data-a="skills">\' + uiIcon("puzzle") + \' Skills…<span class="k">/skills</span>' in UI)

# ---- G: SL-6 — the skill reaches the agent, and one menu -------------------
# The catalogue used to open `openPick(...)`: a MODAL, i.e. a second surface for a
# choice every other command makes in the inline menu (operator: "different artwork
# when pass from the msg box"). And the server resolved `/<name>` only at position
# 0, while the menu INSERTS the token into the text — so a picked skill mid-message
# reached the model as plain prose (live session 7c447d13fd61: "… with the
# /scientist-world , then propose").
AGENT = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
SKILLS = open(os.path.join(REPO, "src", "longrun", "memory", "skills.py"), encoding="utf-8").read()
CTX = open(os.path.join(REPO, "src", "longrun", "model", "context_engine.py"), encoding="utf-8").read()
check("G1 the skills command opens the SAME inline menu, no modal",
      "function openSkillMenu()" in UI and "openSkillPicker" not in UI
      and "openPick(\"🧩 Skill\"" not in UI)
check("G2 /skills seeds the slash token and switches the menu to skills mode",
      'id: "skills", aliases: ["skill"], icon: uiIcon("puzzle"), kind: "menu", menu: "skills", insert: "/",' in UI
      and "_slashSkillsOnly = true;" in UI)
check("G3 skills mode lists the catalogue with no query (the submenu opener)",
      # 2026-11-29 (9ff87ca8f2a6): the same suppression now also covers plugins mode.
      "const cmds = (_skillsMode || _pluginsMode) ? [] : _slashCmdHits(q);" in UI
      and "_matched = _slashSkillsOnly ? _skills.map(s => ({ s })) : [];" in UI)
check("G4 the server resolves /<name> ANYWHERE in the message, not only at 0",
      "_SKILL_SLASH_RE = re.compile(" in AGENT
      and "rest = _SKILL_SLASH_RE.sub(_resolve, message)" in AGENT
      and "if not message or \"/\" not in message:" in AGENT)
check("G5 a UI command is never mistaken for a skill",
      # v1051c: `/reset` and `/unlock` are UI commands too — a message carrying
      # them must not be resolved as a skill named "reset"/"unlock".
      # 2026-11-25 (efbcaac52d63 I2): the hand-typed copy had drifted (status/new/context/
      # ctx/restart were missing); the resolver now reads `core/slash.RESERVED`.
      "from longrun.core.slash import RESERVED" in AGENT
      and "_UI_SLASH_TOKENS = set(_SLASH_RESERVED)" in AGENT)
check("G6 the skill lookup is case-insensitive",
      'wanted = str(name or "").strip().lower()' in SKILLS
      and 'if str(s["name"]).lower() == wanted:' in SKILLS)
check("G7 the context preview measures the SAME text the turn sends",
      "apply_skill_slash(message)" in CTX)

print("\n---\nv775: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
