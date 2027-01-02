#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (auto-save on leaving a field, and config files <-> WebUI in sync.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f88a9582c155 — auto-save on leaving a field, and config files <-> WebUI in sync.

Operator, 2026-12-05: *"the config files and the webui shall be real time synced,
on change of one shall cause the change of the other ... wait i enter full text 12
and after exiting the edit box then save the config synced ... i fear the SAVE
buttons one can forget to click after the edits so you may remove save buttons?"*

What this pins:

  A  AUTO-SAVE   a settings VALUE control saves when the field is LEFT, never per
                 keystroke; it runs the SAME handler the button always ran
  B  CHIP        the button is a STATUS ("✓" / "salva ora" / "✓ salvato"), not a
                 control to remember; MANUAL stays for the raw-YAML editor, the
                 token, the provider and the MCP JSON
  C  SYNC        a backend write (`settings.changed` / `config.saved` /
                 `policy.changed`) re-reads the VISIBLE Settings panel, guarded
  D  WATCHER     the server announces a config file changed OUTSIDE the API, so a
                 hand edit or another writer reaches the UI

Deterministic: source contracts + executed checks. No server, no model, no network.
"""
import os
import sys
import tempfile
import time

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
with open(os.path.join(REPO, "src", "longrun", "core", "events.py"), encoding="utf-8") as fh:
    EV = fh.read()
with open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8") as fh:
    API = fh.read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _body(src, name, nxt):
    a = src.find(name)
    b = src.find(nxt, a + len(name))
    return src[a:b] if a >= 0 and b > a else ""


# ── A · auto-save on leaving the field ────────────────────────────────────────
sched = _body(UI, "function _scheduleAutoSave(el)", 'document.addEventListener("change"')
gate_listeners = _body(UI, '["input", "change"].forEach', "/* 2026-12-05")
check("A1 the auto-save fires on `change` (fires when a box is LEFT), never on keystroke",
      'document.addEventListener("change", e => {' in UI
      and "_scheduleAutoSave(t);" in UI
      and 't.matches("input,select,textarea")' in UI
      and "_scheduleAutoSave" not in gate_listeners,
      "typed '12' is saved whole, once, on blur")
check("A2 it re-runs the SAME save the button owns (no second save routine)",
      "btn.click();" in sched and "if (btn && !btn.disabled && _autoSaveBtn(btn))" in sched,
      "one save path")
check("A3 a failed/blocked save leaves the control live as the fallback",
      "!btn.disabled" in sched, "the click stays the fallback")
check("A4 the debounce timer is per control, and re-arms on the next change",
      "_autoSaveTimers.get(btn)" in sched and "_autoSaveTimers.set(btn" in sched)

# ── B · the chip is a STATUS, and MANUAL is explicit ──────────────────────────
chip = _body(UI, "function _autoSaveChip(btn, dirty)", "function _autoSaveTarget")
btnf = _body(UI, "function _autoSaveBtn(btn)", "function _autoSaveChip")
check("B1 the clean state is a tick, the pending one asks for the field to be left, "
      "the landed one flashes 'saved'",
      '"\\u2713"' in chip and '"salva ora"' in chip and '"\\u2713 salvato"' in chip,
      "✓ / salva ora / ✓ salvato")
check("B2 the manual set is explicit: YAML editor, token, provider, MCP JSON",
      'new Set(["saveConfigFile", "saveToken", "saveProvider", "applyMcpJson"])' in UI
      and 'btn.id === "cfgFileSave"' in btnf, btnf[:80])
check("B3 a control that is not a settings value is never touched",
      'btn.classList.contains("config-save") || btn.hasAttribute("data-save")' in btnf)
check("B4 both gate families render the chip (cards + structured sections)",
      "if (_autoSaveBtn(btn)) _autoSaveChip(btn, dirty);" in UI
      and "_autoSaveChip(save, isDirty);" in UI)
check("B5 the chip has an accessible name (title + aria-label), per the WebUI rules",
      "btn.setAttribute(\"aria-label\", btn.dataset.autoLabel)" in chip)

# ── C · two-way: a backend write reloads the visible panel ────────────────────
sync = _body(UI, "function settingsSyncFromBackend(ev)", "/* RH-22")
check("C1 the three kinds route to the reloader through the ONE feed table",
      '"policy.changed": ev => { settingsSyncFromBackend(ev); },' in UI
      and "subagentsSyncFromBackend(ev); settingsSyncFromBackend(ev); }," in UI)
check("C2 the reloader is guarded (hidden window, a focused field, a pending save, "
      "and our own just-landed save)",
      "if (!w || w.hidden) return;" in sync
      and "if (ae && w.contains(ae)) return;" in sync
      and 'if (document.querySelector(".config-save.dirty")) return;' in sync
      and "if (Date.now() - _lastCfgSaveAt < 1500) return;" in sync, sync[:120])
check("C3 it leaves the Subagents panel to RH-22 and reloads the VISIBLE category",
      'if (cur === "subagents") return;' in sync and "settingsCategory(cur);" in sync)

# ── D · the server watcher ────────────────────────────────────────────────────
watch = _body(EV, "def start_config_watch()", "def stop_config_watch")
files = _body(EV, "def _cfg_watch_files()", "def start_config_watch")
check("D1 the watcher covers both stores a panel reads (config/ + the overlays)",
      'os.path.join(REPO, "config")' in files and '".overlay.yaml"' in files, files[:90])
check("D2 the FIRST scan only primes (starting the service is not a reload storm)",
      'publish("settings.changed"' in watch and "prev is not None and mt != prev" in watch
      and "seen[p] = int(os.stat(p).st_mtime)" in watch)
check("D3 it is a daemon thread with a cooperative stopper",
      "daemon=True" in watch and "def stop_config_watch(" in EV)
check("D4 the server starts it beside the pruner",
      "events.start_config_watch()" in API and "events.start_event_pruning()" in API)
check("D5 it is registered with the ONE shutdown owner",
      '_shutdown.register("config.watch"' in watch)

# ── E · executed: the watcher round-trips on a NON-API write ──────────────────
TMP = tempfile.mkdtemp(prefix="sf-v1674-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import events as E  # noqa: E402

got = []
E.add_listener(lambda ev: got.append(ev))
t = E.start_config_watch()
check("E1 starting the watcher is idempotent (one thread, not one per call)",
      E.start_config_watch() is t and t.is_alive())

ov = os.path.join(os.environ["LONGRUN_DATA_DIR"], "probe.overlay.yaml")
open(ov, "w").write("a: 1\n")                 # 1st write only primes the stamp
time.sleep(E.CFG_WATCH_INTERVAL_S + 0.7)
open(ov, "w").write("a: 2\n")                 # 2nd write moves the mtime -> announce
time.sleep(E.CFG_WATCH_INTERVAL_S + 0.7)
E.stop_config_watch()
seen_files = [ev.get("file") for ev in got if ev.get("kind") == "settings.changed"]
check("E2 a file written by a NON-API writer is announced as settings.changed",
      "probe.overlay.yaml" in seen_files, seen_files[:4])
check("E3 nothing is announced until a stamp actually MOVES (no boot storm)",
      seen_files.count("probe.overlay.yaml") == 1, seen_files.count("probe.overlay.yaml"))
check("E4 the watcher is gone after stop", E.stop_config_watch() is True)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
