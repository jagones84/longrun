/* JAG-279: clipboard + toast. navigator.clipboard needs a SECURE context
   (https/localhost); on a plain-HTTP LAN origin we fall back to the legacy
   execCommand path so copy still works from the DGX UI. */

// M3: cross-module imports
import { $, TOKEN, iconHTML, sessionId, uiIcon } from './01-core.js';
import { authHeaders } from './03-pwa.js';
import { _setAttachmentBusy, addAttachment } from './05-transcript.js';
import { api } from './08-slash-send.js';
import { _modelVision, _visionModelHint, currentModel } from './14-models-approvals.js';
import { refreshSendBtn, runningSessions } from './15-feed.js';
import { _skillsStale, loadSkills, skillsAutocomplete } from './16-tools-panels.js';
import { _fmtSize, esc, kbLoadSessions } from './19-knowledge-docs.js';
import { _short } from './20-git.js';
import { _renderCmdChips } from './23-layout-boot.js';

function copyText(text) {
  const s = String(text == null ? "" : text);
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(s).then(() => true).catch(() => _copyFallback(s));
  }
  return Promise.resolve(_copyFallback(s));
}
function _copyFallback(s) {
  try {
    const ta = document.createElement("textarea");
    ta.value = s;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:-1000px;left:-1000px;opacity:0";
    document.body.appendChild(ta);
    ta.select(); ta.setSelectionRange(0, ta.value.length);
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (e) { return false; }
}
function toast(msg, kind) {
  let box = $("sfToast");
  if (!box) { box = document.createElement("div"); box.id = "sfToast"; document.body.appendChild(box); }
  const t = document.createElement("div");
  t.className = "sf-toast" + (kind ? " " + kind : "");
  t.setAttribute("role", "status");
  t.textContent = msg;
  box.appendChild(t);
  requestAnimationFrame(() => t.classList.add("show"));
  setTimeout(() => { t.classList.remove("show"); setTimeout(() => t.remove(), 240); }, 1900);
}

/* JAG-279: attach a REAL file via the native picker. The browser cannot reveal
   a client path, so we upload the bytes; the server stores them and returns a
   path the model can read. Works for a Windows client against a Linux server. */
async function _uploadFile(file, attachSession) {
  const qs = new URLSearchParams();
  qs.set("name", file.name || "upload.bin");
  if (attachSession) qs.set("session", attachSession);
  if (TOKEN) qs.set("token", TOKEN);
  try {
    return await fetch("/api/attach?" + qs.toString(), {
      method: "POST",
      headers: Object.assign({ "Content-Type": file.type || "application/octet-stream" }, authHeaders()),
      body: file,
    }).then(x => x.json());
  } catch (e) { return { ok: false, error: String(e) }; }
}
async function attachFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const attachSession = sessionId;
  if (!attachSession) {
    toast("Select or create a chat session before attaching documents.", "err");
    return;
  }
  _setAttachmentBusy(attachSession, 1);
  let okN = 0;
  try {
    for (const f of files) {
      const r = await _uploadFile(f, attachSession);
      if (r && r.ok) {
        const att = { kind: "path", label: r.name, value: "file: " + r.path,
                      visual: !!r.visual, indexRequired: !!r.indexable };
        okN++;
        if (r.visual) {
          // JAG-565: images travel as pixels on the turn, never through the KB.
          // Say so BEFORE sending if the pinned model cannot see them.
          const _vision = _modelVision(currentModel());
          const _alt = _visionModelHint();
          toast("🖼 " + r.name + " attached" +
                (_vision === false
                  ? " — this model cannot see images" + (_alt ? "; switch to " + _alt : "")
                  : " — the agent receives the pixels"),
                _vision === false ? "warn" : "ok");
        }
        if (r.indexable) {
          try {
            const ir = await api("POST", "/api/knowledge/auto-route",
                                 { ref: r.path, title: r.name, session: attachSession });
            if (ir && ir.ok) {
              att.ingested = true; att.chunks = ir.chunks || 0;
              att.duplicate = !!ir.duplicate;
              await kbLoadSessions();
              const vis = ir.recommend_visual
                ? " ⚠ little/no text — set image_caption_model to add a vision caption"
                : "";
              const where = ir.notebook_name
                ? " → '" + ir.notebook_name + "' (" + (ir.chunks || 0) + " chunks)"
                : "";
              const embWarn = ir.embed_error
                ? " ⚠ vector error: " + ir.embed_error
                : (ir.pending_embeddings ? " · " + ir.pending_embeddings + " vectors pending" : "");
              toast("📥 " + r.name + (ir.duplicate ? " already indexed" : " indexed") +
                    where + vis + embWarn,
                    (ir.recommend_visual || ir.embed_error || ir.pending_embeddings) ? "warn" : "ok");
            } else {
              att.ingestError = (ir && ir.error) || "knowledge indexing failed";
            }
          } catch (e) {
            att.ingestError = String(e);
          }
          if (att.ingestError)
            toast("📥 ingest failed for " + r.name + ": " + att.ingestError
                  + " — remove it before sending.", "err");
        }
        if (sessionId === attachSession) addAttachment(att);
        else toast(att.ingestError
          ? "Knowledge indexing failed for " + r.name + " in the original session: " + att.ingestError
          : "Uploaded " + r.name + " in the original session; switch back to use it.",
          att.ingestError ? "err" : "warn");
      } else toast("attach failed: " + ((r && r.error) || "?") + " (" + f.name + ")", "err");
    }
    if (okN) toast(okN + (okN > 1 ? " files attached" : " file attached"), "ok");
  } finally {
    _setAttachmentBusy(attachSession, -1);
  }
}

function togglePlus() {
  const m = $("plusMenu"); if (!m) return;
  if (!m.hidden) { m.hidden = true; return; }
  m.innerHTML =
    '<div class="mh">attach</div>' +
    '<div class="mi" data-a="files">📎 Attach files…<span class="k">upload</span></div>' +
    '<div class="mi" data-a="workspace">🗂 Workspace file…<span class="k">browse</span></div>' +
    '<div class="mi" data-a="text">📝 Paste text…<span class="k">text</span></div>' +
    '<div class="sep"></div>' +
    '<div class="mh">insert</div>' +
    '<div class="mi" data-a="commands">⌘ Commands<span class="k">/</span></div>' +
    '<div class="mi" data-a="plugins">' + uiIcon("box") + ' Plugins…<span class="k">/plugins</span></div>' +
    '<div class="mi" data-a="skills">' + uiIcon("puzzle") + ' Skills…<span class="k">/skills</span></div>';
  m.hidden = false;
  m.querySelectorAll(".mi").forEach(it => it.onclick =
    () => { _plusAction(it.dataset.a); m.hidden = true; });
}
function _plusAction(a) {
  const inp = $("inp");
  if (a === "files") {
    $("attachInput").click();
  } else if (a === "workspace") {
    openFsPicker("");
  } else if (a === "text") {
    openTextModal();
  } else if (a === "commands") {
    inp.value = (inp.value.replace(/\s*$/, " ") + "/").replace(/^\s+/, "");
    // JAG-513: the menu now reads the token at the CARET, so park it after the "/".
    try { inp.setSelectionRange(inp.value.length, inp.value.length); } catch (_) {}
    inp.focus(); inp.dispatchEvent(new Event("input"));
  } else if (a === "plugins") {
    openPluginMenu();
  } else if (a === "skills") {
    openSkillMenu();
  }
}
$("plusBtn").onclick = (e) => { e.stopPropagation(); togglePlus(); };
$("attachInput").onchange = () => { attachFiles($("attachInput").files); $("attachInput").value = ""; };
/* JAG-523: the busy-state sync touches `runningSessions` (via refreshSendBtn), which
   is declared later in this script — calling it here was a Temporal Dead Zone crash
   that aborted the whole script. It now runs from the init chain, after every
   declaration exists. */
document.addEventListener("click", (e) => {
  const m = $("plusMenu");
  if (m && !m.hidden && !(e.target.closest && e.target.closest("#plusMenu"))
      && !(e.target.closest && e.target.closest("#plusBtn"))) m.hidden = true;
});
/* JAG-284: composer "⋯" overflow menu — the secondary actions (editor, compact,
   new session) move behind one button so the toolbar stays a single tidy row. */
function SparkEditorToggle() {
  $("moreMenu").hidden = true;
  if (window.SparkEditor && window.SparkEditor.toggle) window.SparkEditor.toggle();
}
function toggleMore() {
  const m = $("moreMenu"), b = $("moreBtn"), open = m.hidden;
  m.hidden = !open;
  if (b) b.setAttribute("aria-expanded", String(open));
}
$("moreBtn").onclick = (e) => {
  e.stopPropagation();
  const mm = $("modelMenu"); if (mm) mm.hidden = true;
  toggleMore();
};
$("moreMenu").addEventListener("click", () => { $("moreMenu").hidden = true; $("moreBtn").setAttribute("aria-expanded", "false"); });
document.addEventListener("click", (e) => {
  const m = $("moreMenu");
  if (m && !m.hidden && !(e.target.closest && e.target.closest("#moreMenu"))
      && !(e.target.closest && e.target.closest("#moreBtn"))) {
    m.hidden = true; $("moreBtn").setAttribute("aria-expanded", "false");
  }
});

/* JAG-279: generic searchable picker modal (workspace files, skills). */
let _pickHits = [], _pickHi = -1, _pickOnPick = null;
let _pickBase = [], _pickRemote = null, _pickTimer = null, _pickSeq = 0;
/* 2decf525fbe8: set only by the workspace FILE picker — it owns the ＋ control and the
   folder the new one is created in. Every other picker (skills, …) leaves it off. */
let _pickFs = false, _pickDir = "";
function openPick(title, hint, items, onPick, remote) {
  _pickHits = items || []; _pickBase = _pickHits.slice();
  _pickHi = _pickHits.length ? 0 : -1; _pickOnPick = onPick || null;
  _pickRemote = remote || null; _pickSeq++;
  $("pickTitle").textContent = title;
  $("pickHint").textContent = hint || "";
  $("pickQuery").value = "";
  $("pickNewDir").hidden = !_pickFs;
  $("pickNewForm").hidden = true; $("pickNewName").value = "";
  $("pickBackdrop").hidden = false; $("pickModal").hidden = false;
  _renderPick(_pickHits);
  setTimeout(() => $("pickQuery").focus(), 0);
}
function closePick() { $("pickBackdrop").hidden = true; $("pickModal").hidden = true; $("pickNewForm").hidden = true; $("pickNewName").value = ""; _pickHits = []; _pickBase = []; _pickRemote = null; _pickOnPick = null; _pickFs = false; _pickDir = ""; }
function _renderPick(hits) {
  const list = $("pickList");
  if (!hits.length) {
    list.innerHTML = '<div class="pick-empty">' +
      (_pickFs ? "nothing here — ＋ creates a folder" : "nothing here") + "</div>";
    return;
  }
  list.innerHTML = hits.map((it, i) =>
    '<div class="pick-row' + (i === _pickHi ? " hl" : "") + '" data-i="' + i + '" role="option">' +
    '<span class="ic">' + iconHTML(it.icon || "•") + '</span>' +
    '<span class="nm">' + esc(it.label || "") + '</span>' +
    (it.sub ? '<span class="sub">' + esc(it.sub) + '</span>' : "") + '</div>').join("");
  list.querySelectorAll(".pick-row").forEach((el, i) => {
    el.onclick = () => { const f = _pickOnPick, it = hits[i]; closePick(); if (f) f(it); };
  });
}
/* JAG-501: with a remote provider the picker searches the WHOLE workspace
   tree (GET /api/fs/find) instead of filtering the current folder's rows. The
   search itself lives in fsfind.js — ONE implementation shared with the folder
   picker and the editor tree. */
async function _pickRemoteRun(q) {
  const F = window.FsFind;
  if (!F || !F.findPaths) return;
  const seq = ++_pickSeq;
  const d = await F.findPaths(q, _pickRemote || {});
  if (seq !== _pickSeq) return;
  const items = (d.results || []).map(h => ({
    icon: h.dir ? "folder" : "file", label: h.rel || h.name,
    sub: h.dir ? "folder" : "file",
    _dir: h.dir ? h.path : undefined, _file: h.dir ? undefined : h.path }));
  if (d.error) items.unshift({ icon: "⚠", label: d.error, sub: "" });
  _pickHits = items; _pickHi = items.length ? 0 : -1;
  _renderPick(items);
  $("pickHint").textContent = (d.count || 0) + " match(es) · ↑/↓ then Enter";
}
function _pickFilter() {
  const q = ($("pickQuery").value || "").trim().toLowerCase();
  if (_pickRemote && q) {
    clearTimeout(_pickTimer);
    _pickTimer = setTimeout(() => _pickRemoteRun(q), 160);
    return;
  }
  const hits = _pickBase.filter(it => !q || (it.label || "").toLowerCase().includes(q)
                                     || (it.sub || "").toLowerCase().includes(q));
  _pickHits = hits;
  _pickHi = hits.length ? 0 : -1;
  _renderPick(hits);
}
function _pickKey(e) {
  if (e.key === "Enter") {
    e.preventDefault();
    const rows = $("pickList").querySelectorAll(".pick-row");
    const hit = rows[_pickHi >= 0 ? _pickHi : 0];
    if (hit) hit.click();
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    const rows = $("pickList").querySelectorAll(".pick-row");
    if (!rows.length) return;
    e.preventDefault();
    _pickHi = (_pickHi + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length;
    rows.forEach((el, i) => el.classList.toggle("hl", i === _pickHi));
    rows[_pickHi].scrollIntoView({ block: "nearest" });
  } else if (e.key === "Escape") { closePick(); }
}
$("pickQuery").oninput = _pickFilter;
$("pickQuery").onkeydown = _pickKey;

/* Workspace file picker — browse the session workspace and attach a file path.
   2decf525fbe8: it is a BROWSER, so it carries the same ＋ create affordance, the same
   row anatomy and the same Enter/Esc naming row as the folder picker. */
async function openFsPicker(path) {
  const qs = new URLSearchParams();
  if (sessionId) qs.set("session", sessionId);
  if (path) qs.set("path", path);
  let d = null;
  try { d = await api("GET", "/api/fs/list?" + qs.toString()); } catch (e) { d = { error: String(e) }; }
  _pickFs = true; _pickDir = (d && d.path) || "";
  const items = [];
  if (d && d.parent) items.push({ icon: "up", label: "parent folder", sub: "", _dir: d.parent });
  (d && d.dirs || []).forEach(x => items.push({ icon: "folder", label: x.name, sub: "", _dir: x.path }));
  (d && d.files || []).forEach(x => items.push({ icon: "file", label: x.name, sub: _fmtSize(x.size), _file: x.path }));
  if (d && d.error) items.push({ icon: "⚠", label: d.error, sub: "" });
  openPick("🗂 Workspace file", (d && d.path) || "", items, (it) => {
    if (!it) return;
    if (it._dir !== undefined) { openFsPicker(it._dir); return; }
    if (it._file) {
      addAttachment({ kind: "path", label: _short(it._file), value: "file: " + it._file });
      toast("attached " + _short(it._file), "ok");
    }
  }, { kind: "any", base: (d && d.path) || "" });
}
/* 2decf525fbe8: the workspace picker's ONE create affordance (Enter creates, Esc cancels). */
function pickNewDirToggle() {
  const form = $("pickNewForm"), inp = $("pickNewName");
  if (form.hidden) { form.hidden = false; inp.value = ""; inp.focus(); }
  else { form.hidden = true; inp.value = ""; }
}
async function pickCreateDir() {
  const inp = $("pickNewName"), name = (inp.value || "").trim();
  if (!name) { $("pickHint").textContent = "type a folder name"; inp.focus(); return; }
  const sid = (typeof sessionId !== "undefined" && sessionId) ? sessionId : "";
  const d = await api("POST", "/api/fs/mkdir", { path: _pickDir, name: name, session: sid });
  if (!d || d.error) { $("pickHint").textContent = "error: " + ((d && d.error) || "create failed"); return; }
  $("pickNewForm").hidden = true; inp.value = "";
  await openFsPicker(d.path);            // open the new folder — one flow, no extra click
  $("pickHint").textContent = "created " + d.path;
}
$("pickNewName").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.stopPropagation(); pickNewDirToggle(); }
});

/* SL-6: the skill catalogue is the SAME inline `/` menu every other command uses.
   It used to open `openPick(...)` — a separate modal window, i.e. two surfaces for
   one choice (and the operator reported it: "different artwork"). `/skills` now
   leaves a bare `/` token in the composer and opens THIS menu in skills mode, so
   the anatomy, the keys (↑/↓/Tab/Enter/Esc) and the insertion are one object. */
let _slashSkillsOnly = false;
let _slashPluginsOnly = false;
let _slashPluginOnly = null;   // a plugin id: the menu shows that plugin's members
function _seedSlashToken() {
  const inp = $("inp"); if (!inp) return;
  const v = inp.value || "";
  const caret = (inp.selectionStart == null) ? v.length : inp.selectionStart;
  // The command's own token was already replaced by "/" (its `insert`); a direct
  // call (the + menu) has none, so seed one where the caret is. Either way the ONE
  // token scanner in skillsAutocomplete() must find where the choice will be written.
  if (!/(^|\s)\/$/.test(v.slice(0, caret))) {
    // after a word the token needs its leading space, or the JAG-513 scanner
    // (which only accepts a "/" at the start or after whitespace) sees no token.
    const before = v.slice(0, caret);
    const sep = (!caret || /\s$/.test(before)) ? "" : " ";
    inp.value = before + sep + "/" + v.slice(caret);
    try { inp.setSelectionRange(caret + sep.length + 1, caret + sep.length + 1); } catch (_) {}
  }
}
function openSkillMenu() {
  const inp = $("inp"); if (!inp) return;
  _seedSlashToken();
  _slashSkillsOnly = true;
  _slashPluginsOnly = false;
  _slashPluginOnly = null;
  inp.focus();
  // 2026-11-22 (operator: "/skills says no skill present but the agent has them"):
  // the picker rendered a BOOT-TIME snapshot and never refetched, so a tab opened
  // before the skills tree was populated (e.g. across a repository move) answered
  // "no skills installed" forever while the server — and therefore the agent's
  // system prompt — listed every skill. Refresh a stale/empty cache, then render.
  if (_skillsStale()) {
    const box = $("slashMenu");
    if (box) { box.innerHTML = '<div class="slashempty">loading skills…</div>'; box.hidden = false; }
    const done = () => { if (_slashSkillsOnly) skillsAutocomplete(); };
    loadSkills().then(done, done);
  } else {
    skillsAutocomplete();
  }
  _renderCmdChips();
}
/* a81b48468504: `/plugins` opens the SAME inline menu restricted to installed plugin
   bundles. Picking one opens its member submenu instead of inserting a token. */
function openPluginMenu() {
  const inp = $("inp"); if (!inp) return;
  _seedSlashToken();
  _slashPluginsOnly = true;
  _slashSkillsOnly = false;
  _slashPluginOnly = null;
  inp.focus();
  skillsAutocomplete();
  _renderCmdChips();
}

/* Paste-text modal. */
function openTextModal() {
  $("textBackdrop").hidden = false; $("textModal").hidden = false;
  setTimeout(() => $("textModalArea").focus(), 0);
}
function closeTextModal() { $("textBackdrop").hidden = true; $("textModal").hidden = true; }
function confirmTextModal() {
  const v = ($("textModalArea").value || "").trim();
  if (v) {
    addAttachment({ kind: "text", label: v.slice(0, 40).replace(/\s+/g, " "), value: v });
    $("textModalArea").value = "";
    toast("text attached", "ok");
  }
  closeTextModal();
}

// M3: module exports
export { copyText, _copyFallback, toast, _uploadFile, attachFiles, togglePlus, _plusAction, SparkEditorToggle, toggleMore, _pickHits, _pickHi, _pickOnPick, _pickBase, _pickRemote, _pickTimer, _pickSeq, _pickFs, _pickDir, openPick, closePick, _renderPick, _pickRemoteRun, _pickFilter, _pickKey, openFsPicker, pickNewDirToggle, pickCreateDir, _slashSkillsOnly, _slashPluginsOnly, _slashPluginOnly, _seedSlashToken, openSkillMenu, openPluginMenu, openTextModal, closeTextModal, confirmTextModal, _setSlashPluginOnly, _setSlashPluginsOnly, _setSlashSkillsOnly};

// M3: globals for inline handlers / classic assets
window.toast = toast;

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setSlashPluginOnly(v) { _slashPluginOnly = v; return v; }
function _setSlashPluginsOnly(v) { _slashPluginsOnly = v; return v; }
function _setSlashSkillsOnly(v) { _slashSkillsOnly = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { SparkEditorToggle, closePick, closeTextModal, confirmTextModal, pickCreateDir, pickNewDirToggle });
