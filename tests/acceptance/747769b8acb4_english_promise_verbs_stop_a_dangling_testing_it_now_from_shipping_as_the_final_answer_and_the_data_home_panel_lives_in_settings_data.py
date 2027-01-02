#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (english promise verbs stop a dangling Testing it now from shipping as the final answer, and the) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""747769b8acb4 — english promise verbs stop a dangling Testing it now from shipping as the final answer, and the data home panel lives in Settings Data

WHY: operator, 2026-12-13 (telegram screenshot): "il verifier dice di
continuare ma la chat si blocca no ce il segno di RUN nella sessione e anche
se ce un thought dopo". Measured on the live store: the verifier bounced the
turn 8 times; the model answered the last bounce with "Testing it now." and
the turn SHIPPED the promise as its final answer (`chat.done error=false`)
— the promise guard never fired because `_PROMISE_VERBS` had the Italian
"testo" but no English "testing", and the verifier footer still read
"incomplete (verifier)" while the chat showed a dangling thought. The same
round: "deve essere in settings -> data il pannello e deve essere fatto bene
come gli altri" — the Data home panel now lives in its own Settings > Data
category instead of buried under Info.

Static pins + a live self-check: no browser, server or network.
Run: python3 tests/acceptance/747769b8acb4_english_promise_verbs_stop_a_dangling_testing_it_now_from_shipping_as_the_final_answer_and_the_data_home_panel_lives_in_settings_data.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))


def _read_spa(_root):
    with io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


spa = _read_spa(REPO)
from longrun.agent.agent import _looks_like_promise  # noqa: E402

# (a) the exact live case plus its neighbours: gerunds are promises,
# past tense and deliveries are not.
check("A1 the live telegram ending is now a promise",
      _looks_like_promise("The verifier is right — I identified the worktree "
                          "route and never tested it. Testing it now.") is True)
check("A2 english gerunds are promises",
      all(_looks_like_promise(s) for s in (
          "Testing it now.", "Trying the worktree route now.",
          "Writing the fixes.", "Working on it.", "Let me try it.")))
check("A3 deliveries and past tense stay results",
      not any(_looks_like_promise(s) for s in (
          "I tested the route: 3/3 pass.",
          "Done: fixed in matrix.py and the tests pass 14/14.",
          "Ho corretto il file e i test passano: 14/14.",
          "**DONE — the worktree route is tested: 3/3 pass.**")))

# (b) the panel shelf: own category, same card, same ids, menu entry.
check("B1 the Data home card sits in its own Settings > Data category",
      'data-cat="data"' in spa and 'id="homeCard"' in spa
      and 'id="homeSummary"' in spa and 'id="backupPath"' in spa
      and 'id="homePath"' in spa
      and spa.index('data-cat="data"') < spa.index('id="homeCard"')
      and spa.index('data-cat="keys"') > spa.index('id="homeCard"'))
check("B2 the category is registered after Info in the menu",
      # 2026-12-13: renamed Data & Backup and moved to the front (right after
      # Diagnostics) — the registration property is unchanged.
      '["data", "Data & Backup"]' in spa
      and spa.index('["data", "Data & Backup"]') < spa.index('["info", ')
      and spa.index('id="homeCard"') > spa.index('data-cat="info"'))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
