#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (ctx window comes from the REAL local server, and the subagent role is) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""8978bff80881 — ctx window comes from the REAL local server, and the subagent role is
honoured (JAG-259).

1) `providers.context_length` used only the hand-edited `context_length` from
   providers.yaml for local models (declared 96000 while the server runs 200000;
   a missing value fell back to the 32768 default), so the auto-compaction
   trigger used the wrong window. It now prefers the local server's REAL
   `--ctx-size`/`n_ctx` (fetched in the background), declared value as fallback.
2) `subagent.spawn` ignored the "subagent" role model, so the WebUI setting had
   no effect.

Deterministic, no live server, no network. Run: python3 tests/8978bff80881_ctx_subagent.py
"""
import os
import sys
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

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import providers as P  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


WIN = "test-win-model"
DGX = "test-dgx-model"

# The SHIPPED providers.yaml now carries ONLY generic cloud providers (f8c775e91f5c) —
# a local `win`/`dgx` is the USER'S and lives in the gitignored overlay, so this
# test must not read one from the tree. Inject a two-provider catalogue for the
# fixtures instead (the same move bfb56dfeabd7 makes), so the ctx-window logic is proven
# independently of any machine's endpoints.
_orig_load = P.load
P.load = lambda reload=False: {
    "providers": [
        {"id": "win", "name": "test win", "kind": "openai", "local": True,
         "base_url": "http://127.0.0.1:8080/v1",
         "models": [{"id": WIN, "context_length": 131072}]},
        {"id": "dgx", "name": "test dgx", "kind": "openai", "local": True,
         "base_url": "http://127.0.0.1:8080/v1",
         "models": [{"id": DGX, "context_length": 131072}]},
    ],
    "default": None,
}

# 1) a live local window wins over the declared value (fresh cache -> no fetch)
P._LOCAL_CTX["win"] = {WIN: 4242}
P._LOCAL_CTX_TS["win"] = time.time()
check("live local window wins over declared",
      P.context_length("win:" + WIN) == 4242,
      str(P.context_length("win:" + WIN)))

# 2) declared fallback when the model has no live entry (cache fresh -> no fetch)
P._LOCAL_CTX["win"] = {"other-model": 7}
P._LOCAL_CTX_TS["win"] = time.time()
check("declared fallback when no live entry",
      P.context_length("win:" + WIN) == 131072,
      str(P.context_length("win:" + WIN)))

# 3) unknown ref -> 0
check("unknown ref -> 0", P.context_length("nope:nope") == 0)

# 4) a DGX alias uses the live window too
P._LOCAL_CTX["dgx"] = {DGX: 55555}
P._LOCAL_CTX_TS["dgx"] = time.time()
check("local dgx alias uses the live window",
      P.context_length("dgx:" + DGX) == 55555,
      str(P.context_length("dgx:" + DGX)))

# 5) static guards for the two wirings
with open(os.path.join(REPO, "src", "longrun", "agent/subagent.py"), encoding="utf-8") as f:
    sa = f.read()
check("subagent.spawn honours the subagent role model",
      'routing.role_model("subagent") or routing.pick("subagent")' in sa)

ix = _read_spa(REPO)
check("chooseModel re-measures the ctx bar",
      "JAG-258: re-measure the context bar" in ix and "loadCtx();" in ix)

with open(os.path.join(REPO, "src", "longrun", "model/providers.py"), encoding="utf-8") as f:
    pv = f.read()
check("providers fetches the local live window (and warms it)",
      "_fetch_local_contexts" in pv
      and 'local_contexts(p.get("id"), block=True)' in pv)

P.load = _orig_load

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

