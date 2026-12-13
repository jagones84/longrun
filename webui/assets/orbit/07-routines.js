/* ------------------------------------------------------------ Routines --- */

// M4: cross-module imports
import { $, esc, short } from './01-api.js';
import { closePopover, openPopover, toast } from './02-popovers.js';

/* feat/automation-task-dialog (Trae parity): the inline create bar + small
   popover edit are replaced by ONE centered modal — "Edit Automation Task" /
   "New Automation Task" — with the same anatomy as the Trae IDE dialog in the
   reference screenshot: Task Name, Trigger Time (preset + time), the big
   "What do you want … to do?" brief, agent + model picks at the foot, View
   history top-right, Cancel / Save bottom-right. */

const TRIGGER_PRESETS = [
  { id: 'day', label: 'Every day' },
  { id: 'hour', label: 'Every hour' },
  { id: 'week', label: 'Every week' },
  { id: 'month', label: 'Every month' },
  { id: 'interval', label: 'Interval (seconds)' },
  { id: 'custom', label: 'Custom cron' },
];

function _pad2(n){ n = parseInt(n, 10); if (isNaN(n)) return '00'; return (n < 10 ? '0' : '') + Math.max(0, Math.min(59, n)); }
function _pad2h(n){ n = parseInt(n, 10); if (isNaN(n)) return '00'; return (n < 10 ? '0' : '') + Math.max(0, Math.min(23, n)); }

function cronFromPreset(preset, timeVal, extra){
  const parts = String(timeVal || '02:09').split(':');
  const hh = Math.max(0, Math.min(23, parseInt(parts[0], 10) || 0));
  const mm = Math.max(0, Math.min(59, parseInt(parts[1], 10) || 0));
  if (preset === 'hour') return { cron: mm + ' * * * *' };
  if (preset === 'day') return { cron: mm + ' ' + hh + ' * * *' };
  if (preset === 'week'){
    const dow = Math.max(0, Math.min(6, parseInt((extra || {}).dow, 10) || 1));
    return { cron: mm + ' ' + hh + ' * * ' + dow };
  }
  if (preset === 'month'){
    const dom = Math.max(1, Math.min(28, parseInt((extra || {}).dom, 10) || 1));
    return { cron: mm + ' ' + hh + ' ' + dom + ' * *' };
  }
  return { cron: '' };
}

/* Reverse a stored cadence into the modal's preset + time, so editing an old
   R-row (interval or raw cron) opens with the right controls selected. */
function presetFromRoutine(r){
  if (r && r.cron){
    const p = String(r.cron).trim().split(/\s+/);
    if (p.length === 5){
      const [mi, hh, dom, mon, dow] = p;
      const isNum = (s, lo, hi) => /^\d+$/.test(s) && +s >= lo && +s <= hi;
      const time = (isNum(hh, 0, 23) ? _pad2h(hh) : '00') + ':' + (isNum(mi, 0, 59) ? _pad2(mi) : '00');
      if (/^\d+$/.test(mi) && hh === '*' && dom === '*' && mon === '*' && dow === '*')
        return { preset: 'hour', time, dow: '1', dom: '1', cron: '' };
      if (isNum(mi, 0, 59) && isNum(hh, 0, 23) && dom === '*' && mon === '*' && dow === '*')
        return { preset: 'day', time, dow: '1', dom: '1', cron: '' };
      if (isNum(mi, 0, 59) && isNum(hh, 0, 23) && dom === '*' && mon === '*' && /^\d+$/.test(dow))
        return { preset: 'week', time, dow, dom: '1', cron: '' };
      if (isNum(mi, 0, 59) && isNum(hh, 0, 23) && isNum(dom, 1, 28) && mon === '*' && dow === '*')
        return { preset: 'month', time, dow: '1', dom, cron: '' };
      return { preset: 'custom', time: '02:09', dow: '1', dom: '1', cron: r.cron };
    }
    return { preset: 'custom', time: '02:09', dow: '1', dom: '1', cron: r.cron };
  }
  return { preset: 'interval', time: '02:09', dow: '1', dom: '1', cron: '',
    every: r && r.every_seconds ? String(r.every_seconds) : '300' };
}

class RoutinesView {
  constructor(api, onChanged){ this.api = api; this.onChanged = onChanged; this.rows = []; this.agents = []; this.models = []; }
  setLookups(agents, models){ this.agents = agents || []; this.models = models || []; }
  render(list){
    this.rows = list || [];
    $("routineCount").textContent = this.rows.length ? String(this.rows.length) : "—";
    const now = Date.now() / 1000;
    $("routines").innerHTML = this.rows.map(r => {
      const nxt = r.next_run ? Math.max(0, Math.round(r.next_run - now)) : 0;
      const cad = r.cron ? ("cron " + r.cron) : (r.every_seconds + "s");
      const title = (r.name ? r.name + " · " : "") + (r.aim || r.goal || "");
      return '<div class="orgrow" data-rid="' + esc(r.id) + '"><span class="aid">' + esc(r.id) + '</span>' +
        '<span class="nm" title="' + esc(title) + '">' + esc(short(r.name || r.aim || r.goal || "", 34)) + '</span>' +
        '<span class="rl">' + esc(r.agent) + '</span>' +
        '<span class="rl" title="' + esc(cad) + ' · next in ' + nxt + 's">' + esc(cad) + '</span>' +
        '<button class="btn ghost" data-rtfire="' + esc(r.id) + '" style="padding:2px 8px" title="run this routine now" aria-label="run ' + esc(r.id) + ' now">\u25B6</button>' +
        '<button class="btn ghost" data-edit="' + esc(r.id) + '" style="padding:2px 8px" title="edit automation task">\u270E</button>' +
        '<button class="btn ghost" data-tog="' + esc(r.id) + '" data-on="' + (r.enabled ? "1" : "0") + '" style="padding:2px 8px">' + (r.enabled ? "pause" : "start") + '</button>' +
        '<button class="btn ghost" data-del="' + esc(r.id) + '" style="padding:2px 8px">✕</button></div>';
    }).join("") || '<div class="empty">no routines — an agent can wake on a cadence.</div>';
    $("routines").querySelectorAll("[data-tog]").forEach(b => { b.onclick = () => this.toggle(b.dataset.tog, b.dataset.tog && b.dataset.on === "1"); });
    $("routines").querySelectorAll("[data-rtfire]").forEach(b => { b.onclick = () => this.runNow(b.dataset.rtfire); });
    $("routines").querySelectorAll("[data-edit]").forEach(b => { b.onclick = () => this.openTaskModal(b.dataset.edit); });
    $("routines").querySelectorAll("[data-del]").forEach(b => { b.onclick = () => this.del(b.dataset.del); });
    // the routine row answers a right-click with the SAME
    // controls it shows, so no list in the deck is right-click-deaf.
    $("routines").querySelectorAll("[data-rid]").forEach(el => {
      el.oncontextmenu = (ev) => {
        if (ev.target.closest && ev.target.closest("input, textarea, a, button")) return;
        ev.preventDefault();
        const rid = el.dataset.rid;
        const r = this.rows.find(x => x.id === rid); if (!r) return;
        const m = openPopover(ev,
          '<div data-rx="run">\u25B6 run now</div>' +
          '<div data-rx="edit">\u270E edit automation task</div>' +
          '<div data-rx="tog">' + (r.enabled ? "\u23F8 pause" : "\u25B6 start") + '</div>' +
          '<div data-rx="del">\u2715 delete routine</div>', {w: 210, h: 152});
        m.querySelector('[data-rx="run"]').onclick = () => { closePopover(); this.runNow(rid); };
        m.querySelector('[data-rx="edit"]').onclick = () => { closePopover(); this.openTaskModal(rid); };
        m.querySelector('[data-rx="tog"]').onclick = () => { closePopover(); this.toggle(rid, !!r.enabled); };
        m.querySelector('[data-rx="del"]').onclick = () => { closePopover(); this.del(rid); };
      };
    });
  }
  /* JAG-536: a routine was create-and-forget — the aim and the cadence were frozen
     at birth. The server now accepts POST /api/routines/<rid>; this form is its door. */
  edit(ev, rid){
    // legacy popover entry kept for API parity tests — the modal is the door now.
    return this.openTaskModal(rid);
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
  openNew(){ return this.openTaskModal(null); }
  async create(){
    return this.openNew();
  }
  openTaskModal(rid){
    const r = rid ? this.rows.find(x => x.id === rid) : null;
    if (rid && !r) { toast("routine not found", "err"); return; }
    const isEdit = !!r;
    const seed = r ? presetFromRoutine(r) : { preset: 'day', time: '02:09', dow: '1', dom: '1', cron: '', every: '300' };
    const agents = (this.agents && this.agents.length ? this.agents : []).filter(a => a.id);
    const models = this.models || [];
    const ov = document.createElement('div'); ov.className = 'ovl rt-ovl';
    const box = document.createElement('div'); box.className = 'dlg rt-dlg';
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-label', isEdit ? 'Edit Automation Task' : 'New Automation Task');
    const histHtml = r ? ('<div class="rt-hist" hidden>' +
      '<div class="small muted">id ' + esc(r.id) + ' · agent ' + esc(r.agent) +
      ' · runs ' + esc(String(r.runs || 0)) +
      (r.last_run ? ' · last ' + esc(new Date(r.last_run * 1000).toLocaleString()) : ' · never run') +
      (r.next_run ? ' · next ' + esc(new Date(r.next_run * 1000).toLocaleString()) : '') +
      (r.skips ? ' · skips ' + esc(String(r.skips)) : '') +
      ' · ' + (r.enabled ? 'enabled' : 'paused') + '</div></div>') : '';
    box.innerHTML =
      '<div class="rt-hd"><b>' + (isEdit ? 'Edit Automation Task' : 'New Automation Task') + '</b>' +
      '<span class="rt-hd-right">' +
      (r ? '<button type="button" class="rt-link" data-x="hist">View history</button>' : '') +
      '<button type="button" class="dlg-x" data-x="close" aria-label="close" title="close">\u2715</button>' +
      '</span></div>' + histHtml +
      '<label class="rt-lbl" for="rtName">Task Name</label>' +
      '<input class="inp rt-name" id="rtName" value="' + esc((r && r.name) || '') + '" placeholder="e.g. longrun missing features research">' +
      '<label class="rt-lbl">Trigger Time</label>' +
      '<div class="rt-trig">' +
      '<select class="inp rt-preset" aria-label="trigger preset">' +
      TRIGGER_PRESETS.map(p => '<option value="' + p.id + '"' + (seed.preset === p.id ? ' selected' : '') + '>' + esc(p.label) + '</option>').join('') +
      '</select>' +
      '<input class="inp rt-time" type="time" value="' + esc(seed.time) + '" aria-label="trigger time">' +
      '<select class="inp rt-dow" aria-label="weekday" title="weekday">' +
      ['1|Mon', '2|Tue', '3|Wed', '4|Thu', '5|Fri', '6|Sat', '0|Sun'].map(o => {
        const [v, l] = o.split('|'); return '<option value="' + v + '"' + (seed.dow === v ? ' selected' : '') + '>' + l + '</option>';
      }).join('') + '</select>' +
      '<input class="inp rt-dom" type="number" min="1" max="28" value="' + esc(seed.dom || '1') + '" aria-label="day of month" title="day of month (1-28)">' +
      '</div>' +
      '<div class="rt-cronrow" hidden><input class="inp rt-cron" placeholder="cron: m h dom mon dow" value="' + esc(seed.cron || ((r && r.cron) || '')) + '"></div>' +
      '<div class="rt-cronrow2" hidden><input class="inp rt-every" type="number" min="30" value="' + esc(seed.every || '300') + '" aria-label="every N seconds"><span class="small muted">seconds, min 30</span></div>' +
      '<label class="rt-lbl" for="rtAim">What do you want Trae to do?</label>' +
      '<div class="rt-genrow"><button type="button" class="btn ghost" data-genfield="routine.goal" data-gen-target="#rtAim" data-genstatus="routine.goal" title="draft this automation with AI — it writes the aim AND picks the agent to fire it, from the agents this panel offers">✨</button>' +
      '<span class="small muted" data-genstatus="routine.goal"></span></div>' +
      '<textarea class="inp rt-aim" id="rtAim" placeholder="Describe the task the agent re-runs on this cadence…">' + esc((r && (r.aim || r.goal)) || '') + '</textarea>' +
      '<div class="rt-foot">' +
      '<select class="inp rt-agent" aria-label="agent">' +
      '<option value="">agent…</option>' +
      agents.map(a => '<option value="' + esc(a.id) + '"' + (r && r.agent === a.id ? ' selected' : '') + '>' + esc((a.name || a.id) + ' · ' + a.id) + '</option>').join('') +
      '</select>' +
      '<select class="inp rt-model" aria-label="model" title="model override (empty = agent default)">' +
      '<option value="">model: agent default</option>' +
      models.map(m => '<option value="' + esc(m.ref) + '"' + (r && r.model === m.ref ? ' selected' : '') + '>' + esc(m.label || m.ref) + '</option>').join('') +
      '</select>' +
      '<span class="sp"></span>' +
      '<button type="button" class="btn" data-x="cancel">Cancel</button>' +
      '<button type="button" class="btn primary" data-x="save">Save</button>' +
      '</div>';
    ov.append(box); document.body.append(ov);
    const q = (sel) => box.querySelector(sel);
    const presetEl = q('.rt-preset'), dowEl = q('.rt-dow'), domEl = q('.rt-dom'),
      timeEl = q('.rt-time'), cronRow = box.querySelector('.rt-cronrow'),
      everyRow = box.querySelector('.rt-cronrow2');
    const syncTrig = () => {
      const p = presetEl.value;
      timeEl.style.display = (p === 'custom' || p === 'interval') ? 'none' : '';
      dowEl.style.display = p === 'week' ? '' : 'none';
      domEl.style.display = p === 'month' ? '' : 'none';
      cronRow.hidden = p !== 'custom';
      everyRow.hidden = p !== 'interval';
    };
    presetEl.onchange = syncTrig; syncTrig();
    const close = () => { ov.remove(); document.removeEventListener('keydown', onKey, true); };
    const onKey = (e) => {
      if (e.key === 'Escape'){ e.preventDefault(); e.stopPropagation(); close(); }
    };
    document.addEventListener('keydown', onKey, true);
    ov.addEventListener('mousedown', (e) => { if (e.target === ov) close(); });
    box.querySelector('[data-x="close"]').onclick = close;
    box.querySelector('[data-x="cancel"]').onclick = close;
    const histBtn = box.querySelector('[data-x="hist"]');
    if (histBtn) histBtn.onclick = () => {
      const h = box.querySelector('.rt-hist'); if (h) h.hidden = !h.hidden;
    };
    setTimeout(() => { try { q('.rt-name').focus(); } catch (_) {} }, 0);
    box.querySelector('[data-x="save"]').onclick = async () => {
      const name = q('.rt-name').value.trim().slice(0, 80);
      const aim = q('.rt-aim').value.trim();
      const agent = q('.rt-agent').value;
      const model = q('.rt-model').value.trim();
      if (!agent){ toast('pick an agent', 'err'); return; }
      if (!aim){ toast('describe what the agent should do', 'err'); return; }
      const preset = presetEl.value;
      const body = { agent, aim, name, model: model || null };
      if (preset === 'custom'){
        const cron = q('.rt-cron').value.trim();
        if (!cron){ toast('enter a 5-field cron', 'err'); return; }
        body.cron = cron;
      } else if (preset === 'interval'){
        body.every_seconds = parseInt(q('.rt-every').value, 10);
      } else {
        const built = cronFromPreset(preset, timeEl.value, { dow: dowEl.value, dom: domEl.value });
        body.cron = built.cron;
      }
      let res;
      if (isEdit){
        // v1453: the body became a variable (cron XOR every_seconds), so the pin is
        // the CALL to the update route, not the inline `{` that used to follow it.
        res = await this.api.post("/api/routines/" + encodeURIComponent(rid), body);
      } else {
        res = await this.api.post("/api/routines", body);
      }
      if (!res || res.ok === false || res.ok === undefined && res.error){ toast((res && res.error) || 'save failed', 'err'); return; }
      if (res && res.ok === false){ toast(res.error || 'save failed', 'err'); return; }
      close();
      if (this.onChanged) this.onChanged();
    };
  }
}

// M4: module exports
export { RoutinesView };
