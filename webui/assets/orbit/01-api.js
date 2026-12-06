"use strict";
/* ---------------------------------------------------------------- Api ---- */
class Api {
  constructor(){
    const qs = new URLSearchParams(location.search);
    this.token = localStorage.getItem("sf_token") || qs.get("token") || "";
    if (qs.get("token")) localStorage.setItem("sf_token", this.token);
  }
  headers(extra){ const h = Object.assign({}, extra||{}); if (this.token) h.Authorization = "Bearer " + this.token; return h; }
  get(path){ return fetch(path, {headers:this.headers()}).then(r => r.json()); }
  post(path, body){ return fetch(path, {method:"POST", headers:this.headers({"Content-Type":"application/json"}), body: JSON.stringify(body||{})}).then(r => r.json()); }
  patch(path, body){ return fetch(path, {method:"PATCH", headers:this.headers({"Content-Type":"application/json"}), body: JSON.stringify(body||{})}).then(r => r.json()); }
  del(path){ return fetch(path, {method:"DELETE", headers:this.headers()}).then(r => r.json()); }
  es(path){ const sep = path.includes("?") ? "&" : "?"; return new EventSource(path + (this.token ? sep + "token=" + encodeURIComponent(this.token) : "")); }
}
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s==null?"":s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const short = (s, n) => { s = String(s==null?"":s); return s.length > n ? s.slice(0, n-1) + "…" : s; };
/* RH-5: the ✨ state slot renders ONE icon, never a sentence — the general WebUI rule
   (`.trae/rules/project_rules.md` § "WebUI graphics"). kind: "" clears the slot,
   "ok" = a draft landed in the field, "warn" = it failed (the reason goes in the
   tooltip, so the row never grows a sentence). */
function genState(host, kind, why){
  if (!host) return;
  host.textContent = "";
  if (!kind) return;
  const s = document.createElement("span");
  s.className = "gen-ic " + kind;
  s.textContent = (kind === "warn") ? "✗" : (kind === "same" ? "=" : "✓");
  const t = why || "";
  s.title = t; s.setAttribute("role", "img"); s.setAttribute("aria-label", t);
  host.append(s);
}
const fillSelect = (sel, agents, ph) => {
  const keep = sel.value;
  // JAG-2.6: the NAME comes FIRST so the browser's own type-ahead (which matches the
  // option text PREFIX only) finds an item by typing its name. With the old
  // "A8 Master" text, typing anything but the id hit nothing.
  sel.innerHTML = '<option value="">' + esc(ph) + '</option>' +
    agents.map(a => '<option value="' + esc(a.id) + '">' + esc(a.name || a.id) +
      ' · ' + esc(a.id) + '</option>').join("");
  sel.value = keep;
};

// M4: module exports
export { Api, $, esc, short, genState, fillSelect };

// M4: globals for inline handlers / classic assets
window.esc = esc;
window.short = short;
