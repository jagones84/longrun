#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a removed shipped rule can be put back (2026-11-05).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""93c4c3a79380 — a removed shipped rule can be put back (2026-11-05).

Operator: *"but i can delete hard blocks but never set them again to defaults!
if i delete a line of the defaults it can be put again, not lost forever"*.

The overlay only stores a DELTA against `config/tools.yaml`, so deleting a
shipped rule left it shadowed by the reduced list with no way back. Now:

  A  the catalogue still knows the SHIPPED list (`deny_default` /
     `always_ask_default`), resolved through the namespace key exactly like
     `tool_spec` resolves the policy;
  B  `POST /api/tools {tool, reset: ["deny"]}` puts the field back to the
     shipped value and the overlay stops carrying it — the default is restored,
     not copied into a second file;
  C  the shipped YAML is never edited (it stays the hand-edited source of truth);
  D  the Permissions page lists the removed defaults with one ↺ per rule and one
     "↺ all" per section, all through POST /api/tools.

Deterministic: temp data dir, no model, no network.
Run: python3 tests/acceptance/93c4c3a79380_permissions_restore.py
"""
import os
import sys
import tempfile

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

TMP = tempfile.mkdtemp(prefix="longrun-v808-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401  (import order)
from longrun.core import api_v02  # noqa: E402
from longrun.tools import registry  # noqa: E402

UI = _read_spa(REPO)
CFG = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
_CFG_MTIME = os.path.getmtime(registry.CONFIG_YAML)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def row(name):
    for t in registry.catalog():
        if t.get("name") == name:
            return t
    return {}


def overlay_text():
    path = registry.OVERLAY_YAML
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        return f.read()


# ---- A: the shipped list is still known ----------------------------------
_ship = registry.shipped_tool("shell.exec") or {}
check("A1 the namespace key answers for the namespaced tool",
      isinstance(_ship.get("deny"), list) and len(_ship.get("deny")) >= 3, _ship.get("deny"))
_git_ship = registry.shipped_tool("git.run") or {}
# 4c67dcdaed0e made `always_ask` carry the SAME `{pattern, proof}` mapping shape as `deny`,
# and `_deny_parts` became the ONE normalizer on both sides. A raw `in` test compared a
# string against a list of mappings and read as "missing" — normalize first, like A4.
check("A2 git.run reads the shipped `git` block",
      "^push(\\s|$)" in registry.deny_parts(_git_ship.get("always_ask"))[0], _git_ship)
check("A3 an unknown tool has no shipped entry",
      registry.shipped_tool("nope.nope") is None)
_row = row("shell.exec")
# Round 102c: a shipped deny entry may be a mapping {pattern, why[, proof]} (round
# 63), and the catalogue publishes PATTERNS — the ONE normalizer is `_deny_parts`.
# Comparing the patterns with the raw mappings compared two shapes, not two lists.
_ship_pats = registry.deny_parts(_ship.get("deny"))[0]
check("A4 the catalogue carries the shipped defaults",
      (_row.get("deny_default") or []) == _ship_pats, _row.get("deny_default"))
# 2026-11-14: this pin hardcoded `["^push(\\s|$)"]`, and the shipped list gained a
# second rule on 2026-11-10 (`^(log|diff|show)\b.*--output`). The test's subject is
# "the catalogue publishes the SHIPPED list and reset restores it", not its content,
# so it reads the shipped list instead of a copy that goes stale.
# 2026-12-01 (4c67dcdaed0e): `always_ask` now ships the `{pattern, proof}` mapping shape
# (like `deny`), so read the SHIPPED list through the ONE normalizer `_deny_parts`.
_asks = registry.deny_parts(_git_ship.get("always_ask"))[0] or ["^push(\\s|$)"]
check("A5 git.run publishes its always-ask default",
      (_row_git := row("git.run")).get("always_ask_default") == _asks, _row_git)

# ---- B: delete a shipped rule, then put it back --------------------------
# The "still offered" set is the PATTERN list (`deny_default`), so the rule we
# remove-then-look-for is the NORMALISED pattern, not the raw `{pattern, proof}`
# mapping the shipped YAML now carries (`_ship_pats` is the ONE normaliser, A4).
_first = _ship_pats[0]
_r = api_v02.update_policy({"tool": "shell.exec", "deny": _ship["deny"][1:]})
registry.load_config(reload=True)
check("B1 the rule can be removed", _r.get("ok") is True, _r)
_d, _why = registry.classify("shell.exec", {"command": "rm -rf / "})
check("B2 with the rule gone the command is no longer hard-blocked",
      _d != "denied", (_d, _why))
check("B3 the removed rule is STILL offered as a default",
      _first in (row("shell.exec").get("deny_default") or []))

_r2 = api_v02.update_policy({"tool": "shell.exec", "reset": ["deny"]})
registry.load_config(reload=True)
check("B4 reset is accepted", _r2.get("ok") is True, _r2)
check("B5 the shipped list is back", (row("shell.exec").get("deny") or []) == _ship_pats,
      row("shell.exec").get("deny"))
_d2, _why2 = registry.classify("shell.exec", {"command": "rm -rf / "})
check("B6 the command is refused again", _d2 == "denied", (_d2, _why2))
_ov_text = overlay_text()
try:
    import yaml
    _ov = (yaml.safe_load(_ov_text) or {}) if _ov_text.strip() else {}
except Exception:  # noqa: BLE001 — no overlay file in this run
    _ov = {}
check("B7 the overlay no longer overrides the field",
      "deny" not in (((_ov.get("tools") or {}).get("shell.exec")) or {}), _ov_text[-200:])
check("B8 the shipped file was never rewritten (the overlay is the operator's layer)",
      os.path.getmtime(registry.CONFIG_YAML) == _CFG_MTIME and "^myblock$" not in CFG)

# ---- B2: the same restore for the always-ask list ------------------------
api_v02.update_policy({"tool": "git.run", "always_ask": []})
registry.load_config(reload=True)
check("B9 always-ask can be emptied", (row("git.run").get("always_ask") or []) == [])
check("B10 it is still listed as a default",
      row("git.run").get("always_ask_default") == _asks)
api_v02.update_policy({"tool": "git.run", "reset": ["always_ask"]})
registry.load_config(reload=True)
check("B11 reset brings it back", row("git.run").get("always_ask") == _asks,
      row("git.run").get("always_ask"))

# ---- C: the API refuses a nonsense field --------------------------------
_bad = api_v02.update_policy({"tool": "shell.exec", "reset": ["nonsense"]})
check("C1 an unknown field is refused",
      _bad.get("ok") is False and "unknown field" in str(_bad.get("error")), _bad)

# ---- D: the Permissions page offers the way back ------------------------
check("D1 the page lists the removed defaults",
      "shipped default(s) removed" in UI and "key + \"_default\"" in UI)
check("D2 one rule can be restored", "data-permrest=" in UI)
check("D3 the whole section can be restored", "data-permrest" in UI
      and "data-permreset=" in UI and "reset: [key]" in UI)
check("D4 restoring goes through POST /api/tools (no second endpoint)",
      'api("POST", "/api/tools", body)' in UI
      and 'api("POST", "/api/tools", { tool: (tools[Number(i)] || {}).name, reset: [key] })' in UI)
check("D5 an empty recover block renders nothing",
      "!items.length ? \"\" :" in UI)

# ---- W: the WRITE path normalises the mapping shape too (round 102d) ---------
# A54's r102c report (item 2b) measured the read side fixed and the write side open:
# `update_policy({"deny": [{"pattern": "^zzz$", "why": "…"}]})` stored `str(dict)`,
# which compiles as a regex and blocks nothing. The operator writes the SAME shape
# the YAML ships, and `_deny_parts` is the one normaliser on both sides.
_rw = api_v02.update_policy({"tool": "shell.exec",
                             "deny": [{"pattern": "^zzz$", "why": "probe"}]})
registry.load_config(reload=True)
_live_deny = row("shell.exec").get("deny") or []
check("W1 a mapping written by the operator lands as its PATTERN, not a repr",
      _rw.get("ok") is True and "^zzz$" in _live_deny
      and not any(str(x).startswith("{") for x in _live_deny), _live_deny)
_dec, _why = registry.classify("shell.exec", {"command": "zzz"})
check("W2 ... and the rule actually blocks", _dec == "denied", (_dec, _why))
_rw2 = api_v02.update_policy({"tool": "shell.exec", "reset": ["deny"]})
registry.load_config(reload=True)
_back = row("shell.exec").get("deny") or []
check("W3 reset restores PATTERNS (the shipped mapping never becomes a rule)",
      _rw2.get("ok") is True and _back == _ship_pats
      and "zzz" not in " ".join(_back), _back)
_rw3 = api_v02.update_policy({"tool": "shell.exec",
                              "auto_approve": [{"pattern": "^x$"}]})
check("W4 a mapping in a STRING list is refused, not stringified",
      _rw3.get("ok") is False and "list of strings" in (_rw3.get("error") or ""), _rw3)
_rw4 = api_v02.update_policy({"tool": "shell.exec",
                              "always_ask": [{"pattern": "^push(\\s|$)", "why": "p"}]})
registry.load_config(reload=True)
_ask = row("shell.exec").get("always_ask") or []
check("W5 always_ask accepts the mapping shape and stores the pattern",
      _rw4.get("ok") is True and "^push(\\s|$)" in _ask
      and not any(str(x).startswith("{") for x in _ask), _ask)
api_v02.update_policy({"tool": "shell.exec", "reset": ["always_ask"]})
registry.load_config(reload=True)

print("\n---")
print("93c4c3a79380: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
