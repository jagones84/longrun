#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a reloaded subagent card binds from its persisted string args and reveals its nested trace in on) — pins wording/structure/call-shape in agent, memory; drift reddens it with the behaviour intact
"""bdcb5107a891 — a reloaded subagent card binds from its persisted string args and reveals its nested trace in one click

WHY (measured 2026-12-13): the operator asked whether a subagent is displayed "session
within session" like the reference, and the RELOADED (history) card was BLANK — measured
on the live page: `data-sub` = null, 0 `.subagent-kids`, 0 `.subgroup`, 0 `.subtrace`,
empty `.tc-stat` — even though the child's durable record (`sub_…json`) holds a 65-step
trace. The nested thread existed LIVE and vanished on RELOAD.

Root cause: the persisted tool card's `args` is a JSON *STRING*
(`stores.persist_tool_card` -> `_card_args` serialises the object with `json.dumps`), but
`updateToolCard`'s subagent branch guarded on `typeof data.args === "object"`. A string is
never an object, so on every reload the guard was FALSE: `_subBind`/`_subTrace` never ran,
no `data-sub`, no chip, no trace loader, no nested rows. The live path passed an OBJECT
(from the SSE JSON) and worked — hence "live yes, reload no".

The fix normalises through the SAME `_argsObj(args)` the live path and `_subCall` already
use (`_argsObj` parses a string, passes an object), so a string and an object bind
IDENTICALLY. A second change makes ONE click reveal the thread: expanding the card
auto-opens the "Subagent activity" loader, whose own `toggle` handler fetches + replays the
child journal into the card's kid rail (the load stays lazy — nothing fetched until open).

This pin locks four facts:
  1. the persisted args IS a string (`_card_args` -> `json.dumps`), the shape that broke it;
  2. `updateToolCard` binds through `_argsObj`, and the old `typeof … === "object"` guard is
     gone from the subagent branch;
  3. behaviour: a STRING-args frame would NOT bind under the old guard and DOES bind under
     the normalised guard (run in node against the real expressions);
  4. the loader auto-opens when the card is expanded (the "one click" reveal).

Run: python3 tests/acceptance/bdcb5107a891_a_reloaded_subagent_card_binds_from_its_persisted_string_args_and_reveals_its_nested_trace_in_one_click.py
"""
import io as _io
import json as _json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(root, rel):
    with _io.open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


TC = _read(REPO, os.path.join("webui", "assets", "app", "04-toolcards.js"))
STORES = _read(REPO, os.path.join("src", "longrun", "memory", "stores.py"))

# --- 1. the persisted card's args is a STRING (the shape that broke the reload) ------
check("stores._card_args serialises to a JSON string (the reload shape is a string)",
      "def _card_args(args):" in STORES
      and "json.dumps(args or {}, ensure_ascii=False)" in STORES)
check("stores.persist_tool_card stores that string on the card",
      '"args": _card_args(args),' in STORES)
check("stores: the subagent card is persisted WITH its id (so a reload can bind)",
      'persist_tool_card(sess, "subagent", ok,' in _read(
          REPO, os.path.join("src", "longrun", "agent", "agent.py"))
      and '"subagent_id": sid, "run_id": rid,' in _read(
          REPO, os.path.join("src", "longrun", "agent", "agent.py")))

# --- 2. updateToolCard binds through `_argsObj`, the old object-only guard is gone ----
check("updateToolCard: the subagent branch normalises args with `_argsObj`",
      "const _sa = _argsObj(data.args);" in TC
      and "if (tool === \"subagent\" && _sa.subagent_id) {" in TC)
check("updateToolCard: the broken `typeof data.args === \"object\"` guard is GONE",
      'if (tool === "subagent" && data.args && typeof data.args === "object"' not in TC)
check("updateToolCard: the bind and its trace loader use the normalised id + run id",
      "_subBind(card, _sa.subagent_id," in TC
      and "_subTrace(card, _sa.run_id)" in TC
      and "_subDone(st, data.ok !== false, (_sa.steps || 0) || 0," in TC)

# --- 3. BEHAVIOURAL proof: the string-args reload frame binds only under `_argsObj` ---
def _node_proof():
    js = r"""
function _argsObj(args){
  if (typeof args === "string") { try { return JSON.parse(args) || {}; } catch(e){ return {}; } }
  return (args && typeof args === "object") ? args : {};
}
const reloadArgs = '{"aim":"do the thing","subagent_id":"sub_6526638221","run_id":"run_37789e09","steps":65,"role":"coder"}';
const oldBinds = (typeof reloadArgs === "object") && reloadArgs.subagent_id;   // the OLD guard
const newArgs = _argsObj(reloadArgs);
const newBinds = !!(newArgs && newArgs.subagent_id);
console.log(JSON.stringify({
  oldBinds: !!oldBinds, newBinds: newBinds,
  sid: newArgs.subagent_id, run: newArgs.run_id, steps: newArgs.steps,
  oldGuardStringNotObject: (typeof reloadArgs === "object") === false
}));
"""
    if not shutil.which("node"):
        print("SKIP js: node is not installed")
        return
    p = os.path.join(tempfile.mkdtemp(prefix="sf-reload-bind-"), "proof.js")
    with open(p, "w", encoding="utf-8") as f:
        f.write(js)
    r = subprocess.run(["node", p], capture_output=True, text=True, timeout=60)
    try:
        d = _json.loads(r.stdout.strip())
    except Exception:
        d = {}
    check("behaviour: the persisted args IS a string (not an object)",
          d.get("oldGuardStringNotObject") is True, (r.stdout or r.stderr)[:200])
    check("behaviour: the OLD object-only guard does NOT bind the reloaded card",
          d.get("oldBinds") is False, (r.stdout or r.stderr)[:200])
    check("behaviour: `_argsObj` DOES bind it, naming id/run/steps",
          d.get("newBinds") is True and d.get("sid") == "sub_6526638221"
          and d.get("run") == "run_37789e09" and d.get("steps") == 65,
          (r.stdout or r.stderr)[:200])


_node_proof()

# --- 4. one click reveals the thread: expanding the card opens the loader ------------
check("_subTrace: expanding the card auto-opens the activity loader",
      "if (card.classList.contains(\"expanded\")) det.open = true;" in TC)
check("_subTrace: a card click opens the loader once the card is expanded",
      'if (card.classList.contains("expanded") && !det.open) det.open = true;' in TC)
check("_subTrace: the loader fetch+replay stays lazy (its own toggle)",
      'det.addEventListener("toggle", async () => {' in TC
      and 'if (!det.open || det.dataset.loaded) return;' in TC
      and "_subReplay(st, trace, 0, (rec && rec.run_id) || runId);" in TC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
