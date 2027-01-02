#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (deterministic price refresh + hot reload (JAG-527).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0d3e70b42378 — deterministic price refresh + hot reload (JAG-527).

The Cost panel's "refresh prices" action updates BOTH sources: OpenRouter's
public model list (the cache) AND `config/prices.yaml` from DeepSeek's OFFICIAL
pricing table. The second one must be deterministic: it parses the table, checks
that cache-hit < cache-miss < output for every model, and writes ONLY when the
whole shape validates — a changed/partial page can never install a wrong price.

The table must also be HOT: a new mtime on any source is picked up by the next
`price_for()`, with no restart. And a price change is never retroactive: the
ledger stores the USD of each call when it happens.

Deterministic: a file:// fixture, no network, no model.
Run: python3 tests/acceptance/0d3e70b42378_prices_refresh.py
"""
import os
import sys
import tempfile
from pathlib import Path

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

TMP = tempfile.mkdtemp(prefix="sf-v527-")
YAML = os.path.join(TMP, "prices.yaml")
os.environ["LONGRUN_PRICES_YAML"] = YAML
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "cache.json")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
os.environ.pop("LONGRUN_PRICES", None)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import costs as C  # noqa: E402

# A missing implementation must FAIL the checks, not crash the file: this is the
# pre-fix state (RED) and it still has to report a count.
_refresh = getattr(C, "refresh_deepseek_prices",
                   lambda **kw: {"ok": False,
                                 "error": "refresh_deepseek_prices not implemented"})

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def page(models, peak_rows, header="MODEL"):
    """A minimal copy of the official table's shape (rowspans included)."""
    html = '<table><tr><td colspan="3">%s</td>' % header
    html += "".join("<td>%s<sup>(1)</sup></td>" % m for m in models) + "</tr>"
    for label, vals in peak_rows:
        html += ('<tr><td rowspan="6">PRICING</td><td rowspan="2">%s</td>'
                 "<td>OFF-PEAK</td>%s</tr>" % (label, "".join(
                     "<td>$%g</td>" % (float(v) / 2) for v in vals)))
        html += "<tr><td>PEAK</td>%s</tr>" % "".join("<td>$%s</td>" % v for v in vals)
    return html + "</table>"


CACHE_HIT = "1M INPUT TOKENS<br>(CACHE HIT)"
CACHE_MISS = "1M INPUT TOKENS<br>(CACHE MISS)"
OUTPUT = "1M OUTPUT TOKENS"

# An entry the official page does NOT list must survive a refresh.
write(YAML, "legacy/keep-me:\n  in: 9\n  out: 18\n")
check("A1 the fixture YAML is loaded", C.price_for("legacy/keep-me") == (9.0, 18.0),
      str(C.price_for("legacy/keep-me")))

fixture = write(os.path.join(TMP, "pricing.html"),
                page(["deepseek-flash", "deepseek-v4-pro"],
                     [(CACHE_HIT, ["0.006", "0.044"]),
                      (CACHE_MISS, ["0.3", "1.32"]),
                      (OUTPUT, ["1.2", "3.96"])]))
res = _refresh(url=Path(fixture).as_uri())
check("A2 the official table refreshes", bool(res.get("ok")), str(res))
check("A2b refresh reports actual vendor models, not provider-scoped aliases",
      res.get("models") == ["deepseek-flash", "deepseek-v4-pro"], str(res.get("models")))
check("A3 the parsed model is priced at its PEAK rates",
      C.price_for("deepseek-flash") == (0.3, 1.2), str(C.price_for("deepseek-flash")))
check("A4 the cache-hit rate is carried too",
      (C.rates_for("deepseek-flash") or {}).get("cache_read") == 0.006,
      str(C.rates_for("deepseek-flash")))
check("A5 only DeepSeek's still-accepted V4 Flash aliases use the Flash rate",
      C.price_for("deepseek:deepseek-v4-flash") == (0.3, 1.2)
      and C.price_for("deepseek:deepseek-v4-flash-vision-exp") == (0.3, 1.2)
      and C.rates_for("deepseek:deepseek-reasoner") is None
      and C.rates_for("deepseek:deepseek-chat") is None,
      str((C.price_for("deepseek:deepseek-v4-flash"),
       C.price_for("deepseek:deepseek-v4-flash-vision-exp"),
       C.rates_for("deepseek:deepseek-reasoner"),
       C.rates_for("deepseek:deepseek-chat"))))
with open(os.path.join(REPO, "config", "providers.yaml"), encoding="utf-8") as _f:
    _providers_yaml = _f.read()
_deepseek_cfg = _providers_yaml.split("  - id: deepseek\n", 1)[1].split(
    "\n  - id: openai", 1)[0]
# Round 77 (2026-11-18) added `deepseek-chat` DELIBERATELY: it is the standard
# chat-completion id, verified live on this key, and `deepseek-flash` spends its
# whole budget reasoning (measured). The retired id is `deepseek-reasoner`; the
# subject is "no RETIRED id", not "no second current id".
check("A5b shipped DeepSeek provider offers current models, not retired IDs",
      "{id: deepseek-flash" in _deepseek_cfg
      and "{id: deepseek-v4-pro" in _deepseek_cfg
      and "{id: deepseek-chat" in _deepseek_cfg
      and "deepseek-reasoner" not in _deepseek_cfg, "")
with open(os.path.join(REPO, "config", "routing.yaml"), encoding="utf-8") as _f:
    _routing_yaml = _f.read()
check("A5c shipped architect fallback uses active DeepSeek Flash",
      "- deepseek:deepseek-flash" in _routing_yaml
      and "- deepseek:deepseek-reasoner" not in _routing_yaml, "")
with open(os.path.join(REPO, "src", "longrun", "agent", "architect.py"),
          encoding="utf-8") as _f:
    _lra_source = _f.read()
_preferred = _lra_source.split("PREFERRED_CHEAP_MODELS = (", 1)[1].split(")", 1)[0]
with open(os.path.join(REPO, "src", "longrun", "model", "prompt.py"),
          encoding="utf-8") as _f:
    _prompt_source = _f.read()
# 2026-12-20 (operator routing order, evo/arch-loop-fix): the preference list
# follows the LIVE routing (the Ember family). "Avoid retired" now also means
# avoid UNREACHABLE and UNROUTED: `deepseek:` direct is network-unreachable
# from the DGX and glm is out of every chain, so neither may be offered to a
# delegate — the two deepseek inclusions below were the previous roster.
check("A5d architect preference and prompt avoid retired models",
      "openrouter:meta/muse-ember-1.1" in _preferred
      and "openrouter:meta/muse-ember" in _preferred
      and "deepseek:" not in _preferred
      and "glm" not in _preferred
      and "deepseek-reasoner" not in _preferred
      and "deepseek-chat" not in _preferred
      and "lra.PREFERRED_CHEAP_MODELS[:4]" in _prompt_source
      and "openrouter:deepseek/deepseek-reasoner" not in _prompt_source, "")
check("A6 an entry the page does not list is preserved",
      C.price_for("legacy/keep-me") == (9.0, 18.0), str(C.price_for("legacy/keep-me")))

# --- hot reload: edit the file, no restart, no explicit cache reset ----------
before = open(YAML, encoding="utf-8").read()
after = before.replace("deepseek-flash:\n  in: 0.3\n  out: 1.2",
                       "deepseek-flash:\n  in: 0.7\n  out: 1.4")
check("B1 the hot-reload fixture actually changed the file", after != before)
write(YAML, after)
check("B2 a new file mtime is picked up by the NEXT lookup",
      C.price_for("deepseek-flash") == (0.7, 1.4), str(C.price_for("deepseek-flash")))

# --- a changed price is NOT retroactive -------------------------------------
rec_old = C.record("led", "deepseek-flash", {"prompt_tokens": 1000000,
                                            "completion_tokens": 0})
check("C1 a call is priced with the table in force at that moment",
      bool(rec_old) and rec_old.get("usd") is not None
      and abs(rec_old["usd"] - 0.7) < 1e-9, str(rec_old))
fixture2 = write(os.path.join(TMP, "pricing2.html"),
                 page(["deepseek-flash"],
                      [(CACHE_HIT, ["0.006"]), (CACHE_MISS, ["0.6"]),
                       (OUTPUT, ["2.4"])]))
res2 = _refresh(url=Path(fixture2).as_uri())
check("C2 a later refresh installs the new price", bool(res2.get("ok"))
      and C.price_for("deepseek-flash") == (0.6, 2.4), str(C.price_for("deepseek-flash")))
rec_new = C.record("led", "deepseek-flash", {"prompt_tokens": 1000000,
                                            "completion_tokens": 0})
check("C3 a NEW call uses the new price",
      bool(rec_new) and rec_new.get("usd") is not None
      and abs(rec_new["usd"] - 0.6) < 1e-9, str(rec_new))
_recent = C.summary("led")["recent"]
_stored_old = [r for r in _recent if r.get("usd") is not None and abs(r["usd"] - 0.7) < 1e-9]
check("C4 the previous call keeps the price it was charged at",
      len(_stored_old) == 1, str([r.get("usd") for r in _recent]))

# --- the procedure refuses to write anything it cannot validate -------------
good = open(YAML, encoding="utf-8").read()
bad_pages = [
    ("only two PEAK rows", page(["deepseek-flash"],
                                [(CACHE_HIT, ["0.006"]), (CACHE_MISS, ["0.3"])])),
    ("cache-hit above cache-miss", page(["deepseek-flash"],
                                        [(CACHE_HIT, ["9"]), (CACHE_MISS, ["0.3"]),
                                         (OUTPUT, ["1.2"])])),
    ("no model header", page([], [], header="PRICES")),
]
for label, html in bad_pages:
    p = write(os.path.join(TMP, "bad.html"), html)
    r = _refresh(url=Path(p).as_uri())
    check("D1 %s -> error, never a raise" % label,
          r.get("ok") is False and bool(r.get("error")), str(r))
    check("D2 %s -> the YAML is untouched" % label,
          open(YAML, encoding="utf-8").read() == good)

r_net = _refresh(url="http://127.0.0.1:1/pricing", timeout=2)
check("E1 an unreachable source returns an error, never raises",
      r_net.get("ok") is False and "error" in r_net, str(r_net))

# --- the Cost panel exposes the action --------------------------------------
ui = _read_spa(REPO)
check("F1 the Cost panel has a refresh-prices button",
      'id="costRefresh"' in ui and "refresh prices" in ui)
check("F2 the handler reports BOTH sources (no vague 'done')",
      "r.openrouter" in ui and "r.deepseek" in ui and "/api/costs/refresh" in ui)
with open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8") as f:
    api = f.read()
check("F3 the route runs the deterministic two-source refresh",
      "costs.refresh_prices()" in api)

# --- G: Ponytail refactor contracts (fswrite, keys.read_secret, promoted cost/grep) ---
from longrun.util import fswrite  # noqa: E402
from longrun.model import keys as _keys  # noqa: E402
from longrun.tools.promoted import cost as _mtx_cost, grep as _mtx_grep  # noqa: E402

_txt_file = os.path.join(TMP, "atomic.txt")
fswrite.write_text(_txt_file, "hello atomic")
check("G1 fswrite.write_text writes atomically and leaves no .tmp behind",
      open(_txt_file, encoding="utf-8").read() == "hello atomic"
      and not [n for n in os.listdir(TMP) if n.endswith(".tmp")])
check("G2 fswrite.safe_id and path_under work on edge cases",
      fswrite.safe_id("../bad/id", "fb") == ".._bad_id"
      and fswrite.path_under(_txt_file, TMP)
      and not fswrite.path_under(REPO, TMP))

os.environ["LONGRUN_TEST_SECRET_XYZ"] = "sec-val-123"
check("G3 keys.read_secret resolves environment secrets",
      _keys.read_secret("LONGRUN_TEST_SECRET_XYZ") == "sec-val-123")

_c_res = _mtx_cost.execute({"session": "led"}, subtool="status")
check("G4 Matrix cost.status returns real ledger aggregates",
      bool(_c_res.get("ok")) and _c_res.get("calls") == 2
      and abs(_c_res.get("total_usd", 0) - 1.3) < 1e-6, str(_c_res))

_g_res = _mtx_grep.execute({"pattern": "hello atomic", "path": TMP, "workspace": TMP}, subtool="search")
check("G5 Matrix grep.search finds regex matches in workspace files",
      bool(_g_res.get("ok")) and _g_res.get("count") == 1
      and _g_res["matches"][0]["line"] == 1, str(_g_res))

print("---")
ok = sum(results)
print("0d3e70b42378: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
