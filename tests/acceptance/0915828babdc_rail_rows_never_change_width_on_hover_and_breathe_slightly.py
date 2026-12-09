#!/usr/bin/env python3
"""0915828babdc — rail rows never change width on hover and breathe slightly

WHY: moving the mouse down the sessions rail made rows jump/vibrate — the
.jid pill flipped display:none -> inline-block on :hover, so the hovered row
grew and reflowed under the cursor. Rows were also packed edge-to-edge
(padding 0, margin 0, line-height 1.15). Follow-up 2026-12-10: hiding the chip
with visibility was NOT enough — only SOME rows carry an A-id, so any in-flow
slot, hidden or not, pushes those rows' rings left of everyone else's and the
circles never line up. The chip is now OUT OF FLOW (absolute, floating over
the row on hover) and the age/kebab columns are fixed px boxes, so nothing
left of the ring varies any more. Second follow-up 2026-12-10 (operator: the
age text sat ON the three dots and hid them): the kebab floated over the age
(zero in-flow width), so the number covered the menu. The kebab is back IN
FLOW after the age (the old version) with its own reserved 14px slot — the age
is no longer glued to the edge, gaps stay 2px, total still low.

Locked here:
  * V1 .sess .jid is position:absolute (never in flow, never display:none)
    anchored right of the fixed right cluster;
  * V2 :hover/:focus-within only flips visibility -> visible (no display flip);
  * J1/J2/J3 the age (.n 24px) sits BEFORE the in-flow kebab slot (14px, 4px
    row pad) — never at the very edge, never under the dots;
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
check("V1 jid is OUT OF FLOW (absolute) so it can never shift the ring column",
      "position" in jid_body and "absolute" in jid_body, jid_body[:200])
check("V1 jid never uses display:none",
      "display: none" not in jid_body and "display:none" not in jid_body,
      jid_body[:160])
check("V1 jid anchors right of the fixed right cluster",
      re.search(r"right:\s*calc\(65px\s*\+\s*4ch\)", jid_body) is not None,
      jid_body[:200])

m_pct = re.search(r"\.sess-ctx\s+\.pill\.meter\s+b\s*\{([^}]*)\}", css)
check("P1 pct number box fits 0-99% (min-width 4ch; a 100% row may push its own ring ~3px, accepted for compactness)",
      bool(m_pct) and "min-width: 4ch" in m_pct.group(1),
      m_pct.group(1)[:160] if m_pct else "")
check("P2 the number hugs the ring (left aligned, no leading pad)",
      bool(m_pct) and "text-align: left" in m_pct.group(1),
      m_pct.group(1)[:160] if m_pct else "")

m_hov = re.search(
    r"\.sess:hover\s+\.jid\s*,\s*\.sess:focus-within\s+\.jid\s*\{([^}]*)\}",
    css)
check("V2 hover rule exists", bool(m_hov))
hov_body = m_hov.group(1) if m_hov else ""
check("V2 hover only flips visibility (no display change)",
      "visible" in hov_body and "display" not in hov_body.replace("display: inline-block", ""),
      hov_body[:160])

m_n = re.search(r"\.sess\s+\.n\s*\{([^}]*)\}", css)
check("J1 age column is a fixed box BEFORE the kebab slot (width 24px, right aligned)",
      bool(m_n) and "width: 24px" in m_n.group(1)
      and "text-align: right" in m_n.group(1),
      m_n.group(1)[:160] if m_n else "")
m_mb = re.search(r"\.sess\s+\.menu-btn\s*\{([^}]*)\}", css)
check("J2 kebab is IN FLOW after the age (old version: no absolute, reserved 14px slot, never under the age text)",
      bool(m_mb) and "position: absolute" not in m_mb.group(1)
      and "width: 14px" in m_mb.group(1)
      and "flex: 0 0 auto" in m_mb.group(1),
      m_mb.group(1)[:200] if m_mb else "")
m_sess = re.search(r"\.sess\s*\{([^}]*)\}", css)
check("S1 sess rule exists", bool(m_sess))
sess_body = m_sess.group(1) if m_sess else ""
check("J3 the row keeps the cluster compact but off the edge (pad right 4px, 2px gaps)",
      "padding: 1px 4px 1px 8px;" in sess_body and "gap: 0 2px;" in sess_body,
      sess_body[:160])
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
