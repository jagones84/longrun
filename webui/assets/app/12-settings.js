/* JAG-487: the auto-compaction policy is live config (config/compaction.yaml, plus
   the WebUI overlay config/compaction.local.yaml). Show it in the Context panel and
   let the operator tune it there — the next turn picks it up, no restart. */

// M3: cross-module imports
import { $, sessionId } from './01-core.js';
import { _shortTok } from './02-chat-todos.js';
import { _resetChatTree } from './05-transcript.js';
import { toast } from './06-composer.js';
import { api } from './08-slash-send.js';
import { loadHistory } from './10-session-actions.js';
import { loadCtx } from './11-context-costs.js';
import { _commandTarget } from './13-plan-goal.js';
import { compactBarClear, compactBarShow, compactionBegin, compactionEnd } from './15-feed.js';
import { applyMcpJson, saveProvider, uiConfirm } from './16-tools-panels.js';
import { SETTINGS_GEN, mountSparkle, settingsSyncFromBackend } from './17-settings-window.js';
import { esc } from './19-knowledge-docs.js';
import { _attr } from './20-git.js';
import { openInEditor } from './21-diff-markdown.js';
import { saveToken } from './23-layout-boot.js';

/* JAG-496: ONE dirty-gate for every save/apply button of the settings class.
   A button carrying the `.config-save` class stays DIMMED and DISABLED until the
   form around it differs from the values it was loaded/saved with; as soon as it
   differs the button lights up (.dirty, accent token). A panel calls
   `gateEnroll(root)` ONCE after it has populated its form — that snapshot is the
   baseline — and `gateEnroll(root)` again after a successful save to re-base. The
   two delegated listeners re-evaluate on any input/change, so nothing is wired
   per field and this logic is never copied per panel. */
function _gateValue(root) {
  const parts = [];
  root.querySelectorAll("input,select,textarea").forEach(el => {
    parts.push((el.type === "checkbox" || el.type === "radio")
      ? (el.checked ? "1" : "0") : String(el.value));
  });
  return parts.join("\u0001");
}
function gateSync(root) {
  if (!root || root._gate === undefined) return;
  const btn = root.querySelector("button.config-save");
  if (!btn) return;
  const dirty = _gateValue(root) !== root._gate;
  btn.disabled = !dirty;
  btn.classList.toggle("dirty", dirty);
  if (btn.dataset.gateTitle === undefined) {
    // The authored title is the IDLE wording ("no changes to save"/"\u2026apply").
    // Keep it for the resting state, but never parrot it while the button is live.
    const authored = (btn.getAttribute("title") || "").trim();
    const idle = /^no changes/i.test(authored) || !authored ? (authored || "no changes to save") : "no changes to save";
    btn.dataset.gateIdle = idle;
    btn.dataset.gateTitle = /^no changes/i.test(authored) ? "" : authored;
  }
  btn.title = dirty ? (btn.dataset.gateTitle || "save changes") : btn.dataset.gateIdle;
  // 2026-12-05 (operator: "one can forget to click save ... you may remove save
  // buttons?"): an AUTO control shows the SAVE STATE instead of a button to
  // remember — "✓" when clean, the accent wording while a change is pending, and
  // "✓ saved" right after it lands (see `_scheduleAutoSave`). A MANUAL control
  // (the raw-YAML editor, keys, provider, the MCP JSON) keeps its authored wording.
  if (_autoSaveBtn(btn)) _autoSaveChip(btn, dirty);
}
function gateEnroll(root) {
  if (!root || !root.querySelector("button.config-save")) return;
  root._gate = _gateValue(root);
  gateSync(root);
}
function _gateOwner(el) {
  for (let n = el; n && n !== document.body; n = n.parentElement) {
    if (n._gate !== undefined) return n;
  }
  return null;
}
["input", "change"].forEach(ev =>
  document.addEventListener(ev, e => { const o = _gateOwner(e.target); if (o) gateSync(o); }, true));
/* 2026-12-05 (operator): "the config files and the webui shall be real time synced
   ... wait i enter full text 12 and after exiting ... then save the config synced
   ... i fear the SAVE buttons one can forget to click after the edits".

   AUTO-SAVE. A settings VALUE control no longer waits for a click: when the field
   is LEFT (`change` fires on blur for a typed box — so "12" is saved whole, never
   "1" then "12" — and immediately for a checkbox/select), the SAME handler the
   button has always run is invoked after a short settle. It reuses the existing
   save path (the card's `data-call`, or the section's `onclick`) — there is no
   second save routine and no second truth.

   MANUAL stays for what must not fire on a stray blur: the raw-YAML editor, the
   secret token, the provider form and the MCP JSON (a whole object replace). */
const CFG_AUTOSAVE_MS = 550;
const CFG_MANUAL_SAVES = new Set(["saveConfigFile", "saveToken", "saveProvider", "applyMcpJson"]);
const _autoSaveTimers = new WeakMap();
// When OUR OWN save lands, its `policy.changed` must not re-render the panel the
// operator is still looking at; `settingsSyncFromBackend` ignores a write this fresh.
let _lastCfgSaveAt = 0;
function _autoSaveBtn(btn) {
  if (!btn) return false;
  const call = (btn.dataset && btn.dataset.call) || "";
  if (btn.id === "cfgFileSave" || CFG_MANUAL_SAVES.has(call)) return false;
  return btn.classList.contains("config-save") || btn.hasAttribute("data-save");
}
function _autoSaveChip(btn, dirty) {
  btn.classList.add("autosave");
  if (btn.dataset.autoLabel === undefined) {
    btn.dataset.autoLabel = (btn.textContent || "").trim() || "save";
    btn.setAttribute("aria-label", btn.dataset.autoLabel);
  }
  const was = btn._autoDirty === true;
  btn._autoDirty = dirty;
  if (dirty) {
    clearTimeout(btn._autoFlash); btn._autoFlash = null;
    btn.textContent = "salva ora";
    btn.title = "a change is pending — leave the field (or click) to save it";
  } else if (was) {
    btn.textContent = "\u2713 salvato";
    btn.title = "saved";
    clearTimeout(btn._autoFlash);
    btn._autoFlash = setTimeout(() => {
      btn._autoFlash = null;
      if (!btn._autoDirty) { btn.textContent = "\u2713"; btn.title = "all changes saved automatically"; }
    }, 1600);
  } else if (!btn._autoFlash) {
    btn.textContent = "\u2713";
    btn.title = "all changes saved automatically";
  }
}
function _autoSaveTarget(el) {
  for (let n = el; n && n !== document.body; n = n.parentElement) {
    if (!n.querySelector) continue;
    const b = n.querySelector("button[data-save], button.config-save");
    if (b) return b;
  }
  return null;
}
function _scheduleAutoSave(el) {
  const btn = _autoSaveTarget(el);
  if (!_autoSaveBtn(btn)) return;
  clearTimeout(_autoSaveTimers.get(btn));
  _autoSaveTimers.set(btn, setTimeout(() => {
    // The gate enabled the control the moment the form went dirty; a click runs
    // the SAME handler the button always ran. A save that fails leaves the control
    // live ("salva ora"), so the click is still the fallback.
    if (btn && !btn.disabled && _autoSaveBtn(btn)) { _lastCfgSaveAt = Date.now(); btn.click(); }
  }, CFG_AUTOSAVE_MS));
}
document.addEventListener("change", e => {
  const t = e.target;
  if (!t || !t.matches || !t.matches("input,select,textarea")) return;
  _scheduleAutoSave(t);
}, true);
/* JAG-488: the complete config/ editor. The structured panels (Harness, Tools,
   Models, Subagents, MCP, Knowledge) cover the files they own; this one makes
   EVERY top-level config/*.yaml readable and writable from the WebUI, with a
   server-side YAML validation before the atomic write. */
let _cfgFilesAt = 0;
let _cfgFileLoadedName = "", _cfgFileBaseline = "", _cfgFileSaving = false;
function _cfgFileHasDraft() {
  const ta = $("cfgFileText");
  return !!(_cfgFileLoadedName && ta && ta.value !== _cfgFileBaseline);
}
function _cfgFileDirty() {
  const sel = $("cfgFileName");
  return !!(sel && sel.value === _cfgFileLoadedName && _cfgFileHasDraft());
}
function _syncConfigFileSaveState() {
  const save = $("cfgFileSave");
  if (!save) return;
  const dirty = _cfgFileDirty();
  save.disabled = !dirty || _cfgFileSaving;
  save.classList.toggle("dirty", dirty);
  save.title = dirty ? "save changed YAML after validation and backup" : "no changes to save";
}
/* evo/config-overlay-wins: for a file whose loader merges a sibling
   `<name>.local.yaml` (OVERLAY_RULES), the editor READS and WRITES that overlay
   — the winning file — so a save is effective at runtime AND survives a
   restart and a `git pull` (the tracked base is never touched). The operator
   used to edit the shipped base, whose value the overlay shadowed and a pull
   could revert: that is the "my edit was gone after restart" report. The banner
   states the provenance; it NEVER rewrites or merges the file itself. */
const CFG_OVERLAY_MAX = 8;
function _cfgOverlayOverridden(eff) {
  return Object.keys(eff).filter(k => {
    const v = eff[k];
    if (!v || typeof v !== "object") return false;
    /* the backend declares `source`; when it does, trust it. When it does not,
       fall back to the value comparison, so this works on a partial payload. */
    if (typeof v.source === "string" && v.source) return v.source === "overlay";
    return v.overlay !== undefined && String(v.overlay) !== String(v.shipped);
  });
}
/* Render (or CLEAR) the provenance banner above the textarea. Feature-detected on
   `overlay_present` + `effective`: an older backend answers without those keys and
   the banner must then take zero pixels. */
function _cfgOverlayBanner(r) {
  const box = $("cfgFileOverlay");
  if (!box) return;
  if (!r || !r.overlay_present || !r.effective) { box.hidden = true; box.innerHTML = ""; return; }
  const eff = r.effective, keys = _cfgOverlayOverridden(eff);
  if (!keys.length) { box.hidden = true; box.innerHTML = ""; return; }
  const name = r.overlay_name || "a .local.yaml overlay";
  const names = (Array.isArray(r.overlay_files) && r.overlay_files.length > 1)
    ? r.overlay_files.join(" + ") : name;
  const rows = keys.slice(0, CFG_OVERLAY_MAX).map(k => {
    const v = eff[k] || {};
    /* by_identity rows (providers, mcp_clients) carry no shipped/effective
       leaf values: they say WHERE the identity lives (in_shipped /
       in_overlay / source, plus the keys the overlay sets). Rendering
       v.shipped for them printed "shipped undefined -> effective undefined"
       (measured live, 2026-12-15, on providers.yaml). */
    if (typeof v.in_shipped === "boolean" || typeof v.in_overlay === "boolean") {
      const where = v.in_overlay && v.in_shipped ? "in shipped + overlay"
        : (v.in_overlay ? "overlay only" : "shipped only");
      const ov = (Array.isArray(v.overridden) && v.overridden.length)
        ? " · overlay sets: " + v.overridden.map(esc).join(", ") : "";
      return "<li><code>" + esc(k) + "</code>: " + where + ov + "</li>";
    }
    return "<li><code>" + esc(k) + "</code>: shipped <b>" + esc(v.shipped) +
      "</b> → effective <b>" + esc(v.effective) + "</b></li>";
  }).join("");
  const more = keys.length > CFG_OVERLAY_MAX
    ? '<li class="cfg-ov-more">+' + (keys.length - CFG_OVERLAY_MAX) + " more</li>" : "";
  box.innerHTML =
    '<div class="cfg-ov-hd">overridden by <code>' + esc(names) + "</code></div>" +
    "<div>some values here are the <b>shipped</b> default, overridden by the " +
    "<b>local overlay</b> <code>" + esc(names) + "</code>. The runtime uses the " +
    "<b>effective</b> value; this <b>textarea</b> edits <code>" + esc(names) +
    "</code>, the overlay that wins — saving here changes what runs, and the " +
    "tracked shipped file is left untouched so the edit survives an update.</div>" +
    '<ul class="cfg-ov-list">' + rows + more + "</ul>" +
    '<button type="button" class="ghost" data-open-overlay="' + esc(name) +
    '">open ' + esc(name) + "</button>";
  box.hidden = false;
  const openBtn = box.querySelector("[data-open-overlay]");
  if (openBtn) openBtn.onclick = () => _cfgOpenOverlay(name);
}
/* The overlay wins over the shipped file, so an edit of the shipped text is
   invisible at runtime. This jumps the editor to the winning file instead —
   one truth, no silent shadowing. */
async function _cfgOpenOverlay(name) {
  const sel = $("cfgFileName");
  if (!sel || !name) return;
  const opts = [...sel.options].map(o => o.value);
  if (!opts.includes(name)) await loadConfigFiles();
  sel.value = name;
  await loadConfigFile(true);
}
async function loadConfigFiles() {
  try {
    const r = await api("GET", "/api/config/files");
    if (!r || !r.ok) return;
    const sel = $("cfgFileName"); if (!sel) return;
    const cur = sel.value;
    const files = r.files || [];
    sel.innerHTML = files.map(f => '<option value="' + esc(f.name) + '">' +
      esc(f.name) + "  ·  " + f.bytes + " B</option>").join("");
    if (cur && files.some(f => f.name === cur)) sel.value = cur;
    else if (files.length) sel.value = files[0].name;
    _cfgFilesAt = Date.now();
    loadConfigFile();
  } catch (e) { /* the panel is informational — never break the app */ }
}
async function loadConfigFile(forceDiscard) {
  const sel = $("cfgFileName"), ta = $("cfgFileText"), info = $("cfgFileInfo"), msg = $("cfgFileMsg");
  if (!sel || !ta) return;
  if (!forceDiscard && _cfgFileHasDraft()) {
    if (sel.value !== _cfgFileLoadedName) sel.value = _cfgFileLoadedName;
    if (msg) msg.textContent = "unsaved changes — save before switching or reloading";
    _syncConfigFileSaveState();
    return;
  }
  const name = sel.value;
  if (!name) return;
  if (msg) msg.textContent = "";
  try {
    const r = await api("GET", "/api/config/file?name=" + encodeURIComponent(name));
    if (!r || !r.ok) { _cfgOverlayBanner(null); if (msg) msg.textContent = (r && r.error) || "cannot read"; return; }
    ta.value = r.text;
    _cfgOverlayBanner(r);
    _cfgFileLoadedName = name;
    _cfgFileBaseline = ta.value;
    _syncConfigFileSaveState();
    if (info) info.textContent = name + " · " + r.text.length + " chars · modified " +
      new Date((r.mtime || 0) * 1000).toLocaleString();
  } catch (e) { if (msg) msg.textContent = String(e); }
}
async function reloadConfigFile() {
  if (_cfgFileHasDraft() && !(await uiConfirm("Discard unsaved changes?",
      "Reloading drops the draft of " + _cfgFileLoadedName + ".", { okLabel: "discard", danger: true }))) return;
  await loadConfigFile(true);
}
async function saveConfigFile() {
  const sel = $("cfgFileName"), ta = $("cfgFileText"), msg = $("cfgFileMsg");
  const info = $("cfgFileInfo"), save = $("cfgFileSave");
  if (!sel || !ta || !_cfgFileDirty()) { _syncConfigFileSaveState(); return; }
  const savedName = sel.value, savedText = ta.value;
  _cfgFileSaving = true; _syncConfigFileSaveState();
  if (msg) msg.textContent = "saving…";
  try {
    const r = await api("POST", "/api/config/file", { name: savedName, text: savedText });
    if (!r || !r.ok) { if (msg) msg.textContent = "not saved — " + ((r && r.error) || "?"); return; }
    _cfgFileLoadedName = savedName;
    _cfgFileBaseline = savedText;
    const wroteTo = r.target || r.name;
    if (msg) msg.textContent = "saved " + wroteTo + " (" + r.bytes + " B) — reloaded: " +
      ((r.reloaded || []).join(", ") || "no owning module (read per call)");
    if (info && ta.value === savedText) {
      info.textContent = wroteTo + " · " + r.bytes + " B · saved " + new Date().toLocaleString();
    }
    toast("config saved: " + wroteTo, "ok");
  } catch (e) { if (msg) msg.textContent = String(e); }
  finally {
    _cfgFileSaving = false;
    _syncConfigFileSaveState();
  }
}
/* JAG-491: structured settings — one schema-driven renderer for every config
   file that has no bespoke panel. The backend declares the fields (type, bounds,
   options, rows); this code only paints controls and posts typed values. */
/* JAG-499b: a structured form's home is its OWN Settings panel. The backend tags
   every section with `panel` (harness / hooks / tools / models / subagents / mcp /
   knowledge); this resolves the container inside that panel, creating it on
   first use. A section with no declared panel — or an unknown one — falls back
   to the Config backup. */
function _settingsSectionHost(panel, id) {
  const box = $("setForms");
  if (!panel) return box;
  const cat = document.querySelector('#swMain .sw-cat[data-cat="' + panel + '"]');
  if (!cat) return box;
  // 2026-11-05: a panel may declare MORE than one home. An explicit
  // `.setFormsHost[data-for="<section id>"]` owns that section; every other
  // section of the panel falls back to the un-tagged host. This is how the
  // re-ranker form renders right under its live picker while Routing stays at
  // the end of the panel — same renderer, two places, no duplicated schema.
  let host = (id && cat.querySelector('.setFormsHost[data-for="' + id + '"]')) ||
             cat.querySelector(".setFormsHost:not([data-for])");
  if (!host) {
    host = document.createElement("div");
    host.className = "setFormsHost";
    // 6142e7117962: the panel heading that said "the config knobs for this area" repeated
    // what the panel title already says (operator: "frasi ridondanti").
    // Only the ONE note that is not obvious — where a value is a default vs an
    // override — survives, and it is a single line above the cards.
    const NOTE = {
      models: "One list in this panel writes the one live file " +
        "(config/routing.local.yaml ▸ roles). The composer's model dropdown " +
        "overrides the chat role for ONE session; the subagent model also " +
        "lives in Settings ▸ Subagents.",
      subagents: "Model + fallback for subagents are set above; the cards below are the " +
        "rest of config/subagents.yaml.",
      compaction: "Automatic and manual compaction share this one global policy and overlay.",
    };
    cat.appendChild(host);
    if (NOTE[panel]) {
      const n = document.createElement("div");
      n.className = "remaining";
      n.style.cssText = "margin:14px 0 6px";
      n.textContent = NOTE[panel];
      cat.insertBefore(n, host);
    }
  }
  return host;
}
async function loadSettingsForms() {
  const box = $("setForms"), ded = $("setDedicated");
  if (!box) return;
  box.innerHTML = '<div class="remaining">loading…</div>';
  let d;
  try { d = await api("GET", "/api/settings"); }
  catch (e) { box.innerHTML = '<div class="remaining" style="color:var(--err)">' + esc(String(e)) + '</div>'; return; }
  if (!d || !d.ok) { box.innerHTML = '<div class="remaining">' + esc((d && d.error) || "unavailable") + '</div>'; return; }
  box.innerHTML = "";
  document.querySelectorAll("#swMain .setFormsHost").forEach(h => { h.innerHTML = ""; });
  let here = 0;
  (d.sections || []).forEach(sec => {
    const host = _settingsSectionHost(sec.panel, sec.id) || box;
    host.appendChild(_setSectionEl(sec, host.hasAttribute("data-merged")));
    if (host === box) here += 1;
  });
  if (!here) {
    box.innerHTML = '<div class="remaining">Every structured form is rendered inside its own ' +
      'Settings panel (Hooks · Harness · Tools · Models · Subagents · MCP · Knowledge). ' +
      'This Config panel is the backup surface.</div>';
  }
  if (ded) {
    const rows = [];
    Object.keys(d.dedicated || {}).forEach(f => Object.keys(d.dedicated[f]).forEach(p =>
      rows.push("<code>" + esc(f) + "</code>" + (p === "*" ? "" : " ▸ " + esc(p)) +
                " → " + esc(d.dedicated[f][p]))));
    ded.innerHTML = '<div class="remaining">Already owned by a dedicated panel — deliberately not duplicated here:</div>' +
      '<div class="remaining" style="margin-top:6px;line-height:1.7">' + rows.join("<br>") + '</div>';
  }
}
function _setSectionValues(card, sec) {
  const values = {};
  (sec.fields || []).forEach(f => {
    // 2026-11-05: a field flagged `owned` is written by ANOTHER control of the same
    // panel (the live re-ranker picker). It is deliberately left OUT of this form's
    // payload: a save here can then never revert the value the picker wrote.
    const el = card.querySelector('[data-path="' + f.path + '"]');
    if (el && el.hasAttribute("data-owned")) return;
    values[f.path] = _setReadField(card, f);
  });
  return values;
}
/* A field can be valid on its own yet wrong TOGETHER with another one: the
   compaction policy needs target < trigger, but each box only knows its own
   bounds (trigger 50 + target 55 are both "valid" alone). Without a guard the
   form lets the combo in and every auto-save then fails with a post-hoc
   "not saved" — the button looks broken. The guard below disables the save
   and says WHY before anything is posted. */
function _compactionComboError(trigger, target) {
  const tr = Number(trigger), ta = Number(target);
  if (!Number.isFinite(tr) || !Number.isFinite(ta)) return "";
  if (ta < 0 || tr <= 0) return "";
  if (ta >= tr)
    return "auto target (%) must be below auto trigger (%) — lower the target or raise the trigger";
  return "";
}
function _secComboError(card, sec) {
  if (!card || !sec || sec.id !== "compaction") return "";
  const tr = card.querySelector('[data-path="trigger_pct"]');
  const ta = card.querySelector('[data-path="target_pct"]');
  if (!tr || !ta) return "";
  const combo = _compactionComboError(tr.value, ta.value);
  if (combo) return combo;
  const fl = card.querySelector('[data-path="keep_recent_min_tokens"]');
  if (fl) {
    const fv = Number(fl.value);
    if (!Number.isFinite(fv) || fv < 0 || fv > 200000)
      return "keep recent tail floor (tokens) must be between 0 and 200000 — 0 keeps the message count only";
  }
  return "";
}
function _syncSectionDirty(card, sec) {
  const save = card.querySelector("[data-save]");
  if (!save) return false;
  const isDirty = JSON.stringify(_setSectionValues(card, sec)) !== card._savedValues;
  save.disabled = !isDirty;
  if (card._saving) save.disabled = true;
  save.classList.toggle("dirty", isDirty);
  save.title = isDirty ? "save changed settings" : "no changes to save";
  const combo = _secComboError(card, sec);
  if (combo) {
    save.disabled = true;
    save.classList.remove("dirty");
    save.title = combo;
    const msg = card.querySelector("[data-msg]");
    if (msg) msg.textContent = combo;
    if (typeof _autoSaveChip === "function") _autoSaveChip(save, false);
    return false;
  }
  // 2026-12-05: a structured section auto-saves like every other settings value
  // (`_scheduleAutoSave`); its control shows the save STATE, not a button to click.
  if (typeof _autoSaveChip === "function") _autoSaveChip(save, isDirty);
  return isDirty;
}
function _settingsFileLinks(files) {
  return (files || []).map(path =>
    '<a href="#" class="filelink" data-config-file="' + esc(path) +
    '" title="open ' + esc(path) + ' in the editor">' + esc(path) + "</a>").join(" · ");
}
function _setSectionEl(sec, merged) {
  const card = document.createElement("div");
  // 2026-11-05: MERGED — the section shares the card of a live picker that already
  // names it (`data-merged` on its host). A card inside a card was the defect this
  // panel kept showing; a merged form is a SHEET, so it gets the plain class.
  card.className = merged ? "set-merged" : "card";
  if (!merged) card.style.marginBottom = "10px";
  card.dataset.file = sec.file; card.dataset.sid = sec.id;
  const files = (sec.files && sec.files.length) ? sec.files : ["config/" + sec.file];
  // 2026-12-16: no special second-list heading any more — the routing
  // table is the Config-panel backup of the one list and carries its own
  // title/help from the schema.
  const secTitle = sec.title;
  const secHelp = sec.help;
  // D4: ONLY the providers section (id/file providers.yaml) gets a collapse
  // toggle on its header — generic renderer, active for that one section, so
  // the blast radius is that card alone. Default OPEN; the choice persists in
  // localStorage under the same key the static Providers card uses
  // (17-settings-window.js toggleProvidersCard).
  const isProviders = sec.id === "providers" || sec.file === "providers.yaml";
  const provCollapsed = isProviders && (() => {
    try { return localStorage.getItem("sf_set_collapsed_providers") === "1"; } catch (e) { return false; }
  })();
  // 3327d69a9405: the actions sit in the header row (right-aligned), not on a second row.
  if (!merged) {
    card.innerHTML = '<div class="set-hd">' +
      '<div class="set-t"' + (secHelp ? ' title="' + _attr(secHelp) + '"' : "") + '>' +
      esc(secTitle) +
      ' <span class="remaining" data-config-files>· ' + _settingsFileLinks(files) + '</span></div>' +
      '<div class="set-acts">' +
      (isProviders
        ? '<button class="ghost" data-providers-toggle aria-expanded="' + (provCollapsed ? "false" : "true") +
          '" title="collapse or reopen the whole Providers section — the choice is remembered (localStorage)">' +
          (provCollapsed ? "▸" : "▾") + "</button>"
        : "") +
      '<button class="ghost config-save" data-save disabled>save ' + esc(sec.id) + "</button>" +
      '<span data-msg class="remaining" role="status" aria-live="polite"></span>' +
      "</div></div>" +
      '<div class="hrow" data-fields></div>' +
      // 2026-12-16 (operator): every card carries its one-line plain-language
      // description VISIBLY — a tooltip is not an explanation. First sentence of
      // the section help, nothing more. 2026-12-17: it was gated to the Models
      // panel, so the Tools cards ("Marketplace categories": "i dont understand")
      // kept their explanation in a hover title nobody reads.
      (secHelp
        ? '<div class="remaining" data-sec-desc style="margin:2px 0 6px">' +
          esc(String(secHelp).split(". ")[0] + ".") + "</div>"
        : "");
  } else {
    // MERGED (2026-11-05): the card above is the header — it already names the stage,
    // links no file and carries no second save chip — so this adds the fields and ONE
    // save, in a footer row.
    card.innerHTML = '<div class="hrow" data-fields></div>' +
      '<div class="set-acts set-foot">' +
      '<button class="ghost config-save" data-save disabled>save ' + esc(sec.id) + "</button>" +
      '<span data-msg class="remaining" role="status" aria-live="polite"></span>' +
      "</div>";
  }
  const box = card.querySelector("[data-fields]");
  if (sec.id === "routing") _setRoutingFields(box, sec);
  else (sec.fields || []).forEach(f => box.appendChild(_setFieldEl(f, (sec.values || {})[f.path])));
  if (isProviders && !merged) {
    box.hidden = provCollapsed;
    const toggle = card.querySelector("[data-providers-toggle]");
    if (toggle) toggle.addEventListener("click", () => {
      box.hidden = !box.hidden;
      try { localStorage.setItem("sf_set_collapsed_providers", box.hidden ? "1" : "0"); } catch (e) {}
      toggle.textContent = box.hidden ? "▸" : "▾";
      toggle.setAttribute("aria-expanded", box.hidden ? "false" : "true");
    });
  }
  card._savedValues = JSON.stringify(_setSectionValues(card, sec));
  card._saving = false;
  card.addEventListener("click", e => {
    const link = e.target instanceof Element ? e.target.closest("[data-config-file]") : null;
    if (!link) return;
    e.preventDefault();
    openInEditor(link.dataset.configFile, { mode: "code" });
  });
  card.addEventListener("input", () => _syncSectionDirty(card, sec));
  card.addEventListener("change", () => _syncSectionDirty(card, sec));
  card.addEventListener("click", e => {
    const target = e.target instanceof Element ? e.target : e.target.parentElement;
    const button = target && target.closest("button");
    if (button && !button.hasAttribute("data-save")) {
      setTimeout(() => _syncSectionDirty(card, sec), 0);
    }
  });
  _syncSectionDirty(card, sec);
  card.querySelector("[data-save]").onclick = () => saveSettingsSection(card, sec);
  // 6142e7117962: the ✨ control belongs on the SAME row as save (it used to be a second
  // full-width button under it). K-5: the registry decides whether this section gets
  // one at all — a section with no generate surface simply has none.
  const _sid = SETTINGS_GEN[sec.id];
  if (_sid) {
    const _ta = card.querySelector("textarea");
    if (_ta) {
      mountSparkle(card.querySelector(".set-acts") || card, _sid,
                   { field: _ta, context: () => ({ file: sec.file, section_id: sec.id }) });
    }
  }
  return card;
}
/* v654: Routing is a TABLE — role · model · pattern · fallbacks — one row per
   role. It used to render as `chat · model`, `chat · pattern`, `chat ·
   fallbacks`, `agent · model` … in one wrapping soup, each fallback list a
   3-row textarea (operator: "routing è disordinatissima e non si capisce
   niente"). `subagent` keeps only `pattern`: its model + fallbacks are owned by
   Settings ▸ Subagents, so the row points there instead of duplicating them.
   v655: the model of `summarizer` / `architect` is ALSO owned elsewhere —
   by the live pickers at the top of this panel (one writer each) — so that cell
   is a read-only pointer, and the table stays the ONE place for pattern +
   fallbacks.
   D4: that ownership now covers EVERY role — the Model per stage grid at the
   top of this panel is generated from GET /api/routing and is the ONE writer
   of every role's model — so EVERY model cell below is the same read-only
   pointer, and this table (the Config-panel backup of the one list,
   same live file) stays the ONE place for pattern + fallbacks. */
const RT_PICKER_OWNED = "set in Settings ▸ Models — the one list, live";
function _setRoutingFields(box, sec) {
  const vals = sec.values || {};
  const roles = [], seen = {};
  (sec.fields || []).forEach(f => {
    const m = String(f.path).match(/^roles\.([^.]+)\.([^.]+)$/);
    if (!m) return;
    if (!seen[m[1]]) { seen[m[1]] = { name: m[1], fields: {} }; roles.push(seen[m[1]]); }
    seen[m[1]].fields[m[2]] = f;
  });
  const grid = document.createElement("div");
  grid.className = "rt-grid";
  grid.style.flex = "1 1 100%";
  grid.innerHTML = '<span class="rt-hd">role</span><span class="rt-hd">model</span>' +
    '<span class="rt-hd">pattern</span><span class="rt-hd">fallbacks</span>';
  const CELLS = [["model", "openrouter:vendor/model"], ["pattern", "local roster substring"],
                 ["fallbacks", "ref, ref, …"]];
  roles.forEach(r => {
    const name = document.createElement("span");
    name.className = "rt-role";
    name.textContent = r.name;
    name.title = "roles." + r.name + " in config/routing.yaml";
    grid.appendChild(name);
    CELLS.forEach(cell => {
      const key = cell[0];
      const f = r.fields[key];
      if (!f) {
        const na = document.createElement("span");
        na.className = "remaining";
        na.textContent = key === "pattern" ? "—"
          : (key === "model" ? RT_PICKER_OWNED : "Settings ▸ Subagents");
        na.title = key === "pattern" ? "this role has no pattern"
          : (key === "model" ? "read-only: " + RT_PICKER_OWNED
             : "this value is owned by Settings ▸ Subagents — one value, one place");
        grid.appendChild(na);
        return;
      }
      if (key === "model") {
        const inp = document.createElement("input");
        inp.className = "inp u-p610 u-fs12";
        inp.id = "rt-" + f.path.replace(/\./g, "-");
        inp.dataset.path = f.path;
        inp.dataset.type = f.type;
        inp.setAttribute("aria-label", r.name + " " + key);
        inp.disabled = true;
        inp.value = String(vals[f.path] == null ? "" : vals[f.path]);
        // disabled but still carrying data-path: the save round-trips the value
        // UNCHANGED (a missing element would wipe it to empty), while the only
        // writer stays the live picker above.
        inp.title = "read-only: " + RT_PICKER_OWNED +
          " — edit it there; this row keeps pattern + fallbacks";
        grid.appendChild(inp);
        return;
      }
      const inp = document.createElement("input");
      inp.className = "inp u-p610 u-fs12";
      inp.id = "rt-" + f.path.replace(/\./g, "-");
      inp.dataset.path = f.path;
      inp.dataset.type = f.type;
      inp.setAttribute("aria-label", r.name + " " + key);
      if (f.type === "strlist") inp.dataset.sep = ",";
      inp.placeholder = f.placeholder || cell[1];
      inp.title = f.help || (r.name + " · " + key);
      inp.value = f.type === "strlist"
        ? (Array.isArray(vals[f.path]) ? vals[f.path].join(", ") : "")
        : String(vals[f.path] == null ? "" : vals[f.path]);
      grid.appendChild(inp);
    });
  });
  box.appendChild(grid);
  const g = (sec.fields || []).find(f => f.path === "default_fallbacks");
  if (g) {
    const wrap = document.createElement("label");
    wrap.className = "remaining u-mt8";
    wrap.style.flex = "1 1 100%";
    wrap.title = "fallback chain tried when a role has no route left";
    wrap.textContent = "global fallbacks ";
    const inp = document.createElement("input");
    inp.className = "inp u-p610 u-fs12";
    inp.id = "rt-default-fallbacks";
    inp.style.marginLeft = "6px";
    inp.dataset.path = g.path;
    inp.dataset.type = "strlist";
    inp.dataset.sep = ",";
    inp.placeholder = "ref, ref, …";
    inp.value = Array.isArray(vals[g.path]) ? vals[g.path].join(", ") : "";
    wrap.appendChild(inp);
    box.appendChild(wrap);
  }
  // 2026-12-11 (100% WebUI<->config sync): the table above owns roles.* and the
  // global fallbacks only. Any OTHER routing field (quota cooldown, cost lock)
  // renders here generically — a declared schema field with no control is a
  // knob the form can never save, which reads exactly like "the save is lost".
  (sec.fields || []).forEach(f => {
    if (String(f.path).startsWith("roles.") || f.path === "default_fallbacks") return;
    box.appendChild(_setFieldEl(f, vals[f.path]));
  });
}
function _setFieldEl(f, val) {
  const wrap = document.createElement("div");
  wrap.className = "set-f";
  // 94d1bdc3d0b0: a field can declare itself full-width (`wide`) so it does not leave a
  // half-empty row next to a textarea-sized neighbour.
  if (f.wide) wrap.classList.add("wide");
  const tip = f.help ? ' title="' + esc(f.help) + '"' : "";
  const dp = ' data-path="' + esc(f.path) + '"';
  if (f.owned) {
    // 2026-11-05: a value written by ANOTHER control of the panel — the live
    // re-ranker picker writes `rerank.yaml model` — renders as a pointer, never
    // as a second input, and stays out of this form's save payload (see
    // _setSectionValues). ONE writer per value.
    wrap.className = "set-owned wide";
    wrap.setAttribute("data-path", f.path);
    wrap.setAttribute("data-owned", "1");
    wrap.title = f.help || "written by another control on this panel";
    wrap.innerHTML = esc(f.label) + ' · <code>' +
      esc(val == null || val === "" ? "(none)" : String(val)) + "</code>";
    return wrap;
  }
  if (f.type === "rows") {
    wrap.classList.add("wide");
    const head = document.createElement("div");
    head.className = "remaining"; head.style.marginBottom = "4px";
    head.textContent = f.label + (f.help ? " — " + f.help : "");
    wrap.appendChild(head);
    const list = document.createElement("div");
    list.dataset.rowlist = f.path;
    (Array.isArray(val) ? val : []).forEach(r => list.appendChild(_setRowEl(f, r)));
    wrap.appendChild(list);
    const add = document.createElement("button");
    add.className = "ghost"; add.textContent = "+ add " + (f.item_label || "row");
    add.onclick = () => list.appendChild(_setRowEl(f, {}));
    wrap.appendChild(add);
    return wrap;
  }
  if (f.type === "bool") {
    wrap.innerHTML = '<label class="remaining u-df u-g6 u-aic u-ptr"' + tip + '>' +
      '<input type="checkbox"' + dp + ' data-type="bool"' + (val ? " checked" : "") + "> " +
      esc(f.label) + "</label>";
    return wrap;
  }
  if (f.type === "int" || f.type === "float") {
    wrap.innerHTML = "<label" + tip + ">" + esc(f.label) +
      ' <input type="number"' + dp + ' data-type="' + f.type + '" step="' +
      (f.type === "float" ? "0.01" : "1") + '"' +
      (f.min != null ? ' min="' + f.min + '"' : "") +
      (f.max != null ? ' max="' + f.max + '"' : "") +
      ' value="' + esc(val == null ? "" : val) + '"></label>';
    return wrap;
  }
  if (f.type === "select") {
    // An option is a plain string (value === label) OR a [value, label] pair — the pair
    // lets a picker STORE a machine id while SHOWING a human name (e.g. a voice pack id
    // with its readable label). Both shapes compare against the current value the same.
    const opts = (f.options || []).map(o => {
      const v = Array.isArray(o) ? o[0] : o;
      const lbl = Array.isArray(o) ? (o[1] == null ? o[0] : o[1]) : o;
      return '<option value="' + esc(v) + '"' +
        (String(val) === String(v) ? " selected" : "") +
        ">" + esc(lbl) + "</option>";
    }).join("");
    wrap.innerHTML = "<label" + tip + ">" + esc(f.label) +
      ' <select' + dp + ' data-type="select">' + opts + "</select></label>";
    return wrap;
  }
  if (f.type === "strlist") {
    wrap.style.flex = "1 1 100%";
    wrap.innerHTML = "<label" + tip + ">" + esc(f.label) +
      ' <textarea' + dp + ' data-type="strlist" rows="3" spellcheck="false" ' +
      'style="width:100%;font-family:ui-monospace,monospace;font-size:12px">' +
      esc((Array.isArray(val) ? val : []).join("\n")) + "</textarea></label>";
    return wrap;
  }
  if (f.type === "textarea") {
    wrap.style.flex = "1 1 100%";
    wrap.innerHTML = "<label" + tip + ">" + esc(f.label) +
      ' <textarea' + dp + ' data-type="textarea" rows="' + (f.rows || 6) + '" ' +
      'style="width:100%;font-family:ui-monospace,monospace;font-size:12px">' +
      esc(val == null ? "" : val) + "</textarea></label>";
    return wrap;
  }
  wrap.innerHTML = "<label" + tip + ">" + esc(f.label) +
    ' <input type="text"' + dp + ' data-type="text" value="' + esc(val == null ? "" : val) +
    '"' + (f.placeholder ? ' placeholder="' + esc(f.placeholder) + '"' : "") + "></label>";
  return wrap;
}
function _setRowEl(f, row) {
  const card = document.createElement("div");
  card.dataset.row = "1";
  card.className = "set-row";
  const head = document.createElement("div");
  head.className = "set-row-hd";
  const ttl = document.createElement("span");
  ttl.className = "set-row-t";
  const del = document.createElement("button");
  del.type = "button";
  del.className = "ghost set-row-x";
  del.textContent = "remove";
  del.setAttribute("aria-label", "remove this " + (f.item_label || "row"));
  del.onclick = () => card.remove();
  head.appendChild(ttl);
  head.appendChild(del);
  card.appendChild(head);
  const grid = document.createElement("div");
  grid.className = "hrow";
  (f.item || []).forEach(sub => grid.appendChild(_setFieldEl(sub, row ? row[sub.path] : null)));
  card.appendChild(grid);
  // 2026-12-17 (operator: "i dont understand"): every row carried the SAME generic
  // title ("area"), so fourteen identically-bordered boxes read as one wall with
  // no way to tell which is which. The row's own NAME is its title now, live while
  // typing; an unnamed row says so instead of pretending to be an "area".
  // A card whose row has no `name` sub-field (the hooks card starts with `event`)
  // still gets a real title: its first control's value, else its generic label.
  const titleEl = grid.querySelector('[data-path="name"]')
    || (f.item || []).map(s => grid.querySelector('[data-path="' + s.path + '"]')).find(Boolean);
  const sync = () => {
    const v = titleEl ? String(titleEl.value || "").trim() : "";
    ttl.textContent = v || ("new " + (f.item_label || "row"));
    ttl.classList.toggle("unnamed", !v);
  };
  if (titleEl) titleEl.addEventListener("input", sync);
  sync();
  return card;
}
function _setReadField(root, f) {
  if (f.type === "rows") {
    const list = root.querySelector('[data-rowlist="' + f.path + '"]');
    const out = [];
    (list ? list.querySelectorAll("[data-row]") : []).forEach(rowEl => {
      const row = {};
      (f.item || []).forEach(sub => { row[sub.path] = _setReadField(rowEl, sub); });
      out.push(row);
    });
    return out;
  }
  const el = root.querySelector('[data-path="' + f.path + '"]');
  if (!el) return f.type === "bool" ? false : (f.type === "strlist" || f.type === "rows" ? [] : "");
  if (f.type === "bool") return !!el.checked;
  if (f.type === "int" || f.type === "float") return el.value === "" ? 0 : Number(el.value);
  if (f.type === "strlist") {
    // v654: a one-line list (the Routing table) separates with a comma; the
    // textarea keeps one item per line.
    const sep = (el.dataset && el.dataset.sep) || "\n";
    return String(el.value || "").split(sep).map(s => s.trim()).filter(Boolean);
  }
  return el.value;
}
async function saveSettingsSection(card, sec) {
  const combo = _secComboError(card, sec);
  if (combo) {
    const msg = card.querySelector("[data-msg]");
    if (msg) msg.textContent = combo;
    _syncSectionDirty(card, sec);
    return;
  }
  const values = _setSectionValues(card, sec);
  const isDirty = JSON.stringify(values) !== card._savedValues;
  if (!isDirty) { _syncSectionDirty(card, sec); return; }
  card._saving = true;
  _syncSectionDirty(card, sec);
  const msg = card.querySelector("[data-msg]");
  if (msg) msg.textContent = "saving…";
  try {
    const r = await api("POST", "/api/settings", { file: sec.file, values });
    if (!r || !r.ok) { if (msg) msg.textContent = "not saved — " + ((r && r.error) || "?"); return; }
    card._savedValues = JSON.stringify(r.values || values);
    if (Array.isArray(r.files)) {
      const fileList = card.querySelector("[data-config-files]");
      if (fileList) fileList.innerHTML = "· " + _settingsFileLinks(r.files);
    }
    if (msg) msg.textContent = "saved — live now";
    if (typeof toast === "function") toast(sec.file + ": saved", "ok");
  } catch (e) { if (msg) msg.textContent = String(e); }
  finally {
    card._saving = false;
    _syncSectionDirty(card, sec);
  }
}
async function compactNow(sid) {
  const S = _commandTarget(sid, "compact");
  if (!S) return;
  const btn = $("compactBtn");
  if (btn) { btn.textContent = "compacting…"; btn.classList.add("busy"); }
  // 2026-11-08: the chat row is shown for the WHOLE request — the POST returns only
  // when the server has finished compacting, so the row is the real run, not a timer.
  compactBarShow(S, "compacting context");
  // 2026-12-08 (operator: *"i send message in msg box while compacting and it disappeared"*):
  // from here until the repaint below finishes, this session is BUSY but has no TURN —
  // the composer must queue instead of sending. Bracketed, so every exit path releases it.
  compactionBegin(S);
  let r = {};
  try { r = await api("POST", "/api/context/compact", { session: S }); }
  finally {
    compactBarClear(S);
    if (btn) { btn.textContent = "compact"; btn.classList.remove("busy"); }
  }
  try {
    // JAG-461: Stop aborts a running compaction server-side -> the transcript is
    // UNCHANGED. Say so instead of pretending a compaction happened.
    if (r && r.aborted) { toast("compaction aborted — context unchanged", "warn"); return; }
    if (r && r.error) { toast(r.error, "err"); return; }
    if (!r || !r.compacted) { toast("nothing to compact in this session", "warn"); return; }
    const kind = r.summary === "llm" ? ("llm:" + (r.summarizer || "?"))
      : (r.summary === "extractive" ? "local fallback (summarizer model unavailable)"
         : (r.summary || "—"));
    // 2026-11-29 (operator): the outcome shows the ENTITY of the compaction, not only the
    // message count — "10k → 2k tokens" from the SAME numbers the marker/header use.
    const _sz = (typeof r.tokens_before === "number")
      ? (" · " + _shortTok(r.tokens_before) + " \u2192 " + _shortTok(r.tokens_after) + " tokens") : "";
    toast("🗜 compacted " + r.compacted + " message(s)" + _sz + " · " + kind,
          r.summary === "extractive" ? "warn" : "ok");
    // The visible proof is the persisted `compact` card replayed from the transcript.
    // A switch during the request owns a DIFFERENT view: never wipe it.
    if (S !== sessionId) return;
    $("log").innerHTML = ""; _resetChatTree(); loadHistory(); loadCtx();
  } finally {
    // 2026-12-08: the LAST thing, AFTER the repaint — releasing the flag is what drains
    // the queue, and a flush started before the wipe above would have its own new turn's
    // bubble erased by it ("first compact, THEN the message").
    compactionEnd(S);
  }
}

/* ---- plan / tasks ---- */

// M3: module exports
export { _gateValue, gateSync, gateEnroll, _gateOwner, _compactionComboError, _secComboError, CFG_AUTOSAVE_MS, CFG_MANUAL_SAVES, _autoSaveTimers, _lastCfgSaveAt, _autoSaveBtn, _autoSaveChip, _autoSaveTarget, _scheduleAutoSave, _cfgFilesAt, _cfgFileLoadedName, _cfgFileBaseline, _cfgFileSaving, _cfgFileHasDraft, _cfgFileDirty, _syncConfigFileSaveState, _cfgOpenOverlay, loadConfigFiles, loadConfigFile, reloadConfigFile, saveConfigFile, _settingsSectionHost, loadSettingsForms, _setSectionValues, _syncSectionDirty, _settingsFileLinks, _setSectionEl, RT_PICKER_OWNED, _setRoutingFields, _setFieldEl, _setRowEl, _setReadField, saveSettingsSection, compactNow };

// M3: globals for inline handlers / classic assets
window.loadConfigFile = loadConfigFile;

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { compactNow, loadConfigFile, reloadConfigFile, saveConfigFile });
