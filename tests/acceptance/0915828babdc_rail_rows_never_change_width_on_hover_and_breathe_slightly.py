#!/usr/bin/env python3
"""0915828babdc — rail rows never change width on hover and breathe slightly

WHY: moving the mouse down the sessions rail made rows jump/vibrate — the
.jid pill flipped display:none -> inline-block on :hover, so the hovered row
grew and reflowed under the cursor. Rows were also packed edge-to-edge
(padding 0, margin 0, line-height 1.15).

Locked here:
  * V1 .sess .jid reserves its slot (visibility:hidden, never display:none)
    so the row keeps its width whether or not the pill is shown;
  * V2 :hover/:focus-within only flips visibility -> visible (no display flip);
  * S1 rows breathe slightly: padding-block >= 1px, margin-bottom >= 1px,
    line-height >= 1.25, min-height >= 18px — still compact, not edge-to-edge;
  * S2 team groups keep a small separation (margin 4px 0 6px).

Run: python3 tests/acceptance/0915828babdc_rail_rows_never_change_width_on_hover_and_breathe_slightly.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with io.open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8") as f:
    css = f.read()
css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

m_jid = re.search(r"\.sess\s+\.jid\s*\{([^}]*)\}", css)
check("V1 jid rule exists", bool(m_jid))
jid_body = m_jid.group(1) if m_jid else ""
check("V1 jid reserves slot via visibility:hidden",
      "visibility" in jid_body and "hidden" in jid_body, jid_body[:160])
check("V1 jid never uses display:none",
      "display: none" not in jid_body and "display:none" not in jid_body,
      jid_body[:160])

m_hov = re.search(
    r"\.sess:hover\s+\.jid\s*,\s*\.sess:focus-within\s+\.jid\s*\{([^}]*)\}",
    css)
check("V2 hover rule exists", bool(m_hov))
hov_body = m_hov.group(1) if m_hov else ""
check("V2 hover only flips visibility (no display change)",
      "visible" in hov_body and "display" not in hov_body.replace("display: inline-block", ""),
      hov_body[:160])

m_sess = re.search(r"\.sess\s*\{([^}]*)\}", css)
check("S1 sess rule exists", bool(m_sess))
sess_body = m_sess.group(1) if m_sess else ""
check("S1 rows breathe: padding-block >= 1px",
      re.search(r"padding:\s*1px", sess_body) is not None, sess_body[:160])
check("S1 rows breathe: margin-bottom >= 1px",
      re.search(r"margin-bottom:\s*1px", sess_body) is not None, sess_body[:160])
m_lh = re.search(r"line-height:\s*([\d.]+)", sess_body)
check("S1 rows breathe: line-height >= 1.25",
      bool(m_lh) and float(m_lh.group(1)) >= 1.25,
      sess_body[:160])
m_mh = re.search(r"min-height:\s*(\d+)px", sess_body)
check("S1 rows breathe: min-height >= 18px",
      bool(m_mh) and int(m_mh.group(1)) >= 18, sess_body[:160])

m_grp = re.search(r"\.sgroup\s*\{([^}]*)\}", css)
check("S2 sgroup rule exists", bool(m_grp))
grp_body = m_grp.group(1) if m_grp else ""
check("S2 groups keep separation (margin 4px 0 6px)",
      "4px 0 6px" in grp_body, grp_body[:120])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
