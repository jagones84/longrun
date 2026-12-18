/* JAG-415 + JAG-2.9: automatic indexing — a background pass keeps the workspace
   index warm (memory/autoidx.py), and a quick incremental refresh still runs right
   before an agent searches so it never reads a stale or half-built index. */

// M3: cross-module imports
import { $, sessionId, R, uiIcon } from './01-core.js';
import { authQS, scroll } from './03-pwa.js';
import { copyText, toast } from './06-composer.js';
import { _rawUrl, api, send } from './08-slash-send.js';
import { _modelShort } from './14-models-approvals.js';
import { _probeVerdict, confirmDelete } from './16-tools-panels.js';
import { openSettings, settingsWin } from './17-settings-window.js';
import { _ago } from './18-inspector.js';
import { _artObserveThumbs, _attr, _short } from './20-git.js';
import { _isImage, mdToHtml, openInEditor, showImage } from './21-diff-markdown.js';

async function loadIndexCfg() {
  try { const c = await api("GET", "/api/index/config"); const cfg = (c && c.config) || c || {}; const el = $("cbAutoIndex"); if (el) el.checked = cfg.auto_index !== false; } catch (e) {}
}
{ const el = $("cbAutoIndex"); if (el) el.onchange = async () => {
    const r = await api("POST", "/api/index/config", { auto_index: el.checked });
    if (typeof toast === "function") toast("automatic indexing " + ((r && r.auto_index) ? "on" : "off"), "ok");
  }; }

/* ---- JAG-403: EMBEDDING model catalogue + cost log ---- */
let emCatalogue = [];
async function emRefresh() {
  try {
    const r = await api("GET", "/api/embedding/models");
    emCatalogue = r.models || [];
    const sel = $("emModel");
    const cur = r.active || "";
    if (sel) {
      sel.innerHTML = '<option value="">(no model — lexical only)</option>' +
        emCatalogue.map(m => {
          const price = (m.price_per_mtok || 0) === 0
            ? " (free)" : (" $" + m.price_per_mtok + "/1Mt");
          return '<option value="' + _attr(m.id) + '">' + esc(m.label) +
                 " · " + m.dim + "d" + esc(price) + "</option>";
        }).join("");
      sel.value = cur;
    }
    emRenderList();
  } catch (e) { /* ignore */ }
}
async function emSetActive() {
  const sel = $("emModel");
  if (!sel) return;
  const v = sel.value;
  try {
    const r = await api("POST", "/api/embedding/active", { model: v });
    if (typeof toast === "function") toast("active embedding: " + (v || "(lexical only)"), "ok");
    emCosts();
  } catch (e) { if (typeof toast === "function") toast("set failed: " + e, "err"); }
}
async function emTest() {
  const sel = $("emModel");
  const out = $("emTestOut");
  if (!sel || !out) return;
  const m = sel.value;
  out.textContent = "probing " + m + "…";
  try {
    const r = await api("GET", "/api/index/embed-test?model=" + encodeURIComponent(m));
    out.textContent = r.ok ? _probeVerdict(true, r.dim + "d · " + r.model)
      : _probeVerdict(false, "", r.error || "no endpoint");
  } catch (e) { out.textContent = "error: " + e; }
}
/* ---- 2026-11-05: the RETRIEVAL re-ranker. Same family as the embedding picker
   above it, so it reads and writes the same way: a live picker, one test, one
   verdict line. Only `rerank: true` refs are offered (GET /api/providers ▸
   rerank_models) — a chat model cannot answer /rerank, and the chat catalogue
   excludes these on purpose. ---- */
async function loadRerankModel() {
  const sel = $("rerankModel");
  if (!sel) return;
  try {
    const d = await api("GET", "/api/providers");
    const rows = (d && d.rerank_models) || [];
    let cur = "";
    try {
      const s = await api("GET", "/api/settings");
      const sec = ((s && s.sections) || []).find(x => x.id === "rerank");
      cur = ((sec && sec.values) || {}).model || "";
    } catch (e) { /* the roster still renders; the selection falls back to the value */ }
    const groups = {};
    rows.forEach(m => {
      const g = groups[m.provider] = groups[m.provider] || { name: m.name || m.provider, items: [] };
      g.items.push(m);
    });
    const opts = Object.keys(groups).map(pid => {
      const g = groups[pid];
      return '<optgroup label="' + _attr(g.name) + '">' + g.items.map(m =>
        '<option value="' + _attr(m.ref) + '"' + (m.ref === cur ? " selected" : "") + '>' +
        esc(m.id) + (m.available ? "" : " · no key") + "</option>").join("") + "</optgroup>";
    }).join("");
    sel.innerHTML = '<option value="">(none — rank fusion only)</option>' + opts;
    sel.value = cur;
    if (cur && sel.value !== cur) {
      // configured but no longer declared in providers.yaml: keep it selectable so
      // the form shows what the harness is REALLY using instead of silently
      // snapping the picker to a different model.
      const o = document.createElement("option");
      o.value = cur;
      o.textContent = cur + " · not declared in providers.yaml";
      sel.appendChild(o);
      sel.value = cur;
    }
  } catch (e) { /* the picker must never break the panel */ }
}
/* 2026-12-18 (operator: "devi aggiungere anche il modello da usare per la
   trascrizione … small large medium … config sincronizzato con la WebUI"): the
   microphone's whisper model, chosen HERE like the re-ranker above. The options come
   from the ONE schema the backend declares (settings ▸ voice.yaml, whose select is
   fed by the whisper cache on disk), and the write goes through POST /api/settings
   into data/voice.overlay.yaml — voice.stt_config is mtime-cached, so the NEXT
   transcription loads the new weights with no restart. */
async function loadSttModel() {
  const sel = $("sttModel");
  if (!sel) return;
  const out = $("sttResult");
  try {
    const s = await api("GET", "/api/settings");
    const sec = ((s && s.sections) || []).find(x => x.id === "voice");
    const f = sec && (sec.fields || []).find(x => x.path === "model");
    const cur = ((sec && sec.values) || {}).model || "";
    const opts = ((f && f.options) || [""]).slice();
    sel.innerHTML = opts.map(o => '<option value="' + _attr(o) + '"' +
      (o === cur ? " selected" : "") + ">" +
      esc(o || "auto (hardware default)") + "</option>").join("");
    if (cur && !opts.includes(cur)) {
      const o = document.createElement("option");
      o.value = cur;
      o.textContent = cur + " · weights not on disk";
      sel.appendChild(o);
    }
    sel.value = cur;
    const dev = $("sttDevice");
    if (dev) dev.textContent = "device: " + (((sec && sec.values) || {}).device || "auto");
  } catch (e) { /* the picker must never break the panel */ }
  if (out) out.textContent = "";
}
async function saveSttModel() {
  const sel = $("sttModel");
  const out = $("sttResult");
  if (!sel) return;
  const v = sel.value;
  try {
    const r = await api("POST", "/api/settings", { file: "voice.yaml", values: { model: v } });
    if (!r || !r.ok) {
      if (out) out.textContent = "not saved — " + ((r && r.error) || "?");
      return;
    }
    if (out) out.textContent = v ? ("saved: transcription = " + v) : "saved: transcription = auto";
    if (typeof toast === "function") toast("transcription: " + (v || "auto"), "ok");
  } catch (e) { if (out) out.textContent = "error: " + e; }
}
async function saveRerankModel() {
  const sel = $("rerankModel");
  const out = $("rerankResult");
  if (!sel) return;
  const v = sel.value;
  try {
    const r = await api("POST", "/api/settings", { file: "rerank.yaml", values: { model: v } });
    if (!r || !r.ok) {
      if (out) out.textContent = "not saved — " + ((r && r.error) || "?");
      return;
    }
    if (out) out.textContent = v ? ("saved: re-ranker = " + v) : "saved: re-ranking off";
    if (typeof toast === "function") toast("re-ranker: " + (v || "off"), "ok");
  } catch (e) { if (out) out.textContent = "error: " + e; }
}
async function rerankTest() {
  const sel = $("rerankModel");
  const out = $("rerankResult");
  if (!sel || !out) return;
  const ref = sel.value;
  if (!ref) { out.textContent = "no re-ranker selected"; return; }
  const b = document.querySelector('[data-call="rerankTest"]');
  if (b) b.disabled = true;
  out.textContent = _modelShort(ref) + " · testing…";
  try {
    const t = await api("POST", "/api/models/test", { ref });
    out.textContent = (t && t.ok)
      ? _probeVerdict(true, ((t.latency_ms || 0) / 1000).toFixed(1) + "s · " +
          (t.ranked_first ? "ranked the query's answer first" : "answered, order not checked"))
      : _probeVerdict(false, "", (t && t.error) || "no answer");
  } catch (e) { out.textContent = "error: " + e; }
  if (b) b.disabled = false;
}
async function emCosts() {
  try {
    const r = await api("GET", "/api/embedding/costs");
    const t = $("emCostTotal");
    if (t) t.textContent = "total so far: $" + (r.total_cost_usd || 0).toFixed(6) +
      "   total tokens: " + (r.total_tokens || 0);
    const bm = $("emCostByModel");
    if (bm) bm.innerHTML = (r.by_model || []).length
      ? ("<table class='ctx-mini' style='width:100%;font-size:12px'>" +
         "<tr><th align='left'>model</th><th align='right'>tokens</th><th align='right'>$ est+real</th><th align='right'>$ real (OR)</th></tr>" +
         r.by_model.map(m =>
           "<tr><td>" + esc(m.model) + "</td><td align='right'>" + m.tokens + "</td>" +
           "<td align='right'>$" + Number(m.total_cost_usd || 0).toFixed(6) + "</td>" +
           "<td align='right'>$" + (m.real_cost_usd || 0).toFixed(6) + "</td></tr>"
         ).join("") + "</table>")
      : '<div class="remaining">no embedding batches logged yet</div>';
    const bd = $("emCostByDay");
    if (bd) bd.innerHTML = (r.by_day || []).length
      ? ("<table class='ctx-mini' style='width:100%;font-size:12px'>" +
         "<tr><th align='left'>day</th><th align='right'>tokens</th><th align='right'>$</th></tr>" +
         r.by_day.map(d =>
           "<tr><td>" + esc(d.day) + "</td><td align='right'>" + d.tokens + "</td>" +
           "<td align='right'>$" + Number(d.cost_usd || 0).toFixed(6) + "</td></tr>"
         ).join("") + "</table>")
      : '';
  } catch (e) { /* ignore */ }
}
/* 76f64a41f747: the embedding cost log is real state; it needs a real exit. The CSV
   export is the only copy of the history, so the confirm says so. */
async function emCostsClear() {
  if (!await confirmDelete("wipe the whole embedding cost log? export the CSV first if you need the history")) return;
  try {
    const r = await api("DELETE", "/api/embedding/costs");
    toast("embedding costs: cleared " + ((r && r.cleared) || 0) + " batches");
  } catch (e) { toast("clear failed: " + e); }
  emCosts();
}
function emExportCsv() {
  // The API serves text/csv with Content-Disposition; we trigger a download.
  // JAG-431r4: window.open cannot send an Authorization header, so the token must
  // ride the query string — otherwise the export 401s whenever the server is
  // started with --token (the HTML/SSE URLs already carry it the same way).
  const u = (window.SF_BASE || "") + "/api/embedding/costs.csv" + (authQS() ? "?" + authQS() : "");
  const w = window.open(u, "_blank");
  if (!w && typeof toast === "function") toast("popup blocked — use the CLI: forge embedding costs", "warn");
}

/* ---- JAG-401: KNOWLEDGE base — GLOBAL notebooks of sources ---- */
let kbState = { notebook: "default" };
function _kbNb(name) { const e = $("kbNbName"); if (e) e.textContent = name || "Default"; }
async function kbStatus() {
  try {
    const s = await api("GET", "/api/knowledge/status");
    const meta = $("indexMeta");
    const ex = s.extractors || {};
    const exTxt = Object.keys(ex).filter(k => ex[k]).join(", ") || "none";
    // d7acd3275bf7: LABELLED numbers, one group per line. A run-on sentence with numbers
    // in the middle is what the operator calls disorder.
    if (meta) meta.innerHTML = (s.exists
      ? ("<div><b>" + (s.notebooks || 0) + "</b> notebooks · <b>" + (s.sources || 0) +
         "</b> sources · <b>" + (s.chunks || 0) + "</b> chunks · " +
         _fmtSize((s.size_kb || 0) * 1024) + "</div>" +
         "<div>embedding <b>" + esc(s.embed_model || "none (bm25 only)") + "</b>" +
         (s.embed_model ? (" · " + (s.embedded || 0) + "/" + (s.chunks || 0) + " embedded" + (s.dim ? (" · dim " + s.dim) : "")) : "") +
         "</div><div>extractors <b>" + esc(exTxt) + "</b>" +
         (ex.markitdown ? "" : " · install <code>markitdown</code> for the best PDF/DOCX fidelity") + "</div>")
      : "empty — create a notebook and add sources.");
    const st = $("indexStat"); if (st) st.textContent = s.exists ? ((s.sources || 0) + " sources") : "empty";
    return s;
  } catch (e) { const meta = $("indexMeta"); if (meta) meta.textContent = "error: " + e; }
}
async function kbLoadNotebooks() {
  const box = $("kbNotebooks"); if (!box) return;
  try {
    const r = await api("GET", "/api/knowledge/notebooks");
    const rows = r.notebooks || [];
    // JAG-403j: the collapsed summary shows the ACTIVE notebook + its source count.
    const act = rows.find(n => n.id === kbState.notebook) || rows[0];
    if ($("kbNbActive")) $("kbNbActive").textContent = act ? ("\u00b7 " + act.name + " (" + (act.sources || 0) + ")") : "";
    box.innerHTML = rows.map(n => {
      const sel = n.id === kbState.notebook;
      // c6ccdf53124a: one-line row — chip + NAME (text) + count + delete. The always-on
      // rename <input> and its ✓ are gone; the name itself opens the editor.
      return '<div class="kb-row' + (sel ? " kb-current" : "") + '">' +
        '<button class="ghost" style="padding:2px 7px' + (sel ? ";color:var(--acc);border-color:var(--acc)" : "") +
        '" data-use="' + _attr(n.id) + '" data-name="' + _attr(n.name) + '" title="use this notebook">' + (sel ? "●" : "○") + '</button>' +
        '<span class="kb-main kb-rename" data-unn="' + _attr(n.id) + '" title="click to rename this notebook">' + esc(n.name) + '</span>' +
        '<span class="kb-meta" title="sources in this notebook">' + _plural(n.sources || 0, "source") + '</span>' +
        (n.id === "default" ? "" : '<button class="ghost" style="padding:2px 6px" data-del="' + _attr(n.id) + '" title="delete notebook">' + uiIcon("trash") + '</button>') +
        '</div>';
    }).join("") || '<div class="remaining">no notebooks</div>';
    box.querySelectorAll("[data-use]").forEach(el => el.onclick = () => kbSelect(el.getAttribute("data-use"), el.getAttribute("data-name")));
    box.querySelectorAll("[data-unn]").forEach(el => el.onclick = () => kbRenameInline(el));
    box.querySelectorAll("[data-del]").forEach(el => el.onclick = () => kbDeleteNotebook(el.getAttribute("data-del")));
  } catch (e) { box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
function kbSelect(id, name) { kbState.notebook = id; _kbNb(name); kbLoadSources(); kbLoadNotebooks(); kbLoadSessions(); }
/* JAG-431r6b: session-scoped notebooks live in the same global DB but are flagged
   is_session=1 + owner=<session>. They are scoped to their owning session, excluded
   from the global corpus & notebook picker, and rendered here in a dedicated
   expandable panel. Selecting one behaves like any notebook (browse sources). */
async function kbLoadSessions() {
  const box = $("kbSessions"); if (!box) return;
  try {
    const r = await api("GET", "/api/knowledge/notebooks");
    const s = r.sessions || [];
    const cntEl = $("kbSessionCount");
    if (cntEl) cntEl.textContent = s.length ? ("· " + _plural(s.length, "session")) : "";
    box.innerHTML = s.map(n => {
      const sel = n.id === kbState.notebook;
      const owner = (n.owner || "");
      const cur = !!owner && owner === sessionId;
      return '<div class="kb-row' + (cur ? " kb-current" : "") + '" data-owner="' + _attr(owner) + '">' +
        '<button class="ghost" style="padding:2px 7px' + (sel ? ";color:var(--acc);border-color:var(--acc)" : "") +
        '" data-use="' + _attr(n.id) + '" data-name="' + _attr(n.name) + '" title="use this session notebook">' + (sel ? "●" : "○") + '</button>' +
        // c6ccdf53124a: a read-only field is a field: the name is text here too.
        '<span class="kb-main" title="' + _attr(owner) + '">' + esc(n.name) + '</span>' +
        (cur ? '<span class="kb-cur" title="the chat you are in right now">* current</span>' : '') +
        '<span style="color:var(--acc);border:1px solid var(--acc);border-radius:6px;padding:0 5px;font-size:10px" title="session-scoped notebook — ' + _attr(owner) + '">session</span>' +
        '<span class="kb-meta" title="sources in this notebook">' + _plural(n.sources || 0, "source") + '</span>' +
        '<button class="ghost" style="padding:2px 6px" data-del="' + _attr(n.id) + '" title="delete this session notebook (purges sources + chunks too)">' + uiIcon("trash") + '</button>' +
        '</div>';
    }).join("") || '<div class="remaining">no session notebooks (attach a PDF from chat with this session to create one)</div>';
    /* 2026-12-18 (operator): selecting a SESSION notebook must move the collapsed
       summary too — it stayed blank after the session ⋮ "Knowledge" redirect,
       because only the global list (kbSelect) repainted `#kbNbName`. */
    box.querySelectorAll("[data-use]").forEach(el => el.onclick = () => { kbState.notebook = el.getAttribute("data-use"); _kbNb(el.getAttribute("data-name")); kbLoadSources(); kbLoadSessions(); });
    box.querySelectorAll("[data-del]").forEach(el => el.onclick = () => kbDeleteNotebook(el.getAttribute("data-del")));
  } catch (e) { box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
/* JAG-526: the `* current` mark must track the chat the operator switches to.
   Re-render the session list only while Knowledge is the visible panel. */
function _kbSyncCurrent() {
  const w = $("settingsWin");
  if (!w || w.hidden) return;
  const cat = document.querySelector('#swMain .sw-cat[data-cat="knowledge"]');
  if (!cat || cat.hidden) return;
  kbLoadSessions();
}
/* JAG-526: the chat tools bar exposes THIS session's knowledge notebook. One
   click opens Settings ▸ Knowledge, expands "Session notebooks", selects the
   notebook whose `owner` is the live session (the id is deterministic on the
   server, so no guessing) and scrolls it into view. Without a match it says so
   instead of leaving the operator to scan every session's notebook.
   2026-12-18 (operator): the session ⋮ menu ("Knowledge") points at the ROW's
   session, which may not be the live one — `sid` is the owner to open, falling
   back to the live session when omitted. */
async function openSessionNotebook(sid) {
  const owner = sid || sessionId;
  if (!owner) { toast("no active session", "warn"); return; }
  openSettings("knowledge");
  const box = $("kbSessionBox");
  if (box) box.open = true;
  await kbLoadSessions();
  let hit = null;
  document.querySelectorAll("#kbSessions .kb-row").forEach(r => {
    if (!hit && r.dataset.owner === owner) hit = r;
  });
  if (hit) {
    const use = hit.querySelector("[data-use]");
    if (use) use.click();
  } else if (typeof toast === "function") {
    toast("no knowledge notebook for this session yet — attach a file to create it", "warn");
  }
  const anchor = box || $("kbSessions");
  if (anchor) anchor.scrollIntoView({block: "center", behavior: "smooth"});
}
/* 2026-12-18 (operator: "is it correctly wired?"): api() RETURNS {error} on a 4xx/5xx
   instead of throwing, so a rejected notebook/source action used to look like success.
   ONE place turns a transport throw OR an {error} payload into a visible toast. */
function _kbErr(op, r, e) {
  const msg = (r && r.error) || (e && (e.message || String(e))) || "unknown error";
  if (typeof toast === "function") toast(op + " failed: " + msg, "err");
}
async function kbCreateNotebook() {
  const name = $("kbNewName") ? $("kbNewName").value.trim() : "";
  if (!name) return;
  try { const r = await api("POST", "/api/knowledge/notebooks", { action: "create", name: name });
    if (r && r.error) { _kbErr("create notebook", r); return; }
    if ($("kbNewName")) $("kbNewName").value = "";
    if (r && r.id) { kbState.notebook = r.id; _kbNb(r.name); }
    kbLoadNotebooks(); kbLoadSources(); kbStatus();
  } catch (e) { _kbErr("create notebook", null, e); }
}
async function kbRenameNotebook(id, name) {
  try { const r = await api("POST", "/api/knowledge/notebooks", { action: "rename", id: id, name: String(name || "").trim() });
    if (r && r.error) { _kbErr("rename notebook", r); return; }
    kbLoadNotebooks();
  } catch (e) { _kbErr("rename notebook", null, e); }
}
/* c6ccdf53124a: open the rename editor IN PLACE on the name itself. Enter saves, Escape
   cancels, blur saves. The row keeps its one-line height while not being edited. */
function kbRenameInline(el){
  const id = el.getAttribute("data-unn");
  const before = el.textContent;
  const inp = document.createElement("input");
  inp.className = "inp kb-name";
  inp.setAttribute("data-unn", id);
  inp.value = before;
  el.replaceWith(inp);
  inp.focus(); inp.select();
  let done = false;
  const finish = (save) => {
    if (done) return; done = true;
    const val = inp.value.trim();
    if (!save || !val || val === before) { kbLoadNotebooks(); return; }
    kbRenameNotebook(id, val);
  };
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter"){ e.preventDefault(); finish(true); }
    else if (e.key === "Escape"){ e.preventDefault(); finish(false); }
  });
  inp.addEventListener("blur", () => finish(true));
}
async function kbDeleteNotebook(id) {
  const isSess = String(id).startsWith("sess-");
  const msg = isSess
    ? "delete this session notebook AND its sources/chunks? (the owning session loses its scoped KB)"
    : "delete this notebook and its sources?";
  if (typeof confirmDelete === "function" && !(await confirmDelete(msg))) return;
  try { const r = await api("POST", "/api/knowledge/notebooks", { action: "delete", id: id });
    if (r && r.error) { _kbErr("delete notebook", r); return; }
    if (kbState.notebook === id) { kbState.notebook = "default"; _kbNb("Default"); }
    kbLoadNotebooks(); kbLoadSessions(); kbLoadSources(); kbStatus();
  } catch (e) { _kbErr("delete notebook", null, e); }
}
/* d7acd3275bf7: one count helper — a number always carries its unit AND its number, with
   thousands grouped. "1 chunks" is the kind of small lie that makes a panel look
   unmaintained. */
function _plural(n, word) {
  const v = Number(n) || 0;
  return v.toLocaleString() + " " + word + (v === 1 ? "" : "s");
}
/* v657: ONE cycle + ONE colour for approval kinds — the same ternary lived in
   three places; when a policy value is added it must change here only. */
function nextApprovalKind(v) {
  return v === "auto" ? "required" : (v === "required" ? "denied" : "auto");
}
function approvalColor(v) {
  return v === "auto" ? "var(--ok)" : (v === "denied" ? "var(--err)" : "var(--warn)");
}
/* v657: one chunk-count span — the sources and the files list both built the
   same `<span class="kb-meta">N chunks</span>` fragment by hand. */
function _chunkSpan(n) {
  return '<span class="kb-meta" title="indexed chunks">' + _plural(n || 0, "chunk") + "</span>";
}
/* A source row: URLs become real hyperlinks (open in a new tab); file paths open
   in the editor (images in the image window, PDFs in the browser viewer).
   d7acd3275bf7: one grammar — `.kb-kind` chip, `.kb-main` object, `.kb-meta` count with
   its unit, `.kb-x` remove. No inline layout styles, so every row lines up. */
function _kbSourceRow(s) {
  const kind = esc(s.kind || "src");
  const ref = s.ref || "";
  const title = s.title || ref;
  const chunks = _chunkSpan(s.chunks);
  let label;
  if (/^https?:\/\//i.test(ref)) {
    label = '<a class="kb-main" href="' + _attr(ref) + '" target="_blank" rel="noopener noreferrer" ' +
      'title="' + _attr(ref) + '">' + esc(title) + "</a>";
  } else if (s.kind === "url" && ref) {
    label = '<a class="kb-main" href="' + _attr(ref) + '" target="_blank" rel="noopener noreferrer" ' +
      'title="' + _attr(ref) + '">' + esc(title) + "</a>";
  } else if (s.kind === "text") {
    // JAG-403h: a pasted-text / research-summary source has NO file — its `ref`
    // IS the title. Rendering it as a link produced a FALSE reference (the editor
    // tried to open a file named after the title and failed). Show it as text.
    label = '<span class="kb-main" title="indexed text (no file) — find it with Search">' +
      esc(title) + "</span>";
  } else if (ref) {
    label = '<a class="kb-main kbopen" href="#" data-ref="' + _attr(ref) + '" ' +
      'title="' + _attr(ref) + '">' + esc(title) + "</a>";
  } else {
    label = '<span class="kb-main remaining">' + esc(title) + "</span>";
  }
  return '<div class="kb-row">' +
    '<span class="kb-kind">' + kind + "</span>" + label + chunks +
    '<button class="kb-x" data-sid="' + _attr(s.id) + '" title="remove this source">✕</button></div>';
}
function _kbOpenRef(ref) {
  if (!ref) return;
  if (/^https?:\/\//i.test(ref)) { window.open(ref, "_blank", "noopener"); return; }
  if (_isImage(ref)) { showImage(_rawUrl(ref)); return; }
  if (/\.pdf$/i.test(ref)) { window.open(_rawUrl(ref), "_blank"); return; }
  openInEditor(ref);
}
function _kbWireSources(box) {
  box.querySelectorAll("[data-sid]").forEach(el =>
    el.onclick = () => kbRemoveSource(el.getAttribute("data-sid")));
  box.querySelectorAll(".kbopen").forEach(el =>
    el.onclick = (e) => { e.preventDefault(); _kbOpenRef(el.getAttribute("data-ref")); });
}
async function kbLoadSources() {
  const box = $("kbSources"); if (!box) return;
  kbState.view = "sources";
  box.innerHTML = '<div class="remaining">loading…</div>';
  try {
    const r = await api("GET", "/api/knowledge/sources?notebook=" + encodeURIComponent(kbState.notebook));
    const rows = r.sources || [];
    if (!rows.length) { box.innerHTML = '<div class="remaining">no sources in this notebook</div>'; return; }
    // A bounded window — a 100-URL import must not blow up the DOM. The CAP is
    // content-based (200 rows); the height is left to the panel's single scroll.
    const LIMIT = 200;
    const shown = rows.slice(0, LIMIT);
    const chunks = rows.reduce((n, s) => n + (s.chunks || 0), 0);
    const head = rows.length > LIMIT
      ? ('<div class="kb-meta" style="text-align:left;margin-bottom:4px">showing <b>' + shown.length +
         '</b> of <b>' + rows.length + '</b> sources</div>')
      : ('<div class="kb-meta" style="text-align:left;margin-bottom:4px"><b>' + _plural(rows.length, "source") +
         "</b> · " + _plural(chunks, "chunk") + "</div>");
    box.innerHTML = head + '<div class="kb-list">' +
      shown.map(_kbSourceRow).join("") + "</div>";
    _kbWireSources(box);
  } catch (e) { box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function kbAddSource() {
  const refs = $("kbRefs") ? $("kbRefs").value.trim() : "";
  if (!refs) return;
  const box = $("kbSources"); if (box) box.innerHTML = '<div class="remaining">fetching…</div>';
  try {
    const r = await api("POST", "/api/knowledge/sources", { notebook: kbState.notebook, refs: refs, session: sessionId || undefined });
    if (r && r.error) { if (box) box.innerHTML = '<div class="remaining">error: ' + esc(r.error) + "</div>"; return; }
    if ($("kbRefs")) $("kbRefs").value = "";
    kbLoadSources(); kbStatus();
  } catch (e) { if (box) box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function kbRemoveSource(sid) {
  try { const r = await api("POST", "/api/knowledge/sources", { remove: sid });
    if (r && r.error) { _kbErr("remove source", r); return; }
    kbLoadSources(); kbStatus();
  } catch (e) { _kbErr("remove source", null, e); }
}
async function kbReembed() {
  const box = $("kbSources");
  if (box) box.innerHTML = '<div class="remaining">embedding pending chunks…</div>';
  try {
    const r = await api("POST", "/api/knowledge/reembed", {});
    if (typeof toast === "function") {
      toast(r.ok ? ("re-embed: " + (r.embedded || 0) + "/" + (r.chunks || 0) + " vectors")
                 : ("re-embed failed: " + (r.error || "unknown")), r.ok ? "ok" : "err");
    }
    kbStatus(); kbLoadSources();
  } catch (e) { if (box) box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function kbFiles() {
  const box = $("kbSources"); if (!box) return;
  kbState.view = "files";
  box.innerHTML = '<div class="remaining">loading…</div>';
  try {
    const r = await api("GET", "/api/knowledge/files?notebook=" + encodeURIComponent(kbState.notebook));
    const rows = r.files || [];
    const chunks = rows.reduce((n, f) => n + (f.chunks || 0), 0);
    box.innerHTML = rows.length
      ? ('<div class="kb-meta" style="text-align:left;margin-bottom:4px"><b>' + _plural(rows.length, "file") +
         "</b> · " + _plural(chunks, "chunk") + "</div>" +
         '<div class="kb-list">' +
         rows.map(f => '<div class="kb-row">' +
           '<span class="kb-kind">file</span>' +
           '<a class="kb-main kbopen" href="#" data-ref="' + _attr(f.path) + '" title="' + _attr(f.path) + '">' +
           esc(f.path) + '</a>' + _chunkSpan(f.chunks) + '</div>').join("") + '</div>')
      : '<div class="remaining">no files in this notebook</div>';
    box.querySelectorAll(".kbopen").forEach(el =>
      el.onclick = (e) => { e.preventDefault(); _kbOpenRef(el.getAttribute("data-ref")); });
  } catch (e) { box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
/* d7acd3275bf7: the refresh control reloads WHAT IS ON SCREEN — the sources list or the
   files list. It used to always jump back to sources, so "↻ sources" silently
   changed the view it claimed to refresh. */
function kbRefresh() {
  if (kbState.view === "files") kbFiles(); else kbLoadSources();
}
/* Merged "Deep search · web → notebook": ONE topic bar; the "auto (agent)" checkbox
   switches between manual discover and the automated deep-search agent. */
function kbResearchMode() {
  const auto = !!($("kbAutoMode") && $("kbAutoMode").checked);
  const opts = $("kbAutoOpts"); if (opts) opts.hidden = !auto;
  const btn = $("kbResearchBtn"); if (btn) btn.innerHTML = auto ? "🧬 deep search" : "🔎 discover";
  const q = $("kbDiscoverQ");
  if (q) q.placeholder = auto ? "deep-search topic (e.g. kubernetes operator patterns)…" : "deep-search topic…";
  if (auto) { const c = $("kbCandidates"); if (c) c.innerHTML = ""; }
  else { const log = $("researchLog"); if (log) log.innerHTML = ""; }
}
function kbResearchGo() {
  if ($("kbAutoMode") && $("kbAutoMode").checked) kbStartResearch();
  else kbDiscover();
}
async function kbDiscover() {
  const q = $("kbDiscoverQ") ? $("kbDiscoverQ").value.trim() : "";
  const box = $("kbCandidates"); if (!box) return;
  if (!q) { box.innerHTML = ""; return; }
  box.innerHTML = '<div class="remaining">searching the web…</div>';
  try {
    const n = Math.max(1, Math.min(10, parseInt(($("researchN") && $("researchN").value) || "6", 10) || 6));
    const r = await api("POST", "/api/knowledge/discover", { q: q, n: n });
    const cs = r.candidates || [];
    if (!cs.length) { box.innerHTML = '<div class="remaining">' + esc(r.error || "no results") + "</div>"; return; }
    box.innerHTML = '<div class="remaining" style="margin-bottom:4px">' + esc(r.engine || "") + " · " + cs.length + " candidates</div>" +
      cs.map((c, i) => '<label style="display:flex;gap:6px;align-items:flex-start;margin-bottom:5px;font-size:11px">' +
        '<input type="checkbox" data-url="' + _attr(c.url) + '" checked>' +
        '<span style="flex:1;word-break:break-all"><b>' + esc(c.title || c.url) + '</b><br>' +
        '<a href="' + _attr(c.url) + '" target="_blank" rel="noopener" style="color:var(--acc)">' + esc(c.url) + '</a><br>' +
        '<span class="remaining">' + esc((c.snippet || "").slice(0, 180)) + "</span></span></label>").join("") +
      '<button class="ghost" onclick="kbImport()">⤓ import selected → ' + esc(($("kbNbName") ? $("kbNbName").textContent : "notebook")) + '</button>';
  } catch (e) { box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function kbImport() {
  const urls = Array.from(document.querySelectorAll('#kbCandidates [data-url]'))
    .filter(el => el.checked).map(el => el.getAttribute("data-url"));
  if (!urls.length) return;
  const box = $("kbCandidates"); if (box) box.innerHTML = '<div class="remaining">importing ' + urls.length + "…</div>";
  try {
    const r = await api("POST", "/api/knowledge/import", { notebook: kbState.notebook, urls: urls, session: sessionId || undefined });
    if (box) box.innerHTML = '<div class="remaining">imported ' + ((r && r.added) || 0) + " / " + urls.length + "</div>";
    kbLoadSources(); kbStatus();
  } catch (e) { if (box) box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function kbSearch() {
  const q = $("kbQuery") ? $("kbQuery").value.trim() : "";
  const box = $("kbResults");
  if (!q) { if (box) box.innerHTML = ""; return; }
  if (box) box.innerHTML = '<div class="remaining">searching…</div>';
  try {
    const r = await api("POST", "/api/knowledge/search", { q: q, notebook: kbState.notebook, k: 12, session: sessionId || undefined });
    const rows = r.results || [];
    box.innerHTML = rows.length
      ? ('<div class="remaining" style="margin-bottom:4px">' + esc(r.mode || "bm25") + " · " + rows.length + " hits · click a hit for full text</div>" +
         rows.map(x => '<div class="ctxitem kbopen" data-ref="' + _attr(x.ref || x.path) + '" data-title="' + _attr(x.title || "") + '">' +
           "<b>" + esc(x.title || x.ref || _short(x.path)) + ":" + (x.start || "") + "</b>" +
           '</div><div class="remaining" style="margin:0 0 6px 4px">' +
           esc((x.snippet || "").replace(/\n/g, " ").slice(0, 220)) + "</div>").join(""))
      : '<div class="remaining">no matches</div>';
    box.querySelectorAll(".kbopen").forEach(el =>
      el.onclick = () => _kbOpenChunk(el.getAttribute("data-ref"), el.getAttribute("data-title")));
  } catch (e) { if (box) box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function _kbOpenChunk(ref, title) {
  if (!ref) return;
  try {
    const r = await api("GET", "/api/knowledge/read?source=" + encodeURIComponent(ref) +
      "&notebook=" + encodeURIComponent(kbState.notebook) +
      (sessionId ? "&session=" + encodeURIComponent(sessionId) : ""));
    if (r && r.ok && (r.text || r.content)) {
      if (typeof toast === "function") toast((title || ref || "source") + " — full text loaded", "ok");
      const box = $("kbResults");
      if (box) {
        const full = String(r.text || r.content || "");
        const pre = document.createElement("div");
        pre.style.cssText = "white-space:pre-wrap;font-size:11px;margin:0 0 10px 4px;max-height:300px;overflow:auto;border-left:2px solid var(--acc);padding-left:8px";
        pre.textContent = full.slice(0, 20000);
        el_anchor(box, pre);
      }
      return;
    }
    _kbOpenRef(ref);
  } catch (e) { _kbOpenRef(ref); }
}
function el_anchor(box, node) { if (box && box.firstChild) box.insertBefore(node, box.firstChild); else if (box) box.appendChild(node); }
async function kbClear() {
  // JAG-403e: nuking the WHOLE knowledge base ALWAYS asks (never suppressed by
  // the "don't ask again" flag).
  if (typeof confirmDelete === "function" &&
      !(await confirmDelete("Delete the WHOLE knowledge base? Every notebook and every source will be lost.", true))) return;
  try { const r = await api("POST", "/api/knowledge/clear", {});
    if (r && r.error) { _kbErr("clear knowledge base", r); return; }
    kbLoadNotebooks(); kbLoadSources(); kbStatus();
  } catch (e) { _kbErr("clear knowledge base", null, e); }
}
async function researchModelLs() {
  // b45a709c376e: ONE writer (POST /api/research/model), TWO views — the Knowledge
  // panel picker and the Settings ▸ Models card stay in sync, neither is a
  // second truth.
  const sels = [$("researchModel"), $("researchModelSettings")].filter(Boolean);
  if (!sels.length) return;
  try {
    const r = await api("GET", "/api/research/model");
    const active = r.active || "";
    const models = r.models || [];
    const groups = {};
    models.forEach(m => { const g = m.group || m.provider || "other"; (groups[g] = groups[g] || []).push(m); });
    const html = Object.keys(groups).map(g =>
      '<optgroup label="' + _attr(g) + '">' + groups[g].map(m =>
        '<option value="' + _attr(m.id) + '"' + (m.id === active ? " selected" : "") + '>' +
        esc(m.label || m.id) + '</option>').join("") + '</optgroup>').join("");
    sels.forEach(sel => {
      sel.innerHTML = html;
      if (active && !models.some(m => m.id === active)) {
        sel.insertAdjacentHTML("afterbegin", '<option value="' + _attr(active) + '" selected>' +
          esc(active) + ' (current)</option>');
      } else { sel.value = active; }
    });
  } catch (e) { sels.forEach(sel => { sel.innerHTML = '<option value="">(load failed)</option>'; }); }
}
async function researchSetActive() {
  // b45a709c376e: `this` is the picker that fired (delegated data-change dispatcher
  // applies the element). Either picker writes the same endpoint — one writer.
  const fired = (this && this.tagName === "SELECT") ? this : null;
  const sel = fired || $("researchModelSettings") || $("researchModel");
  if (!sel || !sel.value) return;
  try {
    const r = await api("POST", "/api/research/model", { model: sel.value });
    if (r && r.ok) { toast("research model: " + r.active); researchModelLs(); }
  } catch (e) { toast("failed: " + String(e)); }
}
async function kbStartResearch() {
  const q = $("kbDiscoverQ") ? $("kbDiscoverQ").value.trim() : "";
  const depth = $("researchDepth") ? $("researchDepth").value : "shallow";
  const n = parseInt(($("researchN") && $("researchN").value) || "5", 10);
  const log = $("researchLog"); if (log) log.innerHTML = "";
  if (!q) { if (log) log.innerHTML = '<div class="remaining">enter a topic first.</div>'; return; }
  const append = (s) => { if (log) { log.innerHTML += s + "<br>"; log.scrollTop = log.scrollHeight; } };
  append("▸ starting research: " + q + "  [depth=" + depth + ", n=" + n + "]");
  try {
    const r = await api("POST", "/api/knowledge/research",
      { q: q, notebook: kbState.notebook || "default", depth: depth, n: n, max_rounds: 4 });
    append("✓ rounds=" + (r.rounds || 0) + ", sources_added=" + (r.sources_added || 0));
    if (r.warning) append("⚠ " + r.warning);
    (r.sources || []).forEach((s, i) => append("  " + (i + 1) + ". " + (s.kind || "?") + " · " + (s.url || s.ref || s.title || "")));
    if (r.plan) append("▸ plan: " + JSON.stringify(r.plan));
    toast("research done — " + (r.sources_added || 0) + " sources imported");
    kbLoadNotebooks(); kbLoadSources(); kbStatus();
  } catch (e) { append("✗ error: " + String(e)); }
}
async function emAddModel() {
  const id = $("emNewId") ? $("emNewId").value.trim() : "";
  if (!id) { toast("a model id is required"); return; }
  const dim = parseInt(($("emNewDim") && $("emNewDim").value) || "0", 10) || 0;
  const price = parseFloat(($("emNewPrice") && $("emNewPrice").value) || "0") || 0;
  const label = ($("emNewLabel") && $("emNewLabel").value.trim()) || id;
  const provider = id.indexOf(":") > 0 ? id.split(":")[0] : "custom";
  try {
    const r = await api("POST", "/api/embedding/models",
      { add: { id: id, dim: dim, price_per_mtok: price, label: label, provider: provider } });
    if (r && r.ok) {
      toast("model added: " + id, "ok");
      ["emNewId", "emNewDim", "emNewPrice", "emNewLabel"].forEach(k => { if ($(k)) $(k).value = ""; });
      emRefresh();
    } else { toast("add failed: " + ((r && r.error) || "?"), "err"); }
  } catch (e) { toast("add failed: " + e, "err"); }
}
async function emRemoveModel(id) {
  try {
    await api("POST", "/api/embedding/models", { remove: id });
    toast("model removed: " + id, "ok");
    emRefresh();
  } catch (e) { toast("remove failed: " + e, "err"); }
}
function emRenderList() {
  const box = $("emModelList"); if (!box) return;
  box.innerHTML = emCatalogue.length
    ? emCatalogue.map(m => '<div style="display:flex;gap:6px;align-items:center;margin-bottom:3px">' +
        '<span class="remaining" style="flex:1;word-break:break-all">' +
        esc(m.label || m.id) + ' <span class="cn">' + (m.dim || 0) + 'd · $' +
        (m.price_per_mtok || 0) + '/1Mt</span></span>' +
        '<button class="ghost" style="padding:2px 6px" data-emid="' + _attr(m.id) + '">✕</button></div>').join("")
    : '<div class="remaining">no models — add one above</div>';
  box.querySelectorAll("[data-emid]").forEach(el =>
    el.onclick = () => emRemoveModel(el.getAttribute("data-emid")));
}

/* ---- JAG-124: workspace file tree + editor ---- */
let _openFile = null;

function esc(s) { return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
function _fmtSize(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " kB";
  return (n / 1048576).toFixed(1) + " MB";
}

async function openFile(path, opts) {
  _openFile = { path: path };
  if (window.SparkEditor) { window.SparkEditor.open(path, opts); return; }
  // JAG-514: the old extra Files card (and its inline status line) is gone —
  // a failed editor load must still say so, through the toast.
  toast("editor not available", "err");
}

async function saveFile() { if (window.SparkEditor) window.SparkEditor.save(); }

/* ---- MyArtifacts — the files the harness produced (GET /api/artifacts) ----
   One card per file, newest first, read from the SAME edit journal the Workspace
   panel reads, so the two can never disagree. The kind glyph is decorative
   inside a named button; a card whose file is gone says "missing" instead of
   pretending it is still there. Clicking a card opens the file in the DEDICATED
   preview window (7d9d1e9cb947) — never the editor dock, never a second browser tab. */
const ART_ICONS = {
  document: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z"/><path d="M14 3v5h5"/><path d="M9 13h6M9 17h4"/>',
  sheet: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M9 4v16M15 4v16"/>',
  slides: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v4M8 20h8"/>',
  html: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3c2.6 2.7 2.6 15.3 0 18M12 3c-2.6 2.7-2.6 15.3 0 18"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.6"/><path d="m21 16-5-5-6 6-3-3-4 4"/>',
  video: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3Z"/>',
  audio: '<path d="M9 18V6l10-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/>',
  code: '<path d="m8 7-5 5 5 5"/><path d="m16 7 5 5-5 5"/><path d="m13 4-2 16"/>',
  data: '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  other: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z"/><path d="M14 3v5h5"/>'
};
/* The chip row follows the reference page: All · HTML · PPT · Document · Sheet ·
   Video · Image, then the formats a harness also produces. EVERY category is
   offered (dimmed at zero) so the operator can see the page recognises the type —
   a filter is a vocabulary, not an occupied slot. */
const ART_KIND_ORDER = ["html", "slides", "document", "sheet", "video", "image",
                        "audio", "code", "data", "other"];
const ART_KIND_LABEL = { html: "HTML", slides: "PPT", document: "Document",
                         sheet: "Sheet", video: "Video", image: "Image",
                         audio: "Audio", code: "Code", data: "Data", other: "Other" };
const _art = { all: [], kinds: {}, kind: "all", q: "", titles: {}, spaces: {},
               scope: "session", ws: "", wsName: "", total: 0, folders: 0, limit: 0 };

function _artIcon(kind) {
  return '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor"'
    + ' stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + (ART_ICONS[kind] || ART_ICONS.other) + "</svg>";
}

/* The folder this view lists: the workspace of the session the SESSIONS PANEL has
   open (never a guess when that session has one). The page names the folder, so
   "this session" is always a folder you can point at. */
function _artPickWorkspace(sess) {
  const rows = (sess && sess.sessions) || [];
  const mine = rows.find(s => s.id === sessionId && s.workspace);
  const any = mine || rows.find(s => s.workspace);
  _art.ws = any ? String(any.workspace) : "";
  _art.wsName = _artFolderName(_art.ws);
}

/* A folder's own name — the label a row from ANOTHER project wears when no
   session wrote the file ("longrun", "jevarium"), so two `report.html` in two
   workspaces are never the same card. */
function _artFolderName(p) {
  const s = String(p || "").replace(/[\\/]+$/, "");
  return s.split(/[\\/]/).pop() || "";
}

async function loadArtifacts() {
  const grid = $("artGrid"); if (!grid) return;
  let sess = null;
  try { sess = await api("GET", "/api/sessions"); } catch (e) { sess = null; }
  _art.titles = {}; _art.spaces = {};
  ((sess && sess.sessions) || []).forEach(s => {
    _art.titles[s.id] = s.title || s.id;
    if (s.workspace) _art.spaces[s.id] = s.workspace;
  });
  _artPickWorkspace(sess);
  _art.folders = new Set(Object.keys(_art.spaces).map(k => _art.spaces[k])).size;
  // TWO questions, both about FOLDERS (the operator's words): the folder of the
  // session the rail has open, or every session's folder. Neither can read 0
  // because a session's journal is empty — a journal is not a folder.
  if (_art.scope !== "all" && !_art.ws) {
    _art.all = []; _art.kinds = {}; _art.total = 0;
    _artSessPaint();
    renderArtifacts();
    grid.innerHTML = '<div class="art-empty">open a session — this view lists its workspace folder'
      + ' — <span class="lnk" data-scope="all" role="button" tabindex="0">show all sessions</span></div>';
    _artWireScopeLinks(grid);
    return;
  }
  // The row cap is `limits.artifacts_list_limit` (config/tools.yaml, settable in
  // Settings ▸ Harness): the SERVER bounds every request, so this page carries no
  // number of its own — it only NAMES the cap it was given when a folder is too
  // big to list in full.
  const qs = _art.scope === "all"
    ? new URLSearchParams({ scope: "sessions" })
    : new URLSearchParams({ scope: "workspace", workspace: _art.ws });
  let out;
  try { out = await api("GET", "/api/artifacts?" + qs.toString()); }
  catch (e) {
    grid.innerHTML = '<div class="art-empty">' + esc(e) + "</div>";
    return;
  }
  if (!out || out.error) {
    grid.innerHTML = '<div class="art-empty">' + esc((out && out.error) || "artifacts unavailable") + "</div>";
    return;
  }
  _art.all = out.artifacts || [];
  _art.kinds = out.kinds || {};
  _art.total = Number(out.count || (_art.all.length)) || _art.all.length;
  _art.limit = Number(out.limit || 0) || _art.all.length;
  // The backend resolved the folders; it is the only place that knows which of
  // them the sandbox admits, so its number replaces the pre-load guess.
  if (_art.scope === "all" && Array.isArray(out.workspaces)) _art.folders = out.workspaces.length;
  renderArtifacts();
}

function _artMatches(a) {
  if (_art.kind !== "all" && a.kind !== _art.kind) return false;
  return !_art.q || (a.name + " " + a.path).toLowerCase().indexOf(_art.q) >= 0;
}
/* The control asks the page's ONE question — which FOLDERS to list — and its two
   answers come from the sessions panel (the titles) and from the session store
   (the folder count), never from the rows on screen: a menu that listed only the
   one session that happened to write a file ("kb test") was answering something
   nobody asked. */
function _artSessPaint() {
  const sel = $("artSess");
  if (!sel) return;
  const mine = _art.titles[sessionId] || _art.wsName || "this session";
  const n = Number(_art.folders || 0);
  /* 2026-11-18 (operator: "webui arts [must be] synced each to the other"): the two
     answers are FOLDERS (312b9f316dbf), while the RH Workspace panel lists what the session
     WROTE (its journal) — the same words over different sets read as a desync. The
     options now name the object they list. */
  const opts = [["session", "This session's folder · " + mine],
                ["all", "All sessions' folders · " + n + " folder" + (n === 1 ? "" : "s")]];
  sel.innerHTML = opts.map(o => '<option value="' + _attr(o[0]) + '">' + esc(o[1]) + "</option>").join("");
  sel.value = _art.scope;
}
function _artWireScopeLinks(box) {
  if (!box) return;
  box.querySelectorAll("[data-scope]").forEach(el => {
    const go = () => { _art.scope = el.dataset.scope; loadArtifacts(); };
    el.onclick = go;
    el.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } };
  });
}

function renderArtifacts() {
  const grid = $("artGrid"); if (!grid) return;
  const shown = _art.all.filter(_artMatches);
  const kinds = {};
  _art.all.forEach(a => { kinds[a.kind] = (kinds[a.kind] || 0) + 1; });
  const cnt = $("artCount");
  if (cnt) {
    // The list may be capped by `limits.artifacts_list_limit` (Settings ▸ Harness).
    // Say so instead of pretending the folder holds only that many files: "5000 of
    // 1862 files" once a filter narrows it, or "5000 of 9000" when the cap bites —
    // and NAME the cap so the operator knows which knob to raise.
    const total = Math.max(Number(_art.total || 0), _art.all.length);
    const capped = _art.all.length < total;
    cnt.textContent = (shown.length === total ? String(total) : shown.length + " of " + total) + " files"
      + (_art.scope === "all" ? " · all sessions" : " · " + (_art.wsName || "this folder"))
      + (capped ? " · cap " + (_art.limit || _art.all.length) + " (Settings ▸ Harness)" : "");
  }
  _artSessPaint();
  const chips = $("artKinds");
  if (chips) {
    const rows = [["all", "All", _art.all.length]].concat(
      ART_KIND_ORDER.map(k => [k, ART_KIND_LABEL[k], kinds[k] || 0]));
    chips.innerHTML = rows.map(r =>
      '<button class="art-chip' + (r[2] ? "" : " is-empty") + '" data-kind="' + r[0] + '"'
      + ' aria-pressed="' + (r[0] === _art.kind) + '" title="' + esc(r[1] + " · " + r[2] + " file" + (r[2] === 1 ? "" : "s")) + '">'
      + esc(r[1]) + "<b>" + Number(r[2] || 0) + "</b></button>").join("");
    chips.querySelectorAll(".art-chip").forEach(b => {
      b.onclick = () => { _art.kind = b.dataset.kind; renderArtifacts(); };
    });
  }
  if (!shown.length) {
    let msg;
    if (!_art.all.length) {
      msg = _art.scope === "all"
        ? "no artifact-typed files in the workspaces of these sessions"
        : "no artifact-typed files in " + esc(_art.wsName || "this folder")
          + ' — <span class="lnk" data-scope="all" role="button" tabindex="0">show all sessions</span>';
    } else msg = "no artifact matches this filter";
    grid.innerHTML = '<div class="art-empty">' + msg + "</div>";
    _artWireScopeLinks(grid);
    return;
  }
  grid.innerHTML = shown.map(a => {
    const dir = a.path.slice(0, Math.max(0, a.path.length - a.name.length)).replace(/[\/\\]$/, "");
    const card = '<button class="art-card" data-path="' + _attr(a.path) + '"'
      + ' aria-label="preview ' + _attr(a.name) + '" title="' + _attr(a.path) + '">'
      + '<span class="art-row"><span class="art-ic">' + _artIcon(a.kind) + "</span>"
      + '<span class="art-kind">' + esc(ART_KIND_LABEL[a.kind] || a.kind) + "</span>"
      + (a.exists ? "" : '<span class="art-gone" title="the file is no longer on disk">missing</span>')
      + "</span>"
      + '<span class="art-name">' + esc(a.name) + "</span>"
      + '<span class="art-path">' + esc(dir) + "</span>"
      + '<span class="art-meta"><span>'
      + esc(a.action === "created" ? "created" : a.action === "modified" ? "edited" : "file") + "</span>"
      + "<span>" + esc(_fmtSize(a.size)) + "</span>"
      + "<span>" + esc(_ago(a.ts)) + "</span>"
      + '<span class="art-sess" title="' + _attr(a.session ? (_art.titles[a.session] || a.session) : (a.workspace || "")) + '">'
      + esc(a.session ? (_art.titles[a.session] || a.session) : _artFolderName(a.workspace)) + "</span>"
      + "</span></button>";
    if (!_pvHasPoster(a.kind, a.path)) return card;
    // The poster is a SIBLING of the button (an iframe inside a button is
    // `nested-interactive`); it is filled only while the card is on screen.
    return '<div class="art-item">'
      + '<div class="art-thumb" data-path="' + _attr(a.path) + '" data-kind="' + _attr(a.kind) + '"'
      + ' aria-hidden="true" title="preview ' + _attr(a.name) + '"></div>' + card + "</div>";
  }).join("");
  grid.querySelectorAll(".art-card").forEach(c => {
    const row = _art.all.find(x => x.path === c.dataset.path) || { path: c.dataset.path };
    c.onclick = () => openPreview(c.dataset.path, row);
    // Right-click is the fast door to what a path is FOR: the absolute path is
    // printed at the top, the copies are one click away.
    c.oncontextmenu = e => {
      e.preventDefault();
      openFileCtx(e.clientX, e.clientY, row || { path: c.dataset.path });
    };
  });
  grid.querySelectorAll(".art-thumb").forEach(t => {
    const row = _art.all.find(x => x.path === t.dataset.path) || { path: t.dataset.path };
    t.onclick = () => openPreview(t.dataset.path, row);
  });
  _artObserveThumbs(grid);
}

/* ---- the preview window (7d9d1e9cb947, views decd157f6ffd) ----------------------------
   A file opens in a DEDICATED window: not the editor dock (the operator asked
   for a window), not a second browser tab. It renders by kind — an image, a
   video, an audio player, a live HTML page in a sandboxed frame, the first rows
   of a workbook, sanitized markdown, a CSV table, or the coloured source — and
   everything else the file can do lives in the ⋯ menu (editor, raw tab, source,
   copies, reload). Esc, ✕ and the backdrop all close it.
   decd157f6ffd: the head carries ⤢ (window ⇄ screen, persisted) and a view switch when
   the file has more than one honest view (markdown/HTML: Preview ⇄ Source;
   CSV/TSV: Table ⇄ Source). The source is CodeMirror, the SAME engine and
   language table as the editor dock (filetypes.js), not a second highlighter. */
const PV_TEXT_EXT = [".md", ".markdown", ".mdx", ".txt", ".rst", ".tex", ".latex",
  ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css", ".scss",
  ".sass", ".less", ".styl", ".html", ".htm", ".xhtml", ".vue", ".svelte", ".json",
  ".jsonl", ".ndjson", ".geojson", ".ipynb", ".xml", ".xsl", ".xsd", ".svg",
  ".plist", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".properties",
  ".sh", ".bash", ".zsh", ".fish", ".ps1", ".psm1", ".bat", ".sql", ".c", ".h",
  ".cpp", ".cxx", ".hpp", ".hxx", ".cc", ".rs", ".go", ".java", ".rb", ".php",
  ".lua", ".pl", ".pm", ".r", ".swift", ".kt", ".kts", ".cs", ".scala", ".dart",
  ".clj", ".cljs", ".hs", ".erl", ".hrl", ".jl", ".cr", ".d", ".elm", ".groovy",
  ".gradle", ".lhs", ".vb", ".pas", ".vhd", ".vhdl", ".sv", ".proto", ".cmake",
  ".mk", ".txt", ".log", ".patch", ".diff", ".csv", ".tsv"];
const PV_VIEW_LABEL = { render: "Preview", source: "Source", table: "Table", tree: "Tree",
  slides: "Slides", outline: "Outline" };
/* 0f32a4aaf861: a document with a native structure earns a TREE next to its source.
   YAML/JSON parse on the SERVER (the same loader the harness uses); XML uses the
   browser's own DOMParser. SVG deliberately stays TEXT (a script container). */
const PV_STRUCT_EXT = [".yaml", ".yml", ".json", ".geojson", ".ipynb"];
const PV_XML_EXT = [".xml", ".xsl", ".xsd", ".plist"];
const LS_PV_FULL = "sf_pv_full";      // "1" = the window fills the screen
let _pv = { row: null, path: "", kind: "", view: "", views: [] };

function _pvExt(p) {
  const m = /\.([A-Za-z0-9]+)$/.exec(String(p || ""));
  return m ? "." + m[1].toLowerCase() : "";
}
function _pvIsPdf(p) { return _pvExt(p) === ".pdf"; }
function _pvIsHtml(p) { return [".html", ".htm", ".xhtml", ".mhtml"].indexOf(_pvExt(p)) >= 0; }
function _pvIsMd(p) { return [".md", ".markdown", ".mdx"].indexOf(_pvExt(p)) >= 0; }
function _pvIsStruct(p) { return PV_STRUCT_EXT.indexOf(_pvExt(p)) >= 0; }
function _pvIsXmlTree(p) { return PV_XML_EXT.indexOf(_pvExt(p)) >= 0; }
function _pvIsText(p) { return PV_TEXT_EXT.indexOf(_pvExt(p)) >= 0; }
/* The media family of a path. The server's kind table owns the chip vocabulary;
   this only decides how the WINDOW paints a file opened from a door that has no
   row (a chat link, a Workspace row) — /api/fs/raw still enforces what is safety-
   servable, so a wrong guess can only produce a message, never a script. */
const PV_MEDIA = { ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
  ".webp": "image", ".bmp": "image", ".ico": "image", ".avif": "image", ".tiff": "image",
  ".mp4": "video", ".webm": "video", ".mov": "video", ".m4v": "video", ".ogv": "video",
  ".mp3": "audio", ".wav": "audio", ".m4a": "audio", ".ogg": "audio", ".flac": "audio",
  ".aac": "audio", ".opus": "audio" };
function _pvMediaKind(p) { return PV_MEDIA[_pvExt(p)] || ""; }
/* Only a kind with a first frame gets a poster on the card. */
function _pvHasPoster(kind, path) {
  return kind === "image" || kind === "video" || kind === "html" || _pvIsPdf(path);
}
/* A path relative to the listed workspace, so a "copy" is usable in a shell. */
function _pvRel(p) {
  const ws = _art.ws ? _art.ws.replace(/[\\/]+$/, "") : "";
  const s = String(p || "");
  return ws && s.indexOf(ws + "/") === 0 ? s.slice(ws.length + 1) : s;
}
function _pvCopy(text) {
  copyText(String(text || "")).then(ok => toast(ok ? "copied" : "copy failed", ok ? "" : "err"));
}

/* The window's families. Path first (a `.md` is a document even when the journal
   row says "document"), then the raw kind for extensions nobody classified. */
function _pvKind(path, row) {
  if (_pvIsHtml(path)) return "html";
  if (_pvIsPdf(path)) return "pdf";
  if (/\.(xlsx|xlsm)$/i.test(path)) return "sheet";
  if (/\.(pptx|pptm|ppt)$/i.test(path)) return "slides";
  if (/\.(csv|tsv)$/i.test(path)) return "csv";
  if (_pvIsMd(path)) return "markdown";
  if (_pvIsStruct(path)) return "structured";
  if (_pvIsXmlTree(path)) return "xmltree";
  const media = _pvMediaKind(path);
  if (media) return media;
  if (_pvIsText(path)) return "text";
  const k = String((row && row.kind) || "");
  return ["image", "video", "audio", "pdf", "sheet"].indexOf(k) >= 0 ? k : "other";
}

/* The honest views of a file, in the order the segmented control shows them.
   One view = no control (a switch with a single answer is noise). */
function _pvViewsFor(path, kind) {
  if (kind === "markdown" || kind === "html") return ["render", "source"];
  if (kind === "csv") return ["table", "source"];
  if (kind === "slides") return ["slides", "outline"];
  if (kind === "structured" || kind === "xmltree") return ["tree", "source"];
  if (kind === "text" || kind === "code" || kind === "data") return ["source"];
  return [];
}

function _pvPaintViews() {
  const box = $("pvViews");
  if (!box) return;
  const views = _pv.views || [];
  if (views.length < 2) { box.hidden = true; box.innerHTML = ""; return; }
  box.hidden = false;
  box.innerHTML = views.map(v => '<button type="button" data-view="' + _attr(v)
    + '" aria-pressed="' + (_pv.view === v ? "true" : "false") + '">'
    + esc(PV_VIEW_LABEL[v] || v) + "</button>").join("");
  box.querySelectorAll("button").forEach(b => {
    b.onclick = () => {
      if (_pv.view === b.dataset.view) return;
      _pv.view = b.dataset.view;
      renderPreview();
    };
  });
}

/* ⤢ / ⤡: one persisted state, so the operator's last choice is the next open. */
function _pvSizePaint() {
  const on = localStorage.getItem(LS_PV_FULL) === "1";
  const w = $("pvWin"), b = $("pvSize");
  if (w) w.classList.toggle("pv-full", on);
  if (!b) return;
  b.textContent = on ? "⤡" : "⤢";
  b.setAttribute("aria-pressed", on ? "true" : "false");
  b.setAttribute("aria-label", on ? "restore the preview size" : "expand the preview");
  b.title = on ? "restore the preview size" : "expand the preview";
}
function _pvToggleSize() {
  localStorage.setItem(LS_PV_FULL, localStorage.getItem(LS_PV_FULL) === "1" ? "0" : "1");
  _pvSizePaint();
}

async function openPreview(path, row) {
  const r = row || _art.all.find(a => a.path === path) || { path: path };
  const kind = _pvKind(path, r);
  const views = _pvViewsFor(path, kind);
  _pv = { row: r, path: path, kind: kind, view: views[0] || "", views: views };
  const name = r.name || _short(path);
  $("pvName").textContent = name;
  $("pvName").title = name;
  $("pvKind").textContent = r.kind ? (ART_KIND_LABEL[r.kind] || r.kind) : "";
  $("pvIc").innerHTML = _artIcon(r.kind || "other");
  $("pvPath").textContent = path;
  const bits = [];
  if (r.exists === false) bits.push("missing on disk");
  else if (typeof r.size === "number") bits.push(_fmtSize(r.size));
  if (r.ts) bits.push(_ago(r.ts));
  if (r.session) bits.push(_art.titles[r.session] || r.session);
  else bits.push("not written by a session");
  $("pvMeta").textContent = bits.join(" · ");
  $("pvBackdrop").hidden = false; $("pvWin").hidden = false;
  closePvMenu(); $("artCtx").hidden = true;
  _pvSizePaint();
  renderPreview();
  const c = $("pvClose"); if (c) c.focus();
}

function closePreview() {
  const w = $("pvWin"), b = $("pvBackdrop"), body = $("pvBody");
  if (w) w.hidden = true;
  if (b) b.hidden = true;
  if (window.LRViewer) window.LRViewer.clear();
  if (body) body.innerHTML = "";
  closePvMenu();
  _pv = { row: null, path: "", kind: "", view: "", views: [] };
}

async function renderPreview() {
  const body = $("pvBody");
  if (!body || !_pv.path) return;
  if (window.LRViewer) window.LRViewer.clear();
  body.innerHTML = "";
  const path = _pv.path;
  const kind = _pv.kind || _pvKind(path, _pv.row);
  _pv.kind = kind;
  if (!(_pv.views || []).length) _pv.views = _pvViewsFor(path, kind);
  if (_pv.views.indexOf(_pv.view) < 0) _pv.view = _pv.views[0] || "";
  _pvPaintViews();
  const note = t => { body.innerHTML = '<div class="pv-note">' + esc(t) + "</div>"; };
  if (_pv.row && _pv.row.exists === false) return note("the file is no longer on disk");
  if (kind === "image") {
    const img = document.createElement("img");
    img.className = "pv-img";
    img.alt = _pv.row.name || _short(path);
    img.onerror = () => note("this image cannot be shown inline — .svg is refused by the preview route on purpose (a script container)");
    img.src = _rawUrl(path);
    body.appendChild(img);
    return;
  }
  if (kind === "video") {
    const v = document.createElement("video");
    v.controls = true; v.preload = "metadata"; v.playsInline = true;
    v.src = _rawUrl(path);
    body.appendChild(v);
    return;
  }
  if (kind === "audio") {
    const a = document.createElement("audio");
    a.controls = true; a.preload = "metadata";
    a.src = _rawUrl(path);
    body.appendChild(a);
    return;
  }
  if (kind === "html") return _pvRenderHtml(body, note);
  if (kind === "pdf") {
    const f = document.createElement("iframe");
    f.className = "pv-frame";
    f.title = _pv.row.name || _short(path);
    f.src = _rawUrl(path);
    body.appendChild(f);
    return;
  }
  if (kind === "sheet") return _pvRenderSheet(body, note);
  if (kind === "slides" && _pv.view === "slides") return _pvRenderSlides(body, note);
  if (kind === "slides" && _pv.view === "outline") return _pvRenderOutline(body, note);
  if (kind === "csv" && _pv.view === "table") return _pvRenderCsv(body, note);
  if (kind === "markdown" && _pv.view === "render") return _pvRenderMd(body, note);
  if (kind === "structured" && _pv.view === "tree") return _pvRenderStruct(body, note);
  if (kind === "xmltree" && _pv.view === "tree") return _pvRenderXmlTree(body, note);
  if (kind === "csv" || kind === "markdown" || kind === "text" || kind === "code"
      || kind === "data" || kind === "structured" || kind === "xmltree"
      || _pvIsText(path)) return _pvRenderText(body, note);
  note("no inline preview for " + (_pvExt(path) || "this file") +
       " — ⋯ › open in the editor, or open the raw file in a new tab");
}

async function _pvRead() {
  try { return await api("GET", "/api/fs/read?path=" + encodeURIComponent(_pv.path)); }
  catch (e) { return null; }
}
function _pvCut(body) {
  const n = document.createElement("div");
  n.className = "pv-sheets";
  n.textContent = "the file is larger than the server's text limit — this is the first part";
  body.appendChild(n);
}

async function _pvRenderHtml(body, note) {
  const r = await _pvRead();
  if (!r || r.error) return note((r && r.error) || "cannot read this file");
  if (r.binary) return note("binary file — no inline preview");
  if (_pv.view === "source") return _pvRenderText(body, note);
  const f = document.createElement("iframe");
  f.className = "pv-frame";
  // Opaque origin (never allow-same-origin WITH allow-scripts): the page's own
  // scripts and charts run, and this app's token/state stay out of its reach.
  f.setAttribute("sandbox", "allow-scripts allow-popups");
  f.setAttribute("referrerpolicy", "no-referrer");
  f.title = _pv.row.name || _short(_pv.path);
  f.srcdoc = r.text || "";
  body.appendChild(f);
  if (r.truncated) {
    const n = document.createElement("div");
    n.className = "pv-sheets";
    n.textContent = "the file is larger than the server's text limit — this frame shows the first part";
    body.appendChild(n);
  }
}

/* Rendered markdown: marked → DOMPurify (the same pipeline as a chat answer). */
async function _pvRenderMd(body, note) {
  const r = await _pvRead();
  if (!r || r.error) return note((r && r.error) || "cannot read this file");
  if (r.binary) return note("binary file — no inline preview");
  const d = document.createElement("div");
  d.className = "pv-md md-content";
  d.innerHTML = mdToHtml(r.text || "");
  body.appendChild(d);
  if (r.truncated) _pvCut(body);
}

/* Source: CodeMirror (viewer.js) with the editor's language table and oneDark.
   The <pre> below is the fallback if the module did not load — plain TEXT, so a
   file can never become HTML. */
async function _pvRenderText(body, note) {
  const r = await _pvRead();
  if (!r || r.error) return note((r && r.error) || "cannot read this file");
  if (r.binary) return note("binary file — no inline preview");
  const wrap = document.createElement("div");
  wrap.className = "pv-code";
  body.appendChild(wrap);
  if (window.LRViewer) {
    window.LRViewer.show(wrap, r.text || "", _pv.path);
  } else {
    const pre = document.createElement("pre");
    pre.className = "pv-text";
    pre.textContent = r.text || "";
    wrap.appendChild(pre);
  }
  if (r.truncated) _pvCut(body);
}

/* 0f32a4aaf861: the structured view. The SERVER parsed YAML/JSON with the harness's own
   loader; this only paints nodes — never innerHTML, so a file value can never
   become markup. Maps/sequences fold; leaves carry their type as a colour class. */
function _pvTreeHead(key, node) {
  const h = document.createElement("span");
  h.className = "pv-tkey";
  h.textContent = key == null ? "root" : key;
  const c = document.createElement("span");
  c.className = "pv-tcount";
  c.textContent = node.t === "map" ? " {" + node.n + "}" : " [" + node.n + "]";
  h.appendChild(c);
  return h;
}
function _pvTreeInto(box, node, key, depth) {
  if (!node || typeof node !== "object") return;
  if (node.t === "map" || node.t === "seq") {
    const d = document.createElement("details");
    d.className = "pv-tnode";
    d.open = depth < 2;
    const s = document.createElement("summary");
    s.appendChild(_pvTreeHead(key, node));
    d.appendChild(s);
    (node.v || []).forEach((it, i) => {
      if (node.t === "map") _pvTreeInto(d, it[1], it[0], depth + 1);
      else _pvTreeInto(d, it, "[" + i + "]", depth + 1);
    });
    if (node.n > (node.v || []).length) {
      const m = document.createElement("div");
      m.className = "pv-tskip";
      m.textContent = "… " + (node.n - (node.v || []).length) + " more";
      d.appendChild(m);
    }
    box.appendChild(d);
    return;
  }
  const row = document.createElement("div");
  row.className = "pv-trow";
  const k = document.createElement("span");
  k.className = "pv-tkey";
  k.textContent = key == null ? "value" : key;
  const v = document.createElement("span");
  v.className = "pv-tval " + (node.t || "str");
  v.textContent = node.t === "str" ? '"' + (node.v || "") + '"' : (node.v || "");
  row.append(k, v);
  box.appendChild(row);
}
async function _pvRenderStruct(body, note) {
  const d = await api("GET", "/api/fs/structured?path=" + encodeURIComponent(_pv.path)).catch(() => null);
  if (!d || !d.ok) return note((d && d.error) || "cannot parse this file");
  const box = document.createElement("div");
  box.className = "pv-tree";
  _pvTreeInto(box, d.tree, null, 0);
  body.appendChild(box);
  if (d.truncated) {
    const n = document.createElement("div");
    n.className = "pv-sheets";
    n.textContent = "the document is larger than the tree limit — this is the first part";
    body.appendChild(n);
  }
}
/* XML: the browser's own parser builds the tree; text nodes and attributes are
   painted as text, so an entity in the file cannot execute. */
function _pvXmlNode(el, budget) {
  if (budget.n <= 0) return null;
  budget.n -= 1;
  const attrs = {};
  Array.from(el.attributes || []).forEach(a => { attrs[a.name] = a.value; });
  const kids = [];
  Array.from(el.childNodes || []).forEach(c => {
    if (c.nodeType === 1) { const n = _pvXmlNode(c, budget); if (n) kids.push(n); }
    else if (c.nodeType === 3 && c.textContent.trim()) {
      kids.push({ t: "str", v: c.textContent.trim().slice(0, 400) });
    }
  });
  return { tag: el.nodeName, attrs: attrs, kids: kids };
}
function _pvXmlInto(box, node, depth) {
  if (!node) return;
  const d = document.createElement("details");
  d.className = "pv-tnode";
  d.open = depth < 2;
  const s = document.createElement("summary");
  const k = document.createElement("span");
  k.className = "pv-tkey xmltag";
  k.textContent = "<" + node.tag + ">";
  s.appendChild(k);
  d.appendChild(s);
  Object.keys(node.attrs || {}).forEach(a => {
    const row = document.createElement("div");
    row.className = "pv-trow";
    const ak = document.createElement("span");
    ak.className = "pv-tkey"; ak.textContent = a;
    const av = document.createElement("span");
    av.className = "pv-tval str"; av.textContent = '"' + node.attrs[a] + '"';
    row.append(ak, av);
    d.appendChild(row);
  });
  (node.kids || []).forEach(c => {
    if (c.tag) { _pvXmlInto(d, c, depth + 1); return; }
    const row = document.createElement("div");
    row.className = "pv-trow";
    const v = document.createElement("span");
    v.className = "pv-tval str"; v.textContent = c.v;
    row.appendChild(v);
    d.appendChild(row);
  });
  box.appendChild(d);
}
async function _pvRenderXmlTree(body, note) {
  const r = await _pvRead();
  if (!r || r.error) return note((r && r.error) || "cannot read this file");
  if (r.binary) return note("binary file — no inline preview");
  const doc = new DOMParser().parseFromString(r.text || "", "application/xml");
  const err = doc.querySelector && doc.querySelector("parsererror");
  if (err) return note("cannot parse this XML: " + String(err.textContent || "").split("\n")[0]);
  const root = doc.documentElement;
  if (!root) return note("this XML has no root element");
  const box = document.createElement("div");
  box.className = "pv-tree";
  _pvXmlInto(box, _pvXmlNode(root, { n: 4000 }), 0);
  body.appendChild(box);
}

/* CSV/TSV: a data file is a TABLE first (RFC-4180 quoting, 500×80 cap). */
function _pvCsvRows(text, delim) {
  const rows = [];
  let row = [], cell = "", q = false;
  const s = String(text || "");
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (q) {
      if (ch === '"') { if (s[i + 1] === '"') { cell += '"'; i++; } else q = false; }
      else cell += ch;
    } else if (ch === '"') q = true;
    else if (ch === delim) { row.push(cell); cell = ""; }
    else if (ch === "\n") {
      row.push(cell);
      rows.push(row);
      row = []; cell = "";
      if (rows.length >= 500) return rows.map(r => r.slice(0, 80));
    } else if (ch !== "\r") cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows.slice(0, 500).map(r => r.slice(0, 80));
}

/* f96cb51739dc: one table renderer for a workbook sheet and a CSV — row numbers, a
   column-letter header and a scroll box, so the panel reads like a spreadsheet
   rather than a text dump. */
function _pvColName(i) {
  let s = "";
  let n = i;
  do { s = String.fromCharCode(65 + (n % 26)) + s; n = Math.floor(n / 26) - 1; } while (n >= 0);
  return s;
}
function _pvSheetTable(rows, numbered) {
  const wrap = document.createElement("div");
  wrap.className = "pv-table-wrap";
  const table = document.createElement("table");
  table.className = "pv-table pv-grid";
  const tb = document.createElement("tbody");
  let cols = 0;
  (rows || []).forEach(cells => { cols = Math.max(cols, (cells || []).length); });
  if (numbered && cols) {
    const hr = document.createElement("tr");
    const corner = document.createElement("th");
    corner.className = "pv-rn pv-colhead";
    hr.appendChild(corner);
    for (let c = 0; c < cols; c++) {
      const th = document.createElement("th");
      th.className = "pv-colhead";
      th.textContent = _pvColName(c);
      hr.appendChild(th);
    }
    tb.appendChild(hr);
  }
  (rows || []).forEach((cells, i) => {
    const tr = document.createElement("tr");
    if (i === 0) tr.className = "pv-headrow";
    if (numbered) {
      const rn = document.createElement("th");
      rn.className = "pv-rn";
      rn.textContent = String(i + 1);
      tr.appendChild(rn);
    }
    (cells || []).forEach(c => {
      const cell = document.createElement(i ? "td" : "th");
      cell.textContent = c;
      tr.appendChild(cell);
    });
    tb.appendChild(tr);
  });
  table.appendChild(tb);
  wrap.appendChild(table);
  return wrap;
}

async function _pvRenderCsv(body, note) {
  const r = await _pvRead();
  if (!r || r.error) return note((r && r.error) || "cannot read this file");
  if (r.binary) return note("binary file — no inline preview");
  const rows = _pvCsvRows(r.text || "", _pvExt(_pv.path) === ".tsv" ? "\t" : ",");
  if (!rows.length) return note("the table is empty");
  body.innerHTML = "";
  const head = document.createElement("div");
  head.className = "pv-sheets";
  head.textContent = rows.length + " row" + (rows.length === 1 ? "" : "s") +
    " · " + (rows[0] || []).length + " cols" + (r.truncated ? " · first part of the file" : "");
  body.appendChild(head);
  body.appendChild(_pvSheetTable(rows, true));
  if (r.truncated) _pvCut(body);
}

/* f96cb51739dc: the workbook is a real spreadsheet view — sheet TABS (the server reads
   one sheet per request), a column-letter header, row numbers and the sheet's
   declared dimensions. */
async function _pvRenderSheet(body, note, sheetName) {
  let url = "/api/fs/sheet?path=" + encodeURIComponent(_pv.path);
  if (sheetName) url += "&sheet=" + encodeURIComponent(sheetName);
  let r = null;
  try { r = await api("GET", url); } catch (e) { r = null; }
  if (!r || r.error) return note((r && r.error) || "cannot read this workbook");
  body.innerHTML = "";
  const bar = document.createElement("div");
  bar.className = "pv-sheet-bar";
  const tabs = document.createElement("div");
  tabs.className = "pv-sheet-tabs";
  (r.sheets || []).forEach(name => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = name;
    b.className = name === r.sheet ? "on" : "";
    b.title = "show the sheet " + name;
    b.onclick = () => { if (name !== r.sheet) _pvRenderSheet(body, note, name); };
    tabs.appendChild(b);
  });
  bar.appendChild(tabs);
  const info = document.createElement("span");
  info.className = "pv-sheet-info";
  const dims = r.dims || {};
  info.textContent = (dims.rows ? dims.rows + " rows × " + dims.cols + " cols · " : "")
    + "sheet " + (r.sheet || "—") + (r.truncated ? " · first " + r.max_rows + " rows" : "");
  bar.appendChild(info);
  body.appendChild(bar);
  if (!(r.rows || []).length) { note("this sheet is empty"); return; }
  body.appendChild(_pvSheetTable(r.rows, true));
}

/* f96cb51739dc: a .pptx draws as SHAPES on a slide canvas — position, size, weight,
   colour and alignment come from the server's python-pptx read, so a deck is not
   flattened to a text outline. Slides ⇄ Outline, arrows and ←/→ navigate. */
let _pvSlideCache = { path: "", data: null, idx: 0 };

function _pvSlideFit(inner, wrap) {
  const k = Math.max(0.05, wrap.clientWidth / 960);
  inner.style.transform = "scale(" + k + ")";
  wrap.style.height = Math.round(inner.offsetHeight * k) + "px";
}
function _pvSlidePaint(body, note) {
  const d = _pvSlideCache.data;
  body.innerHTML = "";
  if (!d || !d.ok) return note((d && d.error) || "cannot read this deck");
  const list = d.slides || [];
  if (!list.length) return note("this deck has no slides");
  const idx = Math.max(0, Math.min(_pvSlideCache.idx, list.length - 1));
  _pvSlideCache.idx = idx;
  const s = list[idx];
  const bar = document.createElement("div");
  bar.className = "pv-slide-bar";
  const prev = document.createElement("button");
  prev.type = "button"; prev.className = "ghost"; prev.textContent = "◀";
  prev.title = "previous slide (←)"; prev.disabled = idx === 0;
  const next = document.createElement("button");
  next.type = "button"; next.className = "ghost"; next.textContent = "▶";
  next.title = "next slide (→)"; next.disabled = idx >= list.length - 1;
  const count = document.createElement("span");
  count.className = "pv-slide-count";
  count.textContent = (idx + 1) + " / " + list.length;
  const title = document.createElement("span");
  title.className = "pv-slide-title";
  title.textContent = s.title || "";
  title.title = s.title || "";
  prev.onclick = () => { _pvSlideCache.idx = idx - 1; _pvSlidePaint(body, note); };
  next.onclick = () => { _pvSlideCache.idx = idx + 1; _pvSlidePaint(body, note); };
  bar.append(prev, count, next, title);
  body.appendChild(bar);

  const wrap = document.createElement("div");
  wrap.className = "pv-slide-wrap";
  const inner = document.createElement("div");
  inner.className = "pv-slide";
  const W = 960, H = Math.round(W / (d.ratio || 16 / 9));
  inner.style.width = W + "px";
  inner.style.height = H + "px";
  const pt = W / ((d.w || 12192000) / 12700);   // design px per typographic pt
  (s.shapes || []).forEach(sh => {
    const el = document.createElement("div");
    el.className = "pv-slide-shape";
    el.style.left = (sh.x * 100) + "%";
    el.style.top = (sh.y * 100) + "%";
    el.style.width = (sh.w * 100) + "%";
    el.style.height = (sh.h * 100) + "%";
    if (sh.bg) el.style.background = sh.bg;
    if (sh.k === "image") {
      const im = document.createElement("img");
      im.src = sh.src; im.alt = ""; im.loading = "lazy";
      el.appendChild(im);
    } else if (sh.k === "table") {
      const tb = document.createElement("table");
      tb.className = "pv-slide-table";
      (sh.rows || []).forEach((cells, ri) => {
        const tr = document.createElement("tr");
        (cells || []).forEach(c => {
          const td = document.createElement(ri ? "td" : "th");
          td.textContent = c;
          tr.appendChild(td);
        });
        tb.appendChild(tr);
      });
      el.appendChild(tb);
    } else {
      const va = String(sh.va || "");
      if (va.indexOf("middle") >= 0) el.style.justifyContent = "center";
      else if (va.indexOf("bottom") >= 0) el.style.justifyContent = "flex-end";
      (sh.paras || []).forEach(pa => {
        const p = document.createElement("div");
        p.className = "pv-slide-p";
        p.style.fontSize = Math.round((pa.sz || 18) * pt) + "px";
        if (pa.b) p.style.fontWeight = "700";
        if (pa.c) p.style.color = pa.c;
        if (pa.al && pa.al !== "left") p.style.textAlign = pa.al;
        if (pa.lv > 0) {
          p.style.paddingLeft = (pa.lv * 18) + "px";
          p.textContent = "• " + (pa.t || "");
        } else {
          p.textContent = pa.t || "";
        }
        el.appendChild(p);
      });
    }
    inner.appendChild(el);
  });
  wrap.appendChild(inner);
  body.appendChild(wrap);
  const fit = () => _pvSlideFit(inner, wrap);
  requestAnimationFrame(fit);
  if (window.ResizeObserver) {
    if (wrap._pvRO) wrap._pvRO.disconnect();
    wrap._pvRO = new ResizeObserver(fit);
    wrap._pvRO.observe(wrap);
  }
  if (s.notes) {
    const n = document.createElement("div");
    n.className = "pv-slide-notes";
    n.textContent = "notes: " + s.notes;
    body.appendChild(n);
  }
  if (d.truncated) {
    const n = document.createElement("div");
    n.className = "pv-sheets";
    n.textContent = "the deck is larger than the slide limit — these are the first " + list.length;
    body.appendChild(n);
  }
}
async function _pvLoadSlides() {
  if (_pvSlideCache.path === _pv.path && _pvSlideCache.data) return _pvSlideCache.data;
  let d = null;
  try { d = await api("GET", "/api/fs/slides?path=" + encodeURIComponent(_pv.path)); } catch (e) { d = null; }
  _pvSlideCache = { path: _pv.path, data: d, idx: 0 };
  return d;
}
async function _pvRenderSlides(body, note) {
  await _pvLoadSlides();
  _pvSlidePaint(body, note);
}
async function _pvRenderOutline(body, note) {
  const d = await _pvLoadSlides();
  body.innerHTML = "";
  if (!d || !d.ok) return note((d && d.error) || "cannot read this deck");
  const box = document.createElement("div");
  box.className = "pv-outline";
  (d.slides || []).forEach((s, i) => {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "pv-outline-card";
    card.title = "open slide " + (i + 1);
    const h = document.createElement("span");
    h.className = "pv-outline-h";
    h.textContent = (i + 1) + " · " + (s.title || "(untitled)");
    card.appendChild(h);
    (s.shapes || []).forEach(sh => {
      if (sh.k === "text") {
        (sh.paras || []).forEach(pa => {
          if (!pa.t) return;
          const p = document.createElement("span");
          p.className = "pv-outline-p lv" + Math.min(3, pa.lv || 0);
          p.textContent = pa.t;
          card.appendChild(p);
        });
      } else if (sh.k === "table") {
        (sh.rows || []).slice(0, 8).forEach(row => {
          const p = document.createElement("span");
          p.className = "pv-outline-p lv2";
          p.textContent = (row || []).join(" · ");
          card.appendChild(p);
        });
      }
    });
    if (s.notes) {
      const n = document.createElement("span");
      n.className = "pv-outline-notes";
      n.textContent = "notes: " + s.notes;
      card.appendChild(n);
    }
    card.onclick = () => { _pvSlideCache.idx = i; _pv.view = "slides"; renderPreview(); };
    box.appendChild(card);
  });
  body.appendChild(box);
}
document.addEventListener("keydown", e => {
  if (!_pv || _pv.kind !== "slides" || _pv.view !== "slides") return;
  const w = $("pvWin");
  if (!w || w.hidden) return;
  const t = e.target;
  if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  const list = ((_pvSlideCache.data || {}).slides || []);
  if (!list.length) return;
  e.preventDefault();
  _pvSlideCache.idx = Math.max(0, Math.min(_pvSlideCache.idx + (e.key === "ArrowRight" ? 1 : -1),
    list.length - 1));
  const body = $("pvBody");
  _pvSlidePaint(body, msg => { body.innerHTML = '<div class="pv-note">' + esc(msg) + "</div>"; });
});

/* One menu geometry for the ⋯ menu and the right-click menu, clamped to the
   viewport so a card in the last row never opens a menu off-screen.
   The page is scaled with CSS `zoom` on <html> (JAG-359, measured: at 1.25 a
   fixed 100px box reports rect.x = 125 while offsetWidth stays 200), so a rect /
   a click point arrives in VISUAL px and `left` is laid out in CSS px. Dividing
   by the zoom is what keeps the popup on its button — without it the menu opened
   ~250 px away and its items sat outside the window, so "copy the path" could
   never be clicked. */
function _uiZoom() {
  const z = parseFloat(getComputedStyle(document.documentElement).zoom);
  return isFinite(z) && z > 0 ? z : 1;
}
function _placeMenu(m, x, y, alignRight) {
  const z = _uiZoom();
  m.style.left = "0px"; m.style.top = "0px";
  const w = m.offsetWidth, h = m.offsetHeight;      // layout px
  // innerWidth/innerHeight are VISUAL px under the app's CSS zoom; the menu's own
  // width/height are layout px. Divide the viewport too, or a click near the right
  // edge places the menu past it (it used to land off-screen and clip its items).
  const vw = window.innerWidth / z, vh = window.innerHeight / z;   // layout px
  const tx = x / z, ty = y / z;                     // visual → layout
  let left = alignRight ? tx - w : tx;
  left = Math.max(8, Math.min(left, vw - w - 8));
  let top = ty;
  if (top + h > vh - 8) top = Math.max(8, ty - h - 8);
  m.style.left = left + "px";
  m.style.top = top + "px";
}

function _pvMenuItems() {
  const path = _pv.path, kind = (_pv.row && _pv.row.kind) || _pvMediaKind(path);
  const items = [
    { ic: "▤", label: "Open in the editor", act: () => { closePreview(); openInEditor(path); } }
  ];
  if (kind === "image" || kind === "video" || kind === "audio" || _pvIsPdf(path))
    items.push({ ic: "↗", label: "Open raw in a new tab", act: () => window.open(_rawUrl(path), "_blank", "noopener") });
  const alt = _pv.views[0] || "render";
  if (_pvIsHtml(path) || _pvIsMd(path) || kind === "structured" || kind === "xmltree")
    items.push({ ic: "{ }", label: _pv.view === "source" ? "Show the rendered view" : "Show the source",
                 act: () => { _pv.view = _pv.view === "source" ? alt : "source"; renderPreview(); } });
  items.push({ ic: "⧉", label: "Copy the absolute path", act: () => _pvCopy(path) });
  items.push({ ic: "⧉", label: "Copy the path inside the workspace", act: () => _pvCopy(_pvRel(path)) });
  items.push({ ic: "↻", label: "Reload", act: () => renderPreview() });
  return items;
}

function closePvMenu() {
  const m = $("pvMenu"), b = $("pvMore");
  if (m) m.hidden = true;
  if (b) b.setAttribute("aria-expanded", "false");
}

function openPvMenu() {
  const m = $("pvMenu"), b = $("pvMore");
  if (!m || !b || !_pv.path) return;
  const items = _pvMenuItems();
  m.innerHTML = items.map((it, i) =>
    '<button type="button" data-i="' + i + '"><span class="mi">' + esc(it.ic)
    + "</span>" + esc(it.label) + "</button>").join("");
  m.querySelectorAll("button").forEach(btn => {
    btn.onclick = () => { closePvMenu(); items[Number(btn.dataset.i)].act(); };
  });
  m.hidden = false;
  const r = b.getBoundingClientRect();
  _placeMenu(m, r.right, r.bottom + 4, true);
  b.setAttribute("aria-expanded", "true");
}

/* The ONE context menu (file cards, workspace rows, and every object the global
   right-click dispatcher fills in). `head` is the object's identity line — a path,
   an id — so "what is this" is answered without a click. */
function _openCtx(x, y, head, items) {
  const m = $("artCtx");
  if (!m || !items || !items.length) return;
  m.innerHTML = (head ? '<div class="cx-path" title="' + _attr(head) + '">' + esc(head) + "</div>" : "")
    + items.map((it, i) => '<button type="button" data-i="' + i + '"><span class="mi">'
      + esc(it.ic) + "</span>" + esc(it.label) + "</button>").join("");
  m.querySelectorAll("button").forEach(btn => {
    btn.onclick = () => { m.hidden = true; items[Number(btn.dataset.i)].act(); };
  });
  m.hidden = false;
  _placeMenu(m, x, y, false);
}

/* Right-click on a file (a card or a Workspace row): the absolute path is the
   first line of the menu, so "what is this file's path" costs no click. */
function openFileCtx(x, y, row) {
  if (!row || !row.path) return;
  const path = row.path;
  const items = [
    { ic: "◧", label: "Preview", act: () => openPreview(path, row) },
    { ic: "▤", label: "Open in the editor", act: () => { closePreview(); openInEditor(path); } },
    { ic: "⧉", label: "Copy the absolute path", act: () => _pvCopy(path) },
    { ic: "⧉", label: "Copy the path inside the workspace", act: () => _pvCopy(_pvRel(path)) },
    { ic: "⧉", label: "Copy the file name", act: () => _pvCopy(row.name || _short(path)) }
  ];
  _openCtx(x, y, path, items);
}

// M3: module exports
export { loadIndexCfg, emCatalogue, emRefresh, emSetActive, emTest, loadRerankModel, saveRerankModel, rerankTest, loadSttModel, saveSttModel, emCosts, emCostsClear, emExportCsv, kbState, _kbNb, kbStatus, kbLoadNotebooks, kbSelect, kbLoadSessions, _kbSyncCurrent, openSessionNotebook, kbCreateNotebook, kbRenameNotebook, kbRenameInline, kbDeleteNotebook, _plural, nextApprovalKind, approvalColor, _chunkSpan, _kbSourceRow, _kbOpenRef, _kbWireSources, kbLoadSources, kbAddSource, kbRemoveSource, kbReembed, kbFiles, kbRefresh, kbResearchMode, kbResearchGo, kbDiscover, kbImport, kbSearch, kbClear, researchModelLs, researchSetActive, kbStartResearch, emAddModel, emRemoveModel, emRenderList, _openFile, esc, _fmtSize, openFile, saveFile, ART_ICONS, ART_KIND_ORDER, ART_KIND_LABEL, _art, _artIcon, _artPickWorkspace, _artFolderName, loadArtifacts, _artMatches, _artSessPaint, _artWireScopeLinks, renderArtifacts, PV_TEXT_EXT, PV_VIEW_LABEL, PV_STRUCT_EXT, PV_XML_EXT, LS_PV_FULL, _pv, _pvExt, _pvIsPdf, _pvIsHtml, _pvIsMd, _pvIsStruct, _pvIsXmlTree, _pvIsText, PV_MEDIA, _pvMediaKind, _pvHasPoster, _pvRel, _pvCopy, _pvKind, _pvViewsFor, _pvPaintViews, _pvSizePaint, _pvToggleSize, openPreview, closePreview, renderPreview, _pvRead, _pvCut, _pvRenderHtml, _pvRenderMd, _pvRenderText, _pvTreeHead, _pvTreeInto, _pvRenderStruct, _pvXmlNode, _pvXmlInto, _pvRenderXmlTree, _pvCsvRows, _pvColName, _pvSheetTable, _pvRenderCsv, _pvRenderSheet, _pvSlideCache, _pvSlideFit, _pvSlidePaint, _pvLoadSlides, _pvRenderSlides, _pvRenderOutline, _uiZoom, _placeMenu, _pvMenuItems, closePvMenu, openPvMenu, _openCtx, openFileCtx, _setOpenFile};

// M3: globals for inline handlers / classic assets
window._placeMenu = _placeMenu;
window._uiZoom = _uiZoom;
window.esc = esc;

// M3: registry for 01-core (leaf module)
Object.defineProperty(R, "esc", { get: () => esc });

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setOpenFile(v) { _openFile = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { closePreview, emAddModel, emCosts, emCostsClear, emExportCsv, emRefresh, emSetActive, emTest, kbAddSource, kbClear, kbCreateNotebook, kbFiles, kbImport, kbReembed, kbRefresh, kbResearchGo, kbResearchMode, kbSearch, kbStatus, loadSttModel, openSessionNotebook, rerankTest, researchModelLs, researchSetActive, saveRerankModel, saveSttModel });
