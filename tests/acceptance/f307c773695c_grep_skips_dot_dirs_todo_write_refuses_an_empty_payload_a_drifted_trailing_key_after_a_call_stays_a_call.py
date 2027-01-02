#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (three defects measured live in session c3481bce7b5c (2026-12-16).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f307c773695c — three defects measured live in session c3481bce7b5c (2026-12-16).

A. `grep.search` walked `.agent/` and `.longrun/scratch` (56 630 files) BEFORE `src/`
   because only `.git` was skipped, and the `limit` cap filled with handoff-doc hits:
   `verifier` returned 100 matches, 90 of them `.agent/`, ZERO from `src/`.
   Every dot-dir is harness/OS state, never the product's source.

B. `todo.write {"todos": []}` was answered ok=True "+0 node(s)" plus a nudge reading
   "Task list saved (0 new step(s))" — 76 of 76 such calls in the event store, in two
   sessions. The mirror `todo.update {"steps": []}` is REFUSED (empty-steps guard), so
   the void call had positive feedback on one path and a refusal on the other.

C. The model drifted its JSON (`{...}, "_native": true}`) — 497 of 541 assistant
   messages carry that marker — and the classifier called the message PROSE: the call
   never ran and the post-turn completeness verifier judged a TOOL-CALL message as the
   turn's FINAL answer (inject_kind=verifier, mid-turn).

Deterministic, no live model, no network, no server.
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-f307c7-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as _srv  # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent as A  # noqa: E402
from longrun.tools.promoted import grep as G  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ------------------------------------------------ A. grep skips dot-dirs -------
_dot = os.path.join(TMP, "dotrepo")
os.makedirs(os.path.join(_dot, ".agent", "docs"), exist_ok=True)
os.makedirs(os.path.join(_dot, ".longrun", "scratch"), exist_ok=True)
os.makedirs(os.path.join(_dot, "src"), exist_ok=True)
for _i in range(30):
    with open(os.path.join(_dot, ".agent", "docs", "h%02d.md" % _i), "w") as f:
        f.write("needle in the handoff doc %d\n" % _i)
    with open(os.path.join(_dot, ".longrun", "scratch", "s%02d.txt" % _i), "w") as f:
        f.write("needle in the scratch %d\n" % _i)
with open(os.path.join(_dot, "src", "real.py"), "w") as f:
    f.write("# needle in the product source\n")
os.makedirs(os.path.join(_dot, ".github", "workflows"), exist_ok=True)
with open(os.path.join(_dot, ".github", "workflows", "ci.yml"), "w") as f:
    f.write("# needle in a CI workflow\n")
_r = G.execute({"pattern": "needle", "limit": 60, "path": _dot,
                "workspace": _dot}, run_id=None)
_files = [m["file"] for m in _r["matches"]]
check("A1 a dot-dir (.agent/.longrun) is never scanned",
      not any(f.startswith((".agent", ".longrun")) for f in _files), _files[:8])
check("A2 the product source is reached",
      any(f.replace(os.sep, "/").startswith("src/") for f in _files), _files[:8])
check("A3 the dots are actually on disk (the test is not vacuously true)",
      os.path.isfile(os.path.join(_dot, ".agent", "docs", "h00.md"))
      and os.path.isfile(os.path.join(_dot, ".longrun", "scratch", "s00.txt")))
_src = open(os.path.join(REPO, "src", "longrun", "tools", "promoted", "grep.py"),
            encoding="utf-8").read()
check("A4 the walk skips EVERY dot-dir, not only .git",
      'not d.startswith(".")' in _src)
check("A5 a repo's own CI dir (.github) is still searched",
      any(f.replace(os.sep, "/").startswith(".github/") for f in _files), _files[:8])

# ------------------------------------------------ B. todo.write refuses a void payload
_events = []


def _ev(kind, **kw):
    _events.append((kind, kw))


def _session():
    sid = "f307c773695c"
    try:
        from longrun.plan import taskgraph
        taskgraph.reset(sid)
    except Exception:  # noqa: BLE001
        pass
    return {"id": sid, "messages": []}


_sess = _session()
_n, _err = A.apply_chat_todos(_sess, {"action": "todo.write", "todos": []}, _ev)
_res = [kw for k, kw in _events if k == "tool.result" and kw.get("tool") == "todo.write"]
check("B1 an EMPTY todos list is REFUSED (ok=False)",
      bool(_res) and _res[-1].get("ok") is False, _res[-1:] if _res else "no result")
check("B2 the refusal returns no change and carries the payload to send",
      _n == 0 and "todo.write" in str(_err) and "todos" in str(_err), (_n, _err))
check("B3 it never claims a node was added",
      bool(_res) and "node" not in str(_res[-1].get("summary") or ""), _res[-1:])
_sess = _session()
_events.clear()
_n2, _err2 = A.apply_chat_todos(
    _sess, {"action": "todo.write", "todos": [{"label": "do the thing", "deps": []}]}, _ev)
check("B4 a REAL payload still applies", _n2 >= 1 and _err2 == "", (_n2, _err2))

# ------------------------------------------------ C. the drifted tail stays a call
_DRIFT = ('Let me quantify the staleness impact.\n'
          '{"action": "tool", "tool": "python.run", "args": {"code": "print(1)"}}, '
          '"_native": true}')
check("C1 a call with a drifted trailing key is machine text",
      A.looks_like_json_action(_DRIFT) is True)
_ex = A.extract_action(_DRIFT) or {}
check("C2 and it parses as the call the model meant", _ex.get("tool") == "python.run", _ex)
check("C3 the live shape that broke (a stray closer too) is covered",
      A.looks_like_json_action(
          '{"action":"tool","tool":"fs.read","args":{"path":"a"}}, '
          '"_native": true}}') is True)
_REPORT = ('Il dispatch era gia riuscito: chiamata '
           '{"action":"dispatch","agent":"A60","goal":"...","wait":true} '
           'eseguita senza errori; nessun tool usato.')
check("C4 a call QUOTED mid-sentence stays prose (no ghost execution)",
      A.looks_like_json_action(_REPORT) is False and A.extract_action(_REPORT) is None)
check("C5 a call followed by more PROSE is not the message's conclusion",
      A.looks_like_json_action('Il commento prima.\n'
                               '{"action":"tool","tool":"fs.read","args":{}} '
                               'and then I read the file.') is False,
      "a tail check must not swallow a sentence that follows the object")
check("C5b the drifted key alone (no stray closer) is also a tail",
      A.looks_like_json_action('{"action":"tool","tool":"fs.read","args":{}}, '
                               '"_native": true') is True)
check("C5c a GENERIC trailing key/value is still prose (no ghost execution)",
      A.looks_like_json_action('I quoted {"action":"tool","tool":"fs.read",'
                               '"args":{}}, "note": "x" in my report.') is False)
check("C6 plain prose is not an action",
      A.looks_like_json_action("Done. The test passes.") is False)

# ------------------------------- D. the auto-index knob has ONE home ---------
# config/index.yaml shipped `automatic: false` and Settings rendered a checkbox for
# it — a key NOTHING reads. The real key is `auto_index` (indexcfg.auto_index),
# toggled from the right-rail Codebase panel (DEDICATED). Toggling the decoy changed
# no behaviour while the index sat 2h stale (index_stale: "auto-index disabled").
import yaml  # noqa: E402
_cfg = yaml.safe_load(open(os.path.join(REPO, "config", "index.yaml"),
                           encoding="utf-8")) or {}
check("D1 config/index.yaml carries no dead `automatic` leaf",
      "automatic" not in _cfg, sorted(_cfg)[:8])
check("D2 the real key is the one the code reads",
      "auto_index" in open(os.path.join(REPO, "src", "longrun", "memory",
                                        "indexcfg.py"), encoding="utf-8").read())
_st = open(os.path.join(REPO, "src", "longrun", "core", "settings.py"),
           encoding="utf-8").read()
check("D3 Settings renders no checkbox for the dead key",
      '_f("automatic", "rebuild automatically"' not in _st)
check("D4 the right-rail control is still the single writer",
      'id="cbAutoIndex"' in open(os.path.join(REPO, "webui", "index.html"),
                                 encoding="utf-8").read())

print("---")
_passed = sum(RESULTS)
print("%d/%d PASS" % (_passed, len(RESULTS)))
sys.exit(0 if _passed == len(RESULTS) else 1)
