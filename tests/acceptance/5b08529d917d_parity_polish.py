#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (five parity fixes: the shortcut, the issue door, the approvals chip,) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5b08529d917d — five parity fixes: the shortcut, the issue door, the approvals chip,
the second door to the Marketplace, and the Recommended row.

  A  Ctrl/⌘+, opens Settings (the IDE shortcut)
  B  Settings ▸ Info opens the bug-report template that ships in the repo
  C  the approval MODE is reported once from the live policy — clicking the chip lands
     on the control that sets it (2026-11-21: Settings ▸ Tools & approvals ▸ Approval
     mode, scrolled + flashed)
  D  the Marketplace is reachable from Settings too, as a PAGE
  E  `featured` items render under "Recommended", not a second vocabulary
"""
import os
import sys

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
JS = open(os.path.join(REPO, "webui", "assets", "market.js"), encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ── A: the shortcut ────────────────────────────────────────────────────────
check("A1 Ctrl/⌘+, opens Settings",
      'if ((e.metaKey || e.ctrlKey) && e.key === ",") { e.preventDefault(); toggleSettings(); }' in UI)
check("A2 it does not swallow the browser's own zoom shortcuts",
      'e.key === ","' in UI and "e.preventDefault(); toggleSettings();" in UI)

# ── B: the issue door ──────────────────────────────────────────────────────
check("B1 the Info panel offers the template",
      'data-call="openIssueTemplate"' in UI and "open bug_report.md" in UI)
check("B2 the template really ships in the repository",
      os.path.isfile(os.path.join(REPO, ".github", "ISSUE_TEMPLATE", "bug_report.md")))
check("B3 the door opens the file, and never invents a copy",
      "openFile(\".github/ISSUE_TEMPLATE/bug_report.md\")" in UI)
check("B4 a failure tells the operator where the file is",
      "open .github/ISSUE_TEMPLATE/bug_report.md from the editor" in UI)

# ── C: the approvals chip ──────────────────────────────────────────────────
check("C1 the chip sits beside the sandbox pill and is hidden until known",
      'id="apprPill"' in UI and 'id="apprPill" hidden' in UI)
check("C2 it reports the LIVE policy mode",
      '_paintApprPill(el, String((r && r.policy && r.policy.mode) || "normal"));' in UI)
check("C3 it is fetched once per page, not on every status poll",
      "if (!loadApprPill._done) { loadApprPill._done = true; loadApprPill(); }" in UI)
check("C4 clicking it lands on Settings ▸ Tools & approvals ▸ Approval mode (2026-11-21)",
      # Operator: "approvals shall open the settings → Tools & approvals menu, focused on
      # the specific approval part, scrolled to". The chip reports the MODE, so clicking it
      # lands on the control that SETS it (Settings ▸ Tools & approvals ▸ Approval mode,
      # id apModeRow, scrolled + flashed) — NOT the Permissions page (a different fact that
      # never sets the mode) and NOT the pending-decisions inbox (the rail's #apprBtn).
      'id="apprPill" hidden data-call="openApprovalSettings"' in UI
      and "function openApprovalSettings()" in UI
      and 'id="apModeRow"' in UI
      and 'row.scrollIntoView({ block: "center" })' in UI
      and 'openSettings("tools")' in UI)
check("C5 the chip never writes the mode itself",
      "apprPill" in UI and not any(
          frag in UI.split('id="apprPill"')[1].split("</button>")[0]
          for frag in ("api(\"POST\"", "api(\"PATCH\"", "api(\"PUT\"")))
check("C6 a dangerous mode is visually distinct",
      'const full = mode === "full";' in UI
      and 'el.className = "pill sbox" + (full ? " warn" : " ok");' in UI)
check("C7 an approval row NAMES its session and jumps to it",
      # 2026-11-21: "the specific session where approval is placed" — the decision is
      # bound to the session that is waiting on it, so the row says which one and opens it.
      'open this session — where this approval is waiting' in UI
      and "selectSession({ id: _asid," in UI)

# ── D: the second door ─────────────────────────────────────────────────────
check("D1 Settings carries a Marketplace row",
      '["market", "Marketplace"]' in UI)
check("D2 the row opens the PAGE, not an empty panel",
      'if (name === "market") { closeSettings(); showMarket(); return; }' in UI)
check("D3 the row is declared in the one navigation list",
      UI.index('["market", "Marketplace"]') > UI.index("const SETTINGS_CATS = ["))

# ── E: one vocabulary ──────────────────────────────────────────────────────
# 0576c4b4c664: Recommended is now a collapsible section like the four kinds (same helper),
# so the pin moved from a bare div to the shared disclosure builder.
check("D4 `featured` renders as Recommended",
      'sectionHtml("recommended", "Recommended"' in JS)
check("E1 no second word for the same row", 'mkt-sect">Featured<' not in JS)

print("\n---\nv1023: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
