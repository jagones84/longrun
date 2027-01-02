#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (job lookup never misses on id shape; subjob is its own row.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""670b74bf0bd6 — job lookup never misses on id shape; subjob is its own row.

b45a709c376e's bridge stripped the J before lookup while the registry is keyed "JN",
so a plan chip read "job not found" for a job the deck showed fine. And a
subjob chip led to the parent instead of its own row (J17 vs J17.4 are
different entities). Locks: backend _norm_jid, full ids on chips,
parent+subjob split in _showJobDetail, deck focusJob rings the exact row.
Deterministic, no network, no model.
"""
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-v610-")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(_tmp, "jobs.json")

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)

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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.orchestrate import jobs as J  # noqa: E402

check("T1 _norm_jid keeps full ids", J._norm_jid("J17") == "J17"
      and J._norm_jid("J17.4") == "J17.4", "full")
check("T2 _norm_jid repairs bare/lowercase ids",
      J._norm_jid("17") == "J17" and J._norm_jid("j17") == "J17"
      and J._norm_jid("17.4") == "J17.4", "repaired")

made = J.JOBS.create("670b74bf0bd6 probe job", coordinator="A1", agents=["A1"])
assert made.get("ok"), made
jid = made["job"]["id"]
bare = jid[1:] if jid.startswith("J") else jid
check("T3 backend get() hits on bare digits too",
      (J.JOBS.get(jid) or {}).get("id") == jid
      and (J.JOBS.get(bare) or {}).get("id") == jid, jid)
check("T4 backend detail() hits on bare digits too",
      (J.JOBS.detail(bare) or {}).get("id") == jid, jid)

HTML = _read_spa(REPO)
check("T5 chips carry FULL store ids (the stripped-id bug is gone)",
      # v906 moved both chips into ONE `_nodeIds` builder, so the id is normalised by
      # `_fullJ` at the single place the chip is drawn — same contract, one writer.
      'data-job="${_attr(_fullJ(id))}"' in HTML
      and "chip(_nodeJob(n), " in HTML and "chip(_nodeSub(n), " in HTML
      and 'replace(/^J/i, ""))" style=' not in HTML, "data-job")
check("T6 _showJobDetail splits parent/subjob and renders the subjob row",
      "const parent = dot < 0 ? full : full.slice(0, dot)" in HTML
      and "subjob ${esc(sub)}</b>" in HTML
      and '_showJobInControl(sub || parent)' in HTML, "split")
check("T7 bridge posts the FULL id (deck keys are full ids)",
      "id: full }, " in HTML or 'id: full }' in HTML, "postMessage")

ORBIT = _read_deck(REPO)
check("T8 deck focusJob expands the parent for dotted ids",
      'const parent = dot < 0 ? full : full.slice(0, dot)' in ORBIT, "parent")
check("T9 deck rings the exact subjob row, job row as fallback",
      '.runrow[data-sub="' in ORBIT and '.runrow.focusring' in ORBIT, "ring")
check("T10 deck never steals a showing-Jobs layout for the handover",
      'isPanelVisible("jobs")' in ORBIT, "layout guard")

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
