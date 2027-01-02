#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Resizing the side panels: mouse AND touch, columns AND drawers (JAG-368).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""967cf40eaef4 — Resizing the side panels: mouse AND touch, columns AND drawers (JAG-368).

Locked here:
  * the border grip runs on POINTER events, so a FINGER works, not just a mouse
    (before this a phone could not resize a panel at all);
  * the grip has `touch-action:none` and out-stacks the circular collapse handle —
    the handle is centred ON the border and its mousedown called stopPropagation,
    so pressing the border at its centre was swallowed by the handle and the border
    never moved (it toggled the panel instead);
  * a panel that is a fixed DRAWER (narrow layout) is resized through a CSS var, with
    a grip glued to its inner edge (positionDrawerResizers);
  * panel clamps account for the open editor dock and in-flow tools bar, and opening
    or closing the dock re-fits the panels (editor.js _notifyLayout -> _settleHandles);
  * the dock itself can never grow so wide that it shoves the inspector off the right
    edge (JAG-369): only the collapse arrows may hide a panel, a resize must not;
  * and it can never COLLAPSE to a sliver either: a stored width below MIN_DOCK_W (or
    a NaN) is repaired and written back on read (JAG-510), so the docked editor can
    never again be laid out but invisible.
Deterministic, no browser. Run: python3 tests/acceptance/967cf40eaef4_panel_resize.py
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

HTML = _read_spa(REPO)
with open(os.path.join(REPO, "webui", "assets", "editor.js"), encoding="utf-8") as f:
    EDITOR = f.read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- A: the grip is pointer-driven (mouse + touch + pen) ----------------------
check("A1 the border grip runs on POINTER events (mouse + finger + pen)",
      'handle.addEventListener("pointerdown", e => {' in HTML
      and 'document.addEventListener("pointermove", move);' in HTML
      and 'document.addEventListener("pointerup", up);' in HTML
      and 'document.addEventListener("pointercancel", up);' in HTML, "")
check("A2 the grip turns off browser touch scrolling on itself",
      'position: relative; z-index: 31; touch-action: none;' in HTML, "")
check("A3 the removable edge arrows are gone, so the grip owns its border",
      ".edge-handle { position: fixed; top: 50%; z-index: 30;" not in HTML
      and "body.collapsed-left #resize-left, body.collapsed-right #resize-right { display: none; }" in HTML, "")
check("A4 the press is captured so a fast drag off the 5px border still tracks",
      'handle.setPointerCapture(e.pointerId)' in HTML, "")

# --- B: a fixed DRAWER is resizable too ---------------------------------------
check("B1 a fixed DRAWER is resized through a CSS var (own width, not the column's)",
      "function _drawerVar(key)" in HTML and '"--drawer-w-left"' in HTML
      and '"--drawer-w-right"' in HTML
      and 'document.documentElement.style.setProperty(_drawerVar(key), w + "px")' in HTML, "")
check("B2 a drawer grip is glued to the drawer's inner edge (centred on the border)",
      "function positionDrawerResizers()" in HTML
      and 'const edge = (s.side === "left") ? r.right : r.left;' in HTML
      and 's.el.style.left = Math.round(edge - half) + "px";' in HTML, "")
check("B3 each drawer carries a resizable width + a shown grip",
      # 2026-11-01: same 44 -> 52 correction as F2 below — the drawer hangs from the
      # 52px topbar, not from a 44px one that no longer exists.
      'right: 46px; top: 52px;' in HTML
      and 'width: min(var(--drawer-w-right, 300px), calc(100vw - 46px)) !important' in HTML
      and 'body.show-right #toolsBar:not([hidden]) { display: flex; position: fixed; right: 0;' in HTML
      and 'body.show-right #resize-right { display: block !important; position: fixed;' in HTML
      and 'width: calc(100vw / var(--zoom, 1)) !important' in HTML
      and 'body.show-left #resize-left { display: block !important; position: fixed;' in HTML, "")
check("B4 a drawer resize is persisted on its own key",
      'localStorage.setItem(key + "_d", String(Math.round(w)));' in HTML
      and 'localStorage.getItem(key + "_d")' in HTML, "")
check("B5 a fixed drawer is not treated as a layout column by the fit maths",
      'getComputedStyle(el).position !== "fixed"' in HTML, "")

# --- C: the editor dock is part of the row budget -----------------------------
check("C1 the panel clamp accounts for the open editor dock",
      "function _dockRoomW(z)" in HTML
      and "avail - ow - CHAT_MIN_W - _dockRoomW(z) - _toolsRoomW(z)" in HTML
      and "over = (lw + rw) - (avail - CHAT_MIN_W - _dockRoomW(z) - _toolsRoomW(z))" in HTML, "")
check("C2 opening/closing the dock re-fits the panels",
      "function _notifyLayout()" in EDITOR and "window._settleHandles" in EDITOR
      and EDITOR.count("_notifyLayout();") == 4, "")

# --- D: the dock can NEVER shove the inspector off-screen (JAG-369) ------------
# The dock is `flex: 0 0 auto`, so the flex algorithm never shrinks it. Dragging its
# left edge wider than the room the two panels + the chat floor leave over-constrains
# the row: it overflows to the RIGHT and #rail is pushed out of the viewport (clipped),
# looking like the inspector vanished. Only the collapse arrows may hide a panel.
check("D1 the app caps the dock by the room the panels + chat floor leave",
      "function _dockMaxW()" in HTML
      and "avail - side - CHAT_MIN_W - _toolsRoomW(z)" in HTML
      and "window._dockMaxW = _dockMaxW;" in HTML, "")
check("D2 the dock drag is bounded by that cap (not only the viewport)",
      "function _dockMaxW()" in EDITOR
      and "dockCap = Math.min(_vw() - 120, _dockMaxW());" in EDITOR
      and "Math.max(MIN_DOCK_W, Math.min(dockCap," in EDITOR, "")
check("D3 releasing the dock resize re-fits the panels (pointerup: mouse + touch)",
      "const _dockUp = () => {" in EDITOR
      and 'state.resizeEl.addEventListener("pointerup", _dockUp);' in EDITOR
      and "_notifyLayout();" in EDITOR, "")
check("D4 a restored dock width is normalised then clamped on every responsive pass",
      "function _dockWidth()" in EDITOR
      and "d.style.width = _dockWidth() + " in EDITOR
      and "Math.max(MIN_DOCK_W, Math.min(sane, _dockMaxW()))" in EDITOR, "")
check("D5 the fit maths also caps an already-too-wide dock (self-heal on resize/zoom)",
      "dk.getBoundingClientRect().width / z > cap + 0.5" in HTML
      and "dk.style.width = Math.round(cap)" in HTML, "")
# JAG-3xx: both dock grips must work by TOUCH (a finger never fires mousedown), and the
# mobile overlay must stop above the composer + tab bar so those buttons stay tappable.
check("D6 both editor grips are touch-capable (pointer events + touch-action:none)",
      "touch-action:none" in EDITOR
      and 'addEventListener("pointerdown"' in EDITOR
      and "setPointerCapture" in EDITOR, "")
check("D7 the mobile overlay stays clear of the chat composer + tab bar",
      "function _bottomChromeH()" in EDITOR
      and "d.style.bottom = _bottomChromeH() + " in EDITOR, "")
# JAG-510: a saved width of 0 / a tiny number / NaN (an old drag, a stale value, a
# corrupt store) made the DOCKED editor a ~30px sliver: `hidden:false`, laid out, and
# the operator saw nothing — "the editor does not open anymore". The stored value must
# be REPAIRED on read and written back, not merely clamped at render time, so a broken
# session can only ever be broken once.
check("D8 a sliver / NaN saved dock width is self-healed AND written back on read",
      "const MIN_DOCK_W = 260;" in EDITOR
      and "const DEFAULT_DOCK_W = 420;" in EDITOR
      and "Number.isFinite(raw) && raw >= MIN_DOCK_W" in EDITOR
      and "localStorage.setItem(LS_W, String(sane))" in EDITOR, "")
check("D9 the floating editor is clamped so its title bar (and tabs) stay reachable",
      "function _clampFloat()" in EDITOR
      and "d.style.left = left + \"px\"; d.style.top = top + \"px\";" in EDITOR
      and "vh - Math.min(r.height, 120)" in EDITOR, "")

# --- E: the mobile bottom tab bar drives the REAL drawers (JAG-381) ------------
# Tapping a tab used to add `#aside.open` + `#backdrop.show`: the screen just dimmed
# while the drawer stayed `display:none` (mobile base) and its resize grip never
# appeared. The tab bar must drive the same classes the panel handles do.
check("E1 a tab opens the real drawer via body.show-left / body.show-right",
      "function _closeDrawers()" in HTML
      and 'document.body.classList.add(t.side === "left" ? "show-left" : "show-right");' in HTML
      and 'document.body.classList.remove("show-left", "show-right");' in HTML, "")
check("E2 the tab bar maps sessions->left, tasks/context/feed->right inspector",
      "const _MOBILE_TABS = {" in HTML
      and 'sessions: { side: "left" }' in HTML
      and '{ side: "right", insp: "plan" }' in HTML
      and '{ side: "right", insp: "context" }' in HTML
      and '{ side: "right", insp: "feed" }' in HTML, "")
check("E3 the legacy `#aside.open` mechanism is gone",
      '$("aside").classList.add("open")' not in HTML, "")
check("E4 the tab bar sits above the dimmer (and the open drawers) so a tab stays tappable",
      "position: relative; z-index: 18;" in HTML, "")
check("E5 the mobile drawer grips are finger-sized (16px)",
      'body.show-left #resize-left { display: block !important; position: fixed;' in HTML
      and HTML.count("width: 16px; z-index: 16;") >= 2, "")
check("E6 an open drawer ends ABOVE the tab bar (bottom-chrome clearance)",
      '"--sf-bottombar"' in HTML
      and "bottom: var(--sf-bottombar, 0px)" in HTML
      and HTML.count("var(--sf-bottombar, 0px)") >= 4, "")
# JAG-391: tapping a tab must LAND on its section, not merely open the drawer at the
# top. The rail is `display:none` until body.show-right is added, so the old order
# called focusInsp() while it was hidden -> scrollIntoView() was a no-op and the panel
# always opened at its first section (Context). The drawer class must come FIRST, and
# the scroll must wait one frame so the freshly-shown rail has laid out.
_OT = HTML.split("function openTab(name)")[1].split("function closeAside")[0]
check("E7 the drawer class is applied BEFORE focusing its section",
      _OT.find('document.body.classList.add(t.side') != -1
      and _OT.find('document.body.classList.add(t.side') < _OT.find('focusInsp(t.insp)'), "")
check("E8 the inspector scroll is deferred one frame (works on a just-shown rail)",
      'requestAnimationFrame(function () { sec.scrollIntoView({ block: "start" }); });' in HTML, "")

# --- F: mobile panel handles open one full-width surface ---------------------
check("F1 mobile left and right panels fill the usable viewport width",
      "body.show-left #aside" in HTML
      and "width: calc(100vw / var(--zoom, 1)) !important" in HTML
      and "body.show-right [data-col=\"context\"]" in HTML
      and "max-width: calc(100vw / var(--zoom, 1))" in HTML
      and "left: 0; right: 0;" in HTML, "")
check("F2 fullscreen mobile drawers preserve top and bottom navigation",
      # 2026-11-01: the drawer's top edge is the TOPBAR's height, and the topbar is
      # 52px (measured: the chat tool rail and #controlView both start at y=52). The
      # pin still said 44px, so it failed against a bar that had already grown.
      "top: 52px;" in HTML and "bottom: var(--sf-bottombar, 0px)" in HTML
      and "position: relative; z-index: 18;" in HTML, "")
check("F3 mobile panel handles close the opposite drawer and sync the tab state",
      "function _toggleMobileDrawer(side)" in HTML
      and '_toggleMobileDrawer("left")' in HTML
      and '_toggleMobileDrawer("right")' in HTML
      and "_closeDrawers();" in HTML
      and "_setTabbarActive" in HTML, "")
check("F4 full-width mobile mode is breakpoint-scoped and keeps desktop resizing",
      "@media (max-width: 900px)" in HTML
      and "if (_vw() <= 900) return _toggleMobileDrawer" in HTML
      and 'else document.body.classList.toggle(_overlayLeft() ? "show-left" : "collapsed-left");'
      in HTML, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
