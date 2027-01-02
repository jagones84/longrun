#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (6 differentiated themes, the context donut, and the live cost ledger (JAG-355).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""52c8272f5063 — 6 differentiated themes, the context donut, and the live cost ledger (JAG-355).

Deterministic (no model, no network beyond a refused localhost port + a file:// payload):

  A) the cost ledger prices each LLM call from its REAL usage, accumulates per
     session, never fakes a zero for an unknown price, and parses a models payload;
  B) static guards: the server folds + pushes per-call cost, the /api/costs routes
     exist, the WebUI has a Cost panel + live listener, the context bar is a DONUT,
     and the battery isolates the cost dir.

Run: python3 tests/acceptance/52c8272f5063_themes_donut_costs.py
"""
import json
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



def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


TMP = tempfile.mkdtemp(prefix="sf-v355-")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "prices.json")
os.environ["LONGRUN_PRICES"] = json.dumps({"deepseek/deepseek-chat": [2.0, 8.0]})
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import costs as C  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- A: cost ledger ----------------------------------------------------------
check("C1 price lookup: exact ref and its basename",
      C.price_for("deepseek/deepseek-chat") == (2.0, 8.0)
      and C.price_for("deepseek-chat") == (2.0, 8.0), str(C.price_for("deepseek-chat")))
check("C2 an unpriced model has no price", C.price_for("mystery/model") is None)
# DeepSeek retired direct `deepseek-chat` and `deepseek-reasoner` on 2026-07-24.
# Do not assign current Flash rates to those historical model IDs.
check("C2b retired provider-direct DeepSeek aliases remain unpriced",
      C.rates_for("deepseek:deepseek-reasoner") is None
      and C.rates_for("deepseek:deepseek-chat") is None
      and C.rates_for("deepseek:deepseek-flash") is not None,
      str((C.rates_for("deepseek:deepseek-reasoner"),
       C.rates_for("deepseek:deepseek-chat"),
       C.rates_for("deepseek:deepseek-flash"))))

rec = C.record("s1", "deepseek/deepseek-chat", {"prompt_tokens": 1000, "completion_tokens": 500})
check("C3 one call is priced from its REAL usage ($2/$8 per 1M)", rec and abs(rec["usd"] - 0.006) < 1e-9, str(rec))
check("C4 the record carries the running session total",
      rec and rec.get("calls") == 1 and abs(rec.get("total_usd") - 0.006) < 1e-9, str(rec.get("total_usd")))

rec2 = C.record("s1", "deepseek/deepseek-chat",
                {"prompt_tokens": 2000, "completion_tokens": 0,
                 "prompt_tokens_details": {"cached_tokens": 1500}})
check("C5 cached tokens are captured from prompt_tokens_details",
      rec2 and rec2.get("cached") == 1500, str(rec2))
check("C6 calls accumulate",
      rec2 and rec2.get("calls") == 2 and abs(rec2.get("total_usd") - 0.01) < 1e-9, str(rec2.get("total_usd")))

u = C.record("s1", "mystery/model", {"prompt_tokens": 10, "completion_tokens": 10})
check("C7 an unpriced model yields usd null (NEVER a fake zero)", u and u["usd"] is None, str(u))
check("C8 a usage with no token counts is ignored",
      C.record("s1", "deepseek/deepseek-chat", {}) is None)

s = C.summary("s1")
check("C9 summary totals + recent (newest first)",
      s["calls"] == 3 and s["priced_calls"] == 2 and s["unknown_calls"] == 1
      and s["recent"][0]["model"] == "mystery/model",
      json.dumps({k: s[k] for k in ("calls", "priced_calls", "unknown_calls")}))
check("C10 by_model groups the calls",
      set(s["by_model"]) == {"deepseek/deepseek-chat", "mystery/model"}, str(list(s["by_model"])))

# refresh parser (offline: a file:// payload — no network)
payload = {"data": [
    {"id": "openai/gpt-x", "pricing": {"prompt": "0.000002", "completion": "0.000008"}},
    {"id": "free/model", "pricing": {"prompt": "0", "completion": "0"}},
]}
pf = os.path.join(TMP, "models.json")
with open(pf, "w", encoding="utf-8") as f:
    json.dump(payload, f)
res = C.refresh_openrouter(url="file://" + pf)
check("C11 refresh parses a models payload into USD-per-1M",
      bool(res.get("ok")) and res.get("count") == 2, str(res))
check("C12 the refreshed cache is (re)loaded and priced",
      C.price_for("openai/gpt-x") == (2.0, 8.0), str(C.price_for("openai/gpt-x")))
check("C13 an explicitly-0 model is FREE, not unknown",
      C.price_for("free/model") == (0.0, 0.0), str(C.price_for("free/model")))
bad = C.refresh_openrouter(url="http://127.0.0.1:1/models", timeout=2)
check("C14 a failed refresh returns an error, never raises",
      bad.get("ok") is False and "error" in bad, str(bad))

# --- B: static guards --------------------------------------------------------
SRV = _read("src", "longrun", "core/server.py") + _read("src", "longrun", "agent/agent.py")
API = _read("src", "longrun", "core/api_v02.py")
HTML = _read_spa(REPO)
BATT = _read("tests", "battery.sh")
COSTS = _read("src", "longrun", "model/costs.py")

check("S1 the server prices each call and pushes `cost.usage`",
      "costs.record(" in SRV and '"cost.usage"' in SRV, "")
check("S2 the /api/costs routes exist (read, refresh, reset)",
      '"/api/costs"' in API and '"/api/costs/refresh"' in API and '"/api/costs/reset"' in API, "")
check("S3 the WebUI has a Cost panel + live listener",
      'data-insp="cost"' in HTML and 'addEventListener("cost.usage"' in HTML
      and "function loadCosts" in HTML, "")
check("S4 the context breakdown is a DONUT now, not the stacked bar",
      "function _ctxDonut" in HTML and ".ctxdonut" in HTML and ".ctxbar" not in HTML, "")
check("S5 the battery isolates the cost dir + the price cache",
      "LONGRUN_COSTS_DIR" in BATT and "LONGRUN_PRICES_FILE" in BATT, "")
check("S6 the price cache path is overridable and the module is stdlib-only",
      "LONGRUN_PRICES_FILE" in COSTS and "urllib.request" in COSTS, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
