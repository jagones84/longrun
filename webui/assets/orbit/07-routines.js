/* ------------------------------------------------------------ Routines --- */

// M4: cross-module imports
import { $, esc, short } from './01-api.js';
import { closePopover, openPopover, toast } from './02-popovers.js';

class RoutinesView {
  constructor(api, onChanged){ this.api = api; this.onChanged = onChanged; this.rows = []; }
  render(list){
    this.rows = list || [];
    $("routineCount").textContent = this.rows.length ? String(this.rows.length) : "—";
    const now = Date.now() / 1000;
    $("routines").innerHTML = this.rows.map(r => {
      const nxt = r.next_run ? Math.max(0, Math.round(r.next_run - now)) : 0;
      const cad = r.cron ? ("cron " + r.cron) : (r.every_seconds + "s");
      return '<div class="orgrow" data-rid="' + esc(r.id) + '"><span class="aid">' + esc(r.id) + '</span>' +
        '<span class="nm" title="' + esc(r.aim || r.goal || "") + '">' + esc(short(r.aim || r.goal || "", 34)) + '</span>' +
        '<span class="rl">' + esc(r.agent) + '</span>' +
        '<span class="rl" title="' + esc(cad) + ' · next in ' + nxt + 's">' + esc(cad) + '</span>' +
        '<button class="btn ghost" data-rtfire="' + esc(r.id) + '" style="padding:2px 8px" title="run this routine now" aria-label="run ' + esc(r.id) + ' now">\u25B6</button>' +
        '<button class="btn ghost" data-edit="' + esc(r.id) + '" style="padding:2px 8px" title="edit aim / cadence">\u270E</button>' +
        '<button class="btn ghost" data-tog="' + esc(r.id) + '" data-on="' + (r.enabled ? "1" : "0") + '" style="padding:2px 8px">' + (r.enabled ? "pause" : "start") + '</button>' +
        '<button class="btn ghost" data-del="' + esc(r.id) + '" style="padding:2px 8px">✕</button></div>';
    }).join("") || '<div class="empty">no routines — an agent can wake on a cadence.</div>';
    $("routines").querySelectorAll("[data-tog]").forEach(b => { b.onclick = () => this.toggle(b.dataset.tog, b.dataset.on === "1"); });
    $("routines").querySelectorAll("[data-rtfire]").forEach(b => { b.onclick = () => this.runNow(b.dataset.rtfire); });
    $("routines").querySelectorAll("[data-edit]").forEach(b => { b.onclick = (ev) => this.edit(ev, b.dataset.edit); });
    $("routines").querySelectorAll("[data-del]").forEach(b => { b.onclick = () => this.del(b.dataset.del); });
    // 2026-11-16 (operator): the routine row answers a right-click with the SAME
    // controls it shows, so no list in the deck is right-click-deaf.
    $("routines").querySelectorAll("[data-rid]").forEach(el => {
      el.oncontextmenu = (ev) => {
        if (ev.target.closest && ev.target.closest("input, textarea, a, button")) return;
        ev.preventDefault();
        const rid = el.dataset.rid;
        const r = this.rows.find(x => x.id === rid); if (!r) return;
        const m = openPopover(ev,
          '<div data-rx="run">\u25B6 run now</div>' +
          '<div data-rx="edit">\u270E edit aim / cadence</div>' +
          '<div data-rx="tog">' + (r.enabled ? "\u23F8 pause" : "\u25B6 start") + '</div>' +
          '<div data-rx="del">\u2715 delete routine</div>', {w: 210, h: 152});
        m.querySelector('[data-rx="run"]').onclick = () => { closePopover(); this.runNow(rid); };
        m.querySelector('[data-rx="edit"]').onclick = () => { closePopover(); this.edit(ev, rid); };
        m.querySelector('[data-rx="tog"]').onclick = () => { closePopover(); this.toggle(rid, !!r.enabled); };
        m.querySelector('[data-rx="del"]').onclick = () => { closePopover(); this.del(rid); };
      };
    });
  }
  /* JAG-536: a routine was create-and-forget — the aim and the cadence were frozen
     at birth. The server now accepts POST /api/routines/<rid>; this form is its door. */
  edit(ev, rid){
    const r = this.rows.find(x => x.id === rid); if (!r) return;
    const fld = (k, label, val, extra) =>
      '<span class="lbl" style="padding:0">' + label + '</span>' +
      '<input class="inp" data-f="' + k + '" value="' + esc(val == null ? "" : val) + '" ' + (extra || "") + '>';
    const form =
      '<form onsubmit="return false" style="display:flex;flex-direction:column;gap:5px;' +
      'padding:4px 2px;white-space:normal;min-width:250px">' +
      fld("aim", "aim", r.aim || r.goal) +
      fld("every_seconds", "every (seconds)", r.every_seconds, 'type="number" min="30"') +
      fld("cron", "cron (blank = interval)", r.cron) +
      '<button class="btn primary" data-a="save" type="button" style="margin-top:4px">save</button>' +
      '</form>';
    const m = openPopover(ev, form, {w: 300, h: 250});
    m.querySelector('[data-a="save"]').onclick = async () => {
      const g = k => (m.querySelector('[data-f="' + k + '"]').value || "").trim();
      const body = { aim: g("aim") };
      if (g("cron")) body.cron = g("cron");
      else body.every_seconds = parseInt(g("every_seconds"), 10);
      const res = await this.api.post("/api/routines/" + encodeURIComponent(rid), body);
      if (!res || res.ok === false){ toast((res && res.error) || "save failed", "err"); return; }
      closePopover();
      if (this.onChanged) this.onChanged();
    };
  }
  // JAG-431r4: `on` is the CURRENT enabled state; the button must flip it.
  async toggle(rid, on){ await this.api.post("/api/routines/" + encodeURIComponent(rid) + (on ? "/disable" : "/enable"), {}); if (this.onChanged) this.onChanged(); }
  async del(rid){ await this.api.del("/api/routines/" + encodeURIComponent(rid)); if (this.onChanged) this.onChanged(); }
  // v1454: fire ONE routine now — the same guards as a scheduled wake (budget,
  // turn lock), so a manual run can never stack turns.
  async runNow(rid){
    const res = await this.api.post("/api/routines/" + encodeURIComponent(rid) + "/fire", {});
    if (!res || res.ok === false){ toast((res && res.error) || "could not run it", "err"); return; }
    toast(rid + " fired");
    if (this.onChanged) this.onChanged();
  }
  async create(){
    const body = { agent: $("rtAgent").value, aim: $("rtGoal").value.trim() };
    const cron = ($("rtCron").value || "").trim();
    if (cron) body.cron = cron; else body.every_seconds = parseInt($("rtEvery").value, 10);
    const r = await this.api.post("/api/routines", body);
    if (!r || !r.ok){ toast((r && r.error) || "create failed", "err"); return; }
    $("rtGoal").value = ""; $("rtCron").value = ""; if (this.onChanged) this.onChanged();
  }
}

// M4: module exports
export { RoutinesView };
