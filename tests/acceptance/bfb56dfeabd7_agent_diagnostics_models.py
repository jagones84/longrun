#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (diagnosable failures, generic local models, no stray Automate.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""bfb56dfeabd7 — diagnosable failures, generic local models, no stray Automate.

Covers the operator-facing gaps found live:
  * the Codebase inspector must not carry a generic architect Automate bar;
  * the chat model picker rejects retired/unknown refs and persists a fallback;
  * a local provider's catalogue is completed from its LIVE server roster;
  * `self action=diagnostics` exposes the SAME Settings report (no duplicate
    checks) and can isolate one code/source.
"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

TMP = tempfile.mkdtemp(prefix="sf-v539-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(ROOT, "src"))

from longrun.core import diagnostics as D          # noqa: E402
from longrun.model import providers as P          # noqa: E402
from longrun.tools import diag                     # noqa: E402
from longrun.tools import registry                 # noqa: E402
from longrun.tools import tools as T               # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(ROOT)

check("A1 Codebase inspector has no generic Automate bar (surfaces are kind-gated)",
      "function genSurface(id)" in ui and "_automateAllowed(" in ui
      and 's.kind === "automate"' in ui
      and "mountSectionAutomate" not in ui and "mountCategoryAutomate" not in ui)
check("A2 the model picker rejects unknown refs and persists an available fallback",
      "function _modelKnown(ref)" in ui
      and "function _ensureAvailableModel()" in ui
      and '"/api/sessions/" + encodeURIComponent(sessionId) + "/model"' in ui
      and "no longer available; switched to" in ui
      and "_ensureAvailableModel();" in ui)

_orig = (P.load, P.local_contexts, P.available)
try:
    P.load = lambda reload=False: {
        "providers": [{
            "id": "dgx", "name": "DGX", "kind": "openai", "local": True,
            "base_url": "http://127.0.0.1:8080/v1",
            "models": [{"id": "declared", "context_length": 4096}],
        }],
        "default": None,
    }
    P.available = lambda provider: True
    P.local_contexts = lambda pid, block=False: {"declared": 4096,
                                                 "installed-new": 8192}
    cat = P.catalog()
    rows = {m["id"]: m for p in cat["providers"] for m in p.get("models", [])}
    check("B1 a local provider lists the live roster, not just providers.yaml",
          rows.get("installed-new", {}).get("ref") == "dgx:installed-new"
          and rows["installed-new"]["context_length"] == 8192
          and rows.get("declared", {}).get("context_length") == 4096,
          sorted(rows))
finally:
    P.load, P.local_contexts, P.available = _orig

_orig_lc = P.local_contexts
try:
    P.local_contexts = lambda pid, block=False: {"installed-new": 8192}
    cfg = {"providers": [{
        "id": "dgx", "local": True, "kind": "openai",
        "base_url": "http://127.0.0.1:8080/v1",
        "models": [{"id": "declared"}],
    }]}
    live_issues = D.validate_provider_config(cfg, {}, {}, "dgx:installed-new")
    check("B6 diagnostics accept an installed live model without a false positive",
          not [i for i in live_issues
               if i.get("code") == "model.id_not_configured"], live_issues)
finally:
    P.local_contexts = _orig_lc

check("B2 registry exposes self.diagnostics with isolation fields",
      "self.diagnostics" in {t["name"] for t in registry.catalog() if t.get("name")}
      and "diagnostics" in (registry.TOOL_SCHEMAS["self"]["properties"]["action"]
                            .get("enum") or [])
      and all(k in registry.TOOL_SCHEMAS["self"]["properties"]
              for k in ("code", "source", "model")))

_CANNED = {
    "ok": True,
    "summary": {"errors": 1, "warnings": 1, "info": 0, "actionable": 2},
    "issues": [
        {"code": "provider.auth_rejected", "severity": "error",
         "source": "openrouter", "session": "s1", "model": "openrouter:x"},
        {"code": "config.value_invalid", "severity": "warning",
         "source": "tools.yaml", "file": "tools.yaml", "field": "runtime.x"},
    ],
}
_orig_collect = D.collect
try:
    D.collect = lambda session_id=None, model=None, host="127.0.0.1": dict(_CANNED)
    full = diag.settings_report()
    check("B3 settings_report reuses the Settings collector verbatim",
          full.get("total") == 2 and full.get("summary") == _CANNED["summary"]
          and [i["code"] for i in full["issues"]]
          == ["provider.auth_rejected", "config.value_invalid"], full)
    one = diag.settings_report(code="provider.auth_rejected")
    check("B4 code/source filters isolate one issue and recount the summary",
          one.get("total") == 1
          and one["issues"][0]["source"] == "openrouter"
          and one.get("summary", {}).get("errors") == 1
          and one.get("summary", {}).get("warnings") == 0
          and diag.settings_report(source="TOOLS")["total"] == 1, one)
finally:
    D.collect = _orig_collect

_orig_report = diag.settings_report
try:
    diag.settings_report = lambda **kwargs: {"ok": True, "total": 1,
                                             "summary": {"errors": 0, "warnings": 1,
                                                         "info": 0, "actionable": 1},
                                             "issues": [{"code": "x"}]}
    res = T.execute("self", {"action": "diagnostics", "code": "x"})
    check("B5 self action=diagnostics attaches the Settings report",
          res.get("ok") is True
          and res.get("diagnostics", {}).get("total") == 1
          and res.get("repo_path") == ROOT, res.get("action"))
finally:
    diag.settings_report = _orig_report

shutil.rmtree(TMP, ignore_errors=True)
print("bfb56dfeabd7: %d/%d PASS" % (sum(results), len(results)))
raise SystemExit(0 if all(results) else 1)
