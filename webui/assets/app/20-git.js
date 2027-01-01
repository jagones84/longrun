/* 2026-11-16 (operator): "right mouse click shall do something when pressed on
   different objects … in all webui objects". The objects that own a real menu
   (agent row, team header, plan step, artifact/file card) answer first and stop the
   event; this ONE listener fills every other object with the actions that are always
   true there — copy its identity, copy its text, and jump to the object it names.
   Text fields, editors and code blocks keep the browser's own menu (copy/paste). */

// M3: cross-module imports
import { $, _inspVisible, sessionId, R } from './01-core.js';
import { _setRailBadge } from './02-chat-todos.js';
import { copyRulesPath, scroll, who } from './03-pwa.js';
import { toast } from './06-composer.js';
import { _rawUrl, api, send } from './08-slash-send.js';
import { _agents, selectSession } from './09-sessions.js';
import { loadHistory } from './10-session-actions.js';
import { _isum } from './11-context-costs.js';
import { _showAgentInOrganigram, _showJobInControl, _showJobThread, graph } from './13-plan-goal.js';
import { confirmDelete, openRulesDir, uiAsk, uiConfirm } from './16-tools-panels.js';
import { _winRestore, mountSparkle } from './17-settings-window.js';
import { _csLabel, _inspSecOf } from './18-inspector.js';
import { _modelShort, currentModel, loadModels, openModelMenu, closeModelMenuHost } from './14-models-approvals.js';
import { _art, _openCtx, _placeMenu, _pv, _pvCopy, _pvIsPdf, _pvToggleSize, _uiZoom, closePreview, closePvMenu, esc, loadArtifacts, openFile, openFileCtx, openPvMenu, renderArtifacts } from './19-knowledge-docs.js';
import { approveEdits, rejectEdits } from './21-diff-markdown.js';
// 2026-12-31: the commit box grows with its message like the composer field — ONE
// grower for every auto-sizing textarea (`_growField`), never a second copy.
import { _growField } from './23-layout-boot.js';

function _sessOfAgentLabel(ref) {
  const raw = String(ref == null ? "" : (ref.name || ref.id || ref)).trim();
  if (!raw) return null;
  // 2026-12-13 (operator: relations must resolve by ANY handle): a session id, an
  // agent label (`A121`), an agent's registry id or its NAME all resolve to the ONE
  // session — a job's coordinator/workers name the agent by NAME, not by `A…`, so
  // the relations menu must accept all three or it silently offers nothing.
  if (_agents[raw]) return raw;                    // it IS a session id
  const want = raw.toUpperCase();
  for (const sid in _agents) {
    const a = _agents[sid];
    if (!a) continue;
    if (("A" + (a.n || String(a.id || "").replace(/\D+/g, ""))).toUpperCase() === want) return sid;
    if (String(a.id || "").toUpperCase() === want) return sid;
    if (String(a.name || "") === raw) return sid;
  }
  return null;
}
function _wireObjectContextMenu() {
  document.addEventListener("contextmenu", e => {
    if (e.defaultPrevented) return;
    const t = e.target;
    if (!t || !t.closest) return;
    if (t.closest("input, textarea, select, [contenteditable='true'], pre, code, .cm-editor, .monaco-editor, #artCtx, #pvMenu, .sess-menu, .pv-menu")) return;
    const host = t.closest("[data-path],[data-sid],[data-id],[data-job],[data-agent]")
              || t.closest(".card, .msg, .ev, .art-item, .edrow, .tool-card, .insp-row");
    const ds = (host && host.dataset) || {};
    const id = ds.sid || ds.id || ds.job || ds.agent || "";
    const sel = String((window.getSelection && window.getSelection()) || "").trim();
    const text = host ? String(host.innerText || host.textContent || "").replace(/\s+/g, " ").trim() : "";
    const items = [];
    if (sel) items.push({ ic: "⧉", label: "Copy the selection", act: () => _pvCopy(sel) });
    if (id) items.push({ ic: "⧉", label: "Copy the id " + id, act: () => _pvCopy(id) });
    if (ds.path) items.push({ ic: "⧉", label: "Copy the path", act: () => _pvCopy(ds.path) });
    if (text && text !== sel) items.push({ ic: "⧉", label: "Copy this text", act: () => _pvCopy(text) });
    // 2026-12-13 (operator: *"right-click … go to the relevant sessions called … see
    // the job in the job panel … put ALL the relations"*): an id found in the object
    // now offers its FULL relation set, not just a single jump — for an agent, open
    // its chat AND show it in the organigram; for a job, open the thread AND focus it
    // in the Control deck.
    const aid = (id + " " + text).match(/\bA\d{2,5}\b/);
    const asid = aid ? _sessOfAgentLabel(aid[0]) : null;
    if (asid) items.push({ ic: "\u2197", label: "Open " + aid[0] + "'s chat",
                           act: () => selectSession({ id: asid }) });
    if (asid) items.push({ ic: "\u2b22", label: "Show " + aid[0] + " in the organigram",
                           act: () => _showAgentInOrganigram(asid) });
    const jid = (id + " " + text).match(/\bJ\d+(?:\.\d+)?\b/);
    if (jid) items.push({ ic: "\u2263", label: "Open the job thread " + jid[0],
                          act: () => _showJobThread(jid[0]) });
    if (jid) items.push({ ic: "\u25a6", label: "Show " + jid[0] + " in the Control deck",
                          act: () => _showJobInControl(jid[0]) });
    if (!items.length) return;   // nothing to offer: leave the native menu alone
    e.preventDefault();
    _openCtx(e.clientX, e.clientY, id || ds.path || "", items);
  });
}

/* ---- posters on the cards -----------------------------------------------
   A poster is created only while its card is on screen and dropped when it
   leaves, so 500 cards never mean 500 live frames. An HTML/PDF poster is a whole
   document, so those are capped at ART_THUMB_LIVE; images and videos are cheap. */
const ART_THUMB_LIVE = 12;
let _artObs = null, _artThumbLive = 0;

function _artObserveThumbs(grid) {
  if (_artObs) _artObs.disconnect();
  _artThumbLive = 0;
  const thumbs = grid.querySelectorAll(".art-thumb");
  if (!thumbs.length) return;
  _artObs = new IntersectionObserver(entries => {
    entries.forEach(en => {
      if (en.isIntersecting) _artThumbFill(en.target);
      else _artThumbDrop(en.target);
    });
  }, { rootMargin: "160px 0px" });
  thumbs.forEach(t => _artObs.observe(t));
}

function _artThumbFill(box) {
  if (!box || box.dataset.on) return;
  const path = box.dataset.path, kind = box.dataset.kind;
  const pdf = _pvIsPdf(path);
  const heavy = kind === "html" || pdf;
  if (heavy && _artThumbLive >= ART_THUMB_LIVE) return;
  box.dataset.on = "1";
  if (heavy) { box.dataset.live = "1"; _artThumbLive += 1; }
  if (kind === "image") {
    const img = new Image();
    img.alt = ""; img.decoding = "async";
    img.onerror = () => _artThumbDrop(box);
    img.src = _rawUrl(path);
    box.appendChild(img);
  } else if (kind === "video") {
    const v = document.createElement("video");
    v.preload = "metadata"; v.muted = true; v.playsInline = true;
    v.src = _rawUrl(path) + "#t=0.1";
    box.appendChild(v);
  } else if (pdf) {
    const f = document.createElement("iframe");
    f.setAttribute("title", ""); f.setAttribute("tabindex", "-1");
    f.setAttribute("aria-hidden", "true");
    f.src = _rawUrl(path);
    box.appendChild(f);
  } else {
    _artThumbHtml(box, path);
  }
}

async function _artThumbHtml(box, path) {
  let r = null;
  try { r = await api("GET", "/api/fs/read?path=" + encodeURIComponent(path)); } catch (e) { r = null; }
  if (!box.dataset.on) return;
  if (!r || r.error || r.binary) { _artThumbDrop(box); return; }
  const f = document.createElement("iframe");
  f.setAttribute("sandbox", "");   // inert poster: no script, no same-origin, no popup
  f.setAttribute("title", ""); f.setAttribute("tabindex", "-1");
  f.setAttribute("aria-hidden", "true");
  f.srcdoc = r.text || "";
  box.innerHTML = "";
  box.appendChild(f);
}

function _artThumbDrop(box) {
  if (!box || !box.dataset.on) return;
  delete box.dataset.on;
  if (box.dataset.live) { delete box.dataset.live; _artThumbLive = Math.max(0, _artThumbLive - 1); }
  box.innerHTML = "";
}

/* A write (agent or editor) while the page is up must repaint it — the same
   event that refreshes the Workspace list. Nothing polls. */
function _artIfOpen() {
  if (document.body.classList.contains("artifacts-on")) loadArtifacts();
}

(function _wireArtifacts() {
  const s = $("artSearch");
  if (s) s.addEventListener("input", () => { _art.q = s.value.trim().toLowerCase(); renderArtifacts(); });
  const r = $("artReload");
  if (r) r.onclick = () => loadArtifacts();
  // The control picks WHICH folders to list, so it re-queries (a different folder
  // is a different answer, not a filter over the old one) — and both answers come
  // from folders on disk, so neither can come back empty because a journal is.
  const ss = $("artSess");
  if (ss) ss.onchange = () => { _art.scope = ss.value; loadArtifacts(); };
  const more = $("pvMore");
  if (more) more.onclick = () => {
    const m = $("pvMenu");
    if (m && !m.hidden) { closePvMenu(); return; }
    openPvMenu();
  };
  const pp = $("pvPath");
  if (pp) pp.onclick = () => { if (_pv.path) _pvCopy(_pv.path); };
  const pz = $("pvSize");
  if (pz) pz.onclick = () => _pvToggleSize();
  // Esc closes the topmost thing this page opened: a menu first, then the window.
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    const m = $("artCtx"), pm = $("pvMenu");
    if (m && !m.hidden) { m.hidden = true; return; }
    if (pm && !pm.hidden) { closePvMenu(); return; }
    if ($("pvWin") && !$("pvWin").hidden) closePreview();
  });
  // A click anywhere outside an open menu closes it (capture, so the click still
  // reaches whatever the operator aimed at).
  document.addEventListener("pointerdown", e => {
    const m = $("artCtx"), pm = $("pvMenu"), more = $("pvMore");
    if (m && !m.hidden && !m.contains(e.target)) m.hidden = true;
    if (pm && !pm.hidden && !pm.contains(e.target) && !(more && more.contains(e.target))) closePvMenu();
  }, true);
})();

/* ---- JAG-127: file-diff journal — change summary, side-by-side diff, undo ----
   The harness journals every fs.write/fs.edit under the session id (chat) or run
   id (agent). We surface it as: a per-turn change chip in the transcript, a
   "Changes" list in the Files panel, and a left→right (before/after) diff modal
   with per-file undo. Green = added, red = removed. */
let _editsBase = null;   // summary snapshot taken before the current turn → per-turn delta
let _diffPath = null;    // file shown in the diff modal
let _diffScopePending = "";  // journal scope handed to showDiff() out of band

function _short(p) { const i = String(p).lastIndexOf("/"); return i >= 0 ? p.slice(i + 1) : String(p); }
function _attr(s) { return esc(s).replace(/"/g, "&quot;"); }
/* The workspace path a file write/edit tool acted on (for the card "diff" button). */
function _toolFilePath(data) {
  const t = data && data.tool;
  if (t !== "fs.write" && t !== "fs.edit") return null;
  // EXACT recorded path FIRST: the tool result echoes the RESOLVED path it
  // journaled (ABSOLUTE when the edit happened in a worktree). A card that passed
  // the model's relative `args.path` made the journal resolve it by a tail match
  // and rebuilt a context-only, zero-change diff of the wrong entry. `data.data`
  // is the tool result `data` (carries `path`); fall back to the call's args.
  const rec = data && data.data && typeof data.data === "object" ? data.data.path : "";
  if (typeof rec === "string" && rec) return rec;
  try {
    const a = typeof data.args === "string" ? JSON.parse(data.args) : (data.args || {});
    return (a && a.path) ? a.path : null;
  } catch (e) { return null; }
}

function _editLine(files) {
  const cr = files.filter(f => f && f.action === "created");
  const md = files.filter(f => f && f.action === "modified");
  const S = a => a.reduce((n, f) => n + (f.add || 0), 0);
  const D = a => a.reduce((n, f) => n + (f.del || 0), 0);
  const parts = [];
  if (cr.length) parts.push(cr.length + " created <span class=\"add\">+" + S(cr) + "</span>");
  if (md.length) parts.push(md.length + " edited <span class=\"add\">+" + S(md) + "</span> <span class=\"del\">−" + D(md) + "</span>");
  return parts.join(" · ");
}

/* Per-turn chip: the files touched since the baseline, with their NET +N/−M
   (the same numbers the diff modal and the Changes list show). */
function _editsDelta(base, cur) {
  const b = {};
  ((base && base.files) || []).forEach(f => { b[f.path] = f; });
  const files = [];
  (cur.files || []).forEach(f => {
    const o = b[f.path];
    const de = (f.edits || 0) - ((o && o.edits) || 0);
    if (de <= 0) return;  // not touched this turn
    const action = (!o && f.action === "created") ? "created" : "modified";
    files.push({ path: f.path, action, add: f.add, del: f.del, edits: de });
  });
  return files;
}

function editsChip(files) {
  if (!files || !files.length) return;
  const wrap = document.createElement("div");
  wrap.className = "msg ai";
  const d = document.createElement("div");
  d.className = "card editchip";
  d.innerHTML =
    '<div class="ehead"><span>✎ <b>' + files.length + "</b> file" + (files.length > 1 ? "s" : "") + " changed</span>" +
    '<span class="remaining" style="flex:1">' + _editLine(files) + "</span>" +
    '<button class="ghost eap" style="font-size:10px" title="keep every changed file as written, clear the pending list">✓ approve all</button>' +
    '<button class="ghost erj" style="font-size:10px" title="restore every changed file to its pre-image">↩ reject all</button></div>' +
    files.filter(Boolean).map(f => '<div class="efile" data-p="' + _attr(f.path) + '" title="' + _attr(f.path) + '">' +
        '<span class="efopen" title="open ' + _attr(f.path) + ' in the editor">' +
        '<span class="edkind' + (f.action === "created" ? " new" : "") + '">' +
        (f.action === "created" ? "new" : "edit") + "</span>" +
        '<span class="en">' + esc(_short(f.path)) + "</span></span>" +
        '<span class="efstat" title="show the diff for this file"><span class="add">+' + f.add + '</span><span class="del">−' + f.del + "</span></span></div>").join("");
  wrap.appendChild(d); $("log").appendChild(wrap); scroll();
  // JAG-452: the filename opens the file in the editor (no diff); the +/-N badge
  // opens the side-by-side diff modal.
  d.querySelectorAll(".efile").forEach(r => {
    const p = r.dataset.p;
    const op = r.querySelector(".efopen"); if (op) op.onclick = () => openFile(p);
    const st = r.querySelector(".efstat"); if (st) st.onclick = () => showDiff(p);
  });
  d.querySelector(".eap").onclick = () => _settleEditChip(d, "approved");
  d.querySelector(".erj").onclick = () => _settleEditChip(d, "rejected");
}

async function _settleEditChip(card, decision) {
  const buttons = Array.from(card.querySelectorAll(".eap, .erj"));
  buttons.forEach(button => { button.disabled = true; });
  try {
    const ok = decision === "approved"
      ? await approveEdits(null) : await rejectEdits(null);
    if (!ok) {
      buttons.forEach(button => { button.disabled = false; });
      return;
    }
    const decided = card.querySelector(decision === "approved" ? ".eap" : ".erj");
    const other = card.querySelector(decision === "approved" ? ".erj" : ".eap");
    if (decided) {
      decided.textContent = decision === "approved" ? "✓ approved" : "↩ rejected";
      decided.title = decision === "approved" ? "changes approved" : "changes rejected";
      decided.disabled = true;
    }
    if (other) other.remove();
  } catch (error) {
    const details = card.querySelector(".ehead .remaining");
    if (details) details.textContent = "review failed: " + String(error);
    buttons.forEach(button => { button.disabled = false; });
  }
}

/* After each chat turn: diff against the baseline and emit a change chip. */
async function refreshEdits() {
  if (!sessionId) return;
  let cur;
  try { cur = await api("GET", "/api/edits?session=" + encodeURIComponent(sessionId)); } catch (e) { return; }
  if (!cur || cur.error) return;
  // JAG-431r4b: an invalid/missing baseline (loadHistory catch -> null, or a failed
  // first fetch) made _editsDelta treat EVERY current file as newly created this
  // turn -> a false "N files changed" chip. Re-baseline silently instead.
  const delta = (_editsBase && !_editsBase.error) ? _editsDelta(_editsBase, cur) : [];
  _editsBase = cur;
  if (delta.length) editsChip(delta);
  if ($("editsList")) _renderEditsList(cur);
}

/* Files panel: full change list for the current session. */
async function loadEdits() {
  const box = $("editsList");
  if (!box) return;
  if (!sessionId) { box.innerHTML = '<div class="remaining">open a session</div>'; $("editsStat").textContent = "—"; return; }
  let cur;
  try { cur = await api("GET", "/api/edits?session=" + encodeURIComponent(sessionId)); }
  catch (e) { box.innerHTML = '<div class="remaining">' + esc(e) + "</div>"; return; }
  _editsBase = cur;
  _renderEditsList(cur);
}

function _renderEditsList(cur) {
  const box = $("editsList"); if (!box) return;
  const files = (cur && cur.files) || [];
  _setRailBadge("editsBtn", files.length);
  _csLabel();   // ROUND 180: the strip's "N files changed" follows the list
  $("editsStat").innerHTML = files.length ? (files.length + " file" + (files.length > 1 ? "s" : "") + " · " + _editLine(files)) : "no changes";
  if (!files.length) { box.innerHTML = '<div class="remaining">no changes recorded in this session</div>'; return; }
  box.innerHTML = "";
  files.forEach(f => {
    const row = document.createElement("div");
    row.className = "ftrow";
    // The disk, not the journal, has the last word: a file another process
    // changed (or deleted) carries a glyph INSIDE the kind chip. The hover text
    // says the rest, and the row stays one name + one meta line.
    const kindChip = (function () {
      const kind = f.action === "created" ? "new" : "edit";
      const d = (f.disk === "changed" || f.disk === "missing") ? f.disk : "";
      if (!d) return '<span class="edkind' + (kind === "new" ? " new" : "") + '">' + kind + "</span>";
      return '<span class="edkind' + (kind === "new" ? " new" : "") + '">' + kind +
        '<span class="eddisk' + (d === "missing" ? " missing" : "") + '" role="img" aria-label="'
        + (d === "missing" ? "missing on disk" : "changed on disk") + '" title="'
        + (d === "missing"
            ? "deleted on disk — reject restores the journal's pre-image"
            : "changed on disk after it was recorded — the counts and the diff show the file as it is now")
        + '">' + (d === "missing" ? "⊘" : "●") + "</span></span>";
    })();
    row.innerHTML =
      // 2026-12-01 (operator): ONE line per change. The basename flexes and
      // truncates; the kind chip, the +/-N badge and the two buttons stay fixed
      // on the right, so a 20-file session costs 20 lines, not 40. The full path
      // stays in the tooltip and in the diff header.
      '<span class="edname" title="' + _attr(f.path) + ' — open in the editor" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer;border-bottom:1px dotted transparent">' +
      esc(_short(f.path)) + "</span>" +
      '<div class="edmeta">' + kindChip +
      // JAG-452: the +/-N badge is its own control (opens the diff); the name opens the file.
      '<span class="edstat" title="show the diff for this file" style="cursor:pointer;border-radius:5px;padding:0 2px;border-bottom:1px dotted var(--line)">' +
      '<span class="add">+' + f.add + '</span><span class="del">−' + f.del + "</span></span>" +
      '<button class="ghost ed-ok" title="approve: keep this file as written, clear it from the list">✓</button>' +
      '<button class="ghost ed-no" title="reject: restore this file to its pre-image">↩</button></div>';
    row.title = f.path;
    row.querySelector(".edname").onclick = () => openFile(f.path);
    row.querySelector(".edstat").onclick = () => showDiff(f.path);
    row.querySelector(".ed-ok").onclick = () => approveEdits(f.path);
    row.querySelector(".ed-no").onclick = () => rejectEdits(f.path);
    // 7d9d1e9cb947: the same right-click menu as an artifact card — the absolute path is
    // the first line, so the rail can answer "where is this file" without a click.
    row.oncontextmenu = e => {
      e.preventDefault();
      openFileCtx(e.clientX, e.clientY,
                  { path: f.path, name: _short(f.path), exists: f.disk !== "missing" });
    };
    box.appendChild(row);
  });
}

/* THE diff window's ONE renderer. The edit journal (a turn's edit) and the
   Source Control panel (a file's git change) both land here — one author for the
   rows, line numbers, header and rail, never a second copy (`skip` rows included). */
function _diffRowsHtml(rows) {
  let oldLine = 1, newLine = 1;
  const html = (rows || []).map(r => {
    if (r.t === "skip") {
      const n = Math.max(0, parseInt(r.n, 10) || 0);
      oldLine += n; newLine += n;
      return '<div class="diffrow r-skip"><span class="dskip">⋯ ' + n
        + " unchanged lines</span></div>";
    }
    const hasOld = r.t === "ctx" || r.t === "del"
      || (r.t === "chg" && r.has_l === true);
    const hasNew = r.t === "ctx" || r.t === "add"
      || (r.t === "chg" && r.has_r === true);
    const oldNumber = hasOld ? oldLine++ : "";
    const newNumber = hasNew ? newLine++ : "";
    return '<div class="diffrow r-' + esc(r.t) + '"><span class="dl"><span class="dnum">'
      + oldNumber + '</span><span class="dtext">' + esc(r.l) + '</span></span>'
      + '<span class="dr"><span class="dnum">' + newNumber
      + '</span><span class="dtext">' + esc(r.r) + "</span></span></div>";
  }).join("");
  return '<div class="diffhead"><span><span></span><span>before</span></span>'
    + '<span><span></span><span>after</span></span></div>' + html;
}
function _openDiffView(o) {
  const journal = o.mode === "journal";
  $("diffTitle").textContent = o.title || "diff";
  $("diffSub").textContent = o.sub || "";
  $("diffStat").innerHTML = o.error ? "" : '<span class="add">+' + (o.add || 0)
    + '</span> <span class="del">−' + (o.del || 0) + "</span>";
  $("diffApprove").hidden = !journal;
  $("diffApprove").disabled = !!o.error;
  $("diffUndo").hidden = !journal;
  $("diffUndo").disabled = !!o.error || o.canUndo === false;
  // 2026-12-07 (operator: *"menu a tendina … collassare il file di diff"*): a MULTI-file
  // diff — each file is its own collapsible <details> with its own +/− stats, so the
  // operator expands only the file they are reading. Single-file diffs keep the old body.
  const secs = o.sections;
  $("diffBody").innerHTML = o.error ? ""
    : (secs && secs.length)
      ? secs.map(s => '<details class="diffsec" open>'
        + '<summary class="diffsec-h"><span class="diffsec-t">' + esc(s.title || "") + "</span>"
        + '<span class="u-f1"></span><span class="diffsec-st"><span class="add">+'
        + (s.add || 0) + '</span> <span class="del">−' + (s.del || 0) + "</span></span></summary>"
        + '<div class="diffsec-b">' + _diffRowsHtml(s.rows || []) + "</div></details>").join("")
      : _diffRowsHtml(o.rows);
  // 2026-12-16: NON-MODAL — no backdrop, so the closing click lands on the target.
  $("diffBackdrop").hidden = true;
  $("diffView").hidden = false;
  // 2026-11-29 (operator): re-clamp NOW that the box is measurable. `_winRestore` at boot
  // ran on a still-`hidden` diff (`offsetWidth` 0 → its 120px fallback), so a place saved
  // on a wider screen opened PAST the viewport edge — taking the rail with it. The runs
  // panel and the settings window already re-place on every open for exactly this reason.
  _winRestore($("diffView"), "sf_win_diff");
  // An error has no rows to map; a MULTI-file diff has no single rail either.
  if (o.error || (secs && secs.length)) { $("diffMap").hidden = true; return; }
  _buildDiffMap();
}
/* A transcript card opens ONLY the change its own tool call made (`at` = the
   journal ts the tool result carries). The whole-file reading belongs to the
   Source Control panel — the GitLens rule the operator named.
   2026-12-13 (subagent diff parity): a nested card's journal lives under the
   CHILD run id; `scopeKey` is an explicit override, else the pending
   out-of-band scope (set on the pinned call sites), else the parent session.
   SAME panel, SAME function, no duplicate. */
async function showDiff(path, at, scopeKey) {
  _diffPath = path;
  const _scopeKey = scopeKey || _diffScopePending || sessionId || "";
  _diffScopePending = "";
  let d;
  try {
    d = await api("GET", "/api/edits/diff?session=" + encodeURIComponent(_scopeKey)
      + "&path=" + encodeURIComponent(path)
      + (at != null && at !== "" ? "&ts=" + encodeURIComponent(at) : ""));
  } catch (e) { d = { error: String(e) }; }
  if (!d || d.error) {
    _openDiffView({ title: _short(path), sub: (d && d.error) || "error",
                    rows: [], mode: "journal", error: true });
    return;
  }
  const scope = d.scope === "edit"
    ? "this edit" + (d.ts ? " · " + new Date(d.ts * 1000).toLocaleTimeString() : "")
    : (d.edits || 1) + " edit(s)";
  _openDiffView({
    title: _short(path), mode: "journal", add: d.add, del: d.del, rows: d.rows || [],
    canUndo: !!(d.add || d.del || (d.rows || []).length),
    sub: path + "  ·  " + scope + "  ·  " + (d.action === "created" ? "created" : "modified")
      + (d.disk === "changed" ? "  ·  file changed on disk" :
        d.disk === "missing" ? "  ·  missing on disk" : "")
      + (d.truncated ? "  ·  truncated" : "")
      // A capped file whose change sits past the stored window: say WHY the rows
      // carry only context, so the card's own counts are never contradicted
      // silently (the note is the server's, never a fabricated zero diff).
      + (d.note ? "  ·  " + d.note : ""),
  });
}
/* The right-edge rail IS the diff's scrollbar (VS Code / GitLens overview): ticks
   mark every change, the translucent window is the thumb, a click jumps and a drag
   scrubs. The body's native bar is hidden, so there is ONE bar — a 7px strip over
   an undraggable scrollbar was the defect ("theres no pointer and clicking in rg
   side will not jump").

   2026-11-29 (operator: *"i marker sull RH sidebar … l'ultima non è proporzionale al
   file in diff"*). The rail used to paint the RENDERED rows over the rendered pixels.
   A diff COLLAPSES unchanged runs (`r-skip`, "830 unchanged lines"), so a change that
   sits in the first fifth of a 25k-line file landed at the bottom of the rail whenever
   the two hunks happened to fill the window. The rail is now the FILE's map: every row
   is placed on an AFTER-side line grid (`skip` advances by its `n`, a delete advances
   by 0), so bands sit where the change really is. The thumb position follows the
   visible file line, while its stable height reflects the rendered viewport. A
   click/drag maps the percentage back to the nearest row. */
function _buildDiffMap() {
  const body = $("diffBody"), map = $("diffMap");
  if (!body || !map) return;
  const bt = body.getBoundingClientRect().top;
  const rows = Array.from(body.querySelectorAll(".diffrow"));
  const kindOf = row => {
    const m = /(?:^|\s)r-(add|del|chg|skip|ctx)(?:\s|$)/.exec(row.className);
    return m ? m[1] : "ctx";
  };
  // AFTER-side line grid: each rendered row owns [start, end).
  const geo = [];
  let after = 0;
  rows.forEach(row => {
    const r = row.getBoundingClientRect();
    const kind = kindOf(row);
    const start = after;
    if (kind === "skip") after += parseInt(String(row.textContent || "").replace(/\D+/g, ""), 10) || 0;
    else if (kind !== "del") after += 1;
    geo.push({ row: row, kind: kind, px: r.top - bt + body.scrollTop, h: r.height,
               start: start, end: after });
  });
  const total = Math.max(1, after);
  // A changed REGION is ONE band, not one tick per line: a contiguous run of
  // add/del/chg rows paints a single bar (green add, red delete, amber change).
  const marks = [];
  let band = null;
  const flush = () => {
    if (!band) return;
    const top = 100 * band.start / total;
    const hgt = Math.max(0.4, 100 * (band.end - band.start) / total);
    marks.push('<i class="dm-band b-' + band.kind + '" style="top:' + top.toFixed(3)
      + "%;height:" + Math.min(hgt, 100 - top).toFixed(3) + '%"></i>');
    band = null;
  };
  geo.forEach(g => {
    if (g.kind !== "add" && g.kind !== "del" && g.kind !== "chg") { flush(); return; }
    const kind = g.kind;
    if (band && Math.abs(band.bottom - g.px) < 1.5) {
      band.bottom = g.px + g.h;
      band.end = g.end;
      if (kind !== "add") band.kind = kind;      // a delete/change inside the run wins
    } else {
      flush();
      band = { start: g.start, end: g.end, kind: kind, bottom: g.px + g.h };
    }
  });
  flush();
  // The thumb is painted FIRST so the change bands stay legible on top of it.
  map.innerHTML = '<b class="dm-thumb"></b>' + marks.join("");
  map.hidden = false;
  const thumb = map.querySelector(".dm-thumb");
  const stableThumbHeight = () => Math.max(3, Math.min(100,
    100 * body.clientHeight / Math.max(1, body.scrollHeight)));
  const sync = () => {
    const h = body.clientHeight || 1;
    const thumbHeight = stableThumbHeight();
    thumb.style.height = thumbHeight + "%";
    const view = geo.filter(g => g.px + g.h > body.scrollTop + 1
                             && g.px < body.scrollTop + h - 1);
    if (!view.length) { thumb.style.top = "0%"; return; }
    const top = 100 * view[0].start / total;
    thumb.style.top = Math.max(0, Math.min(100 - thumbHeight, top)) + "%";
  };
  // A percentage of the rail is a FILE line, not a rendered pixel: land the scroll on
  // the row that owns that line (a collapsed run jumps the whole skipped block).
  const jump = ev => {
    const r = map.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (ev.clientY - r.top) / (r.height || 1)));
    const line = pct * total;
    const hit = geo.find(g => g.end >= line) || geo[geo.length - 1];
    if (hit) body.scrollTop = Math.max(0, hit.px - body.clientHeight * 0.35);
    sync();
  };
  let dragging = false;
  map.onpointerdown = ev => {
    ev.preventDefault();
    dragging = true;
    try { map.setPointerCapture(ev.pointerId); } catch (e) {}
    jump(ev);
  };
  map.onpointermove = ev => { if (dragging) jump(ev); };
  map.onpointerup = () => { dragging = false; };
  map.onpointercancel = () => { dragging = false; };
  map.onwheel = ev => { ev.preventDefault(); body.scrollTop += ev.deltaY; sync(); };
  body.onscroll = sync;
  sync();
  const first = body.querySelector(".diffrow.r-add, .diffrow.r-del, .diffrow.r-chg");
  if (first) {
    const br = body.getBoundingClientRect(), fr = first.getBoundingClientRect();
    body.scrollTop = Math.max(0, body.scrollTop + (fr.top - br.top) - 16);
    sync();
  }
}
function closeDiff() {
  $("diffBackdrop").hidden = true; $("diffView").hidden = true;
  // 2026-11-28: a GIT diff hides the journal's approve/reject pair (they do not
  // apply); closing always restores the journal's own anatomy.
  $("diffApprove").hidden = false; $("diffUndo").hidden = false;
}
/* 2026-12-16 (operator): the diff is a NON-MODAL panel — a click outside closes it AND
   reaches the control behind it (capture phase, no preventDefault), so no click is
   wasted on a focus change first. Escape closes it too, unless a dialog sits above. */
document.addEventListener("pointerdown", e => {
  const v = $("diffView");
  if (!v || v.hidden || v.contains(e.target)) return;
  closeDiff();
}, true);
document.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  const v = $("diffView");
  if (!v || v.hidden) return;
  const above = ["mcpJsonWin", "settingsWin", "gitView", "pvWin", "imgView"]
    .some(id => { const n = $(id); return n && !n.hidden; });
  if (!above) closeDiff();
});

/* ── Source Control (git) ──────────────────────────────────────────────────
   2026-11-28. ONE panel node, TWO mounts: `#gitInspSlot` in the inspector and
   `#gitWinBody` in the expanded window. `gitExpand()` re-parents it, so the
   commit box, its draft and the list exist ONCE — never a mirrored second
   surface. Data comes from `/api/git/*`; the diff reuses the window the edit
   journal already renders (same `{t,l,r}` rows, one renderer). */
const GIT_STATE = { repos: [], sel: [], repo: "", status: null, groups: [], log: null,
                    sha: null, shaRepo: null, files: null, tags: null, bySha: {}, graphStamp: "",
                    cmp: "", compare: null,
                    // 2026-12-08 (operator: *"una specie di compare multirami? … tra i
                    // tre rami e l'ultimo corrente"*): `cmpRefs` is the SET of refs the
                    // multi-ref compare is built from (the two-step `cmp` above stays for
                    // the pair). `cmpBusy` rings the ✨ while the reviewer reads.
                    // `cmpInstr` is the message that refines the comparison, kept so a
                    // reload does not drop what was typed (`_gitLiveSave`).
                    cmpRefs: [], cmpBusy: false, cmpInstr: "",
                    msel: [], mAnchor: "", review: null, rfHidden: {},
                    revBusy: false, revInstr: "",
                    // 2026-12-07 (operator: *"nella review la barra review devo poter
                    // mettere uno o piu' messaggi … messaggi o piu' AI review"*): the
                    // instructions box is multi-line (each line = one message) and every
                    // "Review Diff" run is kept so the operator can stack SEVERAL AI
                    // reviews over the same selection and compare them.
                    reviewRuns: [],
                    // 2026-12-06 (GitLens' "Reviewing Comparison"): the review is a
                    // MODE of the panel, with a checklist grouped by commit, viewed /
                    // excluded marks and an Orient reading plan. `viewed` and
                    // `excluded` are keyed by path and persisted per repo+range.
                    reviewView: false, viewed: {}, excluded: {}, plan: null,
                    orientBusy: false, readPath: "",
                    at: 0, open: (() => {
                      try { return JSON.parse(localStorage.getItem("sf_git_sec") || "{}") || {}; }
                      catch (e) { return {}; }
                    })() };
const _GIT_ROW_H = 44, _GIT_LANE_W = 22, _GIT_SEL_MAX = 4, _GIT_COLORS = 12,
  /* 2026-12-11 (operator, graph beside GitLens': past 6 concurrent lanes every extra
     lane collapsed onto the last column — `Math.min(j, width-1)` with
     `_gitLanes(commits, 6)` — so routes overlapped instead of fanning out): the
     gutter now grows with the history (up to 16 lanes, one hue each), GitLens'
     reading — every branch keeps its own column. */ _GIT_MAX_LANES = 16;
/* 2026-12-18 (operator: *"i don't see origins"*, and GitLens' own row showed a `+1`):
   how many ref chips a commit row draws inline before the tail collapses into ONE
   `+N` chip — a commit can carry a local branch, its remote twin and tags at once,
   and the old hard `slice(0, 2)` dropped the rest with no sign they existed. */
const _GIT_REF_MAX = 3;
/* 2026-12-18: the Graph filter's debounce — ONE timer at module scope, so a fast typist
   (or a paste) never queues a render per keystroke. */
let _gitFilterTimer = 0;
/* 2026-12-07 (operator, his panel beside GitLens': the graphs *"non tornano per
   nulla"*): geometry measured on both. GitLens' lane pitch is 22px against ~33px
   commit rows (ratio 1.5); Longrun's was 18px against 44px rows (ratio 2.44), so its
   lanes were crowded horizontally while the graph stretched vertically. The pitch
   now matches GitLens (22px); the ratio drops to 2.0, the closest a TWO-line row
   reaches. The dot follows: GitLens' is 10px wide at a 22px pitch, so `r=4` plus the
   2px background stroke gives exactly 10px with 12px of daylight at the new pitch
   (with `r=5` the dots nearly touched at the old 18px pitch). */
const _GIT_DOT_R = 4;
// 2026-12-26: no dot-edge join constant any more — the branch curves run INTO
// the node's centre and the fixed-geometry node layer (`.gitgnode`, see
// `_gitGraphRow`) paints over their ends. The join is covered at ANY row
// height, where a viewBox-unit offset drifted as soon as the lane svg
// stretched past 44px and the node it measured against deformed with it.
/* One page of history. The server clamps a page to `repogit.MAX_LOG` (60) and
   answers `more`; the panel draws this many rows, then offers the next page. */
const _GIT_PAGE = 40;
const _GIT_GRAPH_REFRESH_MS = 30000;
let _gitGraphRefreshTimer = null, _gitGraphRefreshBusy = false, _gitGraphRefreshEpoch = 0;

function _gitSession() { return sessionId || ""; }

/* ── the ANALYSIS lifecycle — review + comparison survive a reload AND another device ─
   2026-12-08 (operator: *"se faccio refresh o restart si perde NO si deve perdere…
   avevo fatto fior fior di analisi e persa per un refresh pagina… si deve aprire il
   pannello analysis… sempre collassabile così lo ritroviamo"*, then *"si"* to storing it
   on the SERVER so it reopens after the browser is closed and is reachable from another
   device). In GitLens a review session and its Search & Compare results are PINNED state
   that survives a webview reload. Here `GIT_STATE` lived only in memory, so a refresh
   started empty. The whole analysis blob — review, comparison, the stacked AI runs, the
   Orient plan, the reading position, viewed/excluded marks and the typed instructions —
   is written ONCE per render from the SAME in-memory state, to TWO places:
     1. `localStorage` (per SESSION) — instant, same device;
     2. the SERVER, per REPO (`/api/git/live`) — so another browser/device that opens the
        same repository gets it back, even after this browser was closed.
   `_gitLiveHydrate` picks the NEWER of the two on load (`saved_at`). Only an explicit ✕
   clears it; the back arrow LEAVES the reader and keeps the review as its own
   collapsible section, so it is never lost on a mis-click. */
function _gitLiveKey() { return "sf_git_live:" + (sessionId || "default"); }
let _gitLivePrev = "", _gitLivePrevKey = "", _gitLivePushTimer = null;
/* The server copy is debounced (typing/render must not flood it) and best-effort: a
   failed push never blocks the panel (the localStorage copy still holds it). */
function _gitLivePush(repo, s) {
  if (!repo) return;
  try { clearTimeout(_gitLivePushTimer); } catch (e) {}
  _gitLivePushTimer = setTimeout(() => {
    let blob = null; try { blob = JSON.parse(s); } catch (e) { return; }
    try { api("POST", "/api/git/live", _gitBody({ blob: blob }, repo)).catch(() => {}); }
    catch (e) {}
  }, 800);
}
function _gitLiveSave() {
  const rv = GIT_STATE.review, cmp = GIT_STATE.compare;
  if (!rv && !cmp) return;   // nothing to persist — NEVER wipe a stored analysis
  const obj = {
    review: rv || null, compare: cmp || null,
    reviewRuns: (GIT_STATE.reviewRuns || []).slice(0, 8),
    plan: GIT_STATE.plan || null, readPath: GIT_STATE.readPath || "",
    reviewView: !!GIT_STATE.reviewView,
    viewed: GIT_STATE.viewed || {}, excluded: GIT_STATE.excluded || {},
    instr: GIT_STATE.revInstr || "", cmpInstr: GIT_STATE.cmpInstr || "",
    revModel: GIT_STATE.revModel || "",
  };
  let body = "";
  try { body = JSON.stringify(obj); } catch (e) { return; }
  const key = _gitLiveKey();
  if (body === _gitLivePrev && key === _gitLivePrevKey) return;  // nothing changed
  _gitLivePrev = body; _gitLivePrevKey = key;
  obj.saved_at = Date.now();
  let s = ""; try { s = JSON.stringify(obj); } catch (e) { return; }
  try { localStorage.setItem(key, s); } catch (e) {}
  _gitLivePush((rv && rv.repo) || (cmp && cmp.repo) || _gitRepo(), s);
}
function _gitLiveApply(o) {
  if (!o) return;
  if (o.review && o.review.ok) { GIT_STATE.review = o.review; GIT_STATE.open["review"] = true; }
  if (o.compare && o.compare.ok) { GIT_STATE.compare = o.compare; GIT_STATE.open["compare"] = true; }
  GIT_STATE.reviewRuns = o.reviewRuns || [];
  GIT_STATE.plan = o.plan || null;
  GIT_STATE.readPath = o.readPath || "";
  if (o.viewed && typeof o.viewed === "object") GIT_STATE.viewed = o.viewed;
  if (o.excluded && typeof o.excluded === "object") GIT_STATE.excluded = o.excluded;
  if (typeof o.instr === "string") GIT_STATE.revInstr = o.instr;
  if (typeof o.cmpInstr === "string") GIT_STATE.cmpInstr = o.cmpInstr;
  GIT_STATE.revModel = o.revModel || "";   // "" = routing default (also for legacy blobs)
  GIT_STATE.reviewView = !!o.reviewView && !!(o.review && o.review.ok);
}
/* Same device, instant: the localStorage copy. */
function _gitLiveRestore() {
  try { _gitLiveApply(JSON.parse(localStorage.getItem(_gitLiveKey()) || "null")); } catch (e) {}
}
/* The `when` key of one stacked AI review pass — the SAME identity the server
   tombstones by (`git_analysis._run_when`: the int of `when`, -2 when the value
   is unusable). One key, both sides of the wire, or the two filters disagree. */
function _gitRunWhen(r) {
  const w = Number(r && r.when);
  return Number.isFinite(w) ? Math.trunc(w) : -2;
}
/* Drop, from a candidate live blob, every AI review pass the SERVER has deleted
   (`deletedRuns` tombstones, keyed by `when` — the mirror of the filter
   `live_save` applies server-side). 2026-12-21 (operator: the 16 Dec pass,
   deleted server-side in the morning, was back on his phone at 22:26 — *"sono
   sempre a dodici finding"*): the restore below picks the NEWER copy, and a
   stale localStorage stack is often the newer one, so the pick itself must be
   filtered or the deleted pass renders again and the next save re-pushes it.
   The head run (reviewRuns[0]) is the pass whose full result `review` holds —
   `gitReviewAI` writes the two together — so a tombstoned head takes `review`
   and its reader state with it, exactly what `_gitLiveClear("review")` drops.
   No server tombstones (or no server copy): the blob rides through unchanged. */
function _gitLiveFilterDeleted(o, srv) {
  if (!o || !srv || !Array.isArray(srv.deletedRuns) || !srv.deletedRuns.length) return o;
  const dead = new Set(srv.deletedRuns.map(w => {
    const n = Number(w);
    return Number.isFinite(n) ? Math.trunc(n) : -2;
  }));
  const runs = Array.isArray(o.reviewRuns) ? o.reviewRuns : [];
  const kept = runs.filter(r => !dead.has(_gitRunWhen(r)));
  if (kept.length === runs.length) return o;
  const out = Object.assign({}, o, { reviewRuns: kept });
  if (out.review && runs.length && dead.has(_gitRunWhen(runs[0]))) {
    out.review = null; out.plan = null; out.readPath = "";
    out.viewed = {}; out.excluded = {}; out.reviewView = false;
  }
  return out;
}
/* The full restore: take the NEWER of the localStorage copy and the SERVER copy, so a
   device that never saw this analysis (or a browser that was closed) still gets it back.
   The pick is filtered through the server tombstones before it is applied or
   written back (`_gitLiveFilterDeleted`), so a pass deleted server-side never
   renders again from a stale local copy. */
async function _gitLiveHydrate(repo) {
  let local = null, srv = null;
  try { local = JSON.parse(localStorage.getItem(_gitLiveKey()) || "null"); } catch (e) {}
  try {
    const q = await api("GET", "/api/git/live?session=" + encodeURIComponent(_gitSession())
      + "&repo=" + encodeURIComponent(repo || _gitRepo()));
    if (q && q.ok && q.blob) srv = q.blob;
  } catch (e) {}
  const pick = (srv && (!local || (srv.saved_at || 0) > (local.saved_at || 0))) ? srv : local;
  if (!pick) return;
  const live = _gitLiveFilterDeleted(pick, srv);
  // The pick is authoritative for the analysis: a part the winning blob
  // does NOT hold (deleted server-side, filtered above) must not survive
  // from the restore paint — _gitLiveApply only ever sets, never clears.
  if (!live.review) GIT_STATE.review = null;
  if (!live.compare) GIT_STATE.compare = null;
  _gitLiveApply(live);
  try { localStorage.setItem(_gitLiveKey(), JSON.stringify(live)); } catch (e) {}
  _gitLivePrev = "";   // let the next render re-establish the signature
}
/* Clear ONE part (or all) of the persisted analysis — only the explicit ✕ controls
   call it, so "close" is the one and only thing that ever drops it (both copies). */
function _gitLiveClear(what) {
  let o = null;
  try { o = JSON.parse(localStorage.getItem(_gitLiveKey()) || "null"); } catch (e) { o = null; }
  const repo = (o && o.review && o.review.repo) || (o && o.compare && o.compare.repo)
    || (GIT_STATE.review && GIT_STATE.review.repo)
    || (GIT_STATE.compare && GIT_STATE.compare.repo) || _gitRepo();
  if (o) {
    if (what === "review" || what === "all") {
      o.review = null; o.reviewRuns = []; o.plan = null; o.readPath = "";
      o.viewed = {}; o.excluded = {}; o.reviewView = false;
    }
    if (what === "compare" || what === "all") o.compare = null;
    try {
      if (!o.review && !o.compare) localStorage.removeItem(_gitLiveKey());
      else localStorage.setItem(_gitLiveKey(), JSON.stringify(o));
    } catch (e) {}
  }
  if (!repo) return;
  if (!o || (!o.review && !o.compare)) {
    try { api("POST", "/api/git/live", _gitBody({ clear: true }, repo)).catch(() => {}); } catch (e) {}
  } else {
    _gitLivePush(repo, JSON.stringify(o));
  }
}
/* Delete ONE stacked AI review pass (its `when` stamp is its stable id) — the
   local stack and the SERVER copy move together: the verb edits the stored
   blob, then the normal save re-pushes this device's (identical) state. */
async function _gitRunDelete(when) {
  const w = Number(when) || 0;
  if (!w) return;
  const repo = (GIT_STATE.review && GIT_STATE.review.repo) || _gitRepo();
  GIT_STATE.reviewRuns = (GIT_STATE.reviewRuns || []).filter(r => (r.when || 0) !== w);
  try { await api("POST", "/api/git/live", _gitBody({ run_delete: w }, repo)); } catch (e) {}
  _gitLivePrev = ""; _gitLiveSave(); _gitRender();
  toast("AI review pass deleted");
}
/* Delete EVERY failed AI review pass (the ones carrying an `ai_error`) and
   keep the succeeded ones — the bulk twin of the per-pass ✕ above. */
async function _gitRunsClearFailed() {
  const repo = (GIT_STATE.review && GIT_STATE.review.repo) || _gitRepo();
  const before = (GIT_STATE.reviewRuns || []).length;
  GIT_STATE.reviewRuns = (GIT_STATE.reviewRuns || []).filter(r => !(r && r.ai_error));
  const gone = before - GIT_STATE.reviewRuns.length;
  try { await api("POST", "/api/git/live", _gitBody({ runs_clear_failed: true }, repo)); } catch (e) {}
  _gitLivePrev = ""; _gitLiveSave(); _gitRender();
  if (gone) toast("deleted " + gone + " failed AI review pass" + (gone === 1 ? "" : "es"));
}
function _gitMsgKey(repo) {
  const g = _gitGroup(repo);
  const root = (g && g.st && g.st.root) || repo || "default";
  return "sf_git_msg:" + root;
}
function _gitDraft(repo) {
  try { return localStorage.getItem(_gitMsgKey(repo)) || ""; } catch (e) { return ""; }
}
/* JAG-666: the panel's durable view changes when a branch merge lands, but nothing
   told it — `loadGit()` ran only on clicks, panel switches and the manual reload
   button, so a stale "1 unmerged branch" stayed on screen until F5 (measured live).
   The merge now publishes `evolve.merge` on the existing feed; 15-feed.js forwards
   the kind to THIS hook (15-feed already imports 20-git, so the dependency points
   this way — no cycle). A burst (N merges in one tool call) must repaint once, not
   N times: at most ONE refresh per 500 ms window, and only while the panel is open. */
const _GIT_MERGE_DEBOUNCE_MS = 500;
let _gitMergeTimer = null;
function _gitMergeRefresh() {
  if (_gitMergeTimer) return;            // a burst fires at most one load
  _gitMergeTimer = setTimeout(() => {
    _gitMergeTimer = null;
    if (!_gitOpen()) return;             // an invisible panel repaints on next open
    loadGit();
  }, _GIT_MERGE_DEBOUNCE_MS);
}
/* Visible = the expanded window is open OR the inspector section is expanded. */
function _gitOpen() {
  // 2026-12-13: `hidden` is not visibility. On the phone's sessions view the git
  // section's `.insp-body` stays un-hidden while the whole inspector is off-screen,
  // so this answered TRUE and a session switch fetched /api/git/{repos,live,status,
  // history,log} for a surface nobody could see. The inspector branch now requires
  // the panel to be ON SCREEN (the git PAGE branch keeps its own visibility test).
  const gv = $("gitView");
  if (gv && !gv.hidden) {
    const gr = gv.getBoundingClientRect();
    if (gr.width > 0 && gr.height > 0) return true;
  }
  if (!_inspVisible()) return false;
  const sec = _inspSecOf("git");
  const body = sec && sec.querySelector(".insp-body");
  return !!(body && !body.hidden);
}
function _gitPanel() {
  let p = $("gitPanel");
  if (p) return p;
  p = document.createElement("div");
  p.id = "gitPanel";
  p.className = "gitsc";
  const slot = $("gitInspSlot");
  if (slot) slot.appendChild(p);
  return p;
}
function _gitMount(where) {
  const p = _gitPanel();
  const host = where === "win" ? $("gitWinBody") : $("gitInspSlot");
  if (host && p.parentNode !== host) host.appendChild(p);
  p.classList.toggle("wide", where === "win");
  $("gitBackdrop").hidden = where !== "win";
  $("gitView").hidden = where !== "win";
}
/* data-call of the inspector's "expand" link, the window's ✕ and its backdrop. */
function gitExpand() {
  const toWin = $("gitView").hidden;
  _gitMount(toWin ? "win" : "insp");
  if (toWin) loadGit();
}

/* ── data ─────────────────────────────────────────────────────────────────── */
/* The Repositories section exists because ONE workspace can hold several
   checkouts (the harness + the nested `src/Matrix`). Trae's rule: tick more than
   one and their changes render TOGETHER, each group naming its own repository.
   The PRIMARY (first ticked) feeds the Graph and the rail badge. */
function _gitRepo() {
  if (GIT_STATE.repo) return GIT_STATE.repo;
  try { return localStorage.getItem(_gitRepoKey()) || ""; } catch (e) { return ""; }
}
function _gitRepoKey() { return "sf_git_repo:" + (sessionId || "default"); }
function _gitSelKey() { return "sf_git_sel:" + (sessionId || "default"); }
/* 2026-11-29 (operator: *"se cambio workspace o sessione il Source Control non si sposta
   su quel workspace"*). `GIT_STATE` lives for the whole page, so a selection made in
   workspace A still passed the `known` filter after switching to workspace B and the panel
   stayed there. Forgetting the in-memory reading makes the per-session keys the only
   memory. */
function _gitForget() {
  GIT_STATE.repos = []; GIT_STATE.sel = []; GIT_STATE.repo = "";
  GIT_STATE.groups = []; GIT_STATE.status = null; GIT_STATE.sha = null;
  GIT_STATE.shaRepo = null; GIT_STATE.files = null; GIT_STATE.log = null;
  GIT_STATE.tags = null; GIT_STATE.bySha = {}; GIT_STATE.at = 0;
  GIT_STATE.cmp = ""; GIT_STATE.compare = null; GIT_STATE.cmpRefs = []; GIT_STATE.cmpInstr = "";
  GIT_STATE.msel = []; GIT_STATE.mAnchor = ""; GIT_STATE.review = null;
  GIT_STATE.rfHidden = {}; GIT_STATE.revBusy = false; GIT_STATE.revInstr = "";
  GIT_STATE.reviewRuns = [];
  GIT_STATE.reviewView = false; GIT_STATE.viewed = {}; GIT_STATE.excluded = {};
  GIT_STATE.plan = null; GIT_STATE.orientBusy = false; GIT_STATE.readPath = "";
}
/* A WORKSPACE change invalidates the session's own choice too: those paths belong to the
   old folder. The next load starts from the workspace's own repository (repos[0]). */
function _gitForgetSession() {
  try { localStorage.removeItem(_gitSelKey()); } catch (e) {}
  try { localStorage.removeItem(_gitRepoKey()); } catch (e) {}
  _gitForget();
}
/* Is this checkout inside the workspace the panel just resolved? A stale selection from
   another workspace is not, and it is what this guards against (the backend no longer
   lists the harness checkout as a row, 2026-12-04). */
function _gitInWs(path, ws) {
  if (!ws) return true;
  const w = String(ws).replace(/\/+$/, "");
  if (path === w || String(path).indexOf(w + "/") === 0) return true;
  // 2026-12-03 (operator, TRAE as the reference): a LINKED WORKTREE of a repository in
  // this workspace is a legitimate target even though it lives OUTSIDE the folder (the
  // evolution root). It is accepted only when the server's own repo list returned it
  // as a worktree row — the allow-set stays the server's answer, never a path the
  // browser invented — so the workspace fence still holds for anything else.
  return (GIT_STATE.repos || []).some(r => r && r.worktree && r.path === path);
}
function _gitSel() {
  if (GIT_STATE.sel && GIT_STATE.sel.length) return GIT_STATE.sel;
  const one = _gitRepo();
  return one ? [one] : [];
}
function _gitGroup(path) {
  return (GIT_STATE.groups || []).find(g => g.path === path) || null;
}
function _gitSetSel(list) {
  const paths = (list || []).filter(Boolean).slice(0, _GIT_SEL_MAX);
  if (!paths.length) return;
  GIT_STATE.sel = paths; GIT_STATE.repo = paths[0];
  GIT_STATE.sha = null; GIT_STATE.files = null;
  try { localStorage.setItem(_gitSelKey(), JSON.stringify(paths)); } catch (e) {}
  try { localStorage.setItem(_gitRepoKey(), paths[0]); } catch (e) {}
  loadGit();
}
/* A repository row (not its checkbox) selects that checkout alone. */
function _gitSetRepo(path) { if (path) _gitSetSel([path]); }
/* 2026-12-18 (operator: *"i don't see origins"* → *"improvements?"*): the refs HIDDEN
   from a graph and the row FILTER are the panel's own view state, stored beside
   `sf_git_sel` / `sf_git_repo` — per session, per repository, so switching back
   restores exactly the graph you left. ONE hide mechanism: the `×` on a ref chip and
   the "hide remotes" shortcut write the SAME set (`_gitHidden`), never a second list. */
function _gitGraphKey() { return "sf_git_hidden:" + (sessionId || "default"); }
function _gitHiddenAll() {
  try { return JSON.parse(localStorage.getItem(_gitGraphKey()) || "{}") || {}; }
  catch (e) { return {}; }
}
function _gitHidden(repo) {
  const m = _gitHiddenAll()[repo || ""];
  return Array.isArray(m) ? m.slice() : [];
}
function _gitSetHidden(repo, list) {
  const m = _gitHiddenAll();
  const names = (list || []).filter(Boolean).slice(0, 200);
  if (names.length) m[repo || ""] = names; else delete m[repo || ""];
  try { localStorage.setItem(_gitGraphKey(), JSON.stringify(m)); } catch (e) {}
}
function _gitHideRef(repo, name) {
  if (!name) return;
  const cur = _gitHidden(repo);
  if (cur.indexOf(name) < 0) cur.push(name);
  _gitSetHidden(repo, cur);
  _gitRender();
}
function _gitUnhide(repo) { _gitSetHidden(repo, []); _gitRender(); }
/* Hide EVERY remote-tracking ref the window carries (the shortcut for "I don't want
   the fetched tips on screen") — one pass, then the same show-all button brings them
   back. */
function _gitHideRemotes(repo) {
  const g = _gitGroup(repo) || {};
  const commits = ((g.log || (repo === _gitRepo() ? GIT_STATE.log : null)) || {}).commits || [];
  const cur = _gitHidden(repo);
  commits.forEach(c => (c.refs || []).forEach(r => {
    const n = _gitRefLabel(r);
    if (_gitRefRemote(r) && n && cur.indexOf(n) < 0) cur.push(n);
  }));
  _gitSetHidden(repo, cur);
  _gitRender();
}
/* The commits a Graph DRAWS: a ref the operator hid is stripped from every row (its
   chip and its lane go; the commits stay when another ref still reaches them — GitLens'
   rule), then the filter text narrows the rows. Applied BEFORE `_gitLanes`, so the
   lanes are recomputed on the visible set and no line is left dangling. */
function _gitGraphCommits(commits, repo) {
  const hidden = _gitHidden(repo);
  const q = String(GIT_STATE.gfilter || "").trim().toLowerCase();
  return (commits || []).map(c => {
    if (!hidden.length) return c;
    const refs = (c.refs || []).filter(r => hidden.indexOf(_gitRefLabel(r)) < 0);
    return refs.length === (c.refs || []).length ? c : Object.assign({}, c, { refs: refs });
  }).filter(c => !q
    || (String(c.subject || "") + " " + String(c.author || "") + " "
        + String(c.short || c.sha || "")).toLowerCase().indexOf(q) >= 0);
}
/* The Graph's own toolbar: the row FILTER, the count of hidden refs with the ONE reset
   that brings them back (GitLens' "N hidden"), and the hide-remotes shortcut. */
/* 2026-12-30 (operator, mobile screenshot: *"I want a mode (button in source panels?)
   to put comments on branch trees in one line (not wrapped). Clicking and re-clicking
   would toggle between wrap and non-wrap, so that in non-wrap mode, I can see much more
   compact lines. in mobile mode"*). The 2026-12-26 contract WRAPS every datum so
   none is lost — right by default, but a merge subject then eats 3-4 lines and three
   commits fill the screen. This is the MODE that stops the wrap on demand: ONE boolean,
   persisted per browser, painted as `#gitPanel.git-oneline` — the geometry lives in
   app.css (`.gitsc.git-oneline`), and NOTHING is hidden either way.
   2026-12-31 (operator: *"Why is the wrap commit button only present in the mobile
   version and not the desktop? They shall be equal"*): the wrap is the graph's default
   at EVERY width, so the toggle is offered at every width too — one mode, one memory,
   no dead control on either surface.
   2026-12-31 (operator: *"i want a third mode on click on that icon … much more compact:
   one line per text beside the bullet graph so graph lines appear much more compact, that
   bullet in charts much more close each other … now three modes of display decided by
   subsequent clicks on that icon"*): the boolean becomes a THREE-STATE cycle
   wrap → one-line → dense → wrap, persisted in the same key as `0`/`1`/`d` (the old
   `1`/`0` values keep reading as one-line/wrap, and `o` reads as one-line too, so a
   saved choice survives the upgrade).
   Dense is ONE 22px line per commit beside the lanes: the second text line folds into
   the first (`display: contents`), the avatar/merge glyph goes, the bullet rows sit at
   half the 44px pitch. The boolean helpers stay as the cycle's read/write face —
   `_gitOneLine()` is now "a compact mode is on" (one-line OR dense) — so the standing
   pins keep driving the same door. */
const _GIT_ONELINE_KEY = "sf_git_oneline";
const _GIT_MODES = ["wrap", "oneline", "dense"];
function _gitMode() {
  try {
    const v = localStorage.getItem(_GIT_ONELINE_KEY);
    if (v === "d") return "dense";
    if (v === "1" || v === "o") return "oneline";
    return "wrap";
  } catch (e) { return "wrap"; }
}
function _gitSetMode(mode) {
  const v = _GIT_MODES.indexOf(mode) >= 0 ? mode : "wrap";
  try {
    localStorage.setItem(_GIT_ONELINE_KEY,
      v === "dense" ? "d" : v === "oneline" ? "1" : "0");
  } catch (e) {}
  _gitPaintOneLine();
  return v;
}
function _gitCycleMode() {
  const cur = _gitMode();
  return _gitSetMode(_GIT_MODES[(_GIT_MODES.indexOf(cur) + 1) % _GIT_MODES.length]);
}
function _gitOneLine() { return _gitMode() !== "wrap"; }
function _gitSetOneLine(on) { return _gitSetMode(on ? "oneline" : "wrap") !== "wrap"; }
function _gitToggleOneLine() { return _gitCycleMode() !== "wrap"; }
function _gitPaintOneLine() {
  const p = $("gitPanel");
  if (!p) return;
  const m = _gitMode();
  p.classList.toggle("git-oneline", m === "oneline");
  p.classList.toggle("git-dense", m === "dense");
}
function _gitGraphBar(repo, hiddenN) {
  const _m = _gitMode();   // read ONCE: label, tooltip and glyph must agree
  return '<div class="gitgbar">'
    + '<input class="gitgfilter" data-git-filter="1" data-repo="' + _attr(repo) + '"'
    + ' type="search" value="' + _attr(GIT_STATE.gfilter || "") + '"'
    + ' placeholder="filter commits…" aria-label="filter the graph rows by subject, author or commit id">'
    + (hiddenN
      ? '<button class="ghost gita gitgunhide" data-git-unhide="1" data-repo="' + _attr(repo)
        + '" aria-label="show the refs hidden from this graph" title="show the refs hidden from this graph">'
        + hiddenN + " hidden · show</button>"
      : "")
    // 2026-12-03 (operator: "in source control panel hide remotes shall be a frameless icon
    // as other icons in the webui"): the verb is an ICON-ONLY control now — the same
    // `.git-ic` glyph box the network/rewrite verbs in the group head use (no resting
    // frame, hover surface, accent on focus). The name it no longer prints lives in
    // `aria-label`, and `title` is the visible copy of it.
    + '<button class="ghost gita git-ic gitghiderem" data-git-hide-remotes="1" data-repo="'
    + _attr(repo)
    + '" aria-label="hide every remote-tracking ref from this graph"'
    + ' title="hide every remote-tracking ref (fetched tips) from this graph">'
    + _gitIcon("remotes") + "</button>"
    // 2026-12-30 (operator: *"a mode … to put comments on branch trees in one line (not
    // wrapped). Clicking and re-clicking would toggle"*): ONE control, the glyph = the
    // STATE (the apprPill pattern), aria-pressed = the machine-readable half, the
    // tooltip names the act AND the next mode. It sits in the bar at EVERY width
    // (2026-12-31: the modes it drives apply at every width, so neither surface gets a
    // dead control). Frameless: the CSS drops the ghost border/box — the glyph is the
    // control, the accent tint is the state.
    + '<button class="ghost gita gitoneline" data-git-oneline="1" data-repo="' + _attr(repo)
    + '" aria-pressed="' + (_m !== "wrap" ? "true" : "false") + '"'
    + ' aria-label="graph display mode: ' + _m + ' — click to cycle"'
    + ' title="' + _attr(_m === "dense"
        ? "commit rows: dense — one tight line per commit beside the lanes. Click for wrapped."
        : _m === "oneline"
          ? "commit rows: one line per row — no wrapping (compact). Click for dense."
          : "commit rows: wrapped. Click for one line per row (compact).") + '">'
    + _gitIcon(_m) + "</button>"
    + "</div>";
}
function _gitToggleRepo(path, on) {
  const cur = _gitSel().slice(), at = cur.indexOf(path);
  if (on && at < 0) cur.push(path);
  else if (!on && at >= 0) cur.splice(at, 1);
  else return;
  // The panel always reads at least one repository: a refused untick re-paints the
  // checkbox from the state, so the control never shows a value the data does not.
  // 2026-12-04 (operator: "la checkbox … non funziona su longrun"): the checkbox is
  // never silently `disabled` — a refused untick says WHY, so the click always acts.
  if (!cur.length) { toast("at least one repository stays selected — tick another first"); _gitRender(); return; }
  _gitSetSel(cur);
}
function _gitQFor(sid, repo) {
  return "session=" + sid + (repo ? "&repo=" + encodeURIComponent(repo) : "");
}
/* GitLens' two-step compare ("Select for Compare" → "Compare with Selected"),
   applied to everything this panel lists. A TARGET is a checkout (`ref` empty —
   its HEAD) or a BRANCH of one (`ref` = the branch name), ONE shape for both
   (2026-12-04, operator: *"tutto deve poter confrontare"*). The first click picks,
   the second compares the two TIPS; the answer becomes the Compare section. */
function _gitCmpTarget(root, ref) { return { root: String(root || ""), ref: String(ref || "") }; }
function _gitCmpSame(t, root, ref) {
  return !!t && t.root === root && String(t.ref || "") === String(ref || "");
}
function _gitCmpLabel(t) { return t.ref ? t.ref : _short(t.root); }
async function gitPickCompare(root, ref) {
  const t = _gitCmpTarget(root, ref);
  if (!t.root) return;
  if (!GIT_STATE.cmp) {
    GIT_STATE.cmp = t;
    _gitRender();
    toast("selected " + _gitCmpLabel(t) + " for compare — now pick the second side");
    return;
  }
  if (_gitCmpSame(GIT_STATE.cmp, t.root, t.ref)) { GIT_STATE.cmp = ""; _gitRender(); return; }
  const first = GIT_STATE.cmp;
  GIT_STATE.cmp = "";
  const d = await api("GET", "/api/git/compare?session=" + encodeURIComponent(_gitSession())
    + "&a=" + encodeURIComponent(first.root) + "&b=" + encodeURIComponent(t.root)
    + (first.ref ? "&aref=" + encodeURIComponent(first.ref) : "")
    + (t.ref ? "&bref=" + encodeURIComponent(t.ref) : ""));
  if (!d || d.ok === false) {
    toast((d && d.error) || "cannot compare these checkouts");
    _gitRender();
    return;
  }
  GIT_STATE.compare = d;
  GIT_STATE.open["compare"] = true;
  _gitRender();
}
/* Pick a BRANCH of `root` as a compare side (2026-12-04, operator: *"tutto deve
   poter confrontare"*): the branch list opens in COMPARE mode — each row sets the
   compare target instead of switching branch — so a branch compares against the
   working tree, or two branches against each other. Same two-step as ⇄. */
async function gitPickBranchCompare(anchor, repo) {
  repo = repo || _gitRepo();
  let d = null;
  try { d = await api("GET", "/api/git/branches?"
    + _gitQFor(encodeURIComponent(_gitSession()), repo)); }
  catch (e) { d = null; }
  if (!d || d.error || d.ok === false) { toast((d && d.error) || "could not read branches"); return; }
  const items = ((d.branches) || []).map(b => ({
    ic: (_gitCmpSame(GIT_STATE.cmp, repo, b.name) ? "●" : "○"),
    label: b.name + (b.current ? "   (current)" : "") + (b.worktree ? "   ↗ worktree" : ""),
    act: () => gitPickCompare(repo, b.name),
  }));
  if (!items.length) { toast("no branch to compare in " + _short(repo)); return; }
  const r = anchor.getBoundingClientRect();
  _openCtx(r.left, r.bottom + 4, "compare: " + _short(repo), items);
}
function _gitQ(sid) { return _gitQFor(sid, _gitRepo()); }

/* ── MULTI-ref compare (GitLens' Search & Compare, N-up) ──────────────────────
   2026-12-08 (operator: *"non c'è un tool compare … una specie di compare multirami?
   … tra i tre rami e l'ultimo corrente? … non so se ha senso a tre oppure va fatto due
   a due"*). GitLens compares TWO refs at a time; this answers the SET: tick any number
   of branches, then compare them together — each ref vs the checkout's own line plus
   every PAIR (both readings at once). The set lives in `GIT_STATE.cmpRefs`; the menu is
   its own picker, and a tick re-opens it in place. The reviewer (✨) can then read the
   comparison with the operator's message (`gitCompareAI`). */
function _gitCmpRefs() { return GIT_STATE.cmpRefs || []; }
function _gitCmpRefHas(ref) { return _gitCmpRefs().indexOf(ref) >= 0; }
function _gitCmpRefToggle(ref) {
  const cur = _gitCmpRefs().slice(), at = cur.indexOf(ref);
  if (at >= 0) cur.splice(at, 1); else cur.push(ref);
  GIT_STATE.cmpRefs = cur;
}
async function gitCompareRefs(repo, refs) {
  repo = repo || _gitRepo();
  refs = (refs || _gitCmpRefs()).slice();
  if (refs.length < 2) { toast("pick at least two refs to compare"); return; }
  let d = null;
  try {
    d = await api("GET", "/api/git/compare?session=" + encodeURIComponent(_gitSession())
      + "&repo=" + encodeURIComponent(repo) + "&refs=" + encodeURIComponent(refs.join(",")));
  } catch (e) { d = { ok: false, error: "the compare request failed" }; }
  if (!d || d.ok === false) { toast((d && d.error) || "cannot compare these refs"); _gitRender(); return; }
  GIT_STATE.compare = d;
  GIT_STATE.open["compare"] = true;
  _gitRender();
  const np = (d.pairs || []).length;
  toast("comparing " + (d.refs || []).length + " refs · " + np + " pair" + (np === 1 ? "" : "s"));
}
/* The reviewer over the SAME set (GitLens' instructions box on Compare): the
   comparison is re-read with the operator's one-per-line messages applied. */
async function gitCompareAI(repo, refs) {
  const cmp = GIT_STATE.compare || {};
  repo = repo || (cmp.repo) || _gitRepo();
  refs = (refs || (cmp.refs || []).map(r => r.ref)).slice();
  if (GIT_STATE.cmpBusy || refs.length < 2) { if (refs.length < 2) toast("start a compare first"); return; }
  const box = _gitPanel() && _gitPanel().querySelector(".gitcmp-instr");
  if (box) GIT_STATE.cmpInstr = box.value || "";   // keep it across the busy re-render
  const msgs = String(GIT_STATE.cmpInstr || "").split("\n").map(s => s.trim()).filter(Boolean);
  GIT_STATE.cmpBusy = true;
  GIT_STATE.open["compare"] = true;
  _gitRender();
  let d = null;
  try {
    d = await api("POST", "/api/git/compare", _gitBody({ session: _gitSession(), repo: repo,
                                                         refs: refs, messages: msgs }));
  } catch (e) { d = { ok: false, error: "the compare request failed" }; }
  GIT_STATE.cmpBusy = false;
  if (!d || d.ok === false) {
    toast((d && d.error) || "the comparison failed"); _gitRender(); return;
  }
  GIT_STATE.compare = d;
  _gitRender();
  const n = (d.findings || []).length;
  toast(d.ai_error ? ("compare analysis: " + d.ai_error)
    : ("compare analysis — " + n + " finding" + (n === 1 ? "" : "s")));
}
/* The multi-select menu: the checkout's branches as a checklist, the running
   selection at the top (Compare / Clear), each tick re-opening the menu in place. */
async function gitRepoMultiCompareMenu(anchor, repo) {
  repo = repo || _gitRepo();
  let d = null;
  try { d = await api("GET", "/api/git/branches?"
    + _gitQFor(encodeURIComponent(_gitSession()), repo)); }
  catch (e) { d = null; }
  const picked = _gitCmpRefs();
  const items = [];
  if (picked.length >= 2) items.push({ ic: "⇄", label: "compare the " + picked.length + " selected refs",
    act: () => gitCompareRefs(repo, picked) });
  const branches = (d && !d.error && d.ok !== false) ? (d.branches || []) : [];
  branches.forEach(b => items.push({
    ic: _gitCmpRefHas(b.name) ? "☑" : "☐",
    label: b.name + (b.current ? "   (current)" : ""),
    act: () => { _gitCmpRefToggle(b.name); gitRepoMultiCompareMenu(anchor, repo); },
  }));
  if (picked.length) items.push({ ic: "✕", label: "clear the selection",
    act: () => { GIT_STATE.cmpRefs = []; gitRepoMultiCompareMenu(anchor, repo); } });
  if (!items.length) { toast("no branch to compare in " + _short(repo)); return; }
  const r = anchor.getBoundingClientRect();
  _openCtx(r.left, r.bottom + 4, "compare several refs in " + _short(repo), items);
}

/* ── commit SELECTION + REVIEW (GitLens' Review Changes) ──────────────────────
   2026-12-04 (operator: *"con ctrl+click … selezioni più commit uno per uno … e
   poi tra due selezioni come classico … ci sarà un tasto REVIEW che fa la review
   dei commit contenuti dentro la selezione, trovando i FINDINGS"*). The selection
   is sticky: ctrl/cmd-click toggles one commit, shift-click selects the range from
   the anchor to the clicked row (the classic file-manager rule), Esc clears. */
function _gitMsel() { return GIT_STATE.msel || []; }
function _gitMselHas(sha) { return !!sha && _gitMsel().indexOf(sha) >= 0; }
function _gitMselClear() { GIT_STATE.msel = []; GIT_STATE.mAnchor = ""; _gitRender(); }
// Esc clears the commit selection while the Source Control panel is on screen —
// bound ONCE for the page (a per-render binding would stack listeners).
if (!window._gitEscBound) {
  window._gitEscBound = true;
  document.addEventListener("keydown", ev => {
    if (ev.key !== "Escape" || !(GIT_STATE.msel || []).length) return;
    const panel = _gitPanel();
    if (panel && panel.offsetParent !== null) _gitMselClear();
  });
}
/* Every commit row of one repository, in graph order — the range a shift-click spans. */
function _gitRowsOf(repo) {
  const p = _gitPanel();
  if (!p) return [];
  return Array.from(p.querySelectorAll(".gitgrow[data-sha]"))
    .filter(r => (r.dataset.repo || _gitRepo()) === repo)
    .map(r => r.dataset.sha);
}
function _gitSelClick(sha, repo, ev) {
  if (ev.shiftKey && (GIT_STATE.mAnchor || _gitMsel().length)) {
    const order = _gitRowsOf(repo);
    let a = order.indexOf(GIT_STATE.mAnchor || _gitMsel()[0]);
    const b = order.indexOf(sha);
    if (a < 0) a = b;
    if (b < 0) return;
    const [lo, hi] = a <= b ? [a, b] : [b, a];
    GIT_STATE.msel = order.slice(lo, hi + 1);
    _gitRender();
    return;
  }
  if (ev.ctrlKey || ev.metaKey) {
    const cur = _gitMsel().slice(), at = cur.indexOf(sha);
    if (at >= 0) cur.splice(at, 1); else cur.push(sha);
    GIT_STATE.msel = cur;
    GIT_STATE.mAnchor = sha;
    _gitRender();
    return;
  }
  // A plain click keeps the old behaviour (open the commit's files) and sets the
  // anchor, so a following shift-click ranges from here.
  GIT_STATE.mAnchor = sha;
}
/* ── the review session (GitLens' "Reviewing Comparison") ─────────────────────
   2026-12-06 (operator, GitLens screenshot: *"has also orientation button in
   review … can you implement in longrun?"*). The review is no longer a section
   at the bottom of the panel: it is a MODE that takes the panel over, with the
   header (`base..tip`, progress, findings), the diff reading controls, a
   checklist grouped by COMMIT, viewed/excluded marks, the findings pane and the
   instructions row (Review Diff / Orient / Review in Repo). */
function _gitReviewKey(rv) {
  const s = (rv && rv.scope) || {};
  return "sf_git_rev:" + ((rv && rv.repo) || _gitRepo()) + ":" + (s.range || s.tip || "");
}
function _gitReviewRestore(rv) {
  GIT_STATE.viewed = {}; GIT_STATE.excluded = {};
  try {
    const o = JSON.parse(localStorage.getItem(_gitReviewKey(rv)) || "{}") || {};
    if (o && typeof o.viewed === "object" && o.viewed) GIT_STATE.viewed = o.viewed;
    if (o && typeof o.excluded === "object" && o.excluded) GIT_STATE.excluded = o.excluded;
  } catch (e) {}
}
function _gitReviewPersist(rv) {
  if (!rv) return;
  try {
    localStorage.setItem(_gitReviewKey(rv), JSON.stringify(
      { viewed: GIT_STATE.viewed || {}, excluded: GIT_STATE.excluded || {} }));
  } catch (e) {}
}
/* Every (commit, file) pair, newest commit first — the checklist's own order. A
   path CAN repeat here (two commits touched it); `viewed` is per PATH, so reading
   the file once checks it everywhere, like GitLens. */
function _gitReviewItems(rv) {
  const out = [];
  ((rv && rv.commits) || []).forEach(c => {
    ((c && c.files) || []).forEach(f => {
      out.push(Object.assign({}, f, { commit: c.sha || "", short: c.short || "",
                                       subject: c.subject || "" }));
    });
  });
  return out;
}
/* The reading order: the Orient plan when one is loaded, else commit order. ONE
   row per path — the diff is the unit a reader opens. */
function _gitReviewOrder(rv) {
  const items = _gitReviewItems(rv), byPath = {}, order = [], seen = {};
  items.forEach(f => { if (!byPath[f.path]) byPath[f.path] = f; });
  const plan = GIT_STATE.plan;
  if (plan && (plan.groups || []).length) {
    plan.groups.forEach(g => (g.files || []).forEach(x => {
      const f = byPath[x.path];
      if (f && !seen[x.path]) {
        seen[x.path] = 1;
        order.push(Object.assign({}, f, { note: x.note || "", planGroup: g.name || "" }));
      }
    }));
    (plan.unplaced || []).forEach(p => {
      const f = byPath[p];
      if (f && !seen[p]) { seen[p] = 1; order.push(f); }
    });
  }
  items.forEach(f => { if (!seen[f.path]) { seen[f.path] = 1; order.push(f); } });
  return order;
}
function _gitReviewCounts(rv) {
  const excluded = GIT_STATE.excluded || {}, viewed = GIT_STATE.viewed || {};
  const seen = {};
  let total = 0, done = 0;
  _gitReviewOrder(rv).forEach(f => {
    if (seen[f.path] || excluded[f.path]) return;
    seen[f.path] = 1; total += 1;
    if (viewed[f.path]) done += 1;
  });
  const vis = _gitVisibleFindings(rv || {});
  return { total: total, done: done, open: vis.length,
           dismissed: ((rv && rv.findings) || []).length - vis.length };
}
/* 2026-12-07 (operator: *"anche gli WIP changes devono essere reviewabili … tutte le
   funzioni che hanno i commit veri"*): review the UNCOMMITTED working changes exactly
   like a commit selection. Same review view (checklist, viewed marks, findings, Orient,
   Review Diff), one synthetic "WIP" commit — no commit required. */
async function gitReviewWorking(repo) {
  repo = repo || _gitRepo();
  if (GIT_STATE.revBusy) return;
  GIT_STATE.revBusy = true;
  GIT_STATE.open["review"] = true;
  _gitRender();
  let d = null;
  try {
    d = await api("GET", "/api/git/review?session=" + encodeURIComponent(_gitSession())
      + "&repo=" + encodeURIComponent(repo) + "&scope=working");
  } catch (e) { d = { ok: false, error: "the review request failed" }; }
  GIT_STATE.revBusy = false;
  if (!d || d.ok === false) {
    toast((d && d.error) || "cannot review the working changes"); _gitRender(); return;
  }
  GIT_STATE.review = d;
  GIT_STATE.rfHidden = {};
  GIT_STATE.reviewView = true;
  GIT_STATE.plan = null;
  GIT_STATE.readPath = "";
  _gitReviewRestore(d);
  GIT_STATE.open["review"] = true;
  _gitRender();
  const n = _gitReviewCounts(d);
  toast("Reviewing working changes · " + n.total + " file(s)");
}
async function gitReviewSelection(repo) {
  repo = repo || _gitRepo();
  const shas = _gitMsel();
  if (!shas.length) { toast("select commits first — ctrl-click or shift-click in the graph"); return; }
  const d = await api("GET", "/api/git/review?session="
    + encodeURIComponent(_gitSession()) + "&repo=" + encodeURIComponent(repo)
    + "&shas=" + encodeURIComponent(shas.join(",")));
  if (!d || d.ok === false) { toast((d && d.error) || "cannot review this selection"); return; }
  GIT_STATE.review = d;
  GIT_STATE.rfHidden = {};
  GIT_STATE.reviewView = true;
  GIT_STATE.plan = null;
  GIT_STATE.readPath = "";
  _gitReviewRestore(d);
  GIT_STATE.open["review"] = true;
  _gitRender();
  const n = _gitReviewCounts(d);
  toast((d.findings || []).length + " finding(s) in " + (d.scope || {}).range
        + " · " + n.total + " file(s) to read");
}
/* GitLens' "Orient": ONE model call that plans the READING ORDER (groups by
   concern + a note per file). It is not a layout toggle — it reorders the SAME
   checklist and leaves viewed marks, exclusions and findings alone. */
async function gitReviewOrient(repo) {
  const rv = GIT_STATE.review;
  if (!rv) { toast("start a review first"); return; }
  if (GIT_STATE.orientBusy) return;
  const shas = (rv.commits || []).map(c => c.sha).filter(Boolean);
  if (!shas.length) { toast("start a review first"); return; }
  GIT_STATE.orientBusy = true;
  _gitRender();
  let d = null;
  try {
    const body = { shas: shas, mode: "orient", instructions: GIT_STATE.revInstr || "" };
    // The operator's review-model choice governs Orient too (same conditional
    // shape as gitReviewAI): absent/empty leaves the routing reviewer in charge.
    if (GIT_STATE.revModel) body.model = GIT_STATE.revModel;
    d = await api("POST", "/api/git/review", _gitBody(body, rv.repo || repo));
  } catch (e) { d = { ok: false, error: "the Orient request failed" }; }
  GIT_STATE.orientBusy = false;
  if (!d || d.ok === false) {
    toast((d && d.error) || "cannot plan the reading order"); _gitRender(); return;
  }
  if (d.ai_error || !(d.groups || []).length) {
    GIT_STATE.plan = null;
    toast("Orient: " + (d.ai_error || "no reading plan"), "warn");
  } else {
    GIT_STATE.plan = d;
    const placed = (d.groups || []).reduce((n, g) => n + ((g.files || []).length), 0);
    toast("reading plan: " + d.groups.length + " group(s) · " + placed + " file(s) placed");
  }
  _gitRender();
}
/* GitLens' "Review in Repo": hand the CHANGE to the coding agent. Longrun's
   channel is the composer (never an auto-send), so the brief lands there and the
   operator presses Enter. */
function gitReviewInRepo() {
  const rv = GIT_STATE.review;
  if (!rv) return;
  const inp = $("inp");
  if (!inp) { toast("open a chat, then hand the review to the agent", "warn"); return; }
  const s = rv.scope || {}, sm = rv.summary || {};
  const all = _gitReviewOrder(rv);
  const brief = "Review this change in the repository, as a code reviewer.\n\n"
    + "Repo: " + _short(rv.repo) + "\nRange: " + (s.range || "") + " ("
    + (sm.commits || 0) + " commits, " + (sm.files || 0) + " files)\n"
    + "Read the code, its callers and its tests, then report findings as CRITICAL / "
    + "WARNING / SUGGESTION with file:line and a suggested fix. Do not change files yet.\n\n"
    + "Files:\n"
    + all.map(f => "- " + f.path + " ([" + (f.status || "M") + "] +" + (f.add || 0)
      + "/-" + (f.del || 0) + ")").join("\n");
  inp.value = (inp.value ? inp.value.replace(/\s+$/, "") + "\n\n" : "") + brief;
  inp.dispatchEvent(new Event("input", { bubbles: true }));
  inp.focus();
  toast("the review brief is in the message box — press Enter to send it to the agent");
}
function _gitReviewToggleView(path, on) {
  const rv = GIT_STATE.review; if (!rv) return;
  const seen = GIT_STATE.viewed || (GIT_STATE.viewed = {});
  if (on) seen[path] = true; else delete seen[path];
  _gitReviewPersist(rv);
  _gitRender();
}
function _gitReviewToggleExclude(path) {
  const rv = GIT_STATE.review; if (!rv) return;
  const ex = GIT_STATE.excluded || (GIT_STATE.excluded = {});
  if (ex[path]) delete ex[path]; else ex[path] = true;
  _gitReviewPersist(rv);
  _gitRender();
}
function _gitReviewGroupToggle(sha) {
  const rv = GIT_STATE.review; if (!rv) return;
  const c = (rv.commits || []).find(x => x.sha === sha);
  const files = (c && c.files) || [];
  if (!files.length) return;
  const seen = GIT_STATE.viewed || (GIT_STATE.viewed = {});
  const all = files.every(f => seen[f.path]);
  files.forEach(f => { if (all) delete seen[f.path]; else seen[f.path] = true; });
  _gitReviewPersist(rv);
  _gitRender();
}
function _gitReviewMarkAll(on) {
  const rv = GIT_STATE.review; if (!rv) return;
  const seen = GIT_STATE.viewed || (GIT_STATE.viewed = {});
  _gitReviewOrder(rv).forEach(f => {
    if ((GIT_STATE.excluded || {})[f.path]) return;
    if (on) seen[f.path] = true; else delete seen[f.path];
  });
  _gitReviewPersist(rv);
  _gitRender();
}
function _gitReviewOpen(path, sha) {
  const rv = GIT_STATE.review; if (!rv) return;
  GIT_STATE.readPath = path;
  _gitRender();
  const s = rv.scope || {};
  if (rv.linear && s.base) {
    gitShowDiff(path, false, undefined, rv.repo || _gitRepo(), s.base, s.tip);
  } else {
    gitShowDiff(path, false, sha || undefined, rv.repo || _gitRepo());
  }
}
/* Previous / Next / "Mark Viewed & Next" — Next lands on the nearest file not
   viewed yet, then continues in list order (GitLens' own rule). */
function _gitReviewNav(step) {
  const rv = GIT_STATE.review; if (!rv) return;
  const order = _gitReviewOrder(rv).filter(f => !(GIT_STATE.excluded || {})[f.path]);
  if (!order.length) return;
  let i = order.findIndex(f => f.path === GIT_STATE.readPath);
  if (i < 0) i = 0;
  if (step === "viewnext") {
    GIT_STATE.viewed = GIT_STATE.viewed || {};
    GIT_STATE.viewed[order[i].path] = true;
    _gitReviewPersist(rv);
    let n = -1;
    for (let k = 1; k <= order.length; k++) {
      const j = (i + k) % order.length;
      if (!(GIT_STATE.viewed || {})[order[j].path]) { n = j; break; }
    }
    i = n >= 0 ? n : (i + 1) % order.length;
  } else {
    i = (i + Number(step) + order.length) % order.length;
  }
  _gitReviewOpen(order[i].path, order[i].commit);
}
function _gitReviewSummary(rv) {
  const c = _gitReviewCounts(rv), s = rv.scope || {};
  return "Review " + (s.range || "") + " — " + c.done + "/" + c.total
    + " files viewed · " + c.open + " finding(s) open"
    + (c.dismissed ? " · " + c.dismissed + " dismissed" : "") + "\n"
    + _gitReviewBrief(rv, _gitVisibleFindings(rv), false);
}
/* The LLM-guided review — GitLens' "Review Diff" over the SAME selection. It POSTs
   to /api/git/review, which runs the rule engine first (free, instant) and then ONE
   `reviewer`-role call that adds an overview and focus-area findings. `revBusy` holds
   the button's spinner in place while the model reads. A miss is DATA (`ai_error`):
   the rule findings still land, so the panel never comes back empty on a model hiccup.
   2026-12-07: the instructions box is MULTI-LINE — every non-empty line is a separate
   message the reviewer must apply ("messaggi o piu' AI review"); each run is kept in
   `reviewRuns` so several AI reviews can be stacked over the same selection. */
function _gitReviewMsgs() {
  return String(GIT_STATE.revInstr || "").split("\n")
    .map(s => s.trim()).filter(Boolean).slice(0, 20);
}
/* 2026-12-11: the model selector beside AI Review. It opens the CHAT model picker
   (`openModelMenu`, 14-models-approvals.js:264) into its OWN host, so the whole
   list — search, keyboard, grouping, availability — is the SAME component the
   composer uses, with nothing duplicated; the chosen ref is stored on GIT_STATE and
   re-rendered on the button. Clearing it back to "default" is one more entry in the
   same menu, not a second widget. */
/* 2026-12-26 (operator, mobile): `right:0` anchors the box to its TRIGGER WRAPPER
   (.gitmsel-modelwrap, app.css:249), NOT the viewport, so a trigger sitting mid or
   left of the screen pushed the 340px box past x=0 (left edge + model names
   off-screen, only the right-hand "256k ctx" suffixes visible). Clamp the OPEN box
   to the viewport after render, for EVERY trigger position, with an 8px margin. */
function _gitClampReviewModelHost(host) {
  if (!host || host.hidden) return;
  const margin = 8;
  host.style.transform = "";
  const r = host.getBoundingClientRect();
  let dx = 0;
  if (r.left < margin) dx = margin - r.left;
  else if (r.right > window.innerWidth - margin) dx = (window.innerWidth - margin) - r.right;
  if (dx) host.style.transform = "translateX(" + Math.round(dx) + "px)";
}
function _gitPickReviewModel(repo) {
  const host = $("gitRevModelHost");
  if (!host) return;
  if (!host.hidden) { closeModelMenuHost(); return; }
  host.hidden = false;
  host.classList.add("model-menu");
  // 2026-12-26 (operator, mobile): f32647ee bounded only the HEIGHT. The host is
  // `position:absolute` with no left/right and shrink-to-fit, so it sized to its
  // longest row and ran past the right edge of a phone viewport (✕ off-screen).
  // Bound the WIDTH vs `100vw`, divided by `--zoom` like the other popover rules
  // (app.css:209), and anchor to the trigger's right edge so it grows LEFTWARD.
  host.style.cssText = "position:absolute;right:0;z-index:40;box-sizing:border-box;"
    + "width:min(300px,calc(100vw / var(--zoom,1) - 16px));"
    + "max-width:calc(100vw / var(--zoom,1) - 16px);"
    + "min-width:min(240px,calc(100vw / var(--zoom,1) - 16px));"
    + "max-height:min(50dvh,340px);"
    + "overflow:auto;padding:4px;border:1px solid var(--line);border-radius:6px;"
    + "background:var(--panel,#12161d);box-shadow:0 8px 24px rgba(0,0,0,.45)";
  openModelMenu({
    host: host,
    current: GIT_STATE.revModel || "",
    onPick: (ref) => {
      GIT_STATE.revModel = ref || "";
      host.hidden = true;
      _gitRender();
      toast(GIT_STATE.revModel
        ? ("AI review model: " + _modelShort(GIT_STATE.revModel))
        : "AI review model: routing default");
    },
  });
  _gitClampReviewModelHost(host);
}

async function gitReviewAI(repo) {
  repo = repo || _gitRepo();
  const shas = _gitMsel();
  // A working-changes review (opened from the Changes head) has no commit selection:
  // it POSTs `scope:"working"` instead of `shas` (same review view, same model call).
  const working = !!(GIT_STATE.review && GIT_STATE.review.working);
  if (!working && !shas.length) { toast("select commits first — ctrl-click or shift-click in the graph"); return; }
  if (GIT_STATE.revBusy) return;
  const msgs = _gitReviewMsgs();
  GIT_STATE.revBusy = true;
  GIT_STATE.open["review"] = true;
  _gitRender();
  let d = null;
  try {
    const body = { messages: msgs, instructions: msgs.join("\n") };
    if (working) body.scope = "working"; else body.shas = shas;
    // 2026-12-11: the operator's picker choice rides on the SAME body the server already
    // documents (`POST /api/git/review {..., model?}` — api_v02.py:6075). Absent/empty
    // leaves the field out, so the routing reviewer is used exactly as before.
    if (GIT_STATE.revModel) body.model = GIT_STATE.revModel;
    d = await api("POST", "/api/git/review", _gitBody(body, repo));
  } catch (e) { d = { ok: false, error: "the AI review request failed" }; }
  GIT_STATE.revBusy = false;
  if (!d || d.ok === false) { toast((d && d.error) || "cannot run the AI review"); _gitRender(); return; }
  GIT_STATE.review = d;
  GIT_STATE.rfHidden = {};
  GIT_STATE.reviewView = true;
  // Keep this run as its own AI review so several can be compared (newest first).
  GIT_STATE.reviewRuns = [{
    msgs: msgs, model: d.model || "", overview: d.overview || "",
    focus: ((d.focus_areas || []).map(a => a.name || "")).filter(Boolean),
    ai_error: d.ai_error || "", when: Date.now(),
  }].concat(GIT_STATE.reviewRuns || []).slice(0, 8);
  _gitReviewRestore(d);
  GIT_STATE.open["review"] = true;
  _gitRender();
  if (d.ai_error) toast("AI review: " + d.ai_error, "warn");
  else toast("AI review: " + (d.findings || []).length + " finding(s)"
             + (d.model ? " · " + d.model : ""));
}
function gitCopySelection() {
  const shas = _gitMsel();
  if (!shas.length) return;
  try { navigator.clipboard.writeText(shas.join("\n")); toast("copied " + shas.length + " commit id(s)"); }
  catch (e) { toast("could not copy", "warn"); }
}
/* The findings as a plain-text brief for the AGENT channel — one block per severity,
   each finding on its file:line with its snippet. Nothing is sent: it lands in the
   composer so the operator reads it and presses Enter. */
function _gitReviewBrief(rv, findings, withAsk) {
  const s = rv.scope || {};
  // ONE brief for both readers: a REVIEW (scope/commits/files) and a multi-ref
  // COMPARISON (refs/base) — the same findings shape, so the header adapts.
  const refs = rv.refs || [];
  const head = refs.length
    ? "Branch comparison — " + _short(rv.repo) + " " + refs.map(r => r.ref).join(", ")
      + (rv.base ? " (base " + rv.base + ")" : "")
    : "Code review findings — " + _short(rv.repo) + " " + (s.range || "")
      + " (" + ((rv.summary || {}).commits || 0) + " commits, "
      + ((rv.summary || {}).files || 0) + " files)";
  let out = head
    + (rv.mode === "ai" && rv.model ? " [AI reviewer: " + rv.model + "]" : "") + "\n";
  if (rv.overview) out += "\n" + rv.overview + "\n";
  out += "\n";
  ["critical", "warning", "suggestion"].forEach(sev => {
    const list = findings.filter(f => f.severity === sev);
    if (!list.length) return;
    out += sev.toUpperCase() + "\n";
    list.forEach(f => {
      out += "- " + (f.path ? f.path + (f.line ? ":" + f.line : "") : "whole range")
        + " — " + f.message + "\n";
      if (f.snippet) out += "    " + f.snippet + "\n";
      if (f.suggestion) out += "    fix: " + f.suggestion + "\n";
    });
    out += "\n";
  });
  // The trailing request belongs to the COMPOSER brief (copy / address); a SAVED
  // report is a record of the review, so the save path passes `withAsk:false`.
  if (withAsk !== false) {
    out += "Please fix these findings. For each: state what you will change, apply it, "
      + "and run the relevant tests.";
  }
  return out;
}
/* Save the review as a Markdown file (the operator's *"salvare i findings"*): ONE
   download of the SAME brief, so the report and the composer text never diverge. */
function _gitReviewSave() {
  const rv = GIT_STATE.review;
  if (!rv) return;
  const text = _gitReviewBrief(rv, _gitVisibleFindings(rv), false);
  const stem = String((rv.scope || {}).range || "selection").replace(/[^0-9a-zA-Z._-]+/g, "_");
  const name = "code-review-" + stem + ".md";
  try {
    const url = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
    const a = document.createElement("a");
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("findings saved to " + name);
  } catch (e) { toast("could not save the findings", "err"); }
}
function _gitAddressFindings(rv, findings) {
  if (!rv || !findings || !findings.length) return;
  const inp = $("inp");
  if (!inp) { toast("open a chat, then address the findings", "warn"); return; }
  const brief = _gitReviewBrief(rv, findings);
  inp.value = (inp.value ? inp.value.replace(/\s+$/, "") + "\n\n" : "") + brief;
  inp.dispatchEvent(new Event("input", { bubbles: true }));
  inp.focus();
  toast("findings added to the message box — press Enter to send to the agent");
}
function _gitVisibleFindings(rv) {
  const hid = GIT_STATE.rfHidden || {};
  return (rv.findings || []).filter(f => !hid[f.id]);
}
/* One finding row — rule and AI findings share ONE anatomy: severity chip, message,
   its file:line, a small source badge (`rule`|`ai`), the AI's suggested fix when
   present, the offending line, and the three actions (address / copy / dismiss). */
function _gitFindingHtml(f) {
  const where = f.path ? (f.path + (f.line ? ":" + f.line : "")) : "whole range";
  const src = f.source === "ai"
    ? '<span class="gitfind-src ai" title="found by the AI reviewer">AI</span>'
    : '<span class="gitfind-src rule" title="found by the built-in rule checks">rule</span>';
  return '<div class="gitfind" data-fid="' + _attr(f.id) + '">'
    + '<span class="gitsev sev-' + _attr(f.severity) + '">' + esc(f.severity) + "</span>"
    + '<div class="gitfind-main"><div class="gitfind-msg">' + esc(f.message) + "</div>"
    + '<div class="gitfind-where">' + esc(where) + src + "</div>"
    + (f.suggestion ? '<div class="gitfind-sug"><span>Suggestion</span> ' + esc(f.suggestion) + "</div>" : "")
    + (f.snippet ? '<code class="gitfind-snip">' + esc(f.snippet) + "</code>" : "")
    + "</div>"
    + '<span class="u-f1"></span>'
    + '<button class="ghost gita" data-git-rf-address="' + _attr(f.id) + '" aria-label="address this finding with the agent" title="address this finding with the agent">⇢</button>'
    + '<button class="ghost gita" data-git-rf-copy="' + _attr(f.id) + '" aria-label="copy this finding" title="copy this finding">⧉</button>'
    + '<button class="ghost gita" data-git-rf-dismiss="' + _attr(f.id) + '" aria-label="dismiss this finding" title="dismiss this finding">✕</button>'
    + "</div>";
}
/* Group the visible findings of an AI review by FOCUS AREA (GitLens' "focus areas"),
   keeping the model's own order; the rule findings collect under one last "Rule checks"
   group. A rule-only review stays a flat severity-ordered list (one group, no header). */
function _gitReviewGroups(rv, vis) {
  const order = [];
  (rv.focus_areas || []).forEach(a => { if (a && a.name && order.indexOf(a.name) < 0) order.push(a.name); });
  const byName = {}, groups = [];
  vis.forEach(f => {
    const name = f.focus || (f.source === "ai" ? "AI review" : "Rule checks");
    if (!byName[name]) { byName[name] = { name: name, findings: [] }; groups.push(byName[name]); }
    byName[name].findings.push(f);
  });
  groups.sort((a, b) => {
    const ia = order.indexOf(a.name), ib = order.indexOf(b.name);
    return (ia < 0 ? 9999 : ia) - (ib < 0 ? 9999 : ib);
  });
  // 2026-12-17 (operator: chaotic review graphic): inside a focus area the
  // raw model order put a suggestion above a critical. Severity first
  // (critical > warning > suggestion), then path, then line — the focus
  // areas themselves keep the model's own order (sorted above).
  const rank = { critical: 0, warning: 1, suggestion: 2 };
  groups.forEach(g => g.findings.sort((a, b) =>
    ((rank[a.severity] != null ? rank[a.severity] : 3) - (rank[b.severity] != null ? rank[b.severity] : 3))
    || String(a.path || "").localeCompare(String(b.path || ""))
    || ((a.line || 0) - (b.line || 0))));
  return groups;
}
/* 2026-12-04 (operator: *"perché c'è review? a che serve? solo AI review fa davvero
   qualcosa"*): the deterministic pass must PROVE it ran. This line names every check
   with its hit count, so a clean review reads "10 of 10 checks clean" instead of an
   empty pane that looks like a dead button. Folded by default; the summary is the
   evidence. */
function _gitReviewChecksHtml(rv) {
  const checks = rv.checks || [];
  if (!checks.length) return "";
  const hit = checks.filter(c => (c.hits || 0) > 0).length;
  const clean = checks.length - hit;
  const line = hit
    ? clean + " of " + checks.length + " rule checks clean · " + hit + " flagged"
    : checks.length + " rule checks ran · all clean";
  const rows = checks.map(c => '<div class="gitchk' + (c.hits ? " hit" : "") + '">'
    + '<span class="gitchk-m">' + (c.hits ? "⚑" : "✓") + "</span>"
    + '<span class="gitchk-l">' + esc(c.label) + "</span>"
    + '<span class="u-f1"></span>'
    + '<span class="gitchk-n">' + (c.hits ? c.hits : "clean") + "</span></div>").join("");
  return '<details class="gitrev-chk"><summary>' + esc(line) + "</summary>" + rows + "</details>";
}
/* ── the GitLens-shaped review view (right panel) ──────────────────────────────
   2026-12-06. The checklist is grouped by COMMIT (subject + description + its
   files); each file has a viewed checkbox, an exclusion, its change counts and a
   finding badge. The Orient plan, when present, REPLACES the commit groups with
   ordered reading groups and per-file notes. */
function _gitReviewFileRow(rv, f) {
  const p = String(f.path || ""), i = p.lastIndexOf("/");
  const base = i >= 0 ? p.slice(i + 1) : p, dir = i >= 0 ? p.slice(0, i) : "";
  const viewed = !!(GIT_STATE.viewed || {})[p];
  const excluded = !!(GIT_STATE.excluded || {})[p];
  const n = f.findings || 0;
  const row = '<div class="gitrv-f' + (viewed ? " viewed" : "") + (excluded ? " excluded" : "")
    + '" data-gitv-row="1" data-gitv-path="' + _attr(p) + '" data-gitv-sha="' + _attr(f.commit || "")
    + '" role="button" tabindex="0" aria-label="' + _attr("open the diff of " + p) + '">'
    + '<input type="checkbox" class="gitrv-cb" data-gitv-view="' + _attr(p) + '"'
    + (viewed ? " checked" : "")
    + ' aria-label="' + _attr("mark " + p + " viewed") + '">'
    + _gitChip(f.status || "M")
    + '<span class="gitrv-name" title="' + _attr(p) + '">' + esc(base) + "</span>"
    + (dir ? '<span class="gitrv-dir">' + esc(dir) + "</span>" : "")
    + (n ? '<span class="gitrv-fn" title="' + _attr(n + " finding(s) in this file") + '">⚑ '
      + n + "</span>" : "")
    + (f.binary ? '<span class="gitstat">binary</span>'
      : '<span class="gitstat"><span class="a">+' + (f.add || 0) + '</span> <span class="d">−'
        + (f.del || 0) + "</span></span>")
    + '<button class="ghost gita gitrv-ex" data-gitv-exclude="' + _attr(p) + '"'
    + ' aria-label="' + _attr((excluded ? "include " : "exclude from review ") + p) + '"'
    + ' title="' + _attr(excluded ? "include in the review" : "exclude from the review") + '">'
    + (excluded ? "↺" : "⊘") + "</button>"
    + "</div>";
  return f.note ? '<div class="gitrv-fw">' + row
    + '<div class="gitrv-note">' + esc(f.note) + "</div></div>" : row;
}
function _gitReviewCommitHtml(rv, c) {
  const files = c.files || [];
  if (!files.length) return "";
  const seen = GIT_STATE.viewed || {};
  const all = files.every(f => seen[f.path]);
  const when = c.ct ? _gitAbs(new Date(c.ct * 1000).toISOString()) : "";
  const body = String(c.body || "").trim();
  // 2026-12-16 (operator: *"perché c'è una doppia freccetta … ne basta una"*):
  // NO caret span here - the panel paints ONE chevron for every summary
  // (#inspector / .gitsc.wide details > summary::before, see _gitSecHtml);
  // the span this header used to add was the second arrow on this one row.
  return '<details class="gitrv-commit">'
    + '<summary class="gitrv-ch">'
    + '<span class="gitrv-subj" title="' + _attr(c.subject || "") + '">'
    + esc(c.subject || c.short || "") + "</span>"
    + '<span class="u-f1"></span>'
    + '<span class="gitrv-meta">' + esc(String(c.short || "").slice(0, 7))
    + (when ? " · " + esc(when) : "") + " · " + files.length + " file"
    + (files.length === 1 ? "" : "s") + "</span>"
    + '<button class="ghost gita gitrv-gbtn" data-gitv-group-view="' + _attr(c.sha || "") + '"'
    + ' aria-label="' + _attr(all ? "mark all as not viewed" : "mark all as viewed") + '"'
    + ' title="' + _attr(all ? "mark every file in this commit as not viewed"
      : "mark every file in this commit as viewed") + '">'
    + (all ? "☑" : "☐") + "</button>"
    + "</summary>"
    + (body ? '<div class="gitrv-body">' + esc(body) + "</div>" : "")
    + '<div class="gitrv-files">'
    + files.map(f => _gitReviewFileRow(rv, Object.assign({ commit: c.sha }, f))).join("")
    + "</div></details>";
}
function _gitReviewPlanHtml(rv) {
  const plan = GIT_STATE.plan;
  if (!plan) return "";
  const byPath = {};
  _gitReviewItems(rv).forEach(f => { if (!byPath[f.path]) byPath[f.path] = f; });
  let html = '<div class="gitrv-plan">'
    + '<div class="gitrv-plan-h"><span class="gitrv-plan-t">Reading plan</span>'
    + (plan.model ? '<span class="gitrev-model" title="the model that planned this order">'
      + esc(plan.model) + "</span>" : "")
    + '<span class="u-f1"></span>'
    + '<button class="ghost gita" data-gitv-plan-dismiss="1"'
    + ' aria-label="dismiss the reading plan" title="go back to the commit checklist">'
    + "Dismiss Plan</button></div>";
  if (plan.overview) html += '<div class="gitrev-ov">' + esc(plan.overview) + "</div>";
  (plan.groups || []).forEach((g, gi) => {
    const rows = (g.files || []).map(x => {
      const f = byPath[x.path];
      return f ? _gitReviewFileRow(rv, Object.assign({ note: x.note || "" }, f)) : "";
    }).join("");
    const nf = (g.files || []).length;
    html += '<div class="gitrv-pgroup"><div class="gitrv-pg-h">'
      + '<span class="gitrv-pg-n">' + (gi + 1) + "</span>"
      + '<span class="gitrv-pg-t">' + esc(g.name || "Reading group") + "</span>"
      + '<span class="u-f1"></span><span class="gitrv-pg-c">' + nf + " file"
      + (nf === 1 ? "" : "s") + "</span></div>"
      + (g.summary ? '<div class="gitrv-pg-s">' + esc(g.summary) + "</div>" : "")
      + '<div class="gitrv-files">' + rows + "</div></div>";
  });
  const un = plan.unplaced || [];
  if (un.length) {
    html += '<div class="gitrv-pgroup"><div class="gitrv-pg-h">'
      + '<span class="gitrv-pg-t">Not in the plan</span><span class="u-f1"></span>'
      + '<span class="gitrv-pg-c">' + un.length + "</span></div>"
      + '<div class="gitrv-files">'
      + un.map(p => (byPath[p] ? _gitReviewFileRow(rv, byPath[p]) : "")).join("")
      + "</div></div>";
  }
  return html + "</div>";
}
function _gitReviewViewHtml(rv) {
  const s = rv.scope || {}, sm = rv.summary || {};
  const counts = _gitReviewCounts(rv);
  const order = _gitReviewOrder(rv);
  const idx = order.findIndex(f => f.path === GIT_STATE.readPath);
  const reading = idx >= 0 ? order[idx] : null;
  const baseSh = s.base ? String(s.base).slice(0, 7) : "(root)";
  const tipSh = s.tip ? String(s.tip).slice(0, 7) : "?";
  let html = '<div class="gitrv"><div class="gitrv-head">'
    + '<span class="gitrv-scope" title="' + _attr((s.range || "") + " · "
      + (sm.commits || 0) + " commits") + '">'
    + '<span class="gitrv-sha">' + esc(baseSh) + '</span>'
    + '<span class="gitrv-dots" aria-hidden="true">..</span>'
    + '<span class="gitrv-sha">' + esc(tipSh) + "</span></span>"
    + '<span class="u-f1"></span>'
    + '<span class="gitrv-prog" id="gitvProg">' + counts.done + "/" + counts.total
    + " viewed</span>"
    + '<span class="gitrv-open" id="gitvOpen">' + counts.open + " finding"
    + (counts.open === 1 ? "" : "s") + " open</span>"
    + '<button class="ghost gita" data-git-review-clear="1"'
    + ' aria-label="close the review and reset it" title="close the review (reset)">✕</button></div>'
    // The rule checks that actually ran — kept so the section still PROVES the
    // deterministic pass ran, not only the AI reader.
    + _gitReviewChecksHtml(rv);
  // 2026-12-07 (operator: *"messaggi o piu' AI review"*): every "Review Diff" run is
  // kept so several AI reviews over the SAME selection can be stacked and compared.
  const runs = GIT_STATE.reviewRuns || [];
  if (runs.length) {
    html += '<details class="gitrv-airuns" open>'
      + '<summary class="gitrv-airuns-h"><span class="gitrv-airuns-t">AI reviews</span>'
      + '<span class="gitrv-airuns-n">' + runs.length + "</span></summary>";
    // 2026-12-16 (operator: failed passes — the 401 rows — stayed in the panel
    // FOREVER, with no way to delete them): a failed pass can now be cleared,
    // one by one (the ✕ on its row) or all at once (Clear failed, shown only
    // while at least one failed pass exists). Succeeded passes are untouched.
    const nFailed = runs.filter(r => r && r.ai_error).length;
    if (nFailed) {
      html += '<div class="gitrv-airuns-bar"><span class="u-f1"></span>'
        + '<button class="ghost gita" data-git-runs-clear-failed="1"'
        + ' aria-label="delete every failed AI review pass"'
        + ' title="delete every failed AI review pass (e.g. the 401 rows)">'
        + "Clear failed (" + nFailed + ")</button></div>";
    }
    runs.forEach((run, i) => {
      const msgs = (run.msgs || []);
      html += '<div class="gitrv-airun"><div class="gitrv-airun-h">'
        + '<span class="gitrv-airun-i">#' + (i + 1) + "</span>"
        + (run.model ? '<span class="gitrev-model" title="the model that ran this review">'
          + esc(run.model) + "</span>" : "")
        + '<span class="u-f1"></span>'
        + '<span class="gitrv-airun-f">' + (run.focus || []).length + " focus</span>"
        + '<button class="ghost gita" data-git-run-del="' + (run.when || "") + '"'
        + ' aria-label="delete this AI review pass" title="delete this AI review pass">'
        + "✕</button></div>"
        + (msgs.length ? '<div class="gitrv-airun-msgs">'
          + msgs.map(m => '<span class="gitrv-msg" title="' + _attr(m) + '">' + esc(m)
          + "</span>").join("") + "</div>" : "")
        + (run.overview ? '<div class="gitrv-airun-o">' + esc(run.overview) + "</div>" : "")
        + (run.ai_error ? '<div class="gitrev-err">AI pass: ' + esc(run.ai_error) + "</div>" : "")
        + "</div>";
    });
    html += "</details>";
  }
  if (reading) {
    html += '<div class="gitrv-read" id="gitvRead">'
      + '<span class="gitrv-read-n">Reading ' + (idx + 1) + " of " + order.length + "</span>"
      + '<span class="gitrv-read-p" title="' + _attr(reading.path) + '">'
      + esc(reading.path) + "</span><span class=\"u-f1\"></span>"
      + '<button class="ghost gita" data-gitv-nav="-1" aria-label="previous file in the review"'
      + ' title="previous file">←</button>'
      // 2026-12-17 (operator: "mark as viewed text shall be displayed ON mouse ON
      // only, make an icon that replace") — the wide text button clipped inside the
      // narrow rail (measured: "✓ Mark Viewed & N"). The control is the ICON; the
      // wording lives in a hover/focus label so it never eats the row's width.
      + '<button class="ghost gita gitrv-next" data-gitv-nav="viewnext"'
      + ' aria-label="mark this file viewed and go to the next" title="mark viewed &amp; next">'
      + _gitIcon("viewnext")
      + '<span class="gitrv-tip">Mark Viewed &amp; Next</span></button>'
      + '<button class="ghost gita" data-gitv-nav="1" aria-label="next file in the review"'
      + ' title="next file">→</button></div>';
  }
  if (counts.total && counts.done === counts.total) {
    html += '<div class="gitrv-done"><div class="gitrv-done-h">✓ Review complete</div>'
      + '<div class="gitrv-done-s">' + counts.total + " files viewed"
      + (counts.open ? " · " + counts.open + " finding" + (counts.open === 1 ? "" : "s")
        + " open" : "")
      + (counts.dismissed ? " · " + counts.dismissed + " dismissed" : "") + "</div>"
      + '<div class="gitrv-done-a">'
      + '<button class="ghost gita" data-gitv-copy-summary="1"'
      + ' aria-label="copy the review summary" title="copy the review summary">'
      + "⧉ Copy Summary</button>"
      + (counts.open ? '<button class="ghost gita" data-git-review-address="1"'
        + ' aria-label="address the remaining findings with the agent"'
        + ' title="put the findings in the message box, for the agent">'
        + "Address Remaining with Agent</button>" : "")
      + "</div></div>";
  }
  html += '<div class="gitrv-sec"><div class="gitrv-sec-h">'
    + '<span class="gitrv-sec-t">' + (GIT_STATE.plan ? "Reading plan" : "Checklist") + "</span>"
    + '<span class="u-f1"></span>'
    + '<span class="gitrv-sec-n" id="gitvCheck">' + counts.done + " of " + counts.total
    + " viewed</span>"
    + '<button class="ghost gita gitrv-allbtn" data-gitv-all="1"'
    + ' aria-label="mark every included file viewed or not viewed"'
    + ' title="mark every included file viewed / not viewed">'
    + _gitIcon(counts.total && counts.done === counts.total ? "viewnone" : "viewall")
    + '<span class="gitrv-tip">'
    + (counts.total && counts.done === counts.total ? "Mark all as not viewed" : "Mark all as viewed")
    + "</span></button></div>";
  if (GIT_STATE.plan) html += _gitReviewPlanHtml(rv);
  else {
    const groups = (rv.commits || []).map(c => _gitReviewCommitHtml(rv, c)).join("");
    html += groups || '<div class="remaining">no files to check in this range</div>';
  }
  html += "</div>";
  const vis = _gitVisibleFindings(rv);
  html += '<details class="gitrv-findings">'
    + '<summary class="gitrv-fh"><span class="gitrv-fh-t">Findings</span>'
    + '<span class="gitrv-fh-n">' + counts.open + " open"
    + (counts.dismissed ? " · " + counts.dismissed + " dismissed" : "") + "</span>"
    + "</summary>"
    + '<div class="gitrv-facts">'
    + (vis.length ? '<button class="ghost gita gitrv-addr" data-git-review-address="1"'
      + ' aria-label="address all findings with the agent"'
      + ' title="put every finding in the message box, for the agent">'
      + "Address Findings with Agent</button>" : "")
    + '<span class="u-f1"></span>'
    + '<button class="ghost gita" data-git-review-copy="1" aria-label="copy all findings"'
    + ' title="copy all findings">⧉</button>'
    + '<button class="ghost gita" data-git-review-save="1"'
    + ' aria-label="save the findings to a file" title="save the findings to a Markdown file">'
    + "⤓</button></div>";
  if (rv.ai_error) html += '<div class="gitrev-err">AI pass: ' + esc(rv.ai_error) + "</div>";
  if (!vis.length) {
    html += '<div class="remaining">' + (counts.dismissed
      ? "every finding is dismissed" : "no findings — the reviewed range looks clean") + "</div>";
  } else {
    const fg = rv.mode === "ai" ? _gitReviewGroups(rv, vis) : [{ name: "", findings: vis }];
    html += fg.map(g => (g.name ? '<div class="gitfoc">' + esc(g.name) + "</div>" : "")
      + g.findings.map(f => _gitFindingHtml(f)).join("")).join("");
  }
  if (counts.dismissed) {
    html += '<button class="ghost gita gitrev-reopen" data-git-review-reopen="1"'
      + ' aria-label="reopen dismissed findings" title="reopen dismissed findings">'
      + counts.dismissed + " dismissed · reopen</button>";
  }
  html += "</details>";
  html += '<div class="gitrv-run">'
    + '<textarea class="gitrev-instr" data-gitrev-instr="1" rows="2" spellcheck="false"'
    + ' placeholder="Instructions — one message per line (e.g. focus on security, then error handling); Ctrl/⌘+Enter to review"'
    + ' aria-label="review instructions, one message per line"></textarea>'
    + (rv.model ? '<span class="gitrev-model" title="the model that ran this review">'
      + esc(rv.model) + "</span>" : "")
    + '<button class="ghost gita gitmsel-ai' + (GIT_STATE.revBusy ? " busy" : "") + '"'
    + ' data-git-review-ai="1" data-repo="' + _attr(rv.repo || _gitRepo()) + '"'
    + ' aria-label="run Review Diff on this selection"'
    + ' title="Review Diff — one model call that reads the diff and reports findings">'
    + (GIT_STATE.revBusy ? '<span class="gitbusyring"></span>' : "✨") + " Review Diff</button>"
    + '<button class="ghost gita' + (GIT_STATE.orientBusy ? " busy" : "") + '"'
    + ' data-git-review-orient="1" data-repo="' + _attr(rv.repo || _gitRepo()) + '"'
    + ' aria-label="orientation: plan a reading order for this review"'
    + ' title="Orient — one model call that plans the order to read these files">'
    + (GIT_STATE.orientBusy ? '<span class="gitbusyring"></span>' : "") + " Orient</button>"
    + '<button class="ghost gita" data-git-review-repo="1"'
    + ' aria-label="review the change in the repository with the agent"'
    + ' title="Review in Repo — hand the change to the coding agent (lands in the '
    + 'message box, never auto-sends)">Review in Repo</button>'
    + "</div>";
  return html + "</div>";
}

/* Every POST body names the same pair — one place, never a forgotten repo. */
function _gitBody(extra, repo) {
  return Object.assign({ session: _gitSession(), repo: repo || _gitRepo() }, extra || {});
}
async function loadGit() {
  _gitGraphRefreshEpoch += 1;
  const sid = encodeURIComponent(_gitSession());
  const r = await api("GET", "/api/git/repos?session=" + sid);
  GIT_STATE.repos = (r && r.repos) || [];
  const known = GIT_STATE.repos.map(x => x.path);
  const ws = String((r && r.workspace) || "");
  // The selection survives a reload; a vanished repo — or one from ANOTHER workspace —
  // drops out, and the panel falls back to the workspace's OWN checkout (repos[0],
  // `nested: false`). An EMPTY list stays empty: the backend lists nothing but this
  // workspace's checkouts (2026-12-04), so the panel says the folder has no repository
  // instead of showing another tree's branch.
  // `known` already contains the worktree rows the server listed, and `_gitInWs`
  // admits a worktree only when it IS one of those rows — so a worktree selection
  // survives the reload that used to snap the panel back to the workspace repo.
  let sel = _gitSel().filter(p => known.indexOf(p) >= 0 && _gitInWs(p, ws));
  if (!sel.length) {
    const own = GIT_STATE.repos.find(x => !x.nested) || GIT_STATE.repos[0];
    if (own) sel = [own.path];
  }
  GIT_STATE.sel = sel; GIT_STATE.repo = sel[0] || "";
  try { localStorage.setItem(_gitSelKey(), JSON.stringify(sel)); } catch (e) {}
  try { localStorage.setItem(_gitRepoKey(), GIT_STATE.repo); } catch (e) {}
  // Bring the ANALYSIS (review + comparison) back — from LOCAL storage instantly,
  // then ALWAYS revalidated against the SERVER copy. Only when memory is empty, so
  // a background graph refresh never clobbers live state. The restore paints the
  // local copy first (instant), but it never vetoes the hydrate: the server's
  // record is consulted on every load, so a pass deleted server-side stays
  // deleted here too (2026-12-21: a hydrate conditioned on the restored state
  // never ran when the local copy held a review — the deleted 16 Dec pass
  // rendered on every open while every drill of _gitLiveHydrate passed).
  if (!GIT_STATE.review && !GIT_STATE.compare) {
    _gitLiveRestore();
    await _gitLiveHydrate(GIT_STATE.repo);
  }
  GIT_STATE.groups = await Promise.all(sel.map(async p => {
    const row = GIT_STATE.repos.find(x => x.path === p) || {};
    const q = _gitQFor(sid, p);
    // `history` is the paused-operation read (GitLens' "Conflicts Detected"): fetched
    // WITH the status so the banner is part of the first paint, never a later probe.
    const [d, h] = await Promise.all([
      api("GET", "/api/git/status?" + q),
      api("GET", "/api/git/history?" + q),
    ]);
    return { path: p, name: row.name || p.split("/").pop() || p, st: d || {},
             hist: h || {} };
  }));
  GIT_STATE.status = (GIT_STATE.groups[0] || {}).st || {};
  GIT_STATE.at = Date.now();
  const primary = GIT_STATE.status;
  // History + tags PER TICKED repository: Trae shows one graph per checkout, so
  // every group carries its own (bounded by `_GIT_SEL_MAX`).
  await Promise.all(GIT_STATE.groups.map(async g => {
    if (!(g.st || {}).is_repo) { g.log = null; g.tags = null; return; }
    // 2026-12-26 (panel contract): a failed/timed-out history load must NOT
    // reject loadGit and leave an empty bar — the panel paints its error or
    // stale state and the auto-refresh keeps retrying. Keep the last good
    // graph when one exists, marked stale; otherwise carry the error.
    try {
      g.log = (await api("GET", "/api/git/log?" + _gitQFor(sid, g.path) + "&limit=" + _GIT_PAGE))
        || { commits: [], more: false };
    } catch (e) {
      g.log = (g.log && (g.log.commits || []).length)
        ? Object.assign({}, g.log, { stale: true,
            stale_reason: String((e && e.message) || e || "git log failed") })
        : { ok: false, commits: [], more: false,
            error: String((e && e.message) || e || "git log failed") };
    }
    g.tags = (await api("GET", "/api/git/tags?" + _gitQFor(sid, g.path))) || { tags: [] };
  }));
  // The primary's reading stays on the top-level fields (the rail badge and the
  // single-repo fallback): the SAME object, never a second copy.
  GIT_STATE.log = (GIT_STATE.groups[0] || {}).log || null;
  GIT_STATE.tags = (GIT_STATE.groups[0] || {}).tags || null;
  // One lookup for the hover card: a row carries only its sha.
  GIT_STATE.bySha = {};
  GIT_STATE.groups.forEach(g => ((g.log || {}).commits || []).forEach(c => {
    if (c && c.sha) GIT_STATE.bySha[c.sha] = c;
  }));
  GIT_STATE.graphStamp = _gitGraphSignature();
  _gitRender();
  let n = 0, ahead = 0, behind = 0;
  GIT_STATE.groups.forEach(g => {
    const c = (g.st || {}).counts || {};
    n += (c.staged || 0) + (c.unstaged || 0) + (c.untracked || 0) + (c.conflicted || 0);
    ahead += (g.st || {}).ahead || 0;
    behind += (g.st || {}).behind || 0;
  });
  // Outgoing commits are a change to sync too: the rail says "clean" while five
  // commits waited to be pushed, so the badge counted nothing the operator saw.
  const syncTag = (ahead ? " · ↑" + ahead : "") + (behind ? " · ↓" + behind : "");
  _isum("sGit", primary.is_repo
        ? ((primary.branch || "HEAD") + (n ? " · " + n : "") + syncTag) : "no repo",
        primary.is_repo ? ((n || ahead || behind) ? "warn" : "ok") : "warn");
  const stat = $("gitStat");
  if (stat) stat.textContent = primary.is_repo
    ? "updated " + new Date(GIT_STATE.at).toLocaleTimeString() : (primary.error || "");
  _gitGraphAutoStart();
  return GIT_STATE.status;
}

function _gitGraphSignature() {
  return JSON.stringify((GIT_STATE.groups || []).map(g => ({
    path: g.path,
    branch: (g.st || {}).branch || "",
    log: g.log || null,
    tags: g.tags || null,
  })));
}

/* The paused-operation fingerprint. When it changes, the Changes section (whose ALERT
   names it) must repaint; `_gitUpdateGraphBody` alone would leave a stale banner. */
function _gitConflictSignature() {
  return JSON.stringify((GIT_STATE.groups || []).map(g => {
    const h = g.hist || {};
    return [g.path, !!h.in_progress, h.op || "", h.summary || ""];
  }));
}

function _gitGraphBody(graphGroups, multi) {
  if (!graphGroups.length) return '<div class="remaining">no repository selected</div>';
  return multi
    ? graphGroups.map(g => _gitDisclosure("graph|" + g.path, g.name,
        ((g.log || {}).commits || []).length, _gitGraphHtml(g))).join("")
    : _gitGraphHtml(graphGroups[0]);
}

function _gitGraphAutoStart() {
  if (_gitGraphRefreshTimer) return;
  _gitGraphRefreshTimer = setInterval(_gitGraphAutoTick, _GIT_GRAPH_REFRESH_MS);
}

function _gitMergePagedLog(oldLog, freshLog) {
  const old = (oldLog && oldLog.commits) || [];
  const fresh = (freshLog && freshLog.commits) || [];
  if (old.length <= _GIT_PAGE || !fresh.length) return freshLog;
  const oldAt = new Map(old.map((c, i) => [c.sha, i]));
  let boundaryFresh = -1, boundaryOld = -1;
  fresh.forEach((c, i) => {
    if (oldAt.has(c.sha)) {
      boundaryFresh = i;
      boundaryOld = oldAt.get(c.sha);
    }
  });
  if (boundaryFresh < 0) return freshLog;
  const commits = fresh.slice(0, boundaryFresh + 1).concat(old.slice(boundaryOld + 1));
  return Object.assign({}, freshLog, {
    commits,
    more: !!(oldLog && oldLog.more),
  });
}

async function _gitGraphAutoTick() {
  if (_gitGraphRefreshBusy || document.visibilityState !== "visible" || !_gitOpen()) return;
  const p = $("gitPanel");
  const graphSection = p && p.querySelector('.gsec[data-git-sec="graph"]');
  if (p.contains(document.activeElement)) return;
  const sid = encodeURIComponent(_gitSession());
  const groups = (GIT_STATE.groups || []).filter(g => (g.st || {}).is_repo);
  const paths = groups.map(g => g.path);
  if (!paths.length) return;
  // Graph folded (or every per-repo block folded): the graph needs no refresh, but a
  // PAUSED OPERATION is live state the Changes section must still show — refresh THAT
  // alone and repaint only when it changes (GitLens' "Conflicts Detected" is never
  // hidden behind a collapsed section).
  const graphOpen = graphSection && graphSection.open
    && (groups.length < 2
        || !!graphSection.querySelector('details[data-git-sec^="graph|"][open]'));
  if (!graphOpen) {
    const before = _gitConflictSignature();
    _gitGraphRefreshBusy = true;
    try {
      const fresh = await Promise.all(groups.map(g =>
        api("GET", "/api/git/history?" + _gitQFor(sid, g.path))));
      if (!_gitOpen()) return;
      fresh.forEach((h, i) => { groups[i].hist = h || {}; });
    } catch (e) {
      return;
    } finally {
      _gitGraphRefreshBusy = false;
    }
    if (_gitConflictSignature() !== before) _gitRender();
    return;
  }
  const epoch = _gitGraphRefreshEpoch;
  const conflictBefore = _gitConflictSignature();
  _gitGraphRefreshBusy = true;
  try {
    const fresh = await Promise.all(groups.map(async g => {
      const q = _gitQFor(sid, g.path);
      const [st, log, tags, hist] = await Promise.all([
        api("GET", "/api/git/status?" + q),
        api("GET", "/api/git/log?" + q + "&limit=" + _GIT_PAGE),
        api("GET", "/api/git/tags?" + q),
        api("GET", "/api/git/history?" + q),
      ]);
      if (!st || st.error || !st.is_repo || !log || !Array.isArray(log.commits)) {
        throw new Error("git graph refresh returned incomplete data");
      }
      return { path: g.path, st: st || {}, log: log || { commits: [], more: false },
               tags: tags || { tags: [] }, hist: hist || {} };
    }));
    if (epoch !== _gitGraphRefreshEpoch
        || sid !== encodeURIComponent(_gitSession())
        || paths.join("\0") !== (GIT_STATE.groups || []).filter(g => (g.st || {}).is_repo)
          .map(g => g.path).join("\0")
        || ! _gitOpen()) return;
    fresh.forEach(next => {
      const g = (GIT_STATE.groups || []).find(x => x.path === next.path);
      if (!g) return;
      next.log = _gitMergePagedLog(g.log, next.log);
      g.st = next.st;
      g.log = next.log;
      g.tags = next.tags;
      g.hist = next.hist;
    });
    GIT_STATE.status = (GIT_STATE.groups[0] || {}).st || {};
    GIT_STATE.log = (GIT_STATE.groups[0] || {}).log || null;
    GIT_STATE.tags = (GIT_STATE.groups[0] || {}).tags || null;
    GIT_STATE.bySha = {};
    GIT_STATE.groups.forEach(g => ((g.log || {}).commits || []).forEach(c => {
      if (c && c.sha) GIT_STATE.bySha[c.sha] = c;
    }));
    GIT_STATE.at = Date.now();
    const stat = $("gitStat");
    if (stat) {
      stat.textContent = "updated " + new Date(GIT_STATE.at).toLocaleTimeString();
      stat.removeAttribute("title");
    }
    _gitUpdateGraphBody();
    // A paused operation appearing (or ending) changes the Changes section's ALERT,
    // which lives outside the graph body — repaint the panel ONCE for that state change,
    // never on every tick (a repaint mid-typing would steal the operator's focus).
    if (_gitConflictSignature() !== conflictBefore) _gitRender();
  } catch (e) {
    // Keep the last known graph, but name a failed refresh instead of implying it is live.
    const stat = $("gitStat");
    if (stat) {
      stat.textContent = "graph stale";
      stat.title = "Could not refresh Git graph; showing last successful data. " + String(e || "");
    }
  } finally {
    _gitGraphRefreshBusy = false;
  }
}

function _gitUpdateGraphBody() {
  const p = $("gitPanel");
  const body = p && p.querySelector('.gsec[data-git-sec="graph"] .gsec-b');
  if (!body) return;
  const stamp = _gitGraphSignature();
  if (stamp === GIT_STATE.graphStamp) return;
  GIT_STATE.graphStamp = stamp;
  const graphGroups = (GIT_STATE.groups || []).filter(g => (g.st || {}).is_repo);
  const multi = (GIT_STATE.groups || []).length > 1;
  const rows = [...body.querySelectorAll(".gitgrow[data-sha]")];
  const bodyRect = body.getBoundingClientRect();
  const anchor = rows.find(r => {
    const rect = r.getBoundingClientRect();
    return rect.bottom > bodyRect.top && rect.top < bodyRect.bottom;
  });
  const anchorSha = anchor && anchor.dataset.sha;
  const anchorTop = anchor ? anchor.getBoundingClientRect().top : 0;
  let scrollHost = null;
  for (let e = body.parentElement; e && e !== document.body; e = e.parentElement) {
    const overflow = getComputedStyle(e).overflowY;
    if (e.scrollHeight > e.clientHeight + 1 && /(auto|scroll)/.test(overflow)) {
      scrollHost = e;
      break;
    }
  }
  body.innerHTML = _gitGraphBody(graphGroups, multi);
  // 2026-12-08 (operator: "load more doesnt work"): the in-place paint replaces the
  // graph's nodes, so EVERY handler `_gitWire` attached to the old nodes died — the
  // "load 40 more commits" button (and commit rows, WIP cards, tag buttons) went dead
  // after the first 30-second tick that changed the data. Re-wire the SAME pair
  // `_gitRender` uses; the tip state and the scroll anchor below stay untouched.
  _gitWire(p);
  _gitWireReview(p);
  if (anchorSha && scrollHost) {
    const next = body.querySelector('.gitgrow[data-sha="' + anchorSha + '"]');
    if (next) scrollHost.scrollTop += next.getBoundingClientRect().top - anchorTop;
  }
  if (!multi) {
    const count = body.parentElement.querySelector(".gsec-h .gsec-n");
    if (count) count.textContent = String(((graphGroups[0] || {}).log || {}).commits?.length || 0);
  }
}

/* The next page of a repository's history. `skip` is the number already drawn, so
   the pages tile exactly; `more` is re-read from the server, never assumed. */
async function gitLoadMore(repo) {
  const g = (GIT_STATE.groups || []).find(x => x.path === (repo || _gitRepo()));
  if (!g || !g.log || g._moreBusy) return;
  const drawn = ((g.log.commits) || []).length;
  g._moreBusy = true;
  try {
    const d = await api("GET", "/api/git/log?" + _gitQFor(_gitSession(), g.path)
      + "&limit=" + _GIT_PAGE + "&skip=" + drawn);
    const page = ((d || {}).commits) || [];
    // 2026-12-08 (operator: "load more doesnt work"): HEAD advances between pages, so
    // `skip=drawn` can land INSIDE commits already on screen — a plain concat repeated
    // rows and silently dropped others. Dedupe by sha keeps the drawn ones and appends
    // only what is genuinely new, so the pages tile exactly (the server's `more` is
    // still the only signal for the next page).
    const seen = new Set((g.log.commits || []).map(c => c && c.sha));
    const fresh = page.filter(c => c && c.sha && !seen.has(c.sha));
    g.log.commits = (g.log.commits || []).concat(fresh);
    g.log.more = !!(d && d.more);
    if (!GIT_STATE.bySha) GIT_STATE.bySha = {};
    page.forEach(c => { if (c && c.sha) GIT_STATE.bySha[c.sha] = c; });
    if ((GIT_STATE.groups || [])[0] === g) GIT_STATE.log = g.log;
    _gitRender();
  } catch (e) {
    toast("could not load older commits");
  } finally {
    g._moreBusy = false;
  }
}

/* ── render ───────────────────────────────────────────────────────────────── */
/* Three collapsible sections, the Trae/GitLens anatomy: Changes → Repositories →
   Graph. `<details>` is the disclosure (native keyboard support); the chevron is
   NOT drawn here — the inspector already paints one `::before` for every summary,
   and a second span was the double arrow the operator kept seeing. The expanded
   window is outside `#inspector`, so it draws that same chevron itself. */
function _gitSecHtml(key, title, count, body) {
  const open = GIT_STATE.open[key] !== false;
  return '<details class="gsec" data-git-sec="' + key + '"' + (open ? " open" : "") + ">"
    + '<summary class="gsec-h">'
    + '<span class="gsec-t">' + esc(title) + "</span>"
    + (count != null && count !== "" ? '<span class="gsec-n">' + esc(String(count)) + "</span>" : "")
    + "</summary><div class='gsec-b'>" + body + "</div></details>";
}
function _gitChip(st) {
  const s = String(st || "M");
  return '<span class="gitchip g-' + (/^[A-Z]$/.test(s) ? s : "X") + '" title="' + _attr(s) + '">'
    + esc(s) + "</span>";
}
/* The panel's verb icons: stroke SVGs on `currentColor`, one vocabulary with the
   rail (a bare emoji is not a control — every one carries aria-label + title). */
function _gitIcon(name) {
  const P = {
    fetch: '<path d="M20 11a8 8 0 1 0-2.3 6.3"/><path d="M20 4v7h-7"/>',
    pull: '<path d="M12 4v11"/><path d="m7.5 11 4.5 4.5L16.5 11"/><path d="M4 20h16"/>',
    push: '<path d="M12 15V4"/><path d="m7.5 8.5 4.5-4.5 4.5 4.5"/><path d="M4 20h16"/>',
    amend: '<path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-3-3L5 17z"/><path d="m13.5 6.5 3 3"/>',
    reload: '<path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20 4v5h-5"/>',
    more: '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/>'
      + '<circle cx="19" cy="12" r="1.2"/>',
    /* 2026-12-07 (operator, GitLens' "Open All Changes"): two panes — open every
       changed file as one collapsible diff instead of one file at a time. */
    openall: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 4v16"/>',
    /* 2026-12-07 (GitLens' worktree/tag lifecycle): a DRAWN padlock for a locked
       worktree (the U+1F512 colour emoji is astral — banned by the 4872b8b231d7 ratchet)
       and a tag for the Tags section, same stroke set as every other verb. */
    lock: '<rect x="4" y="11" width="16" height="9" rx="2"/><path d="M8 11V7.5a4 4 0 0 1 8 0V11"/>',
    tag: '<path d="M12.6 3H20a1 1 0 0 1 1 1v7.4a1 1 0 0 1-.3.7l-8.6 8.6a1 1 0 0 1-1.4 0l-7.1-7.1a1 1 0 0 1 0-1.4l8.6-8.6a1 1 0 0 1 .7-.3z"/><circle cx="16.5" cy="7.5" r="1.2"/>',
    // 2026-12-17: the review's "mark viewed & next" verb — a check that hands over
    // to a chevron, so the control reads as one glyph in the narrow rail.
    viewnext: '<path d="M3 12.5 7.5 17 15 8.5"/><path d="m18 9 3 3-3 3"/>',
    // the checklist header's one-tap verbs: a box with a check (mark all viewed)
    // and a box with a dash (mark all back to not viewed).
    viewall: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="m7.5 12.5 3 3 6-6.5"/>',
    viewnone: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M8 12h8"/>',
    // 2026-12-30: the graph's one-line / wrap toggle — the STATE is the glyph.
    // 2026-12-31: three glyphs for three modes, each drawn as the thing it does:
    // wrap stacks lines, oneline is one line, dense is tight lines close together.
    oneline: '<path d="M3 8h13"/><path d="M3 12h15"/><path d="M3 16h9"/><circle cx="19" cy="8" r=".9"/>',
    wrap: '<path d="M3 8h14"/><path d="M3 16h9"/><path d="M18.5 16h3.5"/><path d="m19.6 14.4-1.6 1.6 1.6 1.6"/>',
    dense: '<path d="M3 5h15"/><path d="M3 9.5h17"/><path d="M3 14h13"/><path d="M3 18.5h16"/><circle cx="20" cy="9.5" r=".9"/><circle cx="18" cy="14" r=".9"/>',
    /* 2026-12-03: the graph bar's "hide remotes" verb — a fetched tip with a slash
       across it, so the glyph reads as the act, not as a second filter icon. */
    remotes: '<circle cx="12" cy="12" r="8.2"/><path d="M3.8 12h16.4"/>'
      + '<path d="M12 3.8c2.6 2.6 2.6 13.8 0 16.4M12 3.8c-2.6 2.6-2.6 13.8 0 16.4"/>'
      + '<path d="M4.6 19.4 19.4 4.6"/>',
  };
  return '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor"'
    + ' stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"'
    + ' focusable="false">' + (P[name] || "") + "</svg>";
}
function _gitRow(r, kind, repo) {
  const path = String(r.path || "");
  const i = path.lastIndexOf("/");
  const base = i >= 0 ? path.slice(i + 1) : path;
  const dir = i >= 0 ? path.slice(0, i) : "";
  const stat = (r.add || r.del)
    ? '<span class="a">+' + (r.add || 0) + '</span> <span class="d">−' + (r.del || 0) + "</span>" : "";
  const btn = kind === "staged"
    ? '<button class="ghost gita" data-git-unstage="1" aria-label="unstage ' + _attr(path)
      + '" title="take this change out of the index">−</button>'
    : '<button class="ghost gita" data-git-stage="1" aria-label="stage ' + _attr(path)
      + '" title="stage this change">＋</button>';
  return '<div class="gitrow" data-path="' + _attr(path) + '" data-kind="' + kind
    + '" data-repo="' + _attr(repo || "") + '">'
    + _gitChip(r.status)
    + '<span class="gitname" title="' + _attr(path) + '">' + esc(base) + "</span>"
    + (dir ? '<span class="gitdir">' + esc(dir) + "</span>" : "")
    + '<span class="u-f1"></span>'
    + '<span class="gitstat" title="show the diff for this file">' + stat + "</span>"
    + btn
    + '<button class="ghost gita" data-git-discard="1" aria-label="discard ' + _attr(path)
    + '" title="discard this change">↩</button>'
    + "</div>";
}
/* The ONE control that ADDS a checkout — TRAE's Repositories → Worktrees → Create
   Worktree. Its own builder: the repository row stays a disclosure holding spans
   only, and this NAMED icon button is its SIBLING (a disclosure never contains a
   control). `data-repo` is the repository it acts on. */
function _gitRepoAddHtml(r) {
  return '<button class="ghost gita gitrepo-add" data-git-worktree-add="1" data-repo="'
    + _attr(r.path) + '" aria-label="' + _attr("create a worktree from " + r.name)
    + '" title="' + _attr("create a worktree from " + r.name
      + " — a separate folder on its own branch, shown as another repository")
    + '">＋</button>';
}
/* 2026-12-07 (operator: *"tutti i comandi dai branch e worktree … eliminarli, fare
   fork"*): the "⋯" on a LINKED worktree row — fork its branch or remove the tree.
   `data-repo` is the worktree's MAIN checkout (git runs `worktree remove` there) and
   `data-git-worktree-menu` is the tree itself, so the server never has to guess. */
function _gitWorktreeMenuHtml(r) {
  return '<button class="ghost gita gitrepo-wt" data-git-worktree-menu="' + _attr(r.path)
    + '" data-repo="' + _attr(r.parent || r.path)
    + '" data-git-worktree-locked="' + (r.locked ? "1" : "0")
    + '" aria-label="' + _attr("worktree actions for " + r.name)
    + '" title="' + _attr("lock or unlock this worktree, fork its branch, or remove the tree") + '">⋯</button>';
}
/* 2026-12-04 (operator: "perché non c'è la possibilità di fare compare tra diversi
   worktree? vedi GitLens"): GitLens' two-step compare, rendered like the worktree
   "+". The first click PICKS this checkout; the second click compares the two tips.
   A picked row keeps the glyph lit (`on`) so the pending choice is visible. */
/* ONE compare control per row (2026-12-06, operator: *"perché tutti quei tasti? a
   cosa servono? basta uno … avvicinali"*). There used to be TWO glyphs — `⇄` picked
   a checkout, `⎇` picked a branch — and both fed the SAME two-step pick
   (`gitPickCompare`), so the second one bought nothing and cost a column. The ONE
   button opens the picker: this checkout, or one of its branches. GitLens' anatomy
   (pick a side, then pick the other) is unchanged; only the door is single. */
function _gitRepoCmpHtml(r) {
  const on = _gitCmpSame(GIT_STATE.cmp, r.path, "");
  return '<button class="ghost gita gitrepo-cmp' + (on ? " on" : "") + '" data-git-cmp="'
    + _attr(r.path) + '" aria-pressed="' + (on ? "true" : "false") + '" aria-label="'
    + _attr((on ? "compare with " : "select ") + r.name + " for compare") + '" title="'
    + _attr(on ? "selected — click another side to compare the two tips"
      : "select this checkout or one of its branches, then pick the other side") + '">⇄</button>';
}
/* The ONE control's menu: the checkout itself, or one of its branches. Either
   choice hands the side to the SAME `gitPickCompare`, so the two-step pick and the
   Compare section are untouched — only the number of doors changed. */
async function gitRepoCompareMenu(anchor, repo) {
  repo = repo || _gitRepo();
  let d = null;
  try { d = await api("GET", "/api/git/branches?"
    + _gitQFor(encodeURIComponent(_gitSession()), repo)); }
  catch (e) { d = null; }
  const now = _gitCmpSame(GIT_STATE.cmp, repo, "");
  const items = [
    // The N-up door (2026-12-08): tick SEVERAL branches and compare them together,
    // beside the two-step pair below. Same menu plumbing, one more entry.
    { ic: "⇄", label: "compare several refs…" + (_gitCmpRefs().length
        ? "   (" + _gitCmpRefs().length + " selected)" : ""),
      act: () => gitRepoMultiCompareMenu(anchor, repo) },
    { ic: now ? "●" : "○", label: "this checkout   " + _short(repo),
      act: () => gitPickCompare(repo) }];
  ((d && !d.error && d.ok !== false) ? (d.branches || []) : []).forEach(b => items.push({
    ic: _gitCmpSame(GIT_STATE.cmp, repo, b.name) ? "●" : "○",
    label: b.name + (b.current ? "   (current)" : ""),
    act: () => gitPickCompare(repo, b.name),
  }));
  const r = anchor.getBoundingClientRect();
  _openCtx(r.left, r.bottom + 4, "compare: " + _short(repo), items);
}
/* The MULTI-ref comparison body (GitLens' Search & Compare, N-up): the refs vs the
   base, then EVERY pair with its differing files, then — when the reviewer (✨) ran —
   the overview and the findings grouped by focus area, drawn with the SAME finding
   anatomy the review uses. The instructions box is the operator's message (one line =
   one message) that refines the analysis. */
function _gitCompareRefsHtml(cmp) {
  const refs = cmp.refs || [], pairs = cmp.pairs || [];
  const shaOf = {}; refs.forEach(r => { shaOf[r.ref] = r.sha || ""; });
  const ab = r => {
    const a = r.ahead, b = r.behind;
    if (a == null && b == null) return "";
    return (a ? "↑" + a : "") + (b ? " ↓" + b : "");
  };
  let html = '<div class="gitcmp gitcmp-multi"><div class="git-cap">'
    + '<span class="gitcmp-multi-n">' + refs.length + " refs</span>"
    + (cmp.base ? '<span class="gitcmp-base" title="the line every ref is measured against">vs '
        + esc(cmp.base) + "</span>" : "")
    + '<span class="u-f1"></span>'
    + '<button class="ghost gita" data-git-cmp-clear="1" aria-label="close the comparison"'
    + ' title="close the comparison">✕</button></div>'
    + '<div class="gitcmp-refs">'
    + refs.map(r => '<div class="gitcmp-ref">'
      + '<span class="gitcmp-ref-n">' + esc(r.ref) + "</span>"
      + '<span class="gitcmp-ref-s">' + esc(String(r.short || "").slice(0, 7)) + "</span>"
      + '<span class="u-f1"></span>'
      + '<span class="gitcmp-ref-ab">' + esc(ab(r)) + "</span></div>").join("")
    + "</div>";
  if ((cmp.unknown || []).length) {
    html += '<div class="remaining">unknown refs: ' + esc((cmp.unknown || []).join(", ")) + "</div>";
  }
  pairs.forEach(p => {
    const same = p.same, files = p.files || [];
    html += '<div class="gitcmp-pair"><div class="gitcmp-pair-h">'
      + esc(p.a) + " ↔ " + esc(p.b) + " — "
      + (same ? "identical" : ((p.ahead || 0) + " ahead, " + (p.behind || 0) + " behind"))
      + "</div>";
    if (same) { html += "</div>"; return; }
    html += files.length ? files.map(f => {
      const path = String(f.path || ""), i = path.lastIndexOf("/");
      return '<div class="gitrow" data-git-cmp-pdiff="' + _attr(path) + '"'
        + ' data-a="' + _attr(shaOf[p.a] || "") + '" data-b="' + _attr(shaOf[p.b] || "") + '"'
        + ' role="button" tabindex="0" aria-label="'
        + _attr(path + " — diff " + p.a + " vs " + p.b) + '">'
        + _gitChip(f.status || "M")
        + '<span class="gitname">' + esc(i >= 0 ? path.slice(i + 1) : path) + "</span>"
        + (i >= 0 ? '<span class="gitdir">' + esc(path.slice(0, i)) + "</span>" : "")
        + '<span class="u-f1"></span>'
        + (f.binary ? '<span class="gitstat">binary</span>'
          : '<span class="gitstat"><span class="a">+' + (f.add || 0) + "</span> <span class='d'>−"
            + (f.del || 0) + "</span></span>")
        + "</div>";
    }).join("") : '<div class="remaining">no file differs</div>';
    if (p.truncated) {
      html += '<div class="remaining">the list is capped at ' + files.length + " files</div>";
    }
    html += "</div>";
  });
  html += '<div class="gitcmp-run">'
    + '<textarea class="gitcmp-instr" rows="2" spellcheck="false"'
    + ' placeholder="message to refine the analysis — one per line (optional)"'
    + ' aria-label="instructions for the comparison reviewer, one per line">'
    + esc(GIT_STATE.cmpInstr || "") + "</textarea>"
    + '<span class="u-f1"></span>'
    + (cmp.model ? '<span class="gitrev-model" title="the model that read this comparison">'
      + esc(cmp.model) + "</span>" : "")
    + '<button class="ghost gita' + (GIT_STATE.cmpBusy ? " busy" : "")
    + '" data-git-cmp-run="1" aria-label="analyse this comparison with the reviewer"'
    + ' title="analyse this comparison with the reviewer — your message refines it">'
    + (GIT_STATE.cmpBusy ? '<span class="gitbusyring"></span>' : "✨") + "</button>"
    + "</div>";
  if (cmp.mode === "ai") {
    if (cmp.overview) html += '<div class="gitrev-ov">' + esc(cmp.overview) + "</div>";
    if (cmp.ai_error) html += '<div class="gitrev-err">AI pass: ' + esc(cmp.ai_error) + "</div>";
    const vis = cmp.findings || [];
    if (vis.length) {
      html += _gitReviewGroups(cmp, vis).map(g =>
        (g.name ? '<div class="gitfoc">' + esc(g.name) + "</div>" : "")
        + g.findings.map(f => _gitFindingHtml(f)).join("")).join("");
    } else if (!cmp.ai_error) {
      html += '<div class="remaining">the reviewer flagged nothing in this comparison</div>';
    }
  }
  return html + "</div>";
}
/* The comparison's own body: the two tips and one row per differing file. A row
   opens the file's diff between the two commits through `/api/git/diff?a=&b=`. */
function _gitCompareHtml(cmp) {
  if (cmp.refs) return _gitCompareRefsHtml(cmp);
  const a = cmp.a || {}, b = cmp.b || {};
  const label = x => (x.branch || x.name || "?") + (x.sha ? " · " + String(x.sha).slice(0, 7) : "");
  let html = '<div class="gitcmp"><div class="git-cap">'
    + "<span>" + esc(label(a)) + "</span><span class='gitcmp-arrow' aria-hidden='true'>↔</span>"
    + "<span>" + esc(label(b)) + "</span><span class='u-f1'></span>"
    + '<button type="button" class="ghost gita" data-git-cmp-clear="1"'
    + ' aria-label="close the comparison" title="close the comparison">✕</button></div>';
  const files = cmp.files || [];
  if (!files.length) {
    html += '<div class="remaining">the two checkouts point at the same commit — nothing to compare</div>';
  } else {
    html += files.map(f => {
      const p = String(f.path || ""), i = p.lastIndexOf("/");
      return '<div class="gitrow" data-git-cdiff="' + _attr(p) + '" role="button" tabindex="0"'
        + ' aria-label="' + _attr(p + " — show the diff between the two checkouts") + '">'
        + _gitChip(f.status || "M")
        + '<span class="gitname">' + esc(i >= 0 ? p.slice(i + 1) : p) + "</span>"
        + (i >= 0 ? '<span class="gitdir">' + esc(p.slice(0, i)) + "</span>" : "")
        + '<span class="u-f1"></span>'
        + (f.binary ? '<span class="gitstat">binary</span>'
          : '<span class="gitstat"><span class="a">+' + (f.add || 0) + '</span> <span class="d">−'
            + (f.del || 0) + "</span></span>")
        + "</div>";
    }).join("");
  }
  if (cmp.truncated) {
    html += '<div class="remaining">the list is capped at ' + files.length + " files</div>";
  }
  return html + "</div>";
}
/* ONE row of the Repositories list: a CHECKBOX per checkout (several at once, see
   their changes together) and the row itself selects that one alone. The checkbox
   is a native input OUTSIDE the `role="button"` row — a disclosure never contains
   a control (no nested interactive). `child` marks a worktree row, drawn indented
   under the repository it belongs to (see `_gitReposHtml`). */
function _gitRepoRowHtml(r, child) {
  const sel = _gitSel();
  const on = sel.indexOf(r.path) >= 0;
  const only = sel.length === 1;
  const ab = (r.ahead ? "↑" + r.ahead : "") + (r.behind ? " ↓" + r.behind : "");
  return '<div class="gitrepo-row' + (child ? " wt" : "") + '">'
    + '<input type="checkbox" class="gitrepo-cb" data-git-pick="' + _attr(r.path) + '"'
    + (on ? " checked" : "")
    + ' aria-label="' + _attr("show the changes of " + r.name) + '" title="'
    + _attr(only ? "at least one repository stays selected — tick another before unticking this"
      : "show this repository together with the others")
    + '" />'
    + '<div class="gitrepo' + (on ? " cur" : "") + '" data-git-repo="' + _attr(r.path)
    + '" role="button" tabindex="0" aria-pressed="' + (on ? "true" : "false")
    + '" title="' + _attr(r.path) + ' — click to inspect only this repository">'
    + '<span class="gitrepo-name">' + esc(r.name) + "</span>"
    // 2026-12-06 (operator: *"Worktree deve essere giustificato come colonna e poi
    // a seguire il test"*): the tag used to sit BEFORE the spacer, so when the name
    // wrapped it landed in the middle of the line while the branch sat right. It is
    // now part of the row's RIGHT-HAND group, in front of the branch: tag, branch,
    // ahead/behind, count — one column anatomy at every width.
    + '<span class="u-f1"></span>'
    + (r.worktree ? '<span class="gitrepo-tag" title="' + _attr(r.locked
        ? "a linked git worktree — LOCKED, so prune and remove refuse it"
        : "a linked git worktree — its branch cannot be checked out in the main tree, so this row shows THAT tree") + '">'
      + (r.locked ? '<span class="gitrepo-lock" aria-hidden="true">' + _gitIcon("lock") + "</span>" : "")
      + "worktree</span>"
    // 2026-12-05 (operator, phone screenshot: "quel nested … non mi fa leggere il
    // testo della repository"): the tag sat INLINE and never shrank, so it took the
    // width the NAME needed — `longrun` rendered as `M…`. The operator's own remedy:
    // "mettilo altrove piccolino … oppure mettici l'asterisco". NESTED is now one
    // `*`, with the whole sentence in its `title` (hover / long-press away).
      : (r.nested ? '<span class="gitrepo-tag gitrepo-ast" title="nested — a git repository inside this workspace, not the workspace root" aria-label="nested repository">*</span>' : ""))
    + '<span class="gitrepo-br">' + esc(r.branch || "—") + "</span>"
    + (ab ? '<span class="gitrepo-ab">' + ab + "</span>" : "")
    + (r.changes ? '<span class="gitrepo-n">' + r.changes + "</span>" : "")
    + "</div>"
    // 2026-12-06 (operator: *"perché tutti quei tasti? a cosa servono? basta uno …
    // avvicinali"*): ONE group of controls beside the row, and the row's resting
    // state carries NONE of them. It sits OUTSIDE the `role="button"` row (a
    // button never contains a control) and the CSS hides it until the pointer or
    // the keyboard reaches the row, so the list reads as a table.
    + '<span class="gitrepo-acts">'
    + _gitRepoCmpHtml(r)
    // TRAE's Repositories → Worktrees → Create Worktree. It is built by its OWN
    // function so the row builder stays "spans only"; on a worktree row it is
    // replaced by the "⋯" lifecycle menu (fork / remove) — a worktree already
    // holds the branch, so it offers no "create from here".
    + (r.worktree ? _gitWorktreeMenuHtml(r) : _gitRepoAddHtml(r))
    + "</span>"
    + "</div>";
}
/* Repositories, ONE LEVEL DEEP: a main checkout, then the LINKED worktrees that
   belong to it, nested under it. 2026-12-04 (operator: *"longrun repos dovrebbe
   avere al disotto di lui i worktree afferenti a quella REPO"*): a worktree is a
   child of the repository it was created from, never a flat sibling with no home.
   The parent link is data the server named (`parent`, git's own `worktree list`),
   so the tree is never a path the browser guessed. A worktree whose main checkout
   this workspace did not list still renders — at the top level, so nothing hides. */
function _gitReposHtml() {
  const rows = GIT_STATE.repos || [];
  if (!rows.length) return '<div class="remaining">no repository found in this workspace</div>';
  const mains = rows.filter(r => !r.worktree);
  const wt = rows.filter(r => r.worktree);
  const shown = new Set();
  let html = mains.map(m => {
    const kids = wt.filter(r => (r.parent || "") === m.path);
    kids.forEach(k => shown.add(k.path));
    return _gitRepoRowHtml(m, false)
      + (kids.length
        ? '<div class="gitrepo-kids">' + kids.map(k => _gitRepoRowHtml(k, true)).join("") + "</div>"
        : "");
  }).join("");
  // A worktree the list could not attach to a listed repository is still shown.
  html += wt.filter(r => !shown.has(r.path)).map(r => _gitRepoRowHtml(r, true)).join("");
  return html;
}
/* One repository's commit area + its lists. Trae's Changes section holds the
   commit box on top and the files below; with SEVERAL repositories ticked the same
   block repeats once per checkout, each naming its own repository (Trae's
   multi-repo view). Every control carries `data-repo`, so one handler serves all. */
function _gitGroupHtml(g, multi) {
  const st = g.st || {};
  const repo = g.path || "";
  if (!st.is_repo) {
    return '<div class="gitgrp" data-grp="' + _attr(repo) + '">'
      + '<div class="git-top"><span class="gitgrp-nm" title="' + _attr(repo) + '">'
      + esc(g.name) + '</span><span class="u-f1"></span><span class="remaining">'
      + esc(st.error || "not a git repository") + "</span></div></div>";
  }
  const staged = st.staged || [];
  const conflicts = st.conflicted || [];
  const changes = [].concat(st.unstaged || [], st.untracked || []);
  const branch = st.branch || "HEAD";
  const n = staged.length + changes.length + conflicts.length;
  const aheadN = st.ahead || 0, behindN = st.behind || 0;
  const publish = !st.upstream;
  const syncHint = publish
    ? "publish — push this branch and set its upstream"
    : "sync — fetch, fast-forward when behind, push what is ahead; a diverged branch is refused, never merged";
  const syncCount = (aheadN || behindN)
    ? '<span class="git-sync-n">' + (aheadN ? "↑" + aheadN : "")
      + (behindN ? " ↓" + behindN : "") + "</span>" : "";
  const syncBtn = ((aheadN + behindN) || st.unpublished)
    ? '<button class="git-sync" data-git-sync="1" data-repo="' + _attr(repo)
      + '" aria-label="' + _attr(syncHint) + '" title="' + _attr(syncHint) + '">'
      + (publish ? "Publish" : "Sync") + syncCount + "</button>"
    : "";
  const pushLabel = st.upstream ? "Push" : "Publish";
  // The verbs are ICONS in the group's head row, like the rest of the panel's
  // controls (Trae / GitLens): one vocabulary, every icon named by its title.
  let html = '<div class="gitgrp" data-grp="' + _attr(repo) + '">'
    + '<div class="git-top">'
    + (multi ? '<span class="gitgrp-nm" title="' + _attr(repo) + '">' + esc(g.name) + "</span>" : "")
    + '<button class="git-branch brc br-' + _gitHue(_gitRefName(branch))
    + '" data-git-branch="1" data-repo="' + _attr(repo)
    + '" aria-label="switch branch" title="' + _attr(st.root || "")
    + ' — ' + esc(branch) + ' · click to switch or create a branch">'
    + esc(branch) + '<span aria-hidden="true">▾</span></button>'
    + syncBtn + '<span class="u-f1"></span>'
    // 2026-12-07 (operator: *"un pulsante … che apre tutti i changes … nel diff panel"*):
    // GitLens' "Open All Changes" — every changed file in ONE collapsible diff.
    + '<button class="ghost gita git-ic" data-git-openall="1" data-repo="' + _attr(repo)
    + '" aria-label="open all changes" title="Open all changes — every changed file in one collapsible diff">'
    + _gitIcon("openall") + "</button>"
    // 2026-12-07 (operator: *"anche gli WIP changes devono essere reviewabili e
    // avere tutte le funzioni che hanno i commit veri"*): review the UNCOMMITTED
    // working changes exactly like a commit selection (viewed checklist, findings,
    // Orient, Review Diff) — no commit required.
    + '<button class="ghost gita git-ic" data-git-review-wip="1" data-repo="' + _attr(repo)
    + '" aria-label="review the working changes" title="Review changes — read and check the '
    + 'uncommitted changes like a commit (viewed checklist, findings, Orient, Review Diff)">✨</button>'
    + '<button class="ghost gita git-ic" data-git-fetch="1" data-repo="' + _attr(repo)
    + '" aria-label="fetch from the remote" title="fetch — refresh the remote-tracking refs, change nothing local">'
    + _gitIcon("fetch") + "</button>"
    + '<button class="ghost gita git-ic" data-git-pull="1" data-repo="' + _attr(repo)
    + '" aria-label="pull fast-forward from the upstream" title="pull — fast-forward this branch from its upstream (never a merge)">'
    + _gitIcon("pull") + "</button>"
    + '<button class="ghost gita git-ic" data-git-push="1" data-repo="' + _attr(repo)
    + '" aria-label="' + _attr(pushLabel.toLowerCase() + " this branch") + '" title="'
    + _attr(st.upstream ? "push — send this branch to " + st.upstream
                        : "publish — push this branch and set its upstream") + '">'
    + _gitIcon("push") + "</button>"
    + '<button class="ghost gita git-ic" data-git-amend="1" data-repo="' + _attr(repo)
    + '" aria-label="amend the last commit" title="amend — fold the staged changes into the last commit (a typed message replaces it; empty keeps it)">'
    + _gitIcon("amend") + "</button>"
    + '<button class="ghost gita git-ic" data-git-reload="1" data-repo="' + _attr(repo)
    + '" aria-label="re-read git status" title="re-read git status">' + _gitIcon("reload") + "</button>"
    + '<button class="ghost gita git-ic" data-git-menu="1" data-repo="' + _attr(repo)
    + '" aria-label="more repository actions" title="more — stage all, discard all, copy this path, open the folder">'
    + _gitIcon("more") + "</button>"
    + "</div>"
    + _gitConflictHtml(g)
    + '<div class="git-cbox">'
    // The ✨ host sits right AFTER the caption so it reads as part of the title;
    // the flex spacer follows it, keeping the row full width.
    + '<div class="git-msghd"><span class="git-cap">commit message</span>'
    + '<span class="gitspark"></span><span class="u-f1"></span></div>'
    // 2026-12-31 (operator, phone screenshot: the commit box opened as a 3-line
    // paragraph): the placeholder repeated the Ctrl+Enter shortcut AND the branch, so
    // in a narrow rail it wrapped three lines inside a 44px box. The shortcut already
    // rides on the Commit button (`.git-kbd`) and the branch on the panel's top bar,
    // so the field says only what it is.
    // `rows="1"`: a textarea's intrinsic height is TWO rows, so `min-height: 34px`
    // alone left the box 50px tall (measured, 390px viewport). The `input` handler
    // below grows it with the message (the composer's own `_growField`).
    + '<textarea rows="1" data-git-msg="' + _attr(repo) + '" aria-label="'
    + _attr("commit message on " + branch) + '" placeholder="Commit message"></textarea>'
    + '<div class="git-commitrow">'
    + '<button class="git-commitbtn" data-git-commit="1" data-repo="' + _attr(repo) + '"'
    + (n ? "" : " disabled") + '><span class="git-commitic" aria-hidden="true">✓</span> Commit'
    + '<span class="git-kbd" aria-hidden="true">Ctrl+Enter</span></button>'
    + '<button class="ghost git-commitmore" data-git-commitmenu="1" data-repo="' + _attr(repo)
    + '" aria-label="more commit actions" title="commit · amend · push · sync">▾</button>'
    + "</div></div>"
    + _gitToSyncHtml(st, repo);
  // The files: ONE list needs no caption (the section header already counts it);
  // several lists are separated by their own caption — never two headers for one.
  const lists = [];
  if (conflicts.length) lists.push(["conflicts", conflicts, "changes"]);
  if (staged.length) lists.push(["staged", staged, "staged"]);
  if (changes.length) lists.push(["changes", changes, "changes"]);
  // Trae nests ONE collapsible "Changes" under each repository: its files live
  // there — never loose at the bottom of the group.
  html += _gitFilesHtml(repo, lists, n);
  html += '<div class="remaining git-scope" title="which repository this group reads">'
    + esc(st.root || repo) + (st.target === "fallback" ? " · harness checkout" : "") + "</div>";
  return html + "</div>";
}
/* GitLens' "Conflicts Detected", in the panel (2026-12-08, operator): a merge / rebase /
   cherry-pick / revert PAUSED in this checkout is shown as an ALERT at the top of its
   group — the operation, the unmerged files and the ONE exit — never a silent state to
   discover later. `g.hist` is `/api/git/history`, the same `repogit.history_state` the
   `git.conflicts` tool and the harness notice read. */
function _gitConflictHtml(g) {
  const h = (g && g.hist) || {};
  if (!h.in_progress && !((g && g.st && g.st.conflicted) || []).length) return "";
  const repo = (g && g.path) || "";
  const all = h.unmerged || [];
  const files = all.slice(0, 8);
  return '<div class="git-conflict" role="alert">'
    + '<span class="git-conflict-ic" aria-hidden="true">⚠</span>'
    + '<span class="git-conflict-tx"><b>' + esc(h.summary || "a git operation is paused") + "</b>"
    + (files.length ? '<span class="git-conflict-files">' + files.map(esc).join(" · ")
        + (all.length > files.length ? " · +" + (all.length - files.length) : "") + "</span>" : "")
    + "</span><span class=\"u-f1\"></span>"
    + '<button class="ghost gita git-conflict-abort" data-git-conflict-abort="1" data-repo="'
    + _attr(repo) + '" aria-label="abort the paused git operation" title="Abort — restore '
    + 'the state before the operation (unmerged files are discarded)">Abort</button>'
    + "</div>";
}
/* ONE nested disclosure inside a section — the per-repository "Changes" and the
   per-repository "Graph" of Trae's multi-repo view. Same open-state mechanism as
   the sections (`sf_git_sec`, keyed `files|<repo>` / `graph|<repo>`). `closed` makes
   a block start FOLDED (the tag list): an explicit stored state still wins. */
function _gitDisclosure(key, title, count, body, closed) {
  const open = key in GIT_STATE.open ? GIT_STATE.open[key] : !closed;
  return '<details class="gfld" data-git-sec="' + _attr(key) + '"' + (open ? " open" : "") + ">"
    + '<summary class="gfld-h"><span class="gfld-t">' + esc(title) + "</span>"
    + (count != null && count !== "" ? '<span class="gsec-n">' + count + "</span>" : "")
    + "</summary>"
    + '<div class="gfld-b">' + body + "</div></details>";
}
/* The files of one repository under its OWN collapsible "Changes" (Trae's nested
   disclosure): open by default, state persisted with the panel's other sections. */
function _gitFilesHtml(repo, lists, n) {
  let body;
  if (!lists.length) body = '<div class="remaining">working tree clean</div>';
  else if (lists.length === 1) body = lists[0][1].map(r => _gitRow(r, lists[0][2], repo)).join("");
  else body = lists.map(it => '<div class="git-cap">' + it[0] + " · " + it[1].length + "</div>"
    + it[1].map(r => _gitRow(r, it[2], repo)).join("")).join("");
  return _gitDisclosure("files|" + repo, "Changes", n, body);
}
function _gitRender() {
  // Persist the analysis from the state the caller just set (mutations assign then
  // render), so a reload/refresh can never lose it — see `_gitLiveSave`.
  _gitLiveSave();
  _gitTipHide();
  const p = _gitPanel();
  _gitPaintOneLine();   // 2026-12-30: the graph one-line mode rides the panel class
  const st = GIT_STATE.status || {};
  const groups = GIT_STATE.groups || [];
  const repos = GIT_STATE.repos || [];
  // 2026-12-08 (operator: *"perché review fa sparire gli altri? graph, changes tutti i
  // menu collassabili dentro source panel? review non può essere un menu addizionale
  // semplicemente sempre visibile? chiudendolo con X che lo resetta a valori
  // nominali"*): the review is NO LONGER a takeover mode. It is ONE more collapsible
  // section beside Changes / Repositories / Compare / Graph (see below), so opening a
  // review never hides the rest, and its ✕ resets it to nominal.
  if (!groups.length && !repos.length && !st.is_repo) {
    p.innerHTML = '<div class="remaining">'
      + esc(st.error || "no git repository in this workspace") + "</div>";
    return;
  }
  const multi = groups.length > 1;
  let nChanges = 0;
  groups.forEach(g => {
    const c = (g.st || {}).counts || {};
    nChanges += (c.staged || 0) + (c.unstaged || 0) + (c.untracked || 0) + (c.conflicted || 0);
  });
  const graphGroups = groups.filter(g => (g.st || {}).is_repo);
  const nCommits = graphGroups.reduce((n, g) => n + (((g.log || {}).commits || []).length), 0);
  // Trae's order: Changes on top (the act), then Repositories, then Graph. One
  // `Changes` header — the lists inside carry no second "changes · N". With several
  // repositories the COUNT lives in each group's nested "Changes"; the outer header
  // would print the same number twice.
  let html = _gitSecHtml("changes", multi ? "Changes · " + groups.length + " repos" : "Changes",
                         multi ? "" : (groups.length ? nChanges : ""),
                         groups.length ? groups.map(g => _gitGroupHtml(g, multi)).join("")
                           : '<div class="remaining">' + esc(st.error || "not a git repository") + "</div>");
  html += _gitSecHtml("repos", "Repositories", repos.length ? repos.length : "", _gitReposHtml());
  // The Compare section exists only while a comparison is loaded: its header names
  // the two tips, ESC/✕ clears it, a row opens that file's diff. Folding follows the
  // panel's one `sf_git_sec` state (open by default).
  const cmp = GIT_STATE.compare;
  if (cmp && cmp.ok) {
    const cmpLabel = cmp.refs
      ? (cmp.refs.length + " refs ↔ " + (cmp.base || ""))
      : ((cmp.a.branch || cmp.a.name) + " ↔ " + (cmp.b.branch || cmp.b.name));
    const cmpN = cmp.refs ? (cmp.pairs || []).length : (cmp.files || []).length;
    html += _gitSecHtml("compare", "Compare · " + cmpLabel, cmpN, _gitCompareHtml(cmp));
  }
  // The Review section: ONE more collapsible section (no takeover) — the RICH reader
  // (checklist, viewed marks, Orient plan, findings, instructions) is its body, so the
  // operator keeps the reader AND the other sections. The header count is the open
  // findings; the ✕ inside resets it. `reviewView` is legacy and no longer gates this.
  const rv = GIT_STATE.review;
  if (rv && rv.ok) {
    const vis = _gitVisibleFindings(rv);
    html += _gitSecHtml("review", "Review · " + vis.length + " finding" + (vis.length === 1 ? "" : "s"),
                        vis.length ? vis.length : "", _gitReviewViewHtml(rv));
  }
  // ONE graph per TICKED repository, each its own collapsible block (Trae's
  // multi-repo view). A single checkout keeps the plain list — no needless level.
  const graphBody = _gitGraphBody(graphGroups, multi);
  html += _gitSecHtml("graph", "Graph", multi ? "" : (graphGroups.length ? nCommits : ""), graphBody);
  // A commit click re-renders the whole panel: without this the scroll jumped
  // and the operator lost their place ("non si deve spostare la View").
  // The SCROLLER is not the panel — it is the rail (measured live: #rail is the
  // aside that actually scrolls, scrollTop 1400 -> 292 on a commit click). So the
  // anchor is the row that was visible BEFORE the repaint, at its own viewport
  // offset: the same row must end up at the same screen position.
  const _gitScroller = (() => {
    let e = p;
    while (e && e !== document.body) {
      const oy = getComputedStyle(e).overflowY;
      if (e.scrollHeight > e.clientHeight + 1 && /(auto|scroll)/.test(oy)) return e;
      e = e.parentElement;
    }
    return null;
  })();
  let _gitAnchorSha = GIT_STATE.sha || "", _gitAnchorTop = null;
  let _gitAnchorSec = null, _gitAnchorIdx = -1;
  const _gitScrollTop = _gitScroller ? _gitScroller.scrollTop : null;
  if (_gitScroller) {
    // Measure the anchor row BEFORE the repaint in every case — the selected
    // row included (2026-12-21, operator: a graph commit click *"si sposta
    // visuale sui changes"*). The old code measured a top only when NO commit
    // was selected, so the click case fell back to scrollIntoView on the
    // selected row and dragged every scrollable ancestor to the expanded
    // files block. No view-moving call remains here: when the anchor row is
    // not on screen, the raw scroll offset is restored instead.
    const _vr = _gitScroller.getBoundingClientRect();
    const _row = _gitAnchorSha
      ? p.querySelector('.gitgrow[data-sha="' + _gitAnchorSha + '"]')
      : Array.from(p.querySelectorAll(".gitgrow[data-sha]")).find(r => {
          const b = r.getBoundingClientRect();
          return b.bottom > _vr.top && b.top < _vr.bottom;
        });
    if (_row) {
      _gitAnchorSha = _row.dataset.sha;
      // A sha is NOT unique in the panel: the SAME commit is drawn TWICE, as a
      // to-sync row under Changes AND as its node in the Graph. So the anchor is
      // identified by its SECTION plus its ROW POSITION inside it (2026-12-28,
      // operator: re-clicking a commit to close its files — *"the view camera goes
      // nuts"*): resolving by sha alone AFTER the repaint could return the OTHER
      // copy, so the two measurements described different elements and the delta
      // slammed the scroller to the top. Sha stays as the guard.
      const _sec = typeof _row.closest === "function" ? _row.closest("[data-git-sec]") : null;
      _gitAnchorSec = _sec && typeof _sec.getAttribute === "function" ? _sec.getAttribute("data-git-sec") : null;
      _gitAnchorIdx = _sec && typeof _sec.querySelectorAll === "function" ? Array.from(_sec.querySelectorAll(".gitgrow[data-sha]")).indexOf(_row) : -1;
      _gitAnchorTop = _row.getBoundingClientRect().top;
    }
  }
  p.innerHTML = html;
  if (_gitScroller) {
    // Re-find the anchor in the SAME section at the SAME row index, sha as guard;
    // the panel-wide sha lookup remains only as the fallback for a changed list.
    const _sec2 = _gitAnchorSec
      ? Array.from(p.querySelectorAll("[data-git-sec]")).find(s => typeof s.getAttribute === "function" && s.getAttribute("data-git-sec") === _gitAnchorSec)
      : null;
    const _rows2 = _sec2 ? Array.from(_sec2.querySelectorAll(".gitgrow[data-sha]")) : [];
    const _hit = (_gitAnchorIdx >= 0 && _rows2[_gitAnchorIdx]
                  && _rows2[_gitAnchorIdx].dataset.sha === _gitAnchorSha)
      ? _rows2[_gitAnchorIdx]
      : (_gitAnchorSha ? p.querySelector('.gitgrow[data-sha="' + _gitAnchorSha + '"]') : null);
    if (_hit && _gitAnchorTop != null) {
      _gitScroller.scrollTop += _hit.getBoundingClientRect().top - _gitAnchorTop;
    } else if (_gitScrollTop != null) {
      _gitScroller.scrollTop = _gitScrollTop;
    }
  }
  // The AI review's instructions box lives across re-renders: restore its text and keep
  // `GIT_STATE.revInstr` in sync, so a background render never drops what was typed.
  // Enter re-runs the AI pass over the SAME repository the review belongs to.
  Array.from(p.querySelectorAll("[data-gitrev-instr]")).forEach(inp => {
    const _st = inp._scrollTop || 0, _ss = inp._selStart, _se = inp._selEnd;
    inp.value = GIT_STATE.revInstr || "";
    if (_st) inp.scrollTop = _st;
    try { if (_ss != null) inp.setSelectionRange(_ss, _se); } catch (_) {}
    inp.oninput = () => { GIT_STATE.revInstr = inp.value; inp._scrollTop = inp.scrollTop; inp._selStart = inp.selectionStart; inp._selEnd = inp.selectionEnd; _gitLiveSave(); };
    inp.onkeydown = ev => {
      if (ev.key === "Enter") { ev.preventDefault(); gitReviewAI(((GIT_STATE.review || {}).repo) || undefined); }
    };
  });
  // 2026-12-18: the Graph FILTER. The window is local, so filtering is a re-render; the
  // render the TYPING caused takes the caret back into the box (one-shot flag, consumed
  // here — a later re-render, e.g. a commit click, never steals focus). Esc clears it.
  const _gfWant = !!GIT_STATE.gfocus;
  GIT_STATE.gfocus = 0;
  Array.from(p.querySelectorAll("[data-git-filter]")).forEach((inp, i) => {
    inp.oninput = () => {
      GIT_STATE.gfilter = inp.value; GIT_STATE.gfocus = 1;
      try { clearTimeout(_gitFilterTimer); } catch (e) {}
      _gitFilterTimer = setTimeout(() => _gitRender(), 180);
    };
    inp.onkeydown = ev => {
      if (ev.key === "Escape") { ev.preventDefault(); GIT_STATE.gfilter = ""; _gitRender(); }
    };
    if (_gfWant && i === 0) {
      try { inp.focus(); } catch (e) {}
      const _n = String(GIT_STATE.gfilter || "").length;
      try { inp.setSelectionRange(_n, _n); } catch (e) {}
    }
  });
  // The comparison's message box: keep what is typed in `GIT_STATE.cmpInstr` (and
  // persisted) so a reload does not drop it either.
  Array.from(p.querySelectorAll(".gitcmp-instr")).forEach(ta => {
    ta.oninput = () => { GIT_STATE.cmpInstr = ta.value; _gitLiveSave(); };
    ta.onkeydown = ev => {
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); gitCompareAI(); }
    };
  });
  const scope = $("gitWinScope");
  if (scope) scope.textContent = st.root || "";
  // ONE textarea + ONE ✨ per repository; the draft is keyed by that checkout.
  Array.from(p.querySelectorAll("[data-git-msg]")).forEach(ta => {
    const repo = ta.dataset.gitMsg;
    ta.value = _gitDraft(repo);
    _growField(ta, 160);   // 2026-12-31: a RESTORED multi-line draft must not sit in a one-row box
    ta.oninput = () => {
      try { localStorage.setItem(_gitMsgKey(repo), ta.value); } catch (e) {}
      _growField(ta, 160);
    };
    ta.onkeydown = ev => {
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); gitCommit(repo); }
    };
  });
  // K-2: the ✨ on the commit message — the AI reads what that commit will contain
  // (surface `git.commit_message`) and drafts the message. Mounted on the FRESH
  // host each render, so a re-render never stacks two ✨s.
  Array.from(p.querySelectorAll(".gitspark")).forEach(host => {
    const grp = host.closest("[data-grp]");
    const repo = grp ? grp.dataset.grp : _gitRepo();
    mountSparkle(host, "git.commit_message", {
      field: () => Array.from(p.querySelectorAll("[data-git-msg]"))
        .find(t => t.dataset.gitMsg === repo) || null,
      context: () => ({ session: _gitSession(), repo: repo }),
      filledTitle: "optimize this commit message — same change, clearer and complete",
      title: "write the commit message from what this commit will contain",
    });
  });
  _gitWire(p);
  // The review is a normal section now: wire its reader buttons (viewed / excluded /
  // nav / Orient / Review in Repo) plus the shared summary actions — exactly what the
  // old takeover wired, so the section behaves identically without hiding anything.
  _gitWireReview(p);
}
/* 2026-12-02 (operator: "why the branch doesn't have different colours? depending
   on which branch maybe? high contrast colours"): a branch owns a colour, like
   GitLens' ref labels. The hue comes from the branch NAME, never from the graph
   column, so it is stable across renders and two branches never trade colours. The
   palette is the six dedicated `--br0..5` hues (2026-12-04: vivid, Trae-like) that
   every theme defines, so contrast holds in all nine themes. */
function _gitHue(name) {
  const s = String(name || "");
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
  return h % _GIT_COLORS;
}
/* The name a ref points at: `HEAD -> main` loses the decoration, and a remote twin
   (`origin/main`) hashes like its local branch, so the two chips share one colour. */
function _gitRefName(r) {
  return String(r || "").replace(/^HEAD -> /, "").replace(/^(?:origin|upstream)\//, "");
}
/* 2026-12-18 (operator: *"i don't see origins"*): the LABEL a ref SHOWS — only the
   `HEAD -> ` decoration is dropped, so a remote keeps its `origin/` prefix and a chip
   names the ref exactly as git does. The colour/identity rule stays `_gitRefName`
   (a remote twin paints like its local branch); ONLY the display keeps the prefix. */
function _gitRefLabel(r) {
  return String(r || "").replace(/^HEAD -> /, "");
}
/* A remote-TRACKING ref (`origin/x`, `upstream/x`) — never a tag, never HEAD. */
function _gitRefRemote(r) {
  const n = _gitRefLabel(r);
  return !/^tag: /.test(n) && /^(?:origin|upstream)\//.test(n);
}
/* Is this branch a REMOTE-ONLY one (a fetched tip no local branch carries)? `local`
   is the set of names a LOCAL branch carries (see `_gitLanes`). */
function _gitRefRemoteOnly(branch, local) {
  const nm = _gitRefName(branch);
  return !!(nm && !(local || {})[nm]);
}
/* The branch a `%D` ref list names — a tag (`tag: v1.0`) is not a branch. */
function _gitRefBranch(refs) {
  const names = (refs || []).map(_gitRefName).filter(n => n && !/^tag: /.test(n));
  return names[0] || "";
}
/* Lane layout for the history — the GitLens reading the operator asked for: one
   column per LIVE branch, the first parent keeps its column, an extra parent (a
   merge) opens a NEW column and the row draws the curve down to it. Every key is
   the SHORT sha on BOTH sides (`repogit.log` sends parents as 7 chars), so a linear
   history stays on ONE column and a merge opens exactly the columns it needs.
   `up`/`down` are the vertical segments that pass through the row (above / below
   the dot). `curves` connect the dot to extra parents; an already-live parent lane
   also continues below the row. */
function _gitLanes(commits, maxLanes) {
  const sk = p => String(p || "").slice(0, 7);
  // 2026-12-02 (operator: "also the color of the LINES shall be colored … fix that
  // panel"): a LANE is coloured by the branch it carries, not by its grid position.
  // The branch of every commit is known up front (`refOf`), so a column is born with
  // its colour instead of changing hue when its tip row is reached.
  const refOf = {};
  commits.forEach(c => {
    const b = _gitRefBranch(c.refs);
    if (b) refOf[sk(c.sha) || sk(c.short)] = b;
  });
  const lanes = [], names = [], hues = [], rems = [], rows = [];
  // 2026-12-18 (operator: *"i don't see origins"* — asking whether a fetched branch
  // deserves its OWN line): a remote TWIN is the same commit line, so it gets NO extra
  // lane; but a branch that exists ONLY as a remote tip must LOOK fetched. `localOf` is
  // every name a LOCAL branch carries in this window, so a lane born without one is a
  // remote-only lane and is drawn DASHED (`gl-remote`, see `_gitGraphRow`).
  const localOf = {};
  commits.forEach(c => (c.refs || []).forEach(r => {
    if (!_gitRefRemote(r) && !/^tag: /.test(String(r))) localOf[_gitRefName(r)] = 1;
  }));
  // 2026-12-07 (operator, live graph: *"rami spezzati e multicolore"*): a LANE keeps
  // ONE colour for its WHOLE life. `names[lane]` is retitled whenever a commit on the
  // column carries a ref — and a MERGED branch tip sitting ON the main line repainted
  // the main lane — while `_gitLaneHue` read that name PER ROW, so the SAME line
  // changed hue between two consecutive rows and looked broken/multicoloured. The hue
  // is now set ONCE, when the column is BORN (its tip), and never changes while the
  // column lives: `hues[lane]`. A brand-new column takes its tip branch's hue; an
  // anonymous one (a merge's extra parent) takes the first slot no LIVE lane owns.
  const freeHue = () => {
    const t = {};
    hues.forEach(h => { if (h != null) t[h] = 1; });
    for (let s = 0; s < _GIT_COLORS; s++) if (!t[s]) return s;
    return 0;
  };
  // 2026-12-07 (operator: *"di nuovo ha cambiato fisionomia … c'è un ordine nei
  // colori, vedi Trae … il ramo principale deve essere sempre blu e stare a
  // sinistra"*): the hue is no longer a NAME HASH (`_gitHue`, an arbitrary
  // scramble that made neighbouring branches land on similar or identical slots).
  // It is an ORDERED allocator: the PRIMARY branch — the checkout this graph
  // belongs to (`arguments[2]`, so the pinned `(commits, maxLanes)` signature is
  // preserved for callers/tests) — is ALWAYS slot 0, which is `--br0` (blue); every
  // other branch takes the next slot in the order it FIRST appears (top→bottom), so
  // the palette is deterministic and reads like Trae's (blue trunk, then green/
  // orange/purple…), never a lottery. Slot 0 is reserved for the primary, so an
  // anonymous merge lane never steals the trunk's blue.
  const prim = String((arguments.length > 2 ? arguments[2] : "") || "").replace(/^HEAD -> /, "");
  const order = {};
  let slotNext = 0;
  const hueFor = b => {
    const nm = _gitRefName(b);
    if (!nm) return null;
    if (order[nm] != null) return order[nm];
    if (prim && nm === prim) return (order[nm] = 0);
    const span = prim ? (_GIT_COLORS - 1) : _GIT_COLORS;   // reserve slot 0 for the trunk
    const base = prim ? 1 : 0;
    return (order[nm] = base + (slotNext++ % span));
  };
  const birthHue = b => {
    if (!b) return freeHue();
    const h = hueFor(b);
    return h == null ? freeHue() : h;
  };
  // A lane is a REMOTE-ONLY one when no local branch carries its name (`localOf`) —
  // the flag rides beside the hue, set at the same moments, and never changes.
  const remFlag = b => (_gitRefRemoteOnly(b, localOf) ? 1 : 0);
  let seen = 0;
  commits.forEach(c => {
    const k = sk(c.sha) || sk(c.short);
    let lane = lanes.indexOf(k);
    // `above`: the column ALREADY held this sha, so a line arrives from the row above
    // INTO this dot. It must be drawn or the commit's own lane has only the
    // mid→bottom segment and every ancestor line is cut in half above each dot
    // (operator 2026-11-29: "non c'è continuità nelle linee degli antenati, commit e
    // merge"). A brand-new column (a branch tip, row 0) has nothing above it.
    const above = lane >= 0;
    if (lane < 0) {
      lane = lanes.indexOf(null);
      if (lane < 0) lane = lanes.length;
    }
    // A brand-new column takes its OWN branch (if the commit names one); a live
    // column keeps the branch it already carries, so one line never changes colour.
    // 2026-12-02 (operator, live graph: *"i colori dei rami non sono uniformi, sul ramo
    // non partono dal pallino dello stesso colore"*): a commit that CARRIES a branch
    // retitles its column to that branch — not only when it opens a new one. Before
    // this, a branch whose tip landed in a column already named by another branch kept
    // the OLD name, so the line above the dot was drawn in the other branch's hue while
    // the dot itself took its own branch hue (`_gitGraphRow`'s `dotOwn`): the line and
    // its dot disagreed. One column, one name, one colour.
    if (refOf[k]) names[lane] = refOf[k];
    else if (!above) names[lane] = null;
    // A NEW column (a tip opening or reusing a freed slot) takes its colour NOW and
    // keeps it for its whole life; an interior commit NEVER repaints a live lane —
    // that repaint was exactly the flicker (col 0: 2 → 5 → 2).
    if (!above) { hues[lane] = birthHue(refOf[k]); rems[lane] = remFlag(refOf[k]); }
    // A branch that MERGED BACK here: its column still holds this sha. The line ends
    // at THIS dot (an incoming curve), and the column is freed below — otherwise the
    // line would continue under a commit it already reached (the old renderer did).
    // The NAME is kept: that curve is still the merged branch's line.
    // 2026-12-07 (operator, live graph: *"second error"*): the hue of that curve is
    // read from `hues[j]` BEFORE the column is freed, because the freed slot is reused
    // LOWER in the SAME row by a brand-new branch whose birth overwrites `hues[j]` — so
    // the converging line was repainted in the NEW branch's colour, right where it met
    // the trunk (measured live: col 1 was `gl-1` above the merge, `gl-3` at it/below).
    // `inHues` freezes the PRE-rebirth hue for this row.
    const incoming = [];
    const inHues = {};
    lanes.forEach((v, j) => {
      if (v === k && j !== lane) { incoming.push(j); inHues[j] = hues[j]; lanes[j] = null; }
    });
    const up = [];
    lanes.forEach((v, j) => { if (v && j !== lane) up.push(j); });
    // The commit's OWN lane also enters its dot from the row above (see `above`) —
    // the dot is drawn on top of it. Without it the lane was two disconnected halves.
    if (above) up.push(lane);
    const parents = (c.parents || []).map(sk);
    lanes[lane] = parents[0] || null;
    // A lane that ENDS keeps its name for this row: the segment above the last dot is
    // still that branch's line. The name is replaced only when the slot is reused.
    // TRAE anatomy (2026-12-02): a column is born with ONE branch and keeps that
    // colour down its whole length; an ancestor's ref must not rename a live line.
    if (parents[0] && !names[lane]) names[lane] = refOf[parents[0]] || null;
    const curves = [], continuingCurves = [];
    parents.slice(1).forEach(par => {
      let j = lanes.indexOf(par);
      if (j >= 0) {
        // This parent already has a lane above the merge. Keep its lower vertical
        // segment too, so the curve joins a continuous line instead of a dangling end.
        continuingCurves.push(j);
      } else {
        j = lanes.indexOf(null);
        if (j < 0) { j = lanes.length; lanes.push(par); names.push(refOf[par] || null); hues.push(birthHue(refOf[par])); rems.push(remFlag(refOf[par])); }
        else { lanes[j] = par; names[j] = refOf[par] || null; hues[j] = birthHue(refOf[par]); rems[j] = remFlag(refOf[par]); }
      }
      curves.push(j);
    });
    // Snapshot BEFORE the trailing empty columns are trimmed: this row's own lane may
    // be one of them, and its colour still has to be drawn.
    const snap = names.slice(), hsnap = hues.slice(), rsnap = rems.slice();
    while (lanes.length && lanes[lanes.length - 1] === null) { lanes.pop(); names.pop(); hues.pop(); rems.pop(); }
    const down = [];
    lanes.forEach((v, j) => {
      if (v && (curves.indexOf(j) < 0 || continuingCurves.indexOf(j) >= 0)) down.push(j);
    });
    seen = Math.max(seen, lane, ...up, ...down, ...curves, ...incoming);
    rows.push({ c: c, lane: lane, up: up, down: down,
                curves: curves, incoming: incoming, names: snap, hues: hsnap, rems: rsnap,
                inHues: Object.assign({}, inHues) });
  });
  // 2026-12-11 (operator: extra lanes overlapped the last column): the width is
  // the history's own need (`seen + 1`), never clamped — clamping stacked every
  // lane past the cap onto one x. `maxLanes` stays in the signature for callers.
  void maxLanes;
  return { rows: rows, width: Math.max(1, seen + 1) };
}
/* 2026-12-07 (operator: *"deve essere identico"* — his Longrun panel next to GitLens'
   Commit Graph): GitLens' row is TWO lines — an avatar (or, for a merge, a merge
   glyph) beside the subject, then chips · short sha · author · relative time. These
   three helpers are the missing pieces; the geometry stays the constant's job. */
function _gitAgo(iso) {
  const t = Date.parse(iso || "");
  if (!isFinite(t)) return "";
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 60) return "now";
  if (s < 3600) return Math.round(s / 60) + "m";
  if (s < 86400) return Math.round(s / 3600) + "h";
  if (s < 2592000) return Math.round(s / 86400) + "d";
  return Math.round(s / 2592000) + "mo";
}
function _gitMergeGlyph() {
  return '<span class="gitgav gitgavm" title="merge commit" aria-hidden="true">'
    + '<svg viewBox="0 0 16 16" width="12" height="12">'
    + '<circle cx="4" cy="12" r="2.3" fill="none" stroke="currentColor" stroke-width="1.4"/>'
    + '<circle cx="12" cy="4" r="2.3" fill="none" stroke="currentColor" stroke-width="1.4"/>'
    + '<path d="M5.7 10.3 10.3 5.7" stroke="currentColor" stroke-width="1.4" fill="none"/></svg></span>';
}
/* 2026-12-07 (operator: *"icona git author identica"* — GitLens shows a colourful
   identicon per author, Longrun a flat grey monogram): a deterministic 5×5
   identicon, the same fallback GitLens itself draws when no avatar is available.
   The colour and the symmetric grid come from the author string, so one author is
   always one icon — offline, no Gravatar round-trip, no email leaked to a CDN. */
function _gitHash(s) {
  let h = 2166136261;
  const t = String(s || "");
  for (let i = 0; i < t.length; i++) { h ^= t.charCodeAt(i); h = Math.imul(h, 16777619); }
  return h >>> 0;
}
function _gitIdenticon(name) {
  const h = _gitHash(String(name || "").trim() || "?");
  const hue = h % 360, sat = 45 + (h >> 3) % 20, cell = 3, size = 5;
  let cells = "";
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < 3; x++) {
      if ((h >> ((y * 3 + x) % 30)) & 1) {
        [x, size - 1 - x].forEach(cx => {
          cells += '<rect x="' + (cx * cell) + '" y="' + (y * cell) + '" width="' + cell + '" height="' + cell + '"/>';
        });
      }
    }
  }
  return '<span class="gitgav gitidicon" title="' + _attr(name || "") + '">'
    + '<svg viewBox="0 0 15 15" width="18" height="18">'
    + '<rect width="15" height="15" fill="hsl(' + hue + ',' + sat + '%,30%)"/>'
    + '<g fill="hsl(' + hue + ',' + (sat + 20) + '%,72%)">' + cells + "</g></svg></span>";
}
/* 2026-12-07 (operator: *"l'icona non è quella del mio profilo GitHub — ogni
   committer ha la sua"*): GitLens shows the REAL GitHub profile picture per author.
   The commit author name IS the GitHub login here (`jagones84`), so the browser loads
   `https://github.com/<login>.png`; it sits OVER the deterministic identicon, and on
   any failure (offline, unknown login) the img is removed and the identicon stays —
   never a broken image, never a blank avatar. `referrerpolicy=no-referrer` keeps the
   graph URL out of GitHub's logs. */
function _gitAvatar(name) {
  const login = String(name || "").trim();
  const fb = _gitIdenticon(name);
  if (!login) return fb;
  const src = "https://github.com/" + encodeURIComponent(login) + ".png?size=40";
  return fb.replace("</span>",
    '<img class="gitav-img" src="' + _attr(src) + '" alt="" loading="lazy"'
    + ' referrerpolicy="no-referrer" onerror="this.remove()"></span>');
}
/* WHO wrote a commit — the WORKER, not the human's git name (2026-12-09, operator:
   *"accanto a ogni cazzo di WIP o COMMIT … ci compare il codice dell'agente A1,A2..AN
   … voglio sapere quale agente longrun o che app esterna ha fatto il lavoro, esempio
   trae, vscode, claude code se lasciano traccia"*). The SERVER resolves it
   (`repogit._actor_of`, returned as `commit.actor`): an `Agent:`/`Generated-by:`/
   `Assisted-by:`/`Co-authored-by:` trailer first, else the identity table
   (`trae-solo-agent <solo-agent@trae.ai>` -> Trae). `kind` gives the colour, the
   tooltip says WHICH layer answered, and an `unknown` actor renders NOTHING — a row
   never claims a worker it cannot prove. */
const _ACTOR_KIND = {
  agent: "longrun agent", app: "external app", person: "person",
  harness: "the harness", unknown: "no trace",
};
function _gitActorChip(a) {
  if (!a || !a.label || (a.kind || "unknown") === "unknown") return "";
  // 2026-12-31 (operator: *"The commit code or the agent code? Agent code shall be
  // used, the brief A# code"*): the CHIP shows the agent code (`A36`); the SESSION it
  // came from stays reachable in the tooltip, so the provenance the short label drops
  // is not lost.
  const tip = "who: " + a.label + " — " + (_ACTOR_KIND[a.kind] || a.kind)
    + (a.session ? " · session " + a.session : "")
    + (a.trailer ? " · signed `" + a.trailer + "`" : "")
    + (a.source ? " · via " + a.source : "")
    + (a.github ? " · github.com/" + a.github : "");
  return '<span class="gitgactor gitgactor-' + esc(String(a.kind || "unknown"))
    + '" title="' + _attr(tip) + '" data-actor-kind="' + _attr(String(a.kind || "")) + '">'
    + esc(String(a.label)) + "</span>";
}
/* 2026-12-09 (operator: *"accanto a ogni cazzo di WIP o COMMIT … ci compare il codice
   dell'agente … è una trackhistory … un ciclo di vita da gestire che vive insieme agli
   agenti"*): the WIP card's OWN LIFE — who CREATED the branch, who WORKED in its
   worktree, who COMMITTED, and the merge that closed it. The SERVER builds it
   (`repogit.branch_lifecycle`, returned as `row.lifecycle`) from the durable records
   only, so the chip shows a fact and the tooltip opens the full timeline. A branch
   with no record contributes nothing — the chip is ABSENT, never an invented name. */
function _gitLifecycleChip(lc, hideWho) {
  lc = lc || {};
  const ev = lc.events || [];
  if (!lc.ok || !ev.length) return "";
  const created = ((lc.created || {}).actor || {});
  const worked = lc.worked || [];
  const n = lc.commits || 0;
  const who = created.label || (worked[0] && worked[0].label) || "";
  const state = lc.merged ? "merged"
    : (n ? (n + " commit" + (n === 1 ? "" : "s")) : "open");
  // 2026-12-26 (operator: the agent's alphanumeric code *"duplicated"* across the
  // card's chips): when the OWNER chip already names this same agent (the caller
  // passes `hideWho`, see `_gitLcWhoDup`), the chip prints the STATE only — the
  // name lives once, on the owner chip; the full timeline stays in the tooltip.
  const text = (!hideWho && who ? who + " · " : "") + state;
  const when = t => { try { return new Date(t * 1000).toLocaleDateString(); } catch (e) { return ""; } };
  const lines = ["lifecycle of " + (lc.branch || "")
    + "  (target " + (lc.target || "") + ")"];
  ev.forEach(e => {
    lines.push("  " + e.kind + (e.ts ? " [" + when(e.ts) + "]" : "")
      + " · " + (e.label || "—") + (e.detail ? " — " + e.detail : ""));
  });
  return '<span class="gitwc-life' + (lc.merged ? " merged" : " open")
    + '" title="' + _attr(lines.join("\n")) + '" data-life-branch="' + _attr(lc.branch || "") + '">'
    + esc(text) + "</span>";
}
/* 2026-12-26: does the WIP card's lifecycle `who` repeat the OWNER chip? The
   owner label reads `A1 · <session> · idle|working`; the lifecycle's creator
   label reads `architect (A1)` or a raw session hash (`f8e96452ec2f`) — the
   SAME agent under two spellings, printed twice on one card. The identity
   token (the `A<n>` code as a whole word, or the session hash's first 8
   chars) appearing in BOTH labels means the name is a duplicate. */
function _gitLcWhoDup(wc) {
  const owner = String((wc && wc.owner_label) || "");
  if (!owner) return false;
  const lc = (wc && wc.lifecycle) || {};
  const created = ((lc.created || {}).actor || {});
  const worked = lc.worked || [];
  const who = created.label || (worked[0] && worked[0].label) || "";
  if (!who) return false;
  const code = who.match(/\bA\d+\b/);
  if (code && new RegExp("\\b" + code[0] + "\\b").test(owner)) return true;
  const hex = who.match(/\b[0-9a-f]{8,}\b/);
  if (hex && owner.includes(hex[0].slice(0, 8))) return true;
  return false;
}
/* GitLens groups the graph by DAY with a sticky label ("Today", "Yesterday", the
   date). The header is its own row and must not cut the rails: it repaints the
   columns the NEXT row carries, top to bottom. */
function _gitDayLabel(iso) {
  const t = Date.parse(iso || "");
  if (!isFinite(t)) return "";
  const d = new Date(t), n = new Date();
  const same = (a, b) => a.getFullYear() === b.getFullYear()
    && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  if (same(d, n)) return "Today";
  if (same(d, new Date(n.getTime() - 86400000))) return "Yesterday";
  try { return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }); } catch (e) { return String(iso).slice(0, 10); }
}
/* 2026-12-07 (operator: his panel beside GitLens', *"differenze concettuali
   (gravissimo)"*): GitLens gives a BRANCH one colour for its WHOLE life — a lane
   is identified by the ref it carries, so `Experimental-Refactor` keeps the same
   hue whether git puts it in column 0 or column 3. Longrun coloured a lane by its
   COLUMN SLOT (`col(j) = j`), so the SAME branch changed hue the moment git reused
   another column for it. That is the conceptual difference. The hue now comes from
   the branch NAME (`_gitHue`, an FNV hash of the ref — stable across renders and
   sessions); a lane with NO ref (an anonymous merge lane) takes the first slot no
   NAMED lane of that row uses, so two lanes never share a hue. All three renderers
   (commit row, day header, WIP card) call THIS, otherwise the colour would jump at
   a header seam. */
function _gitLaneHue(row, j) {
  // 2026-12-07: a lane's hue is FROZEN at its birth (`row.hues`, set by `_gitLanes`),
  // so a line never changes colour mid-flight — that was the "rami spezzati e
  // multicolore" bug (a merged branch tip sitting on the main line repainted the main
  // lane, and the hue was re-derived from the name on every row). The name-based body
  // below is the defensive fallback for a row without `hues`; the three renderers
  // (commit row, day header, WIP card) all pass a `_gitLanes` row, so it is not used.
  const hs = (row && row.hues) || [];
  if (hs[j] != null) return hs[j];
  const names = (row && row.names) || [];
  const taken = {};
  names.forEach(n => { if (n) taken[_gitHue(n) % _GIT_COLORS] = 1; });
  // An ANONYMOUS lane (a merge lane that carries no ref yet) hands out the free
  // slots in COLUMN ORDER, walking the lanes to its LEFT first. Without that walk
  // every unnamed lane of the row took slot 0 — the first "free" slot from an
  // empty set — so two anonymous merge lanes drew in the SAME colour (the row
  // `gl-1` the lane test expects came out as `gl-0`). The walk makes the pick
  // distinct per row and stable for a given row.
  for (let k = 0; k < j; k++) {
    if (names[k]) continue;
    for (let s = 0; s < _GIT_COLORS; s++) if (!taken[s]) { taken[s] = 1; break; }
  }
  const own = names[j];
  if (own) return _gitHue(own) % _GIT_COLORS;
  for (let s = 0; s < _GIT_COLORS; s++) if (!taken[s]) return s;
  return Math.min(j, _GIT_COLORS - 1);
}
function _gitGraphDayRow(label, row, width) {
  const h = 22, col = j => _gitLaneHue(row, j);
  const cx = j => 8 + j * _GIT_LANE_W;
  const w = Math.max(26, Math.max(1, width) * _GIT_LANE_W + 8);
  // 2026-12-07 (operator: *"c'è una linea rosa senza senso"*): the header sits ABOVE
  // the next commit, so it repaints ONLY the lanes that exist at that row's TOP — its
  // `up`, its own `lane`, and the lines CONVERGING into it. `down`/`curves` are BORN
  // at the commit's DOT (below this header); painting them here drew a phantom lane
  // (a branch's colour appearing above the merge that creates it). `lane` is kept so
  // the commit's own column never breaks under the header.
  const seen = {};
  const lanes2 = (row.up || []).concat([row.lane], row.incoming || [])
    .filter(j => seen[j] ? false : (seen[j] = 1));
  // 2026-12-07: a converging lane (`row.incoming`) keeps the hue it had ABOVE this
  // header (`row.inHues`), the same rule as the commit row — otherwise the header
  // repainted it in the colour of the branch that reused its freed column.
  const sat = {};
  (row.incoming || []).forEach(j => { sat[j] = 1; });
  const hueOf = j => (sat[j] && row.inHues && row.inHues[j] != null) ? row.inHues[j] : col(j);
  let svg = '<svg class="gitg" width="' + w + '" height="' + h + '" viewBox="0 0 '
    + w + " " + h + '" preserveAspectRatio="none" aria-hidden="true">';
  lanes2.forEach(j => {
    svg += '<line class="gl gl-' + hueOf(j) + '" x1="' + cx(j) + '" y1="0" x2="' + cx(j) + '" y2="' + h + '"/>';
  });
  svg += "</svg>";
  return '<div class="gitgday" aria-hidden="true">' + svg
    + '<span class="gitgdayt">' + esc(label) + "</span></div>";
}
/* The Excel-style comment balloon: a tiny marker on a commit that carries an agent NOTE
   (`refs/notes/longrun`, delivered on the commit as `note`). Its text opens on hover in
   the SAME card the row already shows (`_gitTipShow`), and `title` is the fallback for a
   keyboard focus or any path where the card cannot open. No note → no marker. */
function _gitNoteMark(c) {
  const n = (c && c.note) || "";
  if (!n) return "";
  return '<span class="gitnote" title="' + _attr(n)
    + '" aria-label="' + _attr("note: " + n) + '">'
    + '<svg width="17" height="17" viewBox="0 0 16 16" aria-hidden="true">'
    + '<path d="M2 3h12v8H8l-3.5 3.2V11H2z"/></svg></span>';
}
function _gitGraphRow(row, width, repo) {
  const h = _GIT_ROW_H, mid = h / 2, cx = j => 8 + j * _GIT_LANE_W;
  const col = j => _gitLaneHue(row, j);
  // 2026-12-18: a REMOTE-ONLY lane is drawn DASHED — the branch exists only as a
  // fetched tip, so the dash says "not checked out here" without giving its twin a
  // second line (see `_gitLanes`' `rems`).
  const rem = j => !!((row.rems || [])[j]);
  // 2026-12-07 (operator, live graph: "sono colori troppo simili! se non uguali
  // proprio", then *"differenze concettuali (gravissimo)"*): a lane keeps ONE hue
  // for its whole length and takes it from the BRANCH it carries (`_gitLaneHue`),
  // never from the column index. With `col(j) = j` the same branch changed colour
  // when git reused a column, and two branches could share a hue.
  const laneCls = j => "gl-" + col(j) + (rem(j) ? " gl-remote" : "");
  // TRAE anatomy (2026-12-02, operator: "the branch colours are not uniform, on the
  // branch they do not start from a dot of the same colour"): the DOT always takes
  // the colour of the line it sits on. A dot coloured by its own ref while the lane
  // above it carried another branch's hue was exactly the mismatch reported. With a
  // column-coloured lane this is simply the column's slot.
  const dotCol = col(row.lane);
  const w = Math.max(26, Math.max(1, width) * _GIT_LANE_W + 8);
  // 2026-12-26 (operator, phone: *"show all data … may go newline if forced not
  // seeable in squeezed layout"*): a phone row's text now WRAPS and the row grows
  // past 44px (app.css, ≤640px), so the lane SVG carries a viewBox and the phone
  // stretches it to the row's full height — the SAME mechanism as the commit-files
  // gutter (`gitcflanes`). The geometry still cannot disagree with the drawing;
  // the lines just scale vertically. All three graph-row SVGs (day, commit, WIP)
  // carry it. On a desktop the row is exactly 44px and the scale stays 1.
  // 2026-12-26 (operator, same day: *"deformed shapes"*): the NODE is NOT in this
  // svg — the stretch scaled its r too, and a tall row wore a long oval instead
  // of a dot. The node rides a fixed-geometry layer of its own (`.gitgnode`,
  // built below) centred on the cell; only lines and curves stretch, and they
  // run INTO the centre, where the node paints over their ends.
  let svg = '<svg class="gitg" width="' + w + '" height="' + h + '" viewBox="0 0 '
    + w + " " + h + '" preserveAspectRatio="none" aria-hidden="true">';
  row.up.forEach(j => {
    svg += '<line class="gl ' + laneCls(j) + '" x1="' + cx(j) + '" y1="0" x2="' + cx(j) + '" y2="' + mid + '"/>';
  });
  row.down.forEach(j => {
    svg += '<line class="gl ' + laneCls(j) + '" x1="' + cx(j) + '" y1="' + mid + '" x2="' + cx(j) + '" y2="' + h + '"/>';
  });
  // The branch curves run INTO the node's centre; the node layer (painted over
  // this svg, built below) covers their ends — the join the old dot-edge stop
  // (`_GIT_DOT_JOIN`) faked in viewBox units, which drifted as soon as the
  // phone stretched this svg past 44px.
  row.curves.forEach(j => {
    const x1 = cx(row.lane), x2 = cx(j), startY = mid;
    const c1 = startY + (h - startY) / 2;
    svg += '<path class="gl ' + laneCls(j) + '" d="M' + x1 + " " + startY + " C" + x1 + " " + c1
      + " " + x2 + " " + c1 + " " + x2 + " " + h + '"/>';
  });
  // The hue is the one the lane carried ABOVE this row (`row.inHues`, frozen before
  // a same-row rebirth); reading the live `col(j)` repainted it in the NEW branch's
  // colour. It ends at the centre, under the node layer, like the outgoing curves.
  row.incoming.forEach(j => {
    const x1 = cx(j), x2 = cx(row.lane), endY = mid, c1 = endY / 2;
    const h = (row.inHues && row.inHues[j] != null) ? row.inHues[j] : col(j);
    svg += '<path class="gl gl-' + h + (rem(j) ? " gl-remote" : "") + '" d="M' + x1 + " 0 C" + x1 + " " + c1
      + " " + x2 + " " + c1 + " " + x2 + " " + endY + '"/>';
  });
  svg += "</svg>";
  const c = row.c;
  // 2026-12-07 (operator: the panel and GitLens "non mi sembrano uguali"): GitLens
  // draws a MERGE as a hollow RING and indents its message, a plain commit as a
  // solid dot. Same data, same dot slot — only the anatomy changes, so the lane
  // geometry above is untouched. A merge is `parents.length > 1`.
  const isMerge = (c.parents || []).length > 1;
  // The node layer: a FIXED-geometry svg of its own (no stretch viewBox),
  // centred on the cell — the dot/ring keeps its true shape at any row height
  // and paints over the curve ends that run into its centre. A merge is the
  // hollow RING, a plain commit the solid dot: the same classes the circle
  // carried when it lived in the stretched lane svg.
  const nodeDot = isMerge
    ? '<circle class="gdm gl-' + dotCol + ' gd-' + dotCol + '"'
      + ' cx="' + cx(row.lane) + '" cy="' + mid + '" r="' + _GIT_DOT_R + '"/>'
    : '<circle class="gd gd-' + dotCol + '"'
      + ' cx="' + cx(row.lane) + '" cy="' + mid + '" r="' + _GIT_DOT_R + '"/>';
  const cell = '<span class="gitgcell">' + svg
    + '<svg class="gitgnode" width="' + w + '" height="' + h + '" viewBox="0 0 '
    + w + " " + h + '" aria-hidden="true">' + nodeDot + "</svg></span>";
  // GitLens' HEAD badge: the commit the checkout is ON carries a grey `HEAD` chip
  // beside its refs (`%D` names it `HEAD -> branch`). Without it the row only said
  // the branch, never that this is where you are.
  const isHead = (c.refs || []).some(r => /^HEAD( ->|$)/.test(String(r)));
  const sel = GIT_STATE.sha === c.sha;
  const msel = _gitMselHas(c.sha);
  // 2026-12-07: the plain ref NAMES, computed once. The container tooltip must show
  // NAMES — before it joined the chip HTML, so hovering printed `<span class=…>` as
  // text (the operator's *"non si vede che cosa"*).
  // 2026-12-18 (operator, beside a GitLens row that showed `+1`: *"i don't see
  // origins"*): EVERY ref is named — the first `_GIT_REF_MAX` inline, the tail in ONE
  // `+N` chip (its tooltip lists them). A remote-tracking chip keeps its `origin/`
  // prefix and is drawn DASHED, so a fetched branch is told apart from a checked-out
  // one. The row stays SPANS ONLY (`role="button"` must hold no interactive child), so
  // the Hide lives in the hover CARD, which lists every ref and is already interactive.
  const refNames = (c.refs || []).map(_gitRefLabel);
  const refList = refNames.slice(0, _GIT_REF_MAX).map(name => {
    const tag = /^tag: /.test(name);
    // A branch label sits on ITS commit, so it takes the colour of that row's lane —
    // the same rule as the dot. A label in another hue next to its own line was the
    // second half of the "uniform" complaint (2026-12-02 and 2026-12-04).
    // 2026-12-05: a chip may now shrink on a phone, so the FULL ref must stay
    // reachable — the long-press tooltip is where the rest of the name lives.
    return '<span class="gitref' + (tag ? "" : " brc br-" + col(row.lane))
      + (_gitRefRemote(name) ? " gitref-remote" : "")
      + '" title="' + _attr(name) + '">' + esc(name) + "</span>";
  });
  // The refs past the inline cap collapse into ONE `+N` chip; its tooltip names them,
  // so a commit carrying a branch + its remote twin + tags hides nothing silently.
  // 2026-12-26 (operator, phone: *"show all data without loosing information"*): a
  // tooltip is not data on a phone — the tail refs are ALSO emitted as real spans
  // (`.gitref-tail`, hidden by the base CSS) and the ≤640px rules show them as
  // flowing text INSTEAD of the `+N` chip. One renderer; the viewport picks.
  const restRefs = refNames.slice(_GIT_REF_MAX);
  restRefs.forEach(name => {
    const tag = /^tag: /.test(name);
    refList.push('<span class="gitref gitref-tail' + (tag ? "" : " brc br-" + col(row.lane))
      + (_gitRefRemote(name) ? " gitref-remote" : "")
      + '" title="' + _attr(name) + '">' + esc(name) + "</span>");
  });
  if (restRefs.length) {
    refList.push('<span class="gitref gitref-more" title="' + _attr(restRefs.join(" · "))
      + '">+' + restRefs.length + "</span>");
  }
  // 2026-12-05 (operator, phone screenshot): two chips + a subject do not fit on
  // 390 px. The refs get ONE container so the phone can keep a single chip (the
  // subject stays readable) while the whole list stays in the container's tooltip.
  const refs = refList.length
    ? '<span class="gitgrefs" title="' + _attr(refNames.join(" · ")) + '">' + refList.join("") + "</span>"
    : "";
  return '<div class="gitgrow gitg2' + (sel ? " sel" : "") + (msel ? " msel" : "")
    + (isMerge ? " gitgmerge" : "") + (isHead ? " githeadrow" : "") + '" data-sha="'
    + _attr(c.sha) + '" data-repo="' + _attr(repo || _gitRepo()) + '" role="button" tabindex="0" aria-expanded="' + (sel ? "true" : "false")
    + '" aria-selected="' + (msel ? "true" : "false")
    + '" aria-label="' + _attr((c.subject || "") + " — " + (c.short || "") + (msel ? " · selected for review" : "")) + '">'
    + cell
    // GitLens' anatomy, two lines: [avatar | merge glyph] subject / chips · sha author time.
    + '<span class="gitgb">'
    + '<span class="gitgl1">'
    + (isMerge ? _gitMergeGlyph() : _gitAvatar(c.author))
    + '<span class="gitgsub">' + esc(c.subject || "") + "</span>"
    // 2026-12-08 (operator: *"i balloon piccoli che se passo sopra si apre la nota"*):
    // Excel's cell comment — a small balloon beside the row whose text opens on hover in
    // the row's own card (`_gitTipShow`). `title` is the fallback when no card opens.
    + _gitNoteMark(c) + "</span>"
    + '<span class="gitgl2">' + _gitActorChip(c.actor) + refs
    + (isHead ? '<span class="githead" title="HEAD — the commit this checkout is on">HEAD</span>' : "")
    + '<span class="u-f1"></span>'
    + '<span class="gitgmeta">' + esc(String(c.short || "").slice(0, 8))
    + '<span class="gitgau">' + esc(c.author || "") + "</span>"
    + '<span class="gitgtime" title="' + _attr(_gitAbs(c.date) || "") + '">' + esc(_gitAgo(c.date)) + "</span>"
    + "</span></span></span>"
    + (msel ? '<span class="gitgselmark" aria-hidden="true">✓</span>' : "")
    + "</div>";
}
/* The commits the remote does not have and the ones it has that we do not — the
   VS Code "incoming / outgoing" section. The count alone told the operator
   "5 to sync" and named none of them. Rows are `.gitgrow`, so the ONE commit
   handler opens the files of a commit from this list or from the graph. */
function _gitCommitRow(c, glyph, repo) {
  const subj = c.subject || "(no subject)";
  // 2026-12-18 (operator, phone screenshot: the TO SYNC list eats the panel):
  // a sync row is ONE compact line — subject truncated, sha kept right.
  return '<div class="gitrow gitgrow gitsync" data-sha="' + _attr(c.sha || c.short || "")
    + '" data-repo="' + _attr(repo || _gitRepo()) + '" role="button" tabindex="0" aria-label="'
    + _attr(subj + " — " + (c.author || "") + (c.date ? " · " + c.date : "")) + '">'
    + '<span class="gitchip git-sync-chip" aria-hidden="true">' + glyph + "</span>"
    + '<span class="gitname" title="' + _attr(subj) + '">' + esc(subj) + "</span>"
    + '<span class="u-f1"></span><span class="gitstat">' + esc(c.short || "") + "</span></div>";
}
function _gitToSyncHtml(st, repo) {
  const outg = st.outgoing || [], inc = st.incoming || [];
  const unpublished = !!(st.unpublished && !st.upstream);
  if (!outg.length && !inc.length && !unpublished) return "";
  const bits = [];
  if (outg.length) bits.push(outg.length + " outgoing");
  if (inc.length) bits.push(inc.length + " incoming");
  if (!bits.length) bits.push("not published");
  let html = '<div class="git-cap">to sync · ' + bits.join(" · ") + "</div>";
  html += outg.map(c => _gitCommitRow(c, "↑", repo)).join("");
  html += inc.map(c => _gitCommitRow(c, "↓", repo)).join("");
  if (!outg.length && !inc.length) {
    html += '<div class="remaining githint" title="' + _attr("this branch is not on the remote — Publish sends it and sets its upstream")
      + '">this branch is not on the remote — Publish sends it and sets its upstream</div>';
  }
  return html;
}
/* The files of the clicked commit, nested UNDER its graph row (Trae's rule: the
   commit opens its files, a file opens the diff panel). ONE block — the graph is
   its only mount. */
function _gitCommitFilesHtml(repo, row, width) {
  const sha = GIT_STATE.sha;
  if (!sha) return "";
  const files = GIT_STATE.files || [];
  // 2026-12-09 (operator: "the lines are discontinuous"): this block is inserted
  // BETWEEN the selected commit and the next graph row, and it carried no lane —
  // so opening a commit cut every line for the block's whole height. Paint the
  // lanes the row continues (down + curves) in a full-height gutter on the left;
  // the files then start where the commit's own text starts.
  let laneGut = "";
  if (row && width) {
    const w = Math.max(26, Math.max(1, width) * _GIT_LANE_W + 8);
    const h = _GIT_ROW_H;
    const cx = j => 8 + j * _GIT_LANE_W;
    const seen = {};
    const lanes2 = (row.down || []).concat(row.curves || []).filter(j => {
      if (seen[j]) return false;
      seen[j] = 1;
      return true;
    });
    let s = '<svg class="gitg gitcflanes" width="' + w + '" height="100%" viewBox="0 0 '
      + w + " " + h + '" preserveAspectRatio="none" aria-hidden="true">';
    lanes2.forEach(j => {
      s += '<line class="gl gl-' + _gitLaneHue(row, j) + '" x1="' + cx(j)
        + '" y1="0" x2="' + cx(j) + '" y2="' + h + '"/>';
    });
    laneGut = '<span class="gitcfgut">' + s + "</svg></span>";
  }
  // 2026-12-05 (operator: "I read 'c***' where is the commit date … how am I supposed
  // to know when a commit was made … clicking on the commit must show the date"):
  // clicking a commit opens THIS block, so this block is where the
  // when (and the who) belong — the hover card is a dwell on a mouse and a 220ms hold
  // on a finger, neither of which is a click. `bySha` is the server's own record.
  const rec = (GIT_STATE.bySha || {})[sha] || {};
  const whenAbs = _gitAbs(rec.date) || "";
  const whenRel = _gitRel(rec.date) || "";
  const cwhen = '<div class="git-cap gitcwhen">' + esc(String(rec.short || sha).slice(0, 7))
    + (whenAbs ? ' · committed ' + esc(whenAbs) : ' · the server reported no date for this commit')
    + (whenRel ? ' (' + esc(whenRel) + ')' : '')
    + (rec.author ? ' · ' + esc(rec.author) : '') + "</div>";
  let html = '<div class="gitcfiles' + (laneGut ? " gitcfiles-lanes" : "") + '">'
    + laneGut + '<div class="gitcfin">' + cwhen
    + '<div class="git-cap">files · ' + files.length + "</div>";
  html += files.length ? files.map(f => {
    const p2 = String(f.path || ""), i2 = p2.lastIndexOf("/");
    return '<div class="gitrow" data-repo="' + _attr(repo || _gitRepo()) + '">'
      + '<span class="gitname" data-git-cfile="' + _attr(p2)
      + '" data-sha="' + _attr(sha) + '" title="' + _attr(p2) + ' — show the diff in this commit">'
      + esc(i2 >= 0 ? p2.slice(i2 + 1) : p2) + "</span>"
      + (i2 >= 0 ? '<span class="gitdir">' + esc(p2.slice(0, i2)) + "</span>" : "")
      + '<span class="u-f1"></span><span class="gitstat"><span class="a">+' + (f.add || 0)
      + '</span> <span class="d">−' + (f.del || 0) + "</span></span></div>";
  }).join("") : '<div class="remaining">no file metadata for this commit</div>';
  return html + "</div></div>";
}
/* GitLens' "Working Changes" (WIP) node: a dotted circle above a worktree's tip
   commit, one per worktree (Multi-WIP). 2026-12-07 (operator: *"il ramo WIP è
   staccato … quello WIP dell'altro non può stare diretto ma di lato … linea continua"*,
   then *"la rosa deve stare a destra non lungo la linea rosa (il WIP) perché è un altro
   branch che sta sulla destra"*): three fixes. (1) The row paints the FULL set of lanes
   the tip row touches (up / own / down / curves / incoming) top-to-bottom, exactly like
   the day header — no lane breaks at the card. (2) The framed CARD wraps ONLY the text
   (`.gitwcbox`), leaving the lanes outside it on the left. (3) The dotted NODE is drawn
   to the RIGHT of its own branch line (offset `_GIT_NODE_OFF`) with a short horizontal
   connector, NOT centred on the line: the branch lane stays a clean continuous vertical,
   the node is a marker "a destra" of it — never threaded onto the line. */
/* 2026-12-09 (operator: *"what does it mean that shitty `main`, `external ·
   superpowers`? … is it trae (you)?"*): the two bare chips named nothing, so each
   owner label now carries a plain-words explanation in its tooltip — WHO the chip is
   and WHY, in the same vocabulary the server builder (`repogit._owner_label`) uses. */
const _GIT_OWNER_HINT = {
  "main checkout": "the primary worktree (repo root) — the trunk everyone merges into; "
    + "uncommitted files here are the OPERATOR's own, not an agent's",
  "trae · worktree": "an agent's isolation worktree created OUTSIDE the harness ledger "
    + "(a raw `git worktree add`, no `evo/base-*` tag) — the superpowers root the Trae "
    + "agent uses; no session is recorded for it",
  "unregistered worktree": "a linked worktree created outside the harness — no session "
    + "registered for it",
  "scratch (detached)": "a branchless (detached) worktree — a scratch/verification tree, "
    + "NOT a branch's WIP",
};
function _gitGraphWcRow(wc, tip, width) {
  const h = _GIT_ROW_H, mid = h / 2, OFF = 12;
  const cx = j => 8 + j * _GIT_LANE_W;
  const col = j => _gitLaneHue(tip, j);
  const laneX = cx(tip.lane), nodeX = laneX + OFF;
  const w = Math.max(26, Math.max(1, width) * _GIT_LANE_W + 8, nodeX + 8);
  const seen = {};
  const once = arr => arr.filter(j => {
    if (seen[j]) return false; seen[j] = 1; return true;
  });
  // 2026-12-07 (operator: *"c'è una linea rosa senza senso"*): a WIP row sits directly
  // ABOVE its tip, so it may paint ONLY the lanes that exist at the tip row's TOP —
  // its `up` lanes, its own `lane`, and any line CONVERGING into it (`incoming`). A
  // `down` or `curves` lane is BORN at the tip's own DOT (y=mid, one row BELOW this
  // card), so painting it here drew a phantom stub — a branch's colour appearing
  // above the merge that creates it. (`down` is always a subset of `full` for a tip,
  // so only the `curves` half was ever visible; both are dropped for honesty.)
  const full = once((tip.up || []).concat([tip.lane], tip.incoming || []));
  let svg = '<svg class="gitg" width="' + w + '" height="' + h + '" viewBox="0 0 '
    + w + " " + h + '" preserveAspectRatio="none" aria-hidden="true">';
  // 2026-12-08 (operator: the lanes around a WIP card turn MULTI-COLOURED): a
  // converging lane keeps the hue it had ABOVE the tip (`tip.inHues`), the same
  // rule the commit row and the day header already apply — `col(j)` re-read the
  // CURRENT column hue, and a freed column is re-born by a different branch
  // below the merge, so the card above repainted the converging line in the NEW
  // branch's colour right where it met the trunk.
  const sat = {};
  (tip.incoming || []).forEach(j => { sat[j] = 1; });
  const hueOf = j => (sat[j] && tip.inHues && tip.inHues[j] != null) ? tip.inHues[j] : col(j);
  full.forEach(j => {
    svg += '<line class="gl gl-' + hueOf(j) + '" x1="' + cx(j) + '" y1="0"'
      + ' x2="' + cx(j) + '" y2="' + h + '"/>';
  });
  // short connector from the branch line to the offset node ("a destra", not on it)
  svg += '<line class="gl gl-' + col(tip.lane) + '" x1="' + laneX + '" y1="' + mid
    + '" x2="' + nodeX + '" y2="' + mid + '"/>';
  svg += "</svg>";
  // The dotted node rides the same fixed-geometry layer as the commit node
  // (`.gitgnode`, centred on the cell): in THIS svg the stretch would oval it.
  // The connector above already runs to the node's centre (nodeX, mid), where
  // the node's opaque disc covers its end.
  const cell = '<span class="gitgcell">' + svg
    + '<svg class="gitgnode" width="' + w + '" height="' + h + '" viewBox="0 0 '
    + w + " " + h + '" aria-hidden="true"><circle class="gl gwc gl-' + col(tip.lane)
    + '" cx="' + nodeX + '" cy="' + mid + '" r="' + _GIT_DOT_R + '"/></svg></span>';
  const label = wc.branch || "detached";
  const n = wc.files || 0;
  const clean = !n;
  // GitLens calls the uncommitted node "WIP" and frames its label as a CARD. The
  // frame lives on `.gitwcbox` (the TEXT span), NOT the row, so the lanes stay
  // outside it on the left. The branch chip and the changed-file count ride inside
  // the box; a CLEAN worktree still shows its node as "no changes".
  const sub = clean ? "no changes" : (n + " changed");
  // 2026-12-08 (operator: *"agent unknown … totally broken everything in that chart —
  // can you do professionally"*): the SERVER builds the ONE owner chip the agent tools
  // also return (`owner_label`): `A82 · probe-ab · working|idle`, `main checkout`,
  // `trae · worktree` (an agent tree the registry never saw) or `scratch (detached)`.
  // No branch of this renderer may print `unknown`: a tree we cannot attribute SAYS
  // what it is (`_GIT_OWNER_HINT` spells it out on hover), plus where the answer came
  // from (`owner_source`) and the exact PATH.
  const ownerLab = String(wc.owner_label || "");
  let who = "";
  if (ownerLab) {
    const srcTxt = String(wc.owner_source || "");
    // 2026-12-09 (operator: *"nella codebase deve apparire il nome dell'agente, no
    // external superpowers"*): a worktree created OUTSIDE the harness ledger now gets
    // its owner RECOVERED from the durable turn records, so the chip names the agent
    // (`AX · telegram`, `A91 · 9afc469e`) instead of the path. The tooltip says where
    // the name came from and lists EVERY other session that worked there.
    const hint = _GIT_OWNER_HINT[ownerLab]
      || (srcTxt === "recovered"
        ? "owner RECOVERED from the durable turn records — the worktree was created "
          + "outside the harness ledger, so the agent is read from the event log and "
          + "the edit journal, not from a recorded row"
        : "");
    const tipTxt = "owner: " + ownerLab + (hint ? " — " + hint : "")
      + (srcTxt ? " [" + srcTxt + "]" : "")
      + (wc.session ? " · session " + wc.session : "")
      + (wc.owner_others ? "\nalso worked here: " + wc.owner_others : "")
      + (wc.path ? "\n" + wc.path : "");
    who = '<span class="gitwc-owner' + (wc.main ? " gitwc-owner-main" : "")
      + '" title="' + _attr(tipTxt) + '">'
      + (wc.owner === "session"
        ? '<span class="gitwc-dot' + (wc.alive === true ? " live" : "") + '" aria-hidden="true"></span>'
        : "")
      + esc(ownerLab) + "</span>";
  }
  // 2026-12-08 (operator: *"warning visibili nel source panel … così come i merging
  // errors/conflicts"*): a DIRTY tree with no live/known owner carries the SAME warning
  // the harness relays — marked ON the card, not only in a header.
  const warn = wc.warn
    ? '<span class="gitwc-warn" role="alert" title="' + _attr(wc.warn)
      + '" aria-label="' + _attr(wc.warn) + '">⚠</span>'
    : "";
  return '<div class="gitgrow gitwc' + (clean ? " gitwc-clean" : "") + '" data-git-wc="' + _attr(wc.path || "") + '"'
    + ' role="button" tabindex="0"'
    + ' aria-label="' + _attr("working changes (WIP) in " + label + " — " + sub + " — show the Changes") + '"'
    + ' title="' + _attr(label + " — " + sub + " (WIP — show the Changes)") + '">'
    + cell
    + '<span class="gitwcbox">'
    + '<span class="gitgsub gitwc-label">WIP</span>'
    + '<span class="gitgrefs"><span class="gitref brc br-' + col(tip.lane) + '" title="'
    + _attr(label) + '">' + esc(label) + "</span></span>"
    + '<span class="gitgmeta">' + sub + "</span>" + who
    + _gitLifecycleChip(wc.lifecycle, _gitLcWhoDup(wc)) + warn
    + "</span></div>";
}
function _gitGraphHtml(g) {
  g = g || {};
  const repo = g.path || _gitRepo();
  const allCommits = ((g.log || GIT_STATE.log || {}).commits) || [];
  // 2026-12-18: the graph draws the VISIBLE set — the refs the operator hid are
  // stripped and the filter narrows the rows BEFORE `_gitLanes`, so the lanes are
  // recomputed on exactly what is on screen and no line is left dangling.
  const commits = _gitGraphCommits(allCommits, repo);
  const hiddenN = _gitHidden(repo).length;
  // 2026-12-26 (panel contract): the graph says WHICH state it is in — a
  // load error is an error line (never a silent "no commits"), a stale or
  // partial payload is labelled over the last good graph.
  const _logState = g.log || GIT_STATE.log || {};
  if (_logState.error && !allCommits.length) {
    return _gitGraphBar(repo, hiddenN) + '<div class="remaining">'
      + "could not load the history: " + esc(String(_logState.error))
      + " — retrying automatically</div>";
  }
  const _stateLine = _logState.stale
    ? '<div class="remaining">showing the last computed graph (refresh pending'
      + (_logState.stale_reason ? ": " + esc(String(_logState.stale_reason)) : "") + ")</div>"
    : (_logState.partial
      ? '<div class="remaining">graph computed under time pressure — details refresh on the next pass</div>'
      : "");
  if (!commits.length) {
    return _gitGraphBar(repo, hiddenN) + '<div class="remaining">'
      + ((hiddenN || String(GIT_STATE.gfilter || "").trim())
        ? "every commit in this window is filtered out — clear the filter to see it again"
        : "no commits yet") + "</div>";
  }
  // The checkout this graph belongs to: its branch is the ORDERED palette's slot 0
  // (always blue) — `g.st.branch` is the current branch the worktree row reports.
  const primary = String((g.st && g.st.branch) || "").replace(/^HEAD -> /, "");
  const lanes = _gitLanes(commits, _GIT_MAX_LANES, primary);
  // The Working Changes rows anchor to their worktree's TIP commit (7-char sha, the
  // same key the lanes use): each is drawn right before that commit's row, so it
  // rides the tip's column like GitLens' dotted node. A dirty worktree whose tip is
  // NOT in this window (a selected worktree shows only its own HEAD history) still
  // gets its WIP card — at the TOP — so no dirty tree is ever invisible (operator:
  // *"alcuni WIP non si vedono proprio"*).
  // 2026-12-07 (operator: his panel beside GitLens', *"differenze concettuali
  // (gravissimo)"*): the WIP list answers for the whole REPOSITORY, but a graph
  // belongs to ONE row. Without a fence every graph drew the WIP card of every
  // worktree: measured 8 cards inside each of the 9 graphs (72 cards), and `Matrix`
  // showed 8 WIP rows over its 10 commits — a graph mostly made of somebody else's
  // working tree. GitLens anchors a WIP node to the lane it belongs to, so a card
  // is kept only when it IS this row: the main checkout owns `main`, a linked
  // worktree owns the path the server listed. A payload that does not tag its rows
  // keeps every card, so the fence degrades to the old behaviour, never hides work.
  const allWc = (((g.log || GIT_STATE.log) || {}).worktree_wip
    || ((g.log || GIT_STATE.log) || {}).workchanges) || [];
  const rowInfo = (GIT_STATE.repos || []).find(r => r.path === repo);
  const isMainGraph = !(rowInfo && rowInfo.worktree);
  const ownWc = allWc.filter(wc => {
    const p = String(wc.path || "");
    if (!p) return true;
    // 2026-12-07 (operator: coordination — *"i rami aperti in WIP con che agente li
    // sta facendo … info fondamentali"*): the MAIN graph is GitLens' "All" view, so it
    // shows EVERY worktree's WIP node, each anchored to its OWN branch tip (below) —
    // that is exactly the "what is open, on which branch, who is on it" map. A
    // WORKTREE graph is ONE branch's history, so it keeps only its own card (the other
    // trees' tips are outside its window and would otherwise stack at the top). Before
    // this, the main graph showed only the main checkout's WIP, so every agent's open
    // branch was invisible — the operator asked why sys-prompt-visible had no WIP.
    return isMainGraph ? true : p === repo;
  });
  const presentHeads = {};
  commits.forEach(c => { presentHeads[String(c.short || c.sha || "").slice(0, 7)] = 1; });
  const wcByHead = {}, wcLeft = [];
  ownWc.forEach(wc => {
    const k = String(wc.head || "").slice(0, 7);
    if (!k) return;
    if (presentHeads[k]) (wcByHead[k] = wcByHead[k] || []).push(wc);
    else wcLeft.push(wc);
  });
  // The selection toolbar (GitLens' Review Changes trigger): a sticky count, the
  // REVIEW action for the whole selection, copy, and clear. It rides above the graph
  // of the repository whose commits are selected, so it names what it acts on.
  // 2026-12-04 (operator: *"non vedo nessuna interfaccia … per fare review"*): with no
  // selection the whole review surface used to be INVISIBLE — a gesture nobody can see
  // is not a control. The same row is now always present: empty it TEACHES the gesture,
  // with a selection it is the toolbar.
  const nsel = _gitMsel().length;
  // 2026-12-11 (operator: the AI Review button always used the default reviewer —
  // there was no way to pick the model): a small selector rides next to it and opens
  // the CHAT model picker into its own host, so the same list/search/keyboard is
  // reused with no duplicate component. `GIT_STATE.revModel` holds the operator's
  // choice; while it is empty the request carries NO model, which is exactly the
  // routing default (requirement 3: no behaviour change unless picked).
  const revModel = GIT_STATE.revModel || "";
  const revAi = '<button class="ghost gita gitmsel-ai' + (GIT_STATE.revBusy ? " busy" : "")
    + '" data-git-review-ai="1" data-repo="' + _attr(repo) + '"'
    + ' aria-label="review the selected commits with the AI reviewer"'
    + ' title="AI Review — the cheap reviewer model reads the diff and reasons about '
    + 'logic bugs (one model call; the rule checks run first, free)">'
    + (GIT_STATE.revBusy ? '<span class="gitbusyring"></span>' : "✨") + " AI Review</button>"
    + '<span class="gitmsel-modelwrap">'
    + '<button class="ghost gita gitmsel-model" data-git-review-model="1" data-repo="' + _attr(repo) + '"'
    + ' aria-label="choose the model that runs the AI review" aria-haspopup="true"'
    + ' title="' + _attr(revModel ? ("AI review model: " + revModel + " — click to change")
                                   : "AI review model: routing default — click to choose another") + '">'
    + esc(revModel ? _modelShort(revModel) : "default") + '</button>'
    + '<span class="gitmsel-modelhost" id="gitRevModelHost" hidden></span></span>';
  const bar = nsel ? '<div class="gitmsel">'
    + '<span class="gitmsel-n">' + nsel + " commit" + (nsel > 1 ? "s" : "") + " selected</span>"
    + '<span class="u-f1"></span>'
    + '<button class="ghost gita gitmsel-rev" data-git-review="1" data-repo="' + _attr(repo)
    + '" aria-label="run the free rule checks on the selected commits"'
    + ' title="Review — free, offline rule checks: conflict markers, keys, credentials, '
    + 'debug code, TODOs, secret files, missing tests">Review</button>'
    + revAi
    + '<button class="ghost gita" data-git-msel-copy="1" aria-label="copy the selected commit ids" title="copy the selected commit ids">⧉</button>'
    + '<button class="ghost gita" data-git-msel-clear="1" aria-label="clear the selection" title="clear the selection (Esc)">✕</button>'
    + "</div>" : '<div class="gitmsel gitmsel-hint">'
    // 2026-12-05 (operator, phone screenshot: the hint was TWO lines of DESKTOP
    // vocabulary — `ctrl-click`, `shift-click` — in the prime vertical space of a
    // phone panel, teaching a gesture the device cannot perform). One sentence per
    // device, chosen by CSS: the pointer keeps the exact desktop keys, a finger gets
    // the tap it can actually do.
    + '<span class="remaining"><span class="hint-pointer">select commits to review — '
    + "ctrl-click one by one, shift-click for a range, then Review</span>"
    + '<span class="hint-touch">tap a commit to review it — tap several for a range</span>'
    + "</span></div>";
  // 2026-12-07 (operator: *"vedevo rami non mergiati … che fine hanno fatto?"*): the
  // honest answer to "where are the unmerged branches" — a count against the primary,
  // named in the tooltip. `0` (or no line) means everything in the window is merged into
  // the trunk, which is what a fast-forward integration leaves; it never silently hides
  // a branch that still carries work.
  const un = (g.log || GIT_STATE.log || {}).unmerged;
  const unNames = (un && un.branches) || [];
  const unBase = (un && un.base) || "HEAD";
  // 2026-12-08 (operator: *"possibile che tutti quei commit unmerged siano già nel
  // Experimental-Refactor? non ci credo"*): "unmerged" is ANCESTRY, so a branch whose
  // content a REBASE already landed reads "unmerged" forever with NOTHING to merge. The
  // server answers, per branch, `missing` = how many of its added lines the base does
  // NOT have; the line names the fully-applied ones, the tooltip carries each count, so
  // "superseded" and "real work" are never confused.
  const unSup = (un && un.present) || [];
  const unBy = {};
  ((un && un.detail) || []).forEach(d => { if (d && d.name) unBy[d.name] = d; });
  const unTip = unNames.map(nm => {
    const r = unBy[nm];
    let s = nm;
    if (r && r.missing != null) {
      s += (r.missing === 0 ? " (0 of " + r.added + " lines missing — fully applied)"
        : " (" + r.missing + " of " + r.added + " lines not in " + unBase + ")");
    }
    // 2026-12-08 (operator: *"perché non sono stati etichettati con NOTE?"*): the note
    // says WHY the branch stays unmerged — the reason travels with the count, one read.
    if (r && r.note) s += " — " + String(r.note).slice(0, 240);
    return s;
  }).join(", ");
  const unLine = unNames.length
    ? '<div class="git-unmerged" title="' + _attr("branches not reachable from " + unBase
        + ": " + unTip) + '">⬦ ' + unNames.length + " unmerged branch"
      + (unNames.length > 1 ? "es" : "") + " vs " + esc(unBase)
      + (unSup.length ? " · " + unSup.length + " superseded" : "")
      + ' <span class="git-unmerged-names">'
      + esc(unNames.slice(0, 4).join(" · ")) + "</span></div>"
    : "";
  // 2026-12-08 (operator: *"warning visibili nel source panel … così come i merging
  // errors/conflicts"*): a dirty worktree with NO live/known owner is a hazard the panel
  // must SAY, not one the operator discovers later. Same list the harness relays.
  const wipW = ((g.log || GIT_STATE.log || {}).wip_warnings) || [];
  const wipLine = wipW.length
    ? '<div class="git-wipwarn" role="alert" title="'
      + _attr(wipW.map(w => w.summary).join(" · ")) + '">⚠ ' + wipW.length
      + " worktree" + (wipW.length > 1 ? "s" : "") + " need attention"
      + ' <span class="git-unmerged-names">' + esc((wipW[0] || {}).summary || "")
      + "</span></div>"
    : "";
  let html = _gitGraphBar(repo, hiddenN) + _stateLine + bar + unLine + wipLine + '<div class="git-graph">';
  // WIP cards whose tip is outside this window: render them at the TOP on the first
  // row's column, so every dirty worktree is represented (never an invisible WIP).
  if (wcLeft.length && lanes.rows.length) {
    const topTip = { lane: lanes.rows[0].lane, up: [] };
    wcLeft.forEach(wc => { html += _gitGraphWcRow(wc, topTip, lanes.width); });
  }
  let day = "";
  lanes.rows.forEach((row, ri) => {
    const wcs = wcByHead[String(row.c.short || row.c.sha || "").slice(0, 7)] || [];
    // 2026-12-07 (operator: *"linea tagliata WIP blu … linea continua"*): a WIP card or
    // a day header sits ABOVE this commit but does not itself belong to the row grid, so
    // when the commit opens a NEW column (its own lane is not in `up`) the segment from
    // the row's TOP down to its dot was never drawn — a 22px gap right under the card or
    // the "TODAY" header. `headerAbove` lets us bridge it: the row repaints its own lane
    // from the top so the lane reaches the dot, never a broken line under a header.
    let headerAbove = false;
    // GitLens puts the Working Changes node ABOVE the first commit — it is the
    // uncommitted tip of the tree, so it precedes even the day grouping. A deeper
    // tip (revealed by paging) keeps its node directly above its own commit.
    if (ri === 0) { wcs.forEach(wc => { html += _gitGraphWcRow(wc, row, lanes.width); }); if (wcs.length) headerAbove = true; }
    const d = _gitDayLabel(row.c.date);
    if (d && d !== day) { day = d; html += _gitGraphDayRow(d, row, lanes.width); headerAbove = true; }
    if (ri !== 0) { wcs.forEach(wc => { html += _gitGraphWcRow(wc, row, lanes.width); }); if (wcs.length) headerAbove = true; }
    let paintRow = row;
    if (headerAbove && (row.up || []).indexOf(row.lane) < 0) {
      paintRow = Object.assign({}, row, { up: (row.up || []).concat([row.lane]) });
    }
    const h = _gitGraphRow(paintRow, lanes.width, repo);
    html += row.c.sha === GIT_STATE.sha
      ? h + _gitCommitFilesHtml(repo, row, lanes.width) : h;
  });
  // A commit clicked in the to-sync list (an outgoing/incoming row) is not in the
  // returned window: its files still open, at the end of the list — never nowhere.
  if (GIT_STATE.sha && GIT_STATE.shaRepo === repo
      && !commits.some(c => c.sha === GIT_STATE.sha)) {
    html += _gitCommitFilesHtml(repo);
  }
  // 2026-12-04 (operator: "what is this? … can it be collapsed?"): the tag list is
  // its own FOLDED disclosure. This checkout carries 48 self-evolution checkpoints
  // (`evo/base-*`, `evo/restore-*`, `evo/watchdog-failed-*`, made by core/evolution.py
  // — not releases), and the open list buried the history. Folding the list hides
  // noise; the count stays on the header, the state is remembered per repository.
  // 2026-12-07 (operator: *"tutti i comandi … e chissa che altre cose"*): the list is
  // now a CONTROL surface — create a tag (lightweight, or annotated with a message),
  // push one tag or every tag, delete a local tag (GitLens' Tags view). The section
  // always renders, even with no tags, so "Create tag…" is always reachable.
  const tags = (((g.tags || GIT_STATE.tags) || {}).tags) || [];
  // 2027-01-02 (operator screenshot: the tag subject wrapped one character per
  // line): a tag row is the GRAPH ROW's two-line twin — line 1 the chip BESIDE
  // the subject (which wraps in its own column, never in a sliver), line 2 the
  // target sha and the two actions.
  const tagRows = tags.map(t => '<div class="git-tag">'
    + '<div class="gitgl1">'
    + '<span class="gitref" title="' + _attr(t.name) + '">' + esc(t.name) + "</span>"
    + '<span class="gitgsub" title="' + _attr(t.subject || "") + '">' + esc(t.subject || "") + "</span>"
    + "</div>"
    + '<div class="gitgl2">'
    + '<span class="gitgmeta">' + esc(t.sha || "") + "</span>"
    + '<span class="u-f1"></span>'
    + '<span class="git-tag-acts">'
    + '<button class="ghost gita" data-git-tag-push="' + _attr(t.name) + '" data-repo="' + _attr(repo)
    + '" aria-label="' + _attr("push the tag " + t.name + " to the remote")
    + '" title="push this tag to origin">⇧</button>'
    + '<button class="ghost gita" data-git-tag-del="' + _attr(t.name) + '" data-repo="' + _attr(repo)
    + '" aria-label="' + _attr("delete the local tag " + t.name)
    + '" title="delete this local tag (never the remote one)">⊘</button>'
    + "</span></div></div>").join("");
  const tagBar = '<div class="git-tags-bar">'
    + '<button class="ghost gita" data-git-tag-new="1" data-repo="' + _attr(repo)
    + '" aria-label="create a tag" title="create a tag at HEAD — lightweight, or annotated with a message">'
    + _gitIcon("tag") + " Create tag…</button>"
    + (tags.length ? '<span class="u-f1"></span>'
      + '<button class="ghost gita" data-git-tag-pushall="1" data-repo="' + _attr(repo)
      + '" aria-label="push every tag to the remote" title="push every local tag to origin">⇧ push all</button>'
      : "")
    + "</div>";
  html += _gitDisclosure("tags|" + repo, "Tags", tags.length,
    tagBar + (tagRows || '<div class="remaining">no tags yet</div>'), true);
  // 2026-12-02 (operator: "why the history is limited to a maximum? … if the user
  // wants to load more"): a page is bounded, the HISTORY is not. `more` is the
  // server's exact answer, so the button appears only when older commits exist.
  const lg = (g.log || GIT_STATE.log) || {};
  if (lg.more) {
    html += '<button type="button" class="git-more" data-git-more="' + _attr(repo) + '"'
      + ' aria-label="load the next page of this repository\'s history"'
      + ' title="load the next page of this repository\'s history">load '
      + _GIT_PAGE + " more commits</button>";
  }
  return html + "</div>";
}
/* The commit HOVER CARD: the whole message (subject + body), its author, date,
   short sha and refs, in the panel's own tokens. A native `title` shows one plain
   line — the operator asked for the full text, "with nice graphics". ONE node,
   pointer-events:none, flipped when it would leave the viewport. */
let _gitTipTimer = null;       // dwell before showing on hover
let _gitTipHideTimer = null;   // grace before hiding once the pointer leaves
let _gitTipRow = null;         // the row the open card is anchored to
function _gitTipEl() {
  let t = $("gitTip");
  if (!t) {
    t = document.createElement("div");
    t.id = "gitTip"; t.className = "gittip"; t.hidden = true;
    t.setAttribute("role", "tooltip");
    // 2026-11-29 (operator): the card is INTERACTIVE. It stays open while the pointer or
    // the finger is on it, and its scroller never closes it (a long message used to be
    // clipped, and the card vanished the moment the pointer/finger moved onto it).
    t.addEventListener("mouseenter", () => clearTimeout(_gitTipHideTimer));
    t.addEventListener("mouseleave", _gitTipHideSoon);
    t.addEventListener("wheel", ev => ev.stopPropagation(), { passive: true });
    // 2026-12-12 (operator: "in mobile mode i cannot exit commit window"): the card
    // is opened by a LONG PRESS, which has no pointer to leave it — `mouseleave`
    // never fires on a finger, so the only exit used to be a tap that nothing
    // listened for. The ✕ in the head is the explicit exit; a tap anywhere outside
    // is the gesture exit; Escape is the keyboard exit.
    t.addEventListener("click", ev => {
      // 2026-12-18: a ref's "Hide" on the card is a control of ITS OWN — it must not be
      // read as the close, so it is handled first and the card goes with the ref.
      const hide = ev.target && ev.target.closest && ev.target.closest("[data-git-hide-ref]");
      if (hide) {
        ev.preventDefault(); ev.stopPropagation();
        _gitHideRef(hide.dataset.repo, hide.dataset.gitHideRef);
        _gitTipHide();
        return;
      }
      if (ev.target && ev.target.closest && ev.target.closest("[data-gittip-close]")) {
        ev.preventDefault(); ev.stopPropagation(); _gitTipHide();
      }
    });
    document.addEventListener("pointerdown", ev => {
      const tip = $("gitTip");
      if (!tip || tip.hidden || tip.contains(ev.target)) return;
      _gitTipHide();
    }, true);
    document.addEventListener("keydown", ev => {
      if (ev.key === "Escape") _gitTipHide();
    });
    document.body.appendChild(t);
  }
  return t;
}
function _gitTipHide() {
  if (_gitTipTimer) { clearTimeout(_gitTipTimer); _gitTipTimer = null; }
  if (_gitTipHideTimer) { clearTimeout(_gitTipHideTimer); _gitTipHideTimer = null; }
  _gitTipRow = null;
  const t = $("gitTip"); if (t) t.hidden = true;
}
/* The pointer leaving a ROW starts a short grace, so moving onto the card keeps it open. */
function _gitTipHideSoon() {
  if (_gitTipHideTimer) clearTimeout(_gitTipHideTimer);
  _gitTipHideTimer = setTimeout(_gitTipHide, 180);
}
/* Relative age ("5 minutes ago") from a git ISO date — Trae reads the commit card
   that way; the absolute date rides in parentheses beside it. */
function _gitRel(iso) {
  const t = Date.parse(iso || "");
  if (!isFinite(t)) return "";
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 45) return "just now";
  if (s < 3600) { const m = Math.round(s / 60); return m + (m === 1 ? " minute ago" : " minutes ago"); }
  if (s < 86400) { const h = Math.round(s / 3600); return h + (h === 1 ? " hour ago" : " hours ago"); }
  if (s < 2592000) { const d = Math.round(s / 86400); return d + (d === 1 ? " day ago" : " days ago"); }
  const mo = Math.round(s / 2592000); return mo + (mo === 1 ? " month ago" : " months ago");
}
/* The absolute stamp in Trae's shape: "November 28, 2026 at 8:27 PM". */
function _gitAbs(iso) {
  const t = Date.parse(iso || "");
  if (!isFinite(t)) return "";
  try {
    return new Date(t).toLocaleString(undefined,
      { month: "long", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" });
  } catch (e) { return String(iso).slice(0, 16).replace("T", " "); }
}
function _gitInitials(name) {
  const n = String(name || "").trim();
  if (!n) return "?";
  const parts = n.split(/[\s._-]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : n.slice(0, 2)).toUpperCase();
}
function _gitTipShow(ev, row) {
  const t = _gitTipEl();
  if (_gitTipHideTimer) { clearTimeout(_gitTipHideTimer); _gitTipHideTimer = null; }
  _gitTipRow = row || null;
  const sha = row.dataset.sha || "";
  const c = (GIT_STATE.bySha || {})[sha] || null;
  const subjEl = row.querySelector(".gitgsub");
  const subject = (c && c.subject) || (subjEl && subjEl.textContent) || sha;
  const body = (c && c.body) || "";
  // The agent NOTE on this commit (set by the server from `refs/notes/longrun`), shown
  // in the card — the Excel comment balloon the operator asked to open on hover.
  const note = (c && c.note) || "";
  const author = (c && c.author) || "";
  const iso = (c && c.date) || "";
  const short = (c && c.short) || (sha ? sha.slice(0, 7) : "");
  const rel = _gitRel(iso), abs = _gitAbs(iso);
  // 2026-12-18: the CARD is where a ref is HIDDEN (GitLens' "Hide"): the graph ROW is a
  // `role="button"` and must hold no interactive child (the a11y gate, `F1`), while this
  // card is already interactive, lists EVERY ref, and names the repo that owns the row.
  const cardRepo = (row.dataset && row.dataset.repo) || _gitRepo();
  const refs = ((c && c.refs) || [])
    .map(r => {
      const name = _gitRefLabel(r);
      // The card floats over ONE graph row: its branch label uses that row's lane hue
      // (the dot's `gd-N`), so card, label, dot and line stay one colour. Rows outside
      // the graph (incoming/outgoing) have no dot and fall back to the branch hue.
      const dot = row.querySelector && row.querySelector(".gd");
      const m = dot && /gd-(\d+)/.exec(dot.getAttribute("class") || "");
      const hue = m ? m[1] : _gitHue(_gitRefName(name));
      return '<span class="gitref' + (/^tag: /.test(name) ? ""
        : " brc br-" + hue) + (_gitRefRemote(name) ? " gitref-remote" : "")
        + '">' + esc(name)
        + '<button type="button" class="gittip-refhide" data-git-hide-ref="' + _attr(name)
        + '" data-repo="' + _attr(cardRepo) + '" aria-label="'
        + _attr("hide " + name + " from the graph") + '"'
        + ' title="hide this ref from the graph">Hide</button></span>';
    }).join("");
  const when = rel
    ? rel + (abs ? ' <span class="gittip-abs">(' + esc(abs) + ")</span>" : "")
    : esc(abs);
  const head = (author
      ? '<span class="gittip-av" aria-hidden="true">' + esc(_gitInitials(author)) + "</span>"
        + '<span class="gittip-author">' + esc(author) + "</span>"
      : "")
    + (when ? '<span class="gittip-when">' + when + "</span>" : "");
  t.innerHTML =
      '<div class="gittip-head">' + head
    + '<button type="button" class="gittip-x" data-gittip-close="1" aria-label="close the commit details" title="close">✕</button>'
    + "</div>"
    + '<div class="gittip-sub">' + esc(subject) + "</div>"
    + (body ? '<div class="gittip-body">' + esc(body) + "</div>" : "")
    + (note ? '<div class="gittip-note"><span class="gittip-note-h">note</span>'
        + esc(note) + "</div>" : "")
    + (refs ? '<div class="gittip-refs">' + refs + "</div>" : "")
    + (short ? '<div class="gittip-foot"><code>' + esc(short) + "</code></div>" : "");
  t.hidden = false;
  // Fit ALWAYS inside the viewport. The app runs its root in a CSS `zoom` (JAG-359):
  // `style.left/top` are LAYOUT px while clientX/Y + innerWidth/Height are VISUAL px,
  // so divide the viewport and the anchor by the zoom and clamp in layout px — the same
  // contract as `_placeMenu`. The old code mixed the two spaces, so at any zoom ≠ 1 the
  // card landed off-screen ("va sotto il fuori bordo della pagina e non si vede").
  const z = _uiZoom();
  const vw = window.innerWidth / z, vh = window.innerHeight / z;
  // 2026-12-12 (operator: "sometimes clicking the upper tabs pages doesnt change the
  // page in mobile"): the card is `position:fixed` at z60; a long message opened it at
  // y=12, i.e. OVER the 78px top bar, so every page tab was unreachable while it was
  // open. The card must never paint over the top bar — the tabs are the only way off
  // the page, and a card that hides them traps the operator (same root as the exit).
  const barEl = document.getElementById("topbar");
  const minTop = Math.max(8, Math.round((barEl ? barEl.getBoundingClientRect().bottom : 0) / z) + 8);
  t.style.maxWidth = Math.min(520, vw - 24) + "px";
  const bodyEl = t.querySelector(".gittip-body");
  let w = t.offsetWidth, h = t.offsetHeight;   // layout px, unaffected by CSS zoom
  const availH = Math.max(120, vh - minTop - 8);
  if (h > availH && bodyEl) {                  // a long body shrinks to what fits
    const cur = bodyEl.offsetHeight || 0;
    bodyEl.style.maxHeight = Math.max(48, cur - (h - availH)) + "px";
    w = t.offsetWidth; h = t.offsetHeight;
  }
  const cx = (ev.clientX || 0) / z, cy = (ev.clientY || 0) / z;
  let left = cx + 16, top = cy + 18;
  if (left + w > vw - 8) left = cx - w - 16;    // flip to the cursor's left
  if (top + h > vh - 8) top = cy - h - 18;      // flip above the cursor
  left = Math.max(8, Math.min(left, vw - w - 8));
  const maxTop = Math.max(minTop, vh - h - 8);
  top = Math.max(minTop, Math.min(top, maxTop));
  t.style.left = Math.round(left) + "px";
  t.style.top = Math.round(top) + "px";
}
function _gitWire(p) {
  // The hover card must not survive a re-render or a scroll of its list. Its OWN scroller
  // is the exception: scrolling a long message must never close the card (2026-11-29).
  if (!p._gitTipBound) {
    p._gitTipBound = true;
    p.addEventListener("scroll", _gitTipHide, true);
    window.addEventListener("scroll", ev => {
      const t = ev.target;
      if (t && t.closest && t.closest("#gitTip")) return;
      _gitTipHide();
    }, true);
    // A tap anywhere outside the card (or its row) closes it — the touch counterpart of
    // `mouseleave`, and the way back from the long-press card on a phone.
    document.addEventListener("pointerdown", ev => {
      const tip = $("gitTip");
      if (!_gitTipRow || !tip || tip.hidden) return;
      const t = ev.target;
      if (t && t.closest && (t.closest("#gitTip") || t.closest(".gitgrow"))) return;
      _gitTipHide();
    }, true);
  }
  // The section's open/closed state survives a re-render and a reload (one key).
  Array.from(p.querySelectorAll("details[data-git-sec]")).forEach(d => {
    d.addEventListener("toggle", () => {
      GIT_STATE.open[d.dataset.gitSec] = d.open;
      try { localStorage.setItem("sf_git_sec", JSON.stringify(GIT_STATE.open)); } catch (e) {}
    });
  });
  // Repository CHECKBOXES: tick several → their Changes groups render together.
  Array.from(p.querySelectorAll("[data-git-pick]")).forEach(cb => {
    cb.onchange = () => _gitToggleRepo(cb.dataset.gitPick, cb.checked);
  });
  // A repository row selects that checkout alone (and reloads every section).
  Array.from(p.querySelectorAll("[data-git-repo]")).forEach(row => {
    const go = () => _gitSetRepo(row.dataset.gitRepo);
    row.onclick = go;
    row.onkeydown = ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); go(); } };
  });
  // Every control acts on the repository it names (`data-repo`) — one handler
  // serves the single-repo panel and the multi-repository Changes groups.
  const wire = (sel, fn) => Array.from(p.querySelectorAll(sel)).forEach(b => {
    b.onclick = ev => { ev.stopPropagation(); fn(b.dataset.repo, b); };
  });
  wire("[data-git-reload]", () => loadGit());
  // The paused-operation ALERT's ONE exit (GitLens' "Resolve Conflicts" is the agent's
  // job; the pane offers the abort, exactly like a failed cherry-pick/revert).
  wire("[data-git-conflict-abort]", (repo, b) => _gitHistoryConflict(repo,
    ((_gitGroup(repo) || {}).hist || {}).summary));
  wire("[data-git-more]", repo => gitLoadMore(repo));
  // 2026-12-18: the Graph's view state — hide ONE ref (the `×` on a chip), hide every
  // remote-tracking ref, or bring them all back. ONE mechanism (`_gitHidden`), three doors.
  wire("[data-git-hide-ref]", (repo, b) => _gitHideRef(repo, b.dataset.gitHideRef));
  wire("[data-git-hide-remotes]", repo => _gitHideRemotes(repo));
  wire("[data-git-unhide]", repo => _gitUnhide(repo));
  // 2026-12-30: the wrap / one-line mode — the same wire(), so the state and the paint
  // have ONE owner and the toolbar never carries a second listener.
  wire("[data-git-oneline]", () => { _gitToggleOneLine(); _gitRender(); });
  wire("[data-git-sync]", repo => gitSyncChanges(repo));
  wire("[data-git-commit]", repo => gitCommit(repo));
  wire("[data-git-commitmenu]", (repo, b) => gitCommitMenu(b, repo));
  wire("[data-git-branch]", (repo, b) => gitBranchMenu(b, repo));
  wire("[data-git-fetch]", repo => gitSync("fetch", repo));
  wire("[data-git-pull]", repo => gitSync("pull", repo));
  wire("[data-git-push]", repo => gitSync("push", repo));
  wire("[data-git-amend]", repo => gitAmend(repo));
  // GitLens' "Open All Changes" — every changed file in one collapsible diff panel.
  wire("[data-git-openall]", repo => gitOpenAllChanges(repo));
  wire("[data-git-review-wip]", repo => gitReviewWorking(repo));
  wire("[data-git-menu]", (repo, b) => gitRepoMenu(b, repo));
  wire("[data-git-worktree-add]", repo => gitCreateWorktree(repo));
  // The "⋯" on a linked worktree row: fork its branch or remove the tree.
  wire("[data-git-worktree-menu]", (repo, b) => gitWorktreeMenu(b, repo, b.dataset.gitWorktreeMenu));
  // The Tags section's lifecycle: create / push one / push all / delete a tag.
  wire("[data-git-tag-new]", repo => gitCreateTag(repo));
  wire("[data-git-tag-pushall]", repo => gitPushTags(repo));
  wire("[data-git-tag-push]", (repo, b) => gitPushTags(repo, b.dataset.gitTagPush));
  wire("[data-git-tag-del]", (repo, b) => gitDeleteTag(repo, b.dataset.gitTagDel));
  // Commit selection + review (GitLens' Review Changes).
  wire("[data-git-review]", repo => gitReviewSelection(repo));
  // GitLens' "Review Diff" — the SAME selection, read by the LLM reviewer.
  wire("[data-git-review-ai]", repo => gitReviewAI(repo));
  // 2026-12-11: the model selector next to AI Review. It opens the SAME picker the
  // chat uses (`openModelMenu` from 14-models-approvals) into a local host, and the
  // picked ref is stored on GIT_STATE — it does NOT touch the chat's model. An empty
  // value means "routing default", which is what the request sends when untouched.
  wire("[data-git-review-model]", repo => _gitPickReviewModel(repo));
  const on = (sel, fn) => Array.from(p.querySelectorAll(sel)).forEach(b => {
    b.onclick = ev => { ev.stopPropagation(); fn(b); };
  });
  on("[data-git-msel-copy]", () => gitCopySelection());
  on("[data-git-msel-clear]", () => _gitMselClear());
  on("[data-git-review-clear]", () => {
    // The ✕ is the ONE deliberate close: drop the review (and its persisted copy).
    GIT_STATE.review = null; GIT_STATE.reviewView = false;
    GIT_STATE.plan = null; GIT_STATE.readPath = "";
    _gitLiveClear("review"); _gitRender();
  });
  on("[data-git-run-del]", b => { _gitRunDelete(b.dataset.gitRunDel); });
  on("[data-git-runs-clear-failed]", () => { _gitRunsClearFailed(); });
  // Re-run the AI review with the instructions box's text (GitLens' instructions box).
  on("[data-gitrev-run]", () => gitReviewAI(((GIT_STATE.review || {}).repo) || undefined));
  on("[data-git-review-reopen]", () => { GIT_STATE.rfHidden = {}; _gitRender(); });
  on("[data-git-review-copy]", () => {
    const rv = GIT_STATE.review;
    if (rv) { try { navigator.clipboard.writeText(_gitReviewBrief(rv, _gitVisibleFindings(rv))); toast("copied findings"); } catch (e) {} }
  });
  on("[data-git-review-save]", () => _gitReviewSave());
  on("[data-git-review-address]", () => {
    const rv = GIT_STATE.review;
    if (rv) _gitAddressFindings(rv, _gitVisibleFindings(rv));
  });
  const findOf = b => {
    // A finding lives in the REVIEW, or — for the reviewer's reading of a COMPARISON
    // — in `GIT_STATE.compare` (same anatomy, same actions).
    const rv = GIT_STATE.review
      || ((GIT_STATE.compare && GIT_STATE.compare.mode === "ai") ? GIT_STATE.compare : null);
    const id = b.dataset.gitRfCopy || b.dataset.gitRfAddress || b.dataset.gitRfDismiss || "";
    return { rv: rv, f: rv && (rv.findings || []).find(x => x.id === id) };
  };
  on("[data-git-rf-copy]", b => {
    const { rv, f } = findOf(b);
    if (rv && f) { try { navigator.clipboard.writeText(_gitReviewBrief(rv, [f])); toast("copied finding"); } catch (e) {} }
  });
  on("[data-git-rf-address]", b => {
    const { rv, f } = findOf(b);
    if (rv && f) _gitAddressFindings(rv, [f]);
  });
  on("[data-git-rf-dismiss]", b => {
    GIT_STATE.rfHidden = GIT_STATE.rfHidden || {};
    GIT_STATE.rfHidden[b.dataset.gitRfDismiss] = true;
    _gitRender();
  });
  // GitLens' compare pair: one click picks a checkout, the next compares the two
  // tips. The Compare rows then open ONE file's diff between the two commits.
  Array.from(p.querySelectorAll("[data-git-cmp]")).forEach(b => {
    b.onclick = ev => { ev.stopPropagation(); gitRepoCompareMenu(b, b.dataset.gitCmp); };
  });
  Array.from(p.querySelectorAll("[data-git-cmp-clear]")).forEach(b => {
    b.onclick = ev => { ev.stopPropagation(); GIT_STATE.compare = null; _gitLiveClear("compare"); _gitRender(); };
  });
  Array.from(p.querySelectorAll("[data-git-cdiff]")).forEach(row => {
    const cmp = GIT_STATE.compare || {};
    const open = () => {
      if (!cmp.ok) return;
      gitShowDiff(row.dataset.gitCdiff, false, undefined,
                  cmp.a.root, cmp.a.sha, cmp.b.sha);
    };
    row.onclick = open;
    row.onkeydown = ev => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(); }
    };
  });
  // The MULTI-ref pair rows: each opens its file's diff between THAT pair's commits
  // (the pair's two shas ride on the row), through the SAME diff window.
  Array.from(p.querySelectorAll("[data-git-cmp-pdiff]")).forEach(row => {
    const root = (GIT_STATE.compare || {}).repo;
    const open = () => gitShowDiff(row.dataset.gitCmpPdiff, false, undefined,
                                   root, row.dataset.a, row.dataset.b);
    row.onclick = open;
    row.onkeydown = ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(); } };
  });
  // The reviewer over the comparison (✨) — the operator's message refines it.
  on("[data-git-cmp-run]", () => gitCompareAI());
  Array.from(p.querySelectorAll(".gitrow[data-path]")).forEach(row => {
    const path = row.dataset.path, kind = row.dataset.kind, repo = row.dataset.repo;
    const open = () => gitShowDiff(path, kind === "staged", undefined, repo);
    const name = row.querySelector(".gitname"), stat = row.querySelector(".gitstat");
    if (name) name.onclick = open;
    if (stat) stat.onclick = open;
    const stg = row.querySelector("[data-git-stage]");
    if (stg) stg.onclick = () => gitStage([path], false, repo);
    const uns = row.querySelector("[data-git-unstage]");
    if (uns) uns.onclick = () => gitStage([path], true, repo);
    const dis = row.querySelector("[data-git-discard]");
    if (dis) dis.onclick = () => gitDiscard([path], repo);
  });
  // A Working Changes row (GitLens' dotted node) selects its checkout and opens
  // its Changes — the row is only the summary, the section holds the files.
  on("[data-git-wc]", b => {
    const path = b.dataset.gitWc || "";
    GIT_STATE.open["changes"] = true;
    try { localStorage.setItem("sf_git_sec", JSON.stringify(GIT_STATE.open)); } catch (e) {}
    if (path && path !== _gitRepo() && (GIT_STATE.repos || []).some(r => r.path === path)) {
      _gitSetRepo(path);   // reloads; the open section survives via `sf_git_sec`
      return;
    }
    _gitRender();
    const det = p.querySelector('details[data-git-sec="changes"]');
    if (det && det.scrollIntoView) det.scrollIntoView({ block: "nearest" });
  });
  // A commit row opens ITS files; a file row opens the diff of that commit.
  // `[data-sha]` excludes the Working Changes row — it has no commit to expand.
  Array.from(p.querySelectorAll(".gitgrow[data-sha]")).forEach(row => {
    const sha = row.dataset.sha, repo = row.dataset.repo || _gitRepo();
    // Hover: the full commit message after a short dwell (the native title is one
    // plain line). The pointer may move ONTO the card to scroll it — leaving the row
    // only schedules the hide (2026-11-29).
    row.addEventListener("mouseenter", ev => {
      if (_gitTipHideTimer) { clearTimeout(_gitTipHideTimer); _gitTipHideTimer = null; }
      if (_gitTipRow === row) return;
      clearTimeout(_gitTipTimer);
      _gitTipTimer = setTimeout(() => _gitTipShow(ev, row), 220);
    });
    row.addEventListener("mouseleave", () => { clearTimeout(_gitTipTimer); _gitTipHideSoon(); });
    // 2026-11-29 (operator: *"da mobile appena cerco di scrollare con le dita scompare"*).
    // A phone has no hover: a LONG PRESS opens the card, the finger can then move onto
    // it and scroll its body; a tap elsewhere closes it. The long press must not also
    // toggle the commit, hence the one-shot `tiplock`.
    let _touch = null;
    row.addEventListener("touchstart", ev => {
      const t0 = (ev.touches && ev.touches[0]) || null;
      if (!t0) return;
      _touch = { x: t0.clientX, y: t0.clientY };
      clearTimeout(_gitTipTimer);
      _gitTipTimer = setTimeout(() => {
        row.dataset.tiplock = "1";
        _gitTipShow({ clientX: _touch.x, clientY: _touch.y }, row);
      }, 420);
    }, { passive: true });
    row.addEventListener("touchmove", ev => {
      const t0 = (ev.touches && ev.touches[0]) || null;
      if (!_touch || !t0) return;
      if (Math.abs(t0.clientX - _touch.x) > 8 || Math.abs(t0.clientY - _touch.y) > 8) {
        clearTimeout(_gitTipTimer);
      }
    }, { passive: true });
    row.addEventListener("touchend", () => clearTimeout(_gitTipTimer), { passive: true });
    row.addEventListener("contextmenu", ev => { if (_gitTipRow === row) ev.preventDefault(); });
    const toggle = async () => {
      if (row.dataset.tiplock) { delete row.dataset.tiplock; return; }
      if (GIT_STATE.sha === sha) {
        GIT_STATE.sha = null; GIT_STATE.shaRepo = null; GIT_STATE.files = null; _gitRender(); return;
      }
      GIT_STATE.sha = sha;
      GIT_STATE.shaRepo = repo;
      GIT_STATE.files = [];
      const d = await api("GET", "/api/git/diff?"
        + _gitQFor(encodeURIComponent(_gitSession()), repo)
        + "&sha=" + encodeURIComponent(sha));
      GIT_STATE.files = (d && d.files) || [];
      _gitRender();
    };
    // 2026-12-04 (operator): ctrl/cmd-click toggles ONE commit in the selection,
    // shift-click selects the RANGE from the anchor to this row (the classic rule);
    // both leave the commit's files alone (that is the plain click's job). The plain
    // click also moves the anchor, so a following shift-click ranges from here.
    row.onclick = ev => {
      if (ev.shiftKey || ev.ctrlKey || ev.metaKey) { ev.preventDefault(); _gitSelClick(sha, repo, ev); return; }
      _gitSelClick(sha, repo, ev);
      toggle();
    };
    row.onkeydown = ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); toggle(); } };
    // Right-click: the selection menu (GitLens' row context menu). If this row is not
    // in the selection, it BECOMES the selection first, so the menu always acts on
    // something the operator can see.
    row.addEventListener("contextmenu", ev => {
      ev.preventDefault();
      ev.stopPropagation();
      const x = ev.clientX, y = ev.clientY;
      const _wasSel = _gitMselHas(sha);
      if (!_wasSel) { GIT_STATE.msel = [sha]; GIT_STATE.mAnchor = sha; }
      const n = _gitMsel().length;
      const short = String(sha).slice(0, 7);
      const g = _gitGroup(repo);
      const br = (g && g.st && g.st.branch) || (GIT_STATE.status || {}).branch || "HEAD";
      // GitLens' commit actions (2026-12-07, operator: *"tutti i comandi … e chissa che
      // altre cose"*): besides the SELECTION verbs, act on THIS commit — tag it, start a
      // branch at it, fork it, and the HISTORY actions (cherry-pick / revert / reset).
      // Every one reuses an existing backend (`/api/git/tag`, `/api/git/branch`, `/api/git/fork`,
      // `/api/git/cherry-pick`, `/api/git/revert`, `/api/git/reset`), never a second path.
      // The menu opens FIRST and the selection render is deferred past it: rendering
      // before opening destroyed the row and the menu never appeared ("right-click
      // does nothing on commits").
      const openMenu = () => _openCtx(x, y, "commit " + short, [
        { ic: "☑", label: "Review " + n + " commit" + (n > 1 ? "s" : ""), act: () => gitReviewSelection(repo) },
        { ic: "▤", label: "View findings", act: () => {
            GIT_STATE.open["review"] = true;
            try { localStorage.setItem("sf_git_sec", JSON.stringify(GIT_STATE.open)); } catch (e) {}
            _gitRender();
            const det = p.querySelector('details[data-git-sec="review"]');
            if (det && det.scrollIntoView) det.scrollIntoView({ block: "nearest" });
          } },
        { ic: "⧉", label: "Copy commit id" + (n > 1 ? "s" : ""), act: () => gitCopySelection() },
        { ic: "⊗", label: "Create a tag at " + short + "…", act: () => gitCreateTag(repo, sha) },
        { ic: "＋", label: "Create a branch at " + short + "…", act: () => gitCreateBranchAt(repo, sha) },
        { ic: "⑂", label: "Fork from " + short + "…", act: () => gitForkBranch(repo, sha) },
        { ic: "⇉", label: "Cherry-pick " + short + " onto " + br + "…", act: () => gitCherryPick(repo, sha) },
        { ic: "↩", label: "Revert " + short + "…", act: () => gitRevert(repo, sha) },
        { ic: "↺", label: "Reset " + br + " to " + short + "…", act: () => gitResetMenu(repo, sha, x, y) },
        { ic: "✕", label: "Clear selection", act: () => _gitMselClear() },
      ]);
      // The menu opens FIRST; the selection repaint is deferred past it. When the
      // row was already in the selection there is nothing to repaint, so no
      // re-render happens at all (a re-render on every right-click rebuilt the
      // whole panel under the open menu).
      if (!_wasSel) { setTimeout(() => { _gitRender(); openMenu(); }, 0); }
      else openMenu();
    });
  });
  Array.from(p.querySelectorAll("[data-git-cfile]")).forEach(el => {
    el.onclick = () => {
      const holder = el.closest("[data-repo]");
      gitShowDiff(el.dataset.gitCfile, false, el.dataset.sha,
                  holder ? holder.dataset.repo : _gitRepo());
    };
  });
}

/* The review view's OWN controls (2026-12-06). `_gitWire` above already serves the
   shared review actions (Review Diff, address/copy/save, dismiss/reopen and the
   per-finding buttons); this adds the session controls: exit/back, Orient,
   Review in Repo, viewed/excluded marks, per-commit "mark all", the reading
   controls, the plan dismissal and Copy Summary. */
function _gitWireReview(p) {
  const rv = GIT_STATE.review;
  if (!rv) return;
  const on = (sel, fn) => Array.from(p.querySelectorAll(sel)).forEach(b => {
    b.onclick = ev => { ev.preventDefault(); ev.stopPropagation(); fn(b); };
  });
  on("[data-git-review-orient]", () => gitReviewOrient(rv.repo || undefined));
  on("[data-git-review-repo]", () => gitReviewInRepo());
  on("[data-gitv-all]", () => {
    const c = _gitReviewCounts(rv);
    _gitReviewMarkAll(!(c.total && c.done === c.total));
  });
  on("[data-gitv-plan-dismiss]", () => { GIT_STATE.plan = null; _gitRender(); });
  on("[data-gitv-copy-summary]", () => {
    try { navigator.clipboard.writeText(_gitReviewSummary(rv)); toast("review summary copied"); }
    catch (e) { toast("could not copy the summary", "warn"); }
  });
  on("[data-gitv-exclude]", b => _gitReviewToggleExclude(b.dataset.gitvExclude));
  on("[data-gitv-group-view]", b => _gitReviewGroupToggle(b.dataset.gitvGroupView));
  on("[data-gitv-nav]", b => _gitReviewNav(b.dataset.gitvNav));
  // The checkbox is a control INSIDE the row: its click must not open the diff.
  Array.from(p.querySelectorAll("[data-gitv-view]")).forEach(cb => {
    cb.onclick = ev => ev.stopPropagation();
    cb.onchange = () => _gitReviewToggleView(cb.dataset.gitvView, cb.checked);
  });
  Array.from(p.querySelectorAll("[data-gitv-row]")).forEach(row => {
    const open = ev => {
      if (ev && ev.target && ev.target.closest
          && ev.target.closest("[data-gitv-view], [data-gitv-exclude]")) return;
      _gitReviewOpen(row.dataset.gitvPath, row.dataset.gitvSha);
    };
    row.onclick = open;
    row.onkeydown = ev => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(ev); }
    };
  });
  // The multi-line instructions box survives a re-render; Ctrl/⌘+Enter runs
  // Review Diff (plain Enter stays a newline — one message per line).
  Array.from(p.querySelectorAll("[data-gitrev-instr]")).forEach(inp => {
    inp.value = GIT_STATE.revInstr || "";
    inp.oninput = () => { GIT_STATE.revInstr = inp.value; };
    inp.onkeydown = ev => {
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) {
        ev.preventDefault(); gitReviewAI(rv.repo || undefined);
      }
    };
  });
}

/* ── writes ───────────────────────────────────────────────────────────────── */
/* The ONE input of a repository's commit box (one per group, keyed by repo). */
function _gitMsgInput(repo) {
  const p = _gitPanel();
  return Array.from(p.querySelectorAll("[data-git-msg]"))
    .find(t => t.dataset.gitMsg === repo) || null;
}
/* The control of one repository (`data-repo`), never "the first one on screen". */
function _gitBtn(sel, repo) {
  const p = _gitPanel(), want = repo || _gitRepo();
  return Array.from(p.querySelectorAll(sel)).find(b => b.dataset.repo === want) || null;
}
async function gitStage(paths, unstage, repo) {
  if (!paths || !paths.length) return;
  const r = await api("POST", "/api/git/stage",
    _gitBody({ paths: paths, unstage: !!unstage }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not stage"); return; }
  await loadGit();
}
async function gitDiscard(paths, repo) {
  if (!paths || !paths.length) return;
  const what = paths.length === 1 ? _short(paths[0]) : paths.length + " files";
  const ok = await confirmDelete("Discard " + what
    + "? The working-tree edits are lost; an untracked file is deleted.");
  if (!ok) return;
  const r = await api("POST", "/api/git/discard", _gitBody({ paths: paths }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not discard"); return; }
  await loadGit();
}
/* Commit is ONE act with one meaning: the index when it holds something, else the
   whole working tree (staged first). `opts.then` chains the split button's
   "Commit & Push" / "Commit & Sync" onto the same successful commit. */
async function gitCommit(repo, opts) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo);
  const st = (g && g.st) || GIT_STATE.status || {};
  const ta = _gitMsgInput(repo);
  const msg = ((ta && ta.value) || "").trim();
  if (!msg) { toast("write a commit message first"); if (ta) ta.focus(); return false; }
  const staged = (st.staged || []).length;
  const rest = [].concat(st.unstaged || [], st.untracked || []);
  if (!staged && !rest.length) { toast("nothing to commit"); return false; }
  if (!staged) {
    const s = await api("POST", "/api/git/stage",
      _gitBody({ paths: rest.map(r => r.path) }, repo));
    if (!s || s.error || s.ok === false) { toast((s && s.error) || "could not stage"); return false; }
  }
  const r = await api("POST", "/api/git/commit", _gitBody({ message: msg }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "commit failed"); return false; }
  try { localStorage.removeItem(_gitMsgKey(repo)); } catch (e) {}
  if (ta) ta.value = "";
  toast("committed " + (r.short || String(r.sha || "").slice(0, 7)));
  await loadGit();
  if (opts && typeof opts.then === "function") await opts.then();
  return true;
}
/* The split button's menu (Trae's own): commit, amend, commit & push, commit & sync. */
function gitCommitMenu(anchor, repo) {
  repo = repo || _gitRepo();
  const r = anchor.getBoundingClientRect();
  _openCtx(r.left, r.bottom + 4, "commit", [
    { ic: "✓", label: "Commit", act: () => gitCommit(repo) },
    { ic: "✎", label: "Commit (Amend)", act: () => gitAmend(repo) },
    { ic: "↑", label: "Commit & Push", act: () => gitCommit(repo, { then: () => gitSync("push", repo) }) },
    { ic: "↻", label: "Commit & Sync", act: () => gitCommit(repo, { then: () => gitSyncChanges(repo) }) },
  ]);
}
/* The group head's "…" — Trae's row carries bulk acts beside the verbs: stage or
   discard everything, copy the checkout path, reveal the folder in the editor. */
async function gitRepoMenu(anchor, repo) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo), st = (g && g.st) || {};
  const paths = [].concat(st.unstaged || [], st.untracked || []).map(r => r.path);
  // A cherry-pick / revert / rebase left MID-OPERATION (a conflict) must have an exit
  // in the open: `GET /api/git/history` says which one, so the abort is the FIRST item.
  let hist = null;
  try { hist = await api("GET", "/api/git/history?"
    + _gitQFor(encodeURIComponent(_gitSession()), repo)); } catch (e) { hist = null; }
  const items = [];
  if (hist && hist.op) {
    items.push({ ic: "⊗", label: "Abort the in-progress " + hist.op + "…",
      act: () => _gitHistoryConflict(repo, "the " + hist.op + " is still open") });
  }
  items.push(
    { ic: "＋", label: "Stage all changes", act: () => gitStage(paths, false, repo) },
    { ic: "↩", label: "Discard all changes", act: () => gitDiscard(paths, repo) },
    { ic: "⧉", label: "Copy repository path", act: () => copyRulesPath(repo) },
    { ic: "🗔", label: "Open the folder in the editor", act: () => openRulesDir(repo) },
    // 2026-12-07: GitLens' "Prune Worktrees" — drop the records of trees whose
    // folder is gone, so a branch they falsely hold becomes available again.
    { ic: "⌫", label: "Prune stale worktrees", act: () => gitPruneWorktrees(repo) },
  );
  const r = anchor.getBoundingClientRect();
  _openCtx(r.left, r.bottom + 4, "repository", items);
}
/* Sync Changes: the ONE primary act — fetch, fast-forward when behind, push what
   is ahead. A diverged branch stops it (never merged) and says so. The button
   pulses in place; the label never changes (no second control appears). */
async function gitSyncChanges(repo) {
  repo = repo || _gitRepo();
  const stat = $("gitStat"), btn = _gitBtn("[data-git-sync]", repo);
  if (stat) stat.textContent = "syncing…";
  if (btn) btn.classList.add("busy");
  let r = null;
  try { r = await api("POST", "/api/git/sync", _gitBody({}, repo)); }
  catch (e) { r = { error: String(e) }; }
  if (btn) btn.classList.remove("busy");
  if (!r || r.error || r.ok === false) {
    toast((r && r.diverged)
      ? "the branch diverged from its upstream — the panel will not merge; resolve it by hand"
      : ((r && r.error) || "sync failed"), "err");
  } else {
    const did = (r.steps || []).filter(s => s.ok).map(s => s.verb);
    toast(did.length ? "sync · " + did.join(" → ") : "already up to date");
  }
  await loadGit();
}
/* The three network verbs. `git fetch/pull/push` need a remote and can take a
   while, so the button is put busy and the panel's status line says which verb is
   in flight — the row never reflows (the label is unchanged). A diverged pull is
   reported as such: the panel never merges for the operator. */
async function gitSync(verb, repo) {
  repo = repo || _gitRepo();
  const stat = $("gitStat");
  const busy = verb === "push" ? "pushing…" : verb === "pull" ? "pulling…" : "fetching…";
  if (stat) stat.textContent = busy;
  let r = null;
  try { r = await api("POST", "/api/git/" + verb, _gitBody({}, repo)); }
  catch (e) { r = { error: String(e) }; }
  if (!r || r.error || r.ok === false) {
    toast((r && r.error) || (verb + " failed"), "err");
  } else {
    toast(verb + (r.published ? " · published " + (r.branch || "") : " ok"));
  }
  await loadGit();
}
/* Amend rewrites the last commit. A typed message replaces its message; an empty
   field keeps it (`--no-edit`). With nothing staged it only rewrites the message,
   so the operator is asked first — a silent history rewrite is never done. */
async function gitAmend(repo) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo);
  const st = (g && g.st) || GIT_STATE.status || {};
  const ta = _gitMsgInput(repo);
  const msg = ((ta && ta.value) || "").trim();
  if (!(st.staged || []).length
      && !(await confirmDelete("Nothing is staged — Amend will only rewrite the last "
        + "commit's message. Continue?"))) return;
  const body = _gitBody(msg ? { message: msg } : {}, repo);
  const r = await api("POST", "/api/git/amend", body);
  if (!r || r.error || r.ok === false) {
    toast((r && r.error) || "amend failed"); return;
  }
  if (msg) { try { localStorage.removeItem(_gitMsgKey(repo)); } catch (e) {} if (ta) ta.value = ""; }
  toast("amended " + (r.short || String(r.sha || "").slice(0, 7)));
  await loadGit();
}
/* Show a LINKED worktree as the selected repository — TRAE's "the whole panel
   follows that tree". The row must exist in the server's list first: a stale list
   (a worktree created seconds ago) is refreshed once, never silently dropped. */
async function _gitShowWorktree(path, branch) {
  const has = () => (GIT_STATE.repos || []).some(r => r && r.path === path);
  if (!has()) await loadGit();
  if (!has()) { toast("worktree " + _short(path) + " is not in the list"); return; }
  _gitSetRepo(path);
  toast("showing the worktree " + _short(path) + (branch ? " (" + branch + ")" : ""));
}
/* TRAE's Repositories → Worktrees → Create Worktree: one prompt for the branch
   (an existing one keeps its commits; a new name starts from HEAD), then the new
   tree appears as another repository and the panel selects it. The server picks
   the location and owns every refusal. */
async function gitCreateWorktree(repo) {
  repo = repo || _gitRepo();
  const name = await uiAsk({ title: "Create a worktree",
    placeholder: "branch for the new worktree",
    hint: "A separate folder on its own branch, shown as another repository. "
      + "An existing branch keeps its commits; a new name is created from HEAD." });
  const n = (name || "").trim();
  if (!n) return;
  const r = await api("POST", "/api/git/worktree", _gitBody({ branch: n }, repo));
  if (r && r.code === "worktree" && r.worktree) { await _gitShowWorktree(r.worktree, r.branch || n); return; }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not create the worktree"); return; }
  toast("created the worktree " + _short(r.worktree) + " (" + (r.branch || n) + ")");
  await _gitShowWorktree(r.worktree, r.branch || n);
}
async function _gitSwitch(name, create, repo) {
  const r = await api("POST", "/api/git/switch",
    _gitBody({ name: name, create: !!create }, repo));
  // 2026-12-03 (operator, TRAE as the reference): a branch a LINKED worktree holds
  // cannot be checked out here — git answers `fatal: '<b>' is already used by
  // worktree at '<path>'`. TRAE does not stop there: the selection follows that
  // worktree and the whole panel (Changes, Graph, history) shows IT. The server
  // answers `code:'worktree'` plus the path, so the choice is data, never a string
  // parse in the browser.
  if (r && r.code === "worktree" && r.worktree) {
    await _gitShowWorktree(r.worktree, r.branch || name);
    return;
  }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not switch branch"); return; }
  toast((create ? "created " : "switched to ") + name);
  await loadGit();
}
async function _gitNewBranch(repo) {
  const name = await uiAsk({ title: "New branch", placeholder: "feature/my-change",
    hint: "Created from the current HEAD; the panel never stashes your changes." });
  const n = (name || "").trim();
  if (n) await _gitSwitch(n, true, repo);
}
/* The branch PICKER (VS Code / GitLens anatomy): the branch control lists every
   local branch with its ahead/behind, marks the current one and offers "create". */
async function gitBranchMenu(anchor, repo) {
  repo = repo || _gitRepo();
  let d = null;
  try { d = await api("GET", "/api/git/branches?"
    + _gitQFor(encodeURIComponent(_gitSession()), repo)); }
  catch (e) { d = null; }
  if (!d || d.error || d.ok === false) { toast((d && d.error) || "could not read branches"); return; }
  const items = ((d.branches) || []).map(b => ({
    ic: b.current ? "●" : "○",
    label: b.name + (b.worktree ? "   ↗ worktree" : "") + ((b.ahead || b.behind)
      ? "   ↑" + (b.ahead || 0) + " ↓" + (b.behind || 0)
      : (b.upstream || b.worktree ? "" : "   (no upstream)")),
    // A branch a linked worktree holds is not a checkout target: git refuses it.
    // TRAE shows that worktree, so the row does the same — no failed attempt, no
    // "already in use" toast. `b.worktree` is the server's own git list.
    act: () => {
      if (b.current) return;
      if (b.worktree) { _gitShowWorktree(b.worktree, b.name); return; }
      _gitSwitch(b.name, false, repo);
    },
  }));
  items.push({ ic: "+", label: "Create a new branch…", act: () => _gitNewBranch(repo) });
  // 2026-12-07 (operator: *"tutti i comandi dai branch e worktree … eliminarli, fare
  // fork"*): the branch LIFECYCLE below the picker — GitLens' branch context menu,
  // reachable without a right-click. Rename/delete act on the CURRENT branch; delete
  // opens its own chooser (never the current branch, never one a worktree holds).
  items.push({ ic: "✎", label: "Rename the current branch…", act: () => gitRenameBranch(repo) });
  items.push({ ic: "⊘", label: "Delete a branch…", act: () => gitDeleteBranchMenu(anchor, repo) });
  items.push({ ic: "⑂", label: "Fork this branch into a worktree…", act: () => gitForkBranch(repo) });
  const r = anchor.getBoundingClientRect();
  const g = _gitGroup(repo);
  const brName = (g && g.st && g.st.branch) || (GIT_STATE.status || {}).branch || "HEAD";
  _openCtx(r.left, r.bottom + 4, "branch: " + brName, items);
}
/* ── branch / worktree LIFECYCLE (GitLens + TRAE: create, rename, delete, fork,
   remove, prune). ONE door per family — `/api/git/branch`, `/api/git/worktree`,
   `/api/git/fork` — and every write reloads the panel, so the Repositories list
   and the graph are never stale. A refusal git makes for safety (a branch in use,
   an unmerged delete, a dirty worktree) is a SECOND confirm, never a dead end. ── */
async function gitDeleteBranch(repo, name) {
  repo = repo || _gitRepo();
  let r = await api("POST", "/api/git/branch", _gitBody({ action: "delete", name: name }, repo));
  if (r && r.code === "worktree" && r.worktree) { await _gitShowWorktree(r.worktree, r.branch || name); return; }
  if (r && r.unmerged) {
    const ok = await uiConfirm("Delete " + name + "?",
      "It is not fully merged — deleting it DROPS its commits.", { okLabel: "delete anyway" });
    if (!ok) return;
    r = await api("POST", "/api/git/branch",
      _gitBody({ action: "delete", name: name, force: true }, repo));
  }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not delete the branch", "err"); return; }
  toast("deleted the branch " + name);
  await loadGit();
}
async function gitDeleteBranchMenu(anchor, repo) {
  repo = repo || _gitRepo();
  let d = null;
  try { d = await api("GET", "/api/git/branches?" + _gitQFor(encodeURIComponent(_gitSession()), repo)); }
  catch (e) { d = null; }
  const items = ((d && d.branches) || [])
    .filter(b => !b.current && !b.worktree)
    .map(b => ({ ic: "⊘", label: b.name + ((b.ahead || b.behind)
      ? "   ↑" + (b.ahead || 0) + " ↓" + (b.behind || 0) : ""),
      act: () => gitDeleteBranch(repo, b.name) }));
  if (!items.length) { toast("no branch to delete here — switch away or remove its worktree first"); return; }
  const r = anchor.getBoundingClientRect();
  _openCtx(r.left, r.bottom + 4, "delete a branch", items);
}
async function gitRenameBranch(repo) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo);
  const cur = (g && g.st && g.st.branch) || (GIT_STATE.status || {}).branch || "";
  if (!cur) { toast("no branch checked out here"); return; }
  const name = await uiAsk({ title: "Rename " + cur, placeholder: "new branch name",
    hint: "The branch is renamed in place — its commits and upstream are kept." });
  const n = (name || "").trim();
  if (!n || n === cur) return;
  const r = await api("POST", "/api/git/branch",
    _gitBody({ action: "rename", name: cur, new_name: n }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not rename the branch", "err"); return; }
  toast("renamed " + cur + " → " + n);
  await loadGit();
}
/* GitLens' "Create Branch…" on a commit: a new branch POINTING at `sha`, created
   WITHOUT switching to it (the ref is written, HEAD does not move), so a commit in
   the history can seed a branch you then open in a worktree. */
async function gitCreateBranchAt(repo, sha) {
  repo = repo || _gitRepo();
  const short = String(sha || "").slice(0, 7);
  const name = await uiAsk({ title: "New branch at " + short, placeholder: "feature/from-" + short,
    hint: "A new branch pointing at commit " + short + " — created without switching to it." });
  const n = (name || "").trim();
  if (!n) return;
  const r = await api("POST", "/api/git/branch", _gitBody({ action: "create", name: n, base: sha }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not create the branch", "err"); return; }
  toast("created the branch " + n + " at " + short);
  await loadGit();
}
/* Fork: a NEW branch off `base` (default the current branch) in a NEW worktree. */
async function gitForkBranch(repo, base) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo);
  const cur = base || (g && g.st && g.st.branch) || "HEAD";
  const name = await uiAsk({ title: "Fork " + cur, placeholder: "fork/" + cur,
    hint: "A new branch off " + cur + ", opened in its own worktree — an isolated copy "
      + "you can edit without touching the current tree." });
  const n = (name || "").trim() || ("fork/" + cur);
  const r = await api("POST", "/api/git/fork", _gitBody({ base: cur, branch: n }, repo));
  if (r && r.code === "worktree" && r.worktree) { await _gitShowWorktree(r.worktree, r.branch || n); return; }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not fork", "err"); return; }
  toast("forked " + cur + " → " + (r.branch || n));
  await _gitShowWorktree(r.worktree, r.branch || n);
}
/* ── history actions (GitLens' Cherry Pick / Revert / Reset). ONE door each
   (`/api/git/cherry-pick`, `/api/git/revert`, `/api/git/reset`) and every write reloads
   the panel. A conflict is DATA: the toast says so and offers the ABORT, so a conflicted
   pick is never a dead end. Reset asks the MODE (soft/mixed/hard) first, and a HARD reset
   is a red confirm — it discards the working tree. ── */
async function gitCherryPick(repo, sha) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo);
  const br = (g && g.st && g.st.branch) || "the current branch";
  const short = String(sha).slice(0, 7);
  const ok = await uiConfirm("Cherry-pick " + short + "?",
    "Its change is applied on top of " + br + " as a NEW commit. The original commit stays.",
    { okLabel: "cherry-pick" });
  if (!ok) return;
  const r = await api("POST", "/api/git/cherry-pick", _gitBody({ sha: sha }, repo));
  if (r && r.conflict) { await _gitHistoryConflict(repo, r.error); return; }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not cherry-pick", "err"); return; }
  toast("cherry-picked " + short + " onto " + br);
  await loadGit();
}
async function gitRevert(repo, sha) {
  repo = repo || _gitRepo();
  const short = String(sha).slice(0, 7);
  const ok = await uiConfirm("Revert " + short + "?",
    "A NEW commit is added that undoes " + short + " — history is not rewritten.",
    { okLabel: "revert", danger: true });
  if (!ok) return;
  const r = await api("POST", "/api/git/revert", _gitBody({ sha: sha }, repo));
  if (r && r.conflict) { await _gitHistoryConflict(repo, r.error); return; }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not revert", "err"); return; }
  toast("reverted " + short);
  await loadGit();
}
/* The reset MODE picker — GitLens' "Reset Current Branch to Here…" (Soft / Mixed / Hard). */
function gitResetMenu(repo, sha, x, y) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo);
  const br = (g && g.st && g.st.branch) || "HEAD";
  const short = String(sha).slice(0, 7);
  _openCtx(x, y + 4, "reset " + br + " to " + short, [
    { ic: "○", label: "Soft — keep every change staged", act: () => _gitReset(repo, sha, "soft") },
    { ic: "○", label: "Mixed — keep the changes, unstaged", act: () => _gitReset(repo, sha, "mixed") },
    { ic: "⊘", label: "Hard — DISCARD the working tree", act: () => _gitReset(repo, sha, "hard") },
  ]);
}
async function _gitReset(repo, sha, mode) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo);
  const br = (g && g.st && g.st.branch) || "HEAD";
  const short = String(sha).slice(0, 7);
  const danger = mode === "hard";
  const ok = await uiConfirm("Reset " + br + " to " + short + "?",
    danger ? "HARD reset: it MOVES the branch here and DISCARDS every uncommitted change."
           : "It MOVES the branch " + br + " to " + short + " (" + mode + ").",
    { okLabel: "reset " + mode, danger: danger });
  if (!ok) return;
  const body = { ref: sha, mode: mode };
  if (danger) body.force = true;
  const r = await api("POST", "/api/git/reset", _gitBody(body, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not reset", "err"); return; }
  toast("reset " + br + " to " + short + " (" + mode + ")");
  await loadGit();
}
/* A conflict left the tree mid-operation: say so and offer the ONE exit (abort). */
async function _gitHistoryConflict(repo, msg) {
  const ok = await uiConfirm("Conflicts — the tree is left mid-operation",
    (msg || "the operation hit conflicts") + "\n\nAbort it now, restoring the previous state?",
    { okLabel: "abort", danger: true });
  if (!ok) return;
  const r = await api("POST", "/api/git/history", _gitBody({}, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not abort", "err"); return; }
  toast("aborted — the tree is back where it was");
  await loadGit();
}
/* Remove a linked worktree: confirm, then a SECOND confirm only when git refused
   because the tree has uncommitted work (its own guard is the source of truth). */
async function gitRemoveWorktree(repo, path) {
  repo = repo || _gitRepo();
  const ok = await uiConfirm("Remove this worktree?",
    path + " — its folder is deleted. Committed work stays on its branch.",
    { okLabel: "remove" });
  if (!ok) return;
  let r = await api("POST", "/api/git/worktree", _gitBody({ action: "remove", path: path }, repo));
  if (r && r.locked) {
    toast("this worktree is LOCKED — unlock it before removing", "warn");
    return;
  }
  if (r && r.dirty) {
    const f = await uiConfirm("The worktree has uncommitted changes",
      "Removing it LOSES them.", { okLabel: "remove anyway" });
    if (!f) return;
    r = await api("POST", "/api/git/worktree",
      _gitBody({ action: "remove", path: path, force: true }, repo));
  }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not remove the worktree", "err"); return; }
  toast("removed the worktree " + _short(path));
  await loadGit();
}
async function gitPruneWorktrees(repo) {
  repo = repo || _gitRepo();
  const r = await api("POST", "/api/git/worktree", _gitBody({ action: "prune" }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not prune worktrees", "err"); return; }
  const n = (r.pruned || []).length;
  toast(n ? ("pruned " + n + " stale worktree record" + (n === 1 ? "" : "s"))
          : "no stale worktree record");
  await loadGit();
}
/* GitLens' "Lock Worktree" / "Unlock Worktree". A locked worktree is PROTECTED:
   `prune` and `remove` refuse it, so a stray cleanup cannot delete a tree the
   operator (or a long-running agent) is driving. The optional reason is stored by
   git and shown by `git worktree list`. */
async function gitLockWorktree(repo, path) {
  repo = repo || _gitRepo();
  const reason = await uiAsk({ title: "Lock this worktree", placeholder: "a reason (optional)",
    hint: "A locked worktree is protected — prune and remove refuse it, so a stray cleanup "
      + "cannot delete a tree you are driving. The reason is stored by git." });
  if (reason == null) return;
  const r = await api("POST", "/api/git/worktree",
    _gitBody({ action: "lock", path: path, reason: (reason || "").trim() }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not lock the worktree", "err"); return; }
  toast("locked " + _short(path));
  await loadGit();
}
async function gitUnlockWorktree(repo, path) {
  repo = repo || _gitRepo();
  const r = await api("POST", "/api/git/worktree", _gitBody({ action: "unlock", path: path }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not unlock the worktree", "err"); return; }
  toast("unlocked " + _short(path));
  await loadGit();
}
/* ── tag LIFECYCLE (GitLens' Tags view): create, push, delete. ONE door,
   `/api/git/tag`, and every write reloads the panel so the folded list is fresh.
   Creating a tag at HEAD asks a name, then an optional message (a message makes it
   ANNOTATED); a move of an existing tag is a SECOND confirm, never a dead end. ── */
async function gitCreateTag(repo, ref) {
  repo = repo || _gitRepo();
  const name = await uiAsk({ title: "New tag", placeholder: "v1.0.0",
    hint: "A tag marks " + (ref || "HEAD") + " — lightweight, or annotated if you add a message." });
  const n = (name || "").trim();
  if (!n) return;
  const msg = await uiAsk({ title: "Tag message", placeholder: "optional — makes it an annotated tag",
    hint: "Leave empty for a lightweight tag; a message makes an ANNOTATED tag (git tag -a)." });
  if (msg == null) return;   // the second step was cancelled
  const m = (msg || "").trim();
  const body = { action: "create", name: n, ref: ref || undefined, message: m || undefined };
  let r = await api("POST", "/api/git/tag", _gitBody(body, repo));
  if (r && r.exists) {
    const ok = await uiConfirm("Move the existing tag " + n + "?",
      "It already points at a released commit — moving it retargets the tag.",
      { okLabel: "move it", danger: true });
    if (!ok) return;
    r = await api("POST", "/api/git/tag", _gitBody(Object.assign({}, body, { force: true }), repo));
  }
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not create the tag", "err"); return; }
  toast("created " + (r.annotated ? "annotated " : "") + "tag " + n);
  await loadGit();
}
async function gitDeleteTag(repo, name) {
  repo = repo || _gitRepo();
  const ok = await uiConfirm("Delete the tag " + name + "?",
    "The LOCAL tag is removed; a pushed remote tag is untouched.",
    { okLabel: "delete", danger: true });
  if (!ok) return;
  const r = await api("POST", "/api/git/tag", _gitBody({ action: "delete", name: name }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not delete the tag", "err"); return; }
  toast("deleted the tag " + name);
  await loadGit();
}
async function gitPushTags(repo, name) {
  repo = repo || _gitRepo();
  const r = await api("POST", "/api/git/tag", _gitBody({ action: "push", name: name || undefined }, repo));
  if (!r || r.error || r.ok === false) { toast((r && r.error) || "could not push the tag(s)", "err"); return; }
  toast(name ? ("pushed the tag " + name) : "pushed every tag");
  await loadGit();
}
/* The "⋯" beside a LINKED worktree: lock/unlock, fork its branch or remove the tree.
   `repo` is the worktree's MAIN checkout (the server needs it to run `worktree …`),
   the tree itself rides in `wt`, and `locked` rides on the button (the server's own
   `worktree list` flag) so the menu offers Unlock exactly when the tree IS locked. */
function gitWorktreeMenu(anchor, repo, wt) {
  const r = anchor.getBoundingClientRect();
  const locked = !!(anchor.dataset && anchor.dataset.gitWorktreeLocked === "1");
  const items = [
    { ic: "⑂", label: "Fork this worktree's branch…", act: () => {
      const g = _gitGroup(repo);
      gitForkBranch(repo, (g && g.st && g.st.branch) || undefined);
    } },
  ];
  if (locked) {
    items.push({ ic: "⊙", label: "Unlock this worktree", act: () => gitUnlockWorktree(repo, wt || repo) });
  } else {
    items.push({ ic: "⊗", label: "Lock this worktree…", act: () => gitLockWorktree(repo, wt || repo) });
  }
  items.push({ ic: "⊘", label: "Remove this worktree…", act: () => gitRemoveWorktree(repo, wt || repo) });
  _openCtx(r.left, r.bottom + 4, "worktree: " + _short(wt || repo), items);
}
/* The SAME diff window, fed by /api/git/diff (a whole file's git change — the
   Source Control panel's reading). The journal's approve/reject pair is hidden:
   a git change is staged or discarded, not "approved" into a journal.
   `a`/`b` add the Compare reading: one file between two checkouts' tips. */
async function gitShowDiff(path, staged, sha, repo, a, b) {
  const q = "?" + _gitQFor(encodeURIComponent(_gitSession()), repo || _gitRepo())
    + "&path=" + encodeURIComponent(path)
    + (staged ? "&staged=1" : "") + (sha ? "&sha=" + encodeURIComponent(sha) : "")
    + (a && b ? "&a=" + encodeURIComponent(a) + "&b=" + encodeURIComponent(b) : "");
  const d = await api("GET", "/api/git/diff" + q);
  if (!d || d.error || d.ok === false) { toast((d && d.error) || "cannot read the diff"); return; }
  _openDiffView({
    title: path, mode: "git", add: d.add, del: d.del, rows: d.rows || [],
    sub: d.binary ? "binary file — no text diff"
      : d.truncated ? "file too large to render"
        : a && b ? "checkout A vs checkout B, tip to tip"
          : sha ? "commit " + String(sha).slice(0, 7) + " vs its first parent"
            : staged ? "index vs HEAD" : "working tree vs the index",
  });
}
/* GitLens' "Open All Changes" (2026-12-07, operator: *"un pulsante … che apre tutti i
   changes … nel diff panel … menu a tendina per collassare il file"*): every changed
   file of the working tree in ONE diff panel, each file its own collapsible section
   with its own +/− stats — so the operator expands only the file they read, no editor
   round-trip. A file whose diff fails still lists (0/0) so nothing silently vanishes. */
async function gitOpenAllChanges(repo) {
  repo = repo || _gitRepo();
  const g = _gitGroup(repo), st = (g && g.st) || GIT_STATE.status || {};
  const files = [].concat(st.unstaged || [], st.untracked || []);
  if (!files.length) { toast("no working changes to open"); return; }
  const sections = [];
  for (const f of files) {
    let d = null;
    try {
      d = await api("GET", "/api/git/diff?" + _gitQFor(encodeURIComponent(_gitSession()), repo)
        + "&path=" + encodeURIComponent(f.path));
    } catch (e) { d = null; }
    sections.push({ title: f.path, add: (d && d.add) || 0, del: (d && d.del) || 0,
                    rows: (d && d.rows) || [] });
  }
  const add = sections.reduce((n, s) => n + s.add, 0);
  const del = sections.reduce((n, s) => n + s.del, 0);
  _openDiffView({
    title: "All changes · " + files.length + " file" + (files.length === 1 ? "" : "s"),
    sub: "working tree vs the index — each file collapses on its own",
    add: add, del: del, sections: sections,
  });
}

// M3: module exports
export { _setDiffScope, _sessOfAgentLabel, _wireObjectContextMenu, _gitMergeRefresh, ART_THUMB_LIVE, _artObs, _artThumbLive, _artObserveThumbs, _artThumbFill, _artThumbHtml, _artThumbDrop, _artIfOpen, _editsBase, _diffPath, _short, _attr, _toolFilePath, _editLine, _editsDelta, editsChip, _settleEditChip, refreshEdits, loadEdits, _renderEditsList, _diffRowsHtml, _openDiffView, showDiff, _buildDiffMap, closeDiff, GIT_STATE, _GIT_ROW_H, _GIT_LANE_W, _GIT_SEL_MAX, _GIT_COLORS, _GIT_PAGE, _gitSession, _gitMsgKey, _gitDraft, _gitOpen, _gitPanel, _gitMount, gitExpand, _gitRepo, _gitRepoKey, _gitSelKey, _gitForget, _gitForgetSession, _gitInWs, _gitSel, _gitGroup, _gitSetSel, _gitSetRepo, _gitToggleRepo, _gitQFor, _gitCmpTarget, _gitCmpSame, _gitCmpLabel, gitPickCompare, gitPickBranchCompare, _gitQ, _gitMsel, _gitMselHas, _gitMselClear, _gitRowsOf, _gitSelClick, _gitReviewKey, _gitReviewRestore, _gitReviewPersist, _gitReviewItems, _gitReviewOrder, _gitReviewCounts, gitReviewSelection, gitReviewOrient, gitReviewInRepo, _gitReviewToggleView, _gitReviewToggleExclude, _gitReviewGroupToggle, _gitReviewMarkAll, _gitReviewOpen, _gitReviewNav, _gitReviewSummary, gitReviewAI, gitCopySelection, _gitReviewBrief, _gitReviewSave, _gitAddressFindings, _gitVisibleFindings, _gitFindingHtml, _gitReviewGroups, _gitReviewChecksHtml, _gitReviewFileRow, _gitReviewCommitHtml, _gitReviewPlanHtml, _gitReviewViewHtml, _gitBody, loadGit, gitLoadMore, _gitSecHtml, _gitChip, _gitIcon, _gitRow, _gitRepoAddHtml, _gitRepoCmpHtml, _gitCompareHtml, _gitRepoRowHtml, _gitReposHtml, _gitGroupHtml, _gitDisclosure, _gitFilesHtml, _gitRender, _gitHue, _gitRefName, _gitRefBranch, _gitLanes, _gitGraphRow, _gitCommitRow, _gitToSyncHtml, _gitCommitFilesHtml, _gitGraphHtml, _gitTipTimer, _gitTipHideTimer, _gitTipRow, _gitTipEl, _gitTipHide, _gitTipHideSoon, _gitRel, _gitAbs, _gitInitials, _gitTipShow, _gitWire, _gitWireReview, _gitMsgInput, _gitBtn, gitStage, gitDiscard, gitCommit, gitCommitMenu, gitRepoMenu, gitSyncChanges, gitSync, gitAmend, _gitShowWorktree, gitCreateWorktree, _gitSwitch, _gitNewBranch, gitBranchMenu, gitShowDiff, _setDiffPath, _setEditsBase};

// M3: registry for 01-core (leaf module)
Object.defineProperty(R, "_attr", { get: () => _attr });

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setDiffPath(v) { _diffPath = v; return v; }
function _setDiffScope(v) { _diffScopePending = v || ""; return v; }
function _setEditsBase(v) { _editsBase = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { closeDiff, gitExpand, loadEdits, loadGit });
