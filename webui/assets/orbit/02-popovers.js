/* ------------------------------------------------------- popovers ---- */

/* ONE floating-menu primitive for the deck. The same .ctxmenu surface backs the
   agent→teams picker, the per-TEAM bulk menu (JAG-482) and the constellation
   node menu — and only ONE may be open at a time, so a single module-level
   handle owns it: `openPopover` tears the previous one down, clamps it on
   screen and wires the two dismiss gestures (outside-click, Escape);
   `closePopover` removes it. Callers keep the returned element for their rows. */
let _POP = null;
/* JAG-2.6: make a popover operable from the KEYBOARD. These menus (agent→teams
   picker, team bulk actions, constellation node actions) were click-only: they could
   be opened with the mouse and then not navigated at all. The first item takes focus,
   ArrowUp/Down walk the items, Enter/Space activate, Escape closes (wired by
   `openPopover`). A focused <input>/<button> keeps its own native keys. */
function _popoverKeys(m){
  const items = () => [...m.querySelectorAll("input,button,[data-a]")]
    .filter(el => !el.disabled && el.offsetParent !== null);
  items().forEach(el => { if (el.tabIndex < 0) el.tabIndex = -1; });
  const first = items()[0];
  if (first) setTimeout(() => { try { first.focus(); } catch (_) {} }, 0);
  m.__nav = (e) => {
    const list = items();
    if (!list.length) return;
    const at = list.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp"){
      e.preventDefault();
      const step = (e.key === "ArrowDown" ? 1 : -1);
      const next = at < 0 ? 0 : (at + step + list.length) % list.length;
      try { list[next].focus(); } catch (_) {}
    } else if (e.key === "Enter" && at >= 0 &&
               typeof document.activeElement.click === "function" &&
               document.activeElement.hasAttribute("data-a")){
      // A plain div opens nothing on Enter, so activate it explicitly.
      e.preventDefault();
      document.activeElement.click();
    }
  };
  m.addEventListener("keydown", m.__nav);
}
function openPopover(ev, html, opts){
  const o = opts || {};
  closePopover();
  const m = document.createElement("div"); m.className = "ctxmenu" + (o.cls ? " " + o.cls : "");
  m.innerHTML = html;
  // 5dd5ebfa25e8: every dialog/menu opened through here can be DISMISSED with an ✕, not only by
  // clicking outside or pressing Escape.
  if (o.closable !== false){
    const top = document.createElement("div");
    top.className = "pop-top";
    top.innerHTML = '<button type="button" class="pop-x" aria-label="close" title="close">\u2715</button>';
    top.querySelector(".pop-x").onclick = (ev) => { ev.stopPropagation(); closePopover(); };
    m.insertBefore(top, m.firstChild);
  }
  document.body.appendChild(m);
  m.style.left = Math.max(4, Math.min(ev.clientX, window.innerWidth - (o.w || 224))) + "px";
  m.style.top = Math.max(4, Math.min(ev.clientY, window.innerHeight - (o.h || 150))) + "px";
  _POP = m;
  const h = (e) => {
    const t = e.target;
    if (m.contains(t)) return;
    /* A native <select> popup is a browser-owned widget OUTSIDE the DOM: the mousedown
       that PICKS an option reaches the page as a bare body/html target, so it would
       dismiss this popover before the select's change handler can commit. While a
       <select> inside the popover holds focus, ignore a bare-root mousedown and let the
       change event decide; a click on a REAL outside control still closes as usual. */
    const ae = document.activeElement;
    const bare = !t || t === document.body || t === document.documentElement;
    if (bare && ae && ae.tagName === "SELECT" && m.contains(ae)) return;
    closePopover();
  };
  const k = (e) => { if (e.key === "Escape") closePopover(); };
  m.__h = h; m.__k = k;
  setTimeout(() => { document.addEventListener("mousedown", h); document.addEventListener("keydown", k); }, 0);
  _popoverKeys(m);   // JAG-2.6: keyboard access, not mouse-only
  return m;
}
function closePopover(){ const m = _POP; if (!m) return;
  if (m.__h) document.removeEventListener("mousedown", m.__h);
  if (m.__k) document.removeEventListener("keydown", m.__k);
  if (m.__nav) m.removeEventListener("keydown", m.__nav);
  m.remove(); _POP = null; }

/* 2026-11-15 (operator: "that window is not in the style of the webui"): ONE themed
   dialog for ask + confirm + notice, the same anatomy as WebUI's `uiDialog` and the
   same ✕ dismissal every popover already has (5dd5ebfa25e8). It is a Promise, so a caller
   awaits the operator's answer instead of the browser's blocking box. */
let _dlgBusy = false;
function uiDialog(opts){
  opts = opts || {};
  return new Promise(resolve => {
    if (_dlgBusy){ resolve(opts.input === false ? false : null); return; }
    _dlgBusy = true;
    const ov = document.createElement("div"); ov.className = "ovl";
    const box = document.createElement("div"); box.className = "dlg";
    box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true");
    box.setAttribute("aria-labelledby", "dlgTitle");
    const hd = document.createElement("div"); hd.className = "dlg-hd";
    const title = document.createElement("b"); title.id = "dlgTitle";
    title.textContent = opts.title || (opts.input === false ? "Confirm" : "Enter a value");
    hd.append(title);
    const x = document.createElement("button");
    x.type = "button"; x.className = "dlg-x"; x.textContent = "\u2715";
    x.setAttribute("aria-label", "close"); x.title = "close";
    hd.append(x); box.append(hd);
    if (opts.hint){
      const hint = document.createElement("div");
      hint.className = "hint"; hint.textContent = opts.hint; box.append(hint);
    }
    let field = null;
    if (opts.input !== false){
      field = document.createElement("input");
      field.className = "inp";
      if (opts.secret) field.type = "password";
      field.setAttribute("aria-label", opts.title || "value");
      if (opts.placeholder) field.placeholder = opts.placeholder;
      field.value = opts.value == null ? "" : String(opts.value);
      box.append(field);
    }
    const ft = document.createElement("div"); ft.className = "dlg-ft";
    const no = document.createElement("button");
    no.type = "button"; no.className = "btn"; no.textContent = opts.cancelLabel || "cancel";
    const yes = document.createElement("button");
    yes.type = "button"; yes.className = "btn primary"; yes.textContent = opts.okLabel || "ok";
    if (opts.danger){ yes.style.borderColor = "var(--err)"; yes.style.color = "var(--err)"; }
    if (opts.cancel !== false) ft.append(no);
    ft.append(yes); box.append(ft);
    document.body.append(ov, box);
    let closed = false;
    const close = ok => {
      if (closed) return;
      closed = true;
      document.removeEventListener("keydown", onKey, true);
      _dlgBusy = false;
      ov.remove(); box.remove();
      if (!ok){ resolve(field ? null : false); return; }
      resolve(field ? field.value : true);
    };
    const onKey = e => {
      if (e.key === "Escape"){ e.preventDefault(); e.stopPropagation(); close(false); return; }
      if (e.key !== "Enter") return;
      e.preventDefault(); e.stopPropagation(); close(true);
    };
    yes.onclick = () => close(true);
    no.onclick = () => close(false);
    x.onclick = () => close(false);
    ov.onclick = () => close(false);
    document.addEventListener("keydown", onKey, true);
    setTimeout(() => {
      const f = field || yes;
      try { f.focus(); if (field && field.select) field.select(); } catch (e) {}
    }, 0);
  });
}
function uiAsk(opts){ return uiDialog(Object.assign({}, opts || {}, {input: true})); }
function uiConfirm(title, hint, opts){ return uiDialog(Object.assign({}, opts || {}, {title, hint, input: false})); }
function uiNotice(title, hint){ return uiConfirm(title, hint, {okLabel: "ok", cancel: false}); }
/* A themed replacement for alert(): same window, one OK, and the page stays put. */
function toast(msg, kind){
  const t = document.createElement("div");
  t.className = "toast" + (kind === "err" ? " err" : "");
  t.setAttribute("role", "status");
  t.textContent = String(msg == null ? "" : msg);
  document.body.append(t);
  setTimeout(() => t.remove(), 4500);
}

// M4: module exports
export { _POP, _popoverKeys, openPopover, closePopover, _dlgBusy, uiDialog, uiAsk, uiConfirm, uiNotice, toast };
