/* JAG-105: destructive actions ask ONCE, with a "don't ask again" checkbox that
 * suppresses the prompt until the page is reloaded (the user's "once per
 * reload"). The mobile app already deletes without asking, so only the WebUI
 * needed this. Elements are built with the DOM API so a session title is never
 * injected as HTML. */

// M3: cross-module imports
import { $, TOKEN, iconHTML, numField, sessionId, skillGlyph, uiIcon, setTOKEN} from './01-core.js';
import { authHeaders, copyBtn, scroll, who } from './03-pwa.js';
import { _slashPluginOnly, _slashPluginsOnly, _slashSkillsOnly, openSkillMenu, toast, _setSlashPluginOnly, _setSlashPluginsOnly, _setSlashSkillsOnly} from './06-composer.js';
import { _SLASH_PLUGINS, _echoUiCommand, _slashCmdHits, api, send } from './08-slash-send.js';
import { loadSessions } from './09-sessions.js';
import { _base, _isum, loadCtx, loadRulesPanel } from './11-context-costs.js';
import { gateEnroll } from './12-settings.js';
import { graph } from './13-plan-goal.js';
import { _modelShort, decide, loadModels } from './14-models-approvals.js';
import { refreshSendBtn } from './15-feed.js';
import { mountSparkle, scheduleDiagnosticsRefresh, settingsCategory } from './17-settings-window.js';
import { cbStatus, openPanel } from './18-inspector.js';
import { approvalColor, esc, nextApprovalKind } from './19-knowledge-docs.js';
import { _attr, _gitForgetSession, _gitOpen, loadEdits, loadGit } from './20-git.js';
import { openInEditor } from './21-diff-markdown.js';
import { _pageScale, _renderCmdChips } from './23-layout-boot.js';

let _skipDeleteConfirm = false;
/* 2026-11-07: EVERY dialog is the app's own. A native `prompt()`/`confirm()` draws the
   browser's box — its own title bar, its own OK/Annulla, none of the theme — and the
   operator reported it on the task-evidence flow. ONE anatomy for ask + confirm: the
   SAME `.smback` + `.smodal` the file/skill picker already uses, so there is no second
   surface to keep in sync. Resolves a string (field), `true`/`false` (decision) or
   `null` (cancelled with a field). */
let _uiDlgBusy = false;
function uiDialog(opts) {
  opts = opts || {};
  return new Promise(resolve => {
    if (_uiDlgBusy) { resolve(opts.input === false ? false : null); return; }
    _uiDlgBusy = true;
    const back = document.createElement("div");
    back.className = "smback";
    const box = document.createElement("div");
    box.className = "smodal uidlg";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    box.setAttribute("aria-labelledby", "uidlgTitle");
    const hd = document.createElement("div");
    hd.className = "pick-hd";
    const title = document.createElement("b");
    title.id = "uidlgTitle";
    title.textContent = opts.title || (opts.input === false ? "Confirm" : "Enter a value");
    hd.append(title);
    box.append(hd);
    if (opts.hint) {
      const hint = document.createElement("div");
      hint.className = "remaining";
      hint.style.whiteSpace = "pre-wrap";
      hint.textContent = opts.hint;
      box.append(hint);
    }
    let field = null;
    if (opts.input !== false) {
      field = document.createElement(opts.multiline ? "textarea" : "input");
      field.className = "inp";
      if (opts.secret) field.type = "password";
      field.setAttribute("aria-label", opts.title || "value");
      if (opts.multiline) { field.rows = opts.rows || 4; field.style.resize = "vertical"; }
      if (opts.placeholder) field.placeholder = opts.placeholder;
      field.value = opts.value == null ? "" : String(opts.value);
      box.append(field);
    }
    const ft = document.createElement("div");
    ft.className = "pick-hd";
    ft.style.justifyContent = "flex-end";
    const no = document.createElement("button");
    no.type = "button"; no.className = "ghost"; no.textContent = opts.cancelLabel || "cancel";
    const yes = document.createElement("button");
    yes.type = "button"; yes.className = "ghost"; yes.textContent = opts.okLabel || "ok";
    if (opts.danger) yes.style.cssText = "border-color:var(--err);color:var(--err)";
    ft.append(no, yes);
    box.append(ft);
    document.body.append(back, box);
    let closed = false;
    const close = ok => {
      if (closed) return;
      closed = true;
      document.removeEventListener("keydown", onKey, true);
      _uiDlgBusy = false;
      back.remove(); box.remove();
      if (!ok) { resolve(field ? null : false); return; }
      resolve(field ? field.value : true);
    };
    const onKey = e => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(false); return; }
      if (e.key !== "Enter") return;
      // a multi-line field keeps Enter for a newline; Ctrl/Cmd+Enter submits.
      if (field && field.tagName === "TEXTAREA" && !(e.ctrlKey || e.metaKey)) return;
      e.preventDefault(); e.stopPropagation(); close(true);
    };
    yes.onclick = () => close(true);
    no.onclick = () => close(false);
    back.onclick = () => close(false);
    document.addEventListener("keydown", onKey, true);
    setTimeout(() => {
      const f = field || yes;
      try { f.focus(); if (field && field.select) field.select(); } catch (e) {}
    }, 0);
  });
}
function uiAsk(opts) { return uiDialog(Object.assign({ input: true }, opts || {})); }
function uiConfirm(title, hint, opts) {
  return uiDialog(Object.assign({ title, hint, input: false, okLabel: "ok" }, opts || {}));
}

function confirmDelete(message, force) {
  if (_skipDeleteConfirm && !force) return Promise.resolve(true);
  return new Promise(resolve => {
    const ov = document.createElement("div");
    ov.id = "sfConfirm";
    ov.style.cssText = "position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center";
    const box = document.createElement("div");
    box.className = "card";
    box.style.cssText = "width:min(90vw,360px);display:flex;flex-direction:column;gap:12px";
    const msg = document.createElement("div");
    msg.textContent = message;
    const label = document.createElement("label");
    label.style.cssText = "display:flex;gap:8px;align-items:center;font-size:12px;color:var(--dim);cursor:pointer";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    label.appendChild(cb);
    label.appendChild(document.createTextNode(" don't ask again (until reload)"));
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:8px;justify-content:flex-end";
    const no = document.createElement("button");
    no.className = "ghost"; no.textContent = "cancel";
    const yes = document.createElement("button");
    yes.className = "ghost"; yes.textContent = "delete";
    yes.style.cssText = "border-color:var(--err);color:var(--err)";
    row.append(no, yes);
    box.append(msg, label, row);
    ov.appendChild(box);
    document.body.appendChild(ov);
    const done = ok => {
      if (ok && cb.checked) _skipDeleteConfirm = true;
      ov.remove();
      resolve(ok);
    };
    yes.onclick = () => done(true);
    no.onclick = () => done(false);
    ov.onclick = e => { if (e.target === ov) done(false); };
  });
}

/* ---- v0.8 context rail panels ---- */
function json_pre(el, d) { el.innerHTML = '<pre style="white-space:pre-wrap;font-size:11px;color:var(--dim)">' + JSON.stringify(d, null, 2).replace(/</g, "&lt;") + '</pre>'; }

function scheduleApprovalSave(el, mode) {
  if (!el) return;
  // 2026-12-13: never write defaults from a stale/failed render — if the panel
  // has not loaded the real policy yet, the DOM fallbacks (`false`/`"required"`)
  // would overwrite the operator's approved overlay with shipped defaults.
  if (!el._policyLoaded) {
    const msg = el.querySelector("#apPolicyMsg");
    if (msg) msg.textContent = "loading current policy…";
    return;
  }
  if (mode) el._approvalMode = mode;
  const revision = (el._approvalRevision || 0) + 1;
  el._approvalRevision = revision;
  if (el._approvalSaveTimer) clearTimeout(el._approvalSaveTimer);
  const msg = el.querySelector("#apPolicyMsg");
  if (msg) msg.textContent = "changes pending…";
  el.querySelectorAll('button[data-pol="mode"]').forEach(button => {
    const selected = button.dataset.val === el._approvalMode;
    const full = button.dataset.val === "full";
    button.style.color = selected ? (full ? "var(--err)" : "var(--ok)") : "";
    button.style.borderColor = selected
      ? (full ? "color-mix(in srgb, var(--err) 65%, transparent)"
        : "color-mix(in srgb, var(--ok) 50%, transparent)") : "";
    button.setAttribute("aria-pressed", String(selected));
  });
  el._approvalSaveTimer = setTimeout(() => {
    el._approvalSaveTimer = null;
    const outside = el.querySelector("#apOutside");
    const timeout = Number((el.querySelector("#apTimeout") || {}).value);
    const matrix = el.querySelector("#apMatrixPromote");
    const matrixEnabled = el.querySelector("#apMatrixEnabled");
    const nucleousUnlock = el.querySelector("#apNucleousUnlock");
    if (!Number.isInteger(timeout) || timeout < 10 || timeout > 86400) {
      if (msg && el._approvalRevision === revision) {
        msg.textContent = "not saved — timeout must be between 10 and 86400 seconds";
      }
      return;
    }
    const approvals = {
      mode: el._approvalMode || "normal",
      outside_workspace: (outside || {}).value || "required",
      timeout_secs: timeout,
      allow_matrix_promote: !!(matrix || {}).checked,
      matrix_enabled: matrixEnabled ? !!matrixEnabled.checked : true,
      allow_nucleous_write: !!(nucleousUnlock || {}).checked,
      auto_implement_documents: !!((el.querySelector("#apAutoDocs") || {}).checked)
    };
    if (msg && el._approvalRevision === revision) msg.textContent = "saving…";
    const save = (el._approvalSaveChain || Promise.resolve()).catch(() => null)
      .then(() => api("POST", "/api/tools", {approvals}));
    el._approvalSaveChain = save;
    save.then(result => {
      if (!result || !result.ok) throw new Error((result && result.error) || "save failed");
      if (msg && el._approvalRevision === revision) msg.textContent = "saved";
    }).catch(error => {
      if (msg && el._approvalRevision === revision) msg.textContent = "not saved — " + String(error);
    });
  }, 350);
}

/* JAG-536: uninstall ONE Matrix tool. `matrix.remove` deletes the namespace FILE
   (src/Matrix/tools/<namespace>.py) and hot-reloads, so every `<namespace>.*`
   sub-tool goes with it — the confirm says so before asking. A promoted Nucleous
   copy is reported by the server, never deleted, and a built-in tool has no door
   here at all (the button only exists on origin=matrix rows). */
async function uninstallMatrixTool(name, el) {
  const ns = String(name || "").split(".")[0];
  const go = await confirmDelete(
    "Uninstall the Matrix tool " + name + "?\n\n" +
    "This deletes src/Matrix/tools/" + ns + ".py and hot-reloads, so EVERY " +
    ns + ".* sub-tool disappears (one file holds a whole namespace).\n" +
    "A promoted Nucleous copy is never touched. This cannot be undone from here.");
  if (!go) return;
  let r = {};
  try { r = await api("POST", "/api/matrix/remove", { kind: "tool", name: name }); }
  catch (e) { r = { ok: false, error: String(e) }; }
  if (r && r.ok === false) { toast("uninstall failed: " + (r.error || "?")); return; }
  toast("uninstalled " + name + " — " + ((r && r.removed) ? r.removed : "removed"));
  renderTools(el, await api("GET", "/api/tools"));
}

/* The tools filter survives a panel re-render (enable/disable, `tools.changed`). */
let _toolsQuery = "";
/* Same rank the skills panel uses (_skillSearchScore, SL-4): exact > prefix >
 * name-contains > anything-else-contains. A multi-word query requires every word
 * anywhere in the row (name + description + origin + access). */
function _toolSearchScore(name, hay, query) {
  const n = String(name || "").toLowerCase();
  if (!query) return 1;
  if (n === query) return 5;
  if (n.startsWith(query)) return 4;
  if (n.includes(query)) return 3;
  if (hay.includes(query)) return 2;
  return 0;
}

function renderTools(el, d) {
  const tools = (d && d.tools) || d || [];
  const sandboxEl = $("sandboxPanel") || el;
  if (!Array.isArray(tools)) { json_pre(el, d); json_pre(sandboxEl, d); return; }
  // JAG-127c: global approval policy (persisted server-side in the overlay).
  const pol = (d && d.policy) || {};
  // Only a REAL policy payload arms the autosave (see scheduleApprovalSave).
  el._policyLoaded = Boolean(d && d.policy && typeof d.policy === "object");
  const mode = pol.mode || "normal";
  el._approvalMode = mode;
  const mk = (k, v, cur, extra) => { const on = cur === v; const danger = v === "full";
    const c = on ? (danger ? "color:var(--err);border-color:color-mix(in srgb, var(--err) 65%, transparent)" : "color:var(--ok);border-color:color-mix(in srgb, var(--ok) 50%, transparent)") : "";
    return `<button class="ghost" data-pol="${k}" data-val="${v}" aria-pressed="${on}" style="${c}">${extra || v}</button>`; };
  // 2026-11-17 (operator: ".matrix is not a full relative path"): print the REAL
  // zones, absolute. `src/Matrix` is relative to the checkout; the runtime dir is
  // `<data home>/matrix` (JAG-533, default ~/.longrun/matrix) — there is no
  // `.Matrix` folder in the repo any more, only the legacy ignore rule.
  const mx = (d && d.matrix) || {};
  const shortPath = p => String(p || "")
    .replace(/^\/(?:home|Users)\/[^/]+/, "~")
    .replace(/^[A-Za-z]:\\Users\\[^\\]+/, "~");
  const pathRow = (label, p) => `<div class="pol-path">
      <span class="pol-lbl">${label}</span>
      <code title="${_attr(p)}">${esc(shortPath(p) || "—")}</code>
    </div>`;
  const policyCard =
    `<div class="card pol-card" style="margin-bottom:10px">
       <div class="set-hd">
         <div class="set-t" title="FULL = never ask for ordinary tools. Three things stay locked even on FULL, enforced in code: gated org/WebUI tools (the Tools panel's access badge on each row states who may call it — any session · team lead · Architect or a granted session), matrix.promote_to_nucleous (needs its own checkbox below), nucleous writes (needs the red DANGEROUS toggle). Otherwise ANY action that reaches outside the session workspace (file reads/writes, shell commands, git) needs approval.">🔓 Global approval policy</div>
         <span class="remaining" id="apPolicyMsg" role="status" aria-live="polite" style="margin-left:auto">changes save automatically — each one is audited</span>
       </div>
       <div class="pol-sec">
         <div class="pol-row" id="apModeRow">
           <span class="pol-lbl">Approval mode</span>
           <div class="pol-seg">${mk("mode", "normal", mode)} ${mk("mode", "full", mode, "FULL — never ask")}</div>
         </div>
         <div class="pol-row">
           <span class="pol-lbl">Outside workspace</span>
           <div class="pol-ctl">
             <select id="apOutside" title="Outside the session workspace: ask, or allow automatically.">
               <option value="required"${(pol.outside_workspace || "required") === "required" ? " selected" : ""}>ask</option>
               <option value="auto"${pol.outside_workspace === "auto" ? " selected" : ""}>allow</option>
             </select>
             <span class="pol-note">ask = approval dialog · allow = run automatically</span>
           </div>
         </div>
         <div class="pol-row">
           <span class="pol-lbl">Decision timeout</span>
           <div class="pol-ctl">
             <input id="apTimeout" type="number" min="10" max="86400" value="${Number(pol.timeout_secs || 300)}" title="How long a run waits for a human decision.">
             <span class="pol-note">seconds a run may wait for you</span>
           </div>
         </div>
       </div>
       <div class="pol-sec">
         <div class="pol-hd">Documents</div>
         <label class="pol-check" title="With FULL approval, also authorise the IMPLEMENTATION of a document the agent itself asked for (the docs tool). The composer's /plan and /spec, and the CLI, only ever write the document — they never implement it.">
           <input id="apAutoDocs" type="checkbox"${pol.auto_implement_documents ? " checked" : ""}>
           <span><b>Auto-approve plans and specs</b><span class="remaining">with FULL, the agent may implement what it planned</span></span>
         </label>
       </div>
       <div class="pol-sec">
         <div class="pol-hd">Matrix zone — live, editable, outside the Nucleous</div>
         ${pathRow("Code", mx.src)}
         ${pathRow("Runtime", mx.dot)}
         <label class="pol-check" title="Live toggle: uncheck to disable every Matrix tool, hook, rule, skill and the shadow WebUI, leaving only the immutable Nucleous active">
           <input id="apMatrixEnabled" type="checkbox"${pol.matrix_enabled !== false ? " checked" : ""}>
           <span><b>Enable live Matrix zone</b><span class="remaining">tools · hooks · rules · skills · shadow WebUI</span></span>
         </label>
         <label class="pol-check" title="Exclusive authorization to promote tested Matrix code permanently into Legacy Nucleous (even FULL mode does not unlock this)">
           <input id="apMatrixPromote" type="checkbox"${pol.allow_matrix_promote ? " checked" : ""}>
           <span><b>Allow Matrix → Nucleous permanent promotion</b><span class="remaining">runs <code>promote_to_nucleous</code> after a verified test</span></span>
         </label>
       </div>
       <div class="pol-sec">
         <div class="pol-hd" style="color:var(--err)">Danger zone</div>
         <label class="pol-check" style="color:var(--err)" title="DANGEROUS self-evolution switch. ON: the agent may rewrite the harness ITSELF — but only inside isolated git worktrees (branch evo/&lt;name&gt;) it creates with the evolve tool, each carrying a tagged restore point; what works is merged into Experimental-Refactor (master stays operator-only). The main checkout is NEVER written in place. OFF: self-evolution is refused. Off by default; never unlocked by FULL approval mode.">
           <input id="apNucleousUnlock" type="checkbox"${pol.allow_nucleous_write ? " checked" : ""}>
           <span><b>Enable self-evolution (worktrees)</b><span class="remaining">the agent rewrites the harness in isolated trees, never in place</span></span>
         </label>
       </div>
     </div>`;
  // 2026-11-28 (operator: "delete this box entirely, it is useless"): the read-only
  // "Documents" card duplicated the docs.* rows already listed in the tools tree and
  // repeated a policy sentence; it is gone. The document policy is the ONE checkbox
  // above ("Auto-approve plans and specs"); the docs.* tools keep their per-tool row.
  // JAG-451: approval policy BY CATEGORY — everything the harness emits on its own.
  const KINDS = [
    ["skills", "Self-generated skills", "mined skill drafts → promoted into skills/created/"],
    // EV-17: evolve's CODE arm — a green mined pattern becomes a Matrix tool. AUTO
    // makes the background pass write it; ASK (the default) opens a matrix proposal
    // that writes + hot-loads only when you approve it; DENIED never emits code.
    ["matrix", "Matrix code (self-evolve)", "executable Matrix tools forged from mined tool sequences"],
    ["proposals", "Rule / skill proposals", "agent-proposed changes to Global_rules.md / Project_rules.md or skills"],
    ["memory", "Distilled memory", "auto-written lessons in data/memory/"],
    ["subagent", "Subagent spawns", "delegating a subtask to a child agent"],
  ];
  const kinds = pol.kinds || {};
  const kindLabel = v => v === "auto" ? "AUTO — apply without asking"
    : (v === "denied" ? "DENIED — never emit" : "ASK — approval dialog");
  const kindsCard =
    `<div class="card" style="margin-bottom:10px">
       <div class="set-t" title="Click a policy to cycle AUTO → ASK → DENIED. AUTO applies + records it; ASK raises an approval you decide; DENIED never emits.">🔐 Approval by category</div>
       ${KINDS.map(([k, label, desc]) => {
         const v = kinds[k] || "required";
         const col = approvalColor(v);
         return `<div style="display:flex;align-items:center;gap:10px;margin:6px 0">
           <span style="flex:1"><b>${esc(label)}</b><div class="remaining">${esc(desc)}</div></span>
           <button class="ghost" style="font-size:10px;color:${col}" data-kind="${k}" title="${esc(kindLabel(v))} — click to cycle">${esc(v)} ⟳</button>
         </div>`;
       }).join("")}
     </div>`;
  // 2026-11-05 (operator: "Build permission page out of the tools e approval"):
  // the permissions editor is its OWN Settings category now (`renderPermissions`):
  // Permissions = what may EVER run; Approvals (the right-hand panel) = the
  // decisions that are waiting for you. Keeping them in one card made the two
  // read as the same thing — they are not.
  // JAG-488: the sandbox block was read-only (the topbar pill) — no way to switch
  // the backend, the image or the limits from the WebUI. Now it is editable here.
  const sbc = (d && d.sandbox_config) || {};
  const probe = (d && d.sandbox) || {};
  const avail = probe.available || {};
  const availTxt = Object.keys(avail).map(k => k + ": " + (avail[k].ok ? "ok" : "no (" + avail[k].detail + ")")).join(" · ");
  const sbOpts = ["auto", "docker", "bwrap", "nsjail", "none"].map(v =>
    '<option value="' + v + '"' + ((sbc.backend || "none") === v ? " selected" : "") + ">" + v + "</option>").join("");
  const sbCard =
    `<div class="card" id="sbxCard" style="margin-bottom:10px">
       <div class="hcard-hd"><span class="dot" style="--hc:${probe.isolated ? "var(--ok)" : "var(--warn)"}"></span>
         <b>Sandbox</b><span class="hc-sub">shell and Python isolation</span></div>
       <div class="sbx-state ${probe.isolated ? "is-isolated" : "is-host"}" role="status" aria-live="polite">
         <div class="sbx-state-head"><span class="sbx-dot" aria-hidden="true"></span>
           <div><span class="remaining">Active backend</span><b>${esc(probe.backend || "?")}</b></div>
           <span class="sbx-mode">${probe.isolated ? "ISOLATED" : "HOST EXECUTION"}</span>
         </div>
         <div class="remaining sbx-description">Requested <b>${esc(probe.requested || "?")}</b>.
           Auto selects the first available backend: Docker, bubblewrap, then nsjail.
           <b>none</b> runs on the host.</div>
         ${probe.error ? '<div class="cb-error">' + esc(probe.error) + "</div>" : ""}
         ${availTxt ? '<details class="sbx-availability"><summary>Backend checks</summary><div>' + esc(availTxt) + "</div></details>" : ""}
       </div>
       <div class="sbx-grid">
         <label title="Which isolation backend to use">Backend<select class="inp" id="sbxBackend">${sbOpts}</select></label>
         <label title="Container image for the Docker backend">Container image<input class="inp" id="sbxImage" type="text" value="${esc(sbc.image || "alpine:latest")}"></label>
         <label class="sbx-check" title="Give the Docker container host network access"><span>Host network</span><input id="sbxNetwork" type="checkbox"${sbc.network ? " checked" : ""}></label>
         <label title="Per-command wall clock">Timeout (seconds)<input class="inp" id="sbxTimeout" type="number" min="1" value="${Number(sbc.timeout_secs || 900)}"></label>
         <label title="Container memory cap">Memory (MB)<input class="inp" id="sbxMem" type="number" min="16" value="${Number(sbc.memory_mb || 256)}"></label>
         <label title="Maximum number of processes in the container">Process limit<input class="inp" id="sbxPids" type="number" min="8" value="${Number(sbc.pids_limit || 128)}"></label>
         <label title="CPU quota for the container">CPU cores<input class="inp" id="sbxCpus" type="number" min="0.1" max="64" step="0.1" value="${Number(sbc.cpus || 1)}"></label>
         <label title="Mount point for the per-run scratch dir, relative to the data home">Scratch workspace<input class="inp" id="sbxWorkspace" type="text" value="${esc(sbc.workspace || "sandbox")}"></label>
       </div>
       <button class="ghost config-save" id="sbxSave" disabled title="no changes to save">save sandbox</button>
       <div class="remaining" id="sbxMsg"></div>
     </div>`;
  sandboxEl.innerHTML = sbCard;
  // JAG-498: an MCP server registers MANY tools whose names share a namespace
  // (`pmcp__gateway.` ×26, `fs.` ×3). Listing them flat made the panel a wall of
  // `pmcp__gateway.*` rows. Group by the name's namespace — derived from the NAME
  // alone, so it covers every origin (native, external MCP, Matrix) with no
  // backend contract — and let each group collapse. The open/closed state is
  // remembered in localStorage. Standalone names (no separator) stay a flat list.
  // With a global AUTO mode (FULL) every tool is auto-approved (registry.classify),
  // so a row shows that relation instead of a misleading per-tool `required`.
  const globalAuto = ["full", "auto", "yolo"].indexOf(String(mode).toLowerCase()) >= 0;
  const groups = new Map();
  tools.forEach(t => {
    const nm0 = String(t.name || t.id || "?");
    // JAG-498b: namespace = text before the LAST dot (`fs.read` -> `fs`,
    // `pmcp__gateway.catalog_search` -> `pmcp__gateway`). An external MCP tool
    // named `<client>__<tool>` with NO dot (`github__create_issue`) falls back to
    // the `__` client separator so ANY MCP server groups, not only those that
    // ship their own dotted sub-namespace.
    const dot = nm0.lastIndexOf(".");
    const sep = dot > 0 ? dot : nm0.indexOf("__");
    const g = sep > 0 ? nm0.slice(0, sep) : "";
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(t);
  });
  let _open = {};
  try { _open = JSON.parse(localStorage.getItem("longrun:toolGroups") || "{}") || {}; }
  catch (_e) { _open = {}; }
  // JAG-295-fix: `name`/`description` can come from a third-party MCP server, so
  // both the text and the data-* attribute sinks must be escaped.
  // JAG-463: the data-* attributes must carry the RAW name — they used to reuse
  // the esc()'d text, so a name with & or a quote POSTed a mangled tool name.
  // JAG-511: every row states WHERE the tool comes from. `origin` is already
  // emitted by registry.catalog() (nucleous | mcp | matrix) — the panel used to hide
  // it, so a native harness tool and a third-party MCP tool looked identical.
  // 5146ea684a88 (operator: "tools nominati exclusive per architect ma non è vero — anche i
  // capi dei team li usano"): the row states WHO may call the tool. The class comes
  // from the server (`access`, computed by the gate itself in registry.catalog), so
  // the page holds no list of its own; `origin` stays the SECTION key only.
  const ACCESS_BADGE = {
    everyone: '<span class="sk-badge sk-core" title="any session may call it — no grant required (org chart lookup, MCP probe, or a baseline tool such as job.*, agentcall.*)">any session</span>',
    coordinator: '<span class="sk-badge sk-core" title="team lead — any agent with at least one direct report may run it over its own subtree; no grant required">team lead</span>',
    architect: '<span class="sk-badge sk-core" title="needs the Architect session or a session granted allow_architect — approvals.mode=full does NOT bypass this">Architect / grant</span>'
  };
  const ORIGIN_BADGE = {
    nucleous: '<span class="sk-badge sk-core" title="ships with the harness (registry schemas)">built-in</span>',
    // A row without an `access` class is an older server: state the gate, not a guess.
    exclusive: '<span class="sk-badge sk-core" title="gated built-in tool — the access badge states who may call it">gated</span>',
    // 7597c6d8188c: `job.*` is available to every COORDINATOR — an agent with at least one
    // direct report — over its own org subtree. No grant, no FULL bypass.
    delegation: '<span class="sk-badge sk-core" title="delegation tool — any agent with at least one direct report may use it on its own org subtree (no Teamorg grant)">delegation</span>',
    mcp: '<span class="sk-badge sk-mcp" title="discovered from a configured MCP server">MCP</span>',
    matrix: '<span class="sk-badge sk-matrix" title="Matrix zone — editable, outside the Nucleous">matrix</span>'
  };
  const originBadge = t => ACCESS_BADGE[String(t.access || "")]
    || ORIGIN_BADGE[String(t.origin || "nucleous")] || ORIGIN_BADGE.nucleous;
  const toolRow = t => {
    const on = t.enabled !== false;
    const ap = t.approval || "auto";
    const nm = esc(t.name || t.id || "?");
    const nmRaw = _attr(t.name || t.id || "?");
    // JAG-536: ONLY a Matrix tool can be uninstalled from here. The built-in set is
    // never removable, so the button is rendered from the registry's own origin.
    const isMatrix = String(t.origin || "") === "matrix";
    const apColor = approvalColor(ap);
    // 64dc10710223 (operator: "it's useless you leave 'grant still required' if it's not true in
    // the tool — remove please; there's already the per-tool box auto/required"). The
    // per-tool policy below IS the state; the dual-permission fact lives ONCE in the
    // `exclusive` origin badge's tooltip instead of a warning repeated on every row.
    const isExcl = String(t.origin || "") === "exclusive";
    // 7597c6d8188c: a DELEGATION tool's permission is org position, so FULL lifts only its
    // approval class — the same reason the "FULL ⇒ auto" note must not promise more.
    const isGated = isExcl || String(t.origin || "") === "delegation";
    const eff = (globalAuto && ap !== "auto" && !isGated)
      ? '<span class="remaining" style="color:var(--err)" title="global approval mode is FULL: this tool is auto-approved no matter what is stored here">FULL ⇒ auto</span>'
      : "";
    // The filter haystack: what a search term may hit besides the name.
    const hay = _attr(((t.name || t.id || "") + " " + (t.description || "") + " " +
                       (t.origin || "") + " " + (t.access || "")).toLowerCase());
    return `<div class="card tool-row" data-name="${nmRaw}" data-hay="${hay}">` +
      `<span class="tool-on" style="color:${on ? "var(--ok)" : "var(--dim)"}">${on ? "●" : "○"}</span>` +
      `<span class="tool-name" title="${nmRaw}">${nm}</span>${originBadge(t)}${eff}` +
      `<span class="tool-actions">` +
        `<button class="ghost" style="font-size:10px;color:${apColor}" data-ap="${nmRaw}" data-cur="${ap}" title="stored per-tool policy — click to cycle">${esc(ap)} ⟳</button>` +
        `<button class="ghost" style="font-size:10px" data-adv="${nmRaw}" title="roots · deny · allow_hosts · auto_approve">⚙</button>` +
        `<button class="ghost" style="font-size:10px" data-tool="${nmRaw}" data-on="${on}">${on ? "disable" : "enable"}</button>` +
        (isMatrix ? `<button class="ghost" style="font-size:10px;color:var(--err)" data-mtxrm="${nmRaw}" title="uninstall this Matrix tool: delete its source file, drop its policy entries and hot-reload. The built-in set is never removable.">uninstall</button>` : "") +
      `</span>` +
      `</div>` +
      (t.description ? `<div class="remaining" style="margin:-4px 0 8px 22px">${esc(t.description)}</div>` : "");
  };
  // Order namespaces like a filesystem tree: natural A→Z on the namespace path,
  // so sibling namespaces (`agent`, `team`, `webui`) and their sub-namespaces
  // stay adjacent instead of being scattered by their tool count. Rows inside a
  // namespace follow the same order.
  const _nat = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
  groups.forEach(list => list.sort((a, b) => _nat(a.name || a.id || "?", b.name || b.id || "?")));
  const gNames = Array.from(groups.keys()).filter(g => g).sort(_nat);
  const _flat = groups.get("") || [];
  // JAG-511: the namespaces are now nested under ONE collapsible section per origin
  // (built-in / MCP / Matrix), mirroring the skills panel. A group's origin is the
  // most common origin among its tools.
  const _originKey = g => {
    const list = groups.get(g) || [];
    const counts = {};
    list.forEach(t => { const o = String(t.origin || "nucleous"); counts[o] = (counts[o] || 0) + 1; });
    const best = Object.keys(counts).sort((a, b) => counts[b] - counts[a])[0];
    return best === "delegation" ? "delegation" : (best === "exclusive" ? "exclusive" : (best === "mcp" ? "mcp" : (best === "matrix" ? "matrix" : "nucleous")));
  };
  const nsTree = names => names.map(g => {
    const list = groups.get(g);
    const gOn = list.filter(t => t.enabled !== false).length;
    const aps = Array.from(new Set(list.map(t => t.approval || "auto")));
    const gAp = aps.length === 1 ? aps[0] : "mixed";
    const gCol = gAp === "mixed" ? "var(--dim)" : approvalColor(gAp);
    const gid = _attr(g);
    // JAG-534: a Matrix namespace is where the agent's own tools land at runtime;
    // its groups start OPEN so a freshly generated tool is visible instead of
    // hidden behind a collapsed "▸ cost" row ("non li vedo nel pannello tool").
    const open = _open[g] !== undefined ? !!_open[g] : (_originKey(g) === "matrix");
    return `<div class="card" data-group="${gid}" style="padding:6px 8px;margin-bottom:6px">` +
      `<div class="tg-head" style="display:flex;align-items:center;gap:8px;cursor:pointer;flex-wrap:wrap">` +
        `<span class="tg-caret" style="width:10px;color:var(--dim)">${open ? "▾" : "▸"}</span>` +
        `<span style="font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(g)}</span>` +
        `<span class="remaining" style="flex:0 0 auto">${gOn}/${list.length} enabled</span>` +
        `<button class="ghost" style="margin-left:auto;font-size:10px;color:${gCol}" data-gap="${gid}" data-gcur="${esc(gAp)}" title="policy applied to EVERY tool of this group — click to cycle">${esc(gAp)} ⟳ all</button>` +
        `<button class="ghost" style="font-size:10px" data-gbulk="${gid}" data-gon="${gOn === list.length ? "1" : "0"}">${gOn === list.length ? "disable" : "enable"} all</button>` +
      `</div>` +
      `<div class="tg-body" style="display:${open ? "block" : "none"};margin-top:6px">` +
        list.map(toolRow).join("") + `</div></div>`;
  }).join("");
  let _openO = {};
  try { _openO = JSON.parse(localStorage.getItem("longrun:toolOrigins") || "{}") || {}; }
  catch (_e) { _openO = {}; }
  const ORIGIN_SECTIONS = [
    ["nucleous", "Built-in", "shipped with the harness — the registry's own tool schemas"],
    ["exclusive", "Built-in · gated", "org and WebUI automation — the badge on each row states who may call it: any session · team lead · Architect or a granted session"],
    ["delegation", "Team jobs · baseline", "job.* — a BASELINE tool every session may call (operator, 2026-12-19); a coordinator still reaches only its own subtree, job.delete still asks first"],
    ["mcp", "MCP · external servers", "discovered from the configured MCP clients; opt-in"],
    ["matrix", "Matrix", "live zone outside the Nucleous — promote to make it permanent"],
  ];
  const tree = ORIGIN_SECTIONS.map(([key, title, note]) => {
    const ns = gNames.filter(g => _originKey(g) === key);
    const flats = _flat.filter(t => String(t.origin || "nucleous") === key);
    const count = ns.reduce((n, g) => n + (groups.get(g) || []).length, 0) + flats.length;
    if (!count) return "";
    const o = _openO[key] === undefined ? true : !!_openO[key];
    const inner = nsTree(ns) + (flats.length
      ? '<div data-flat><div class="remaining" data-flatnote style="margin:10px 0 6px">no namespace — standalone tools</div>' +
        flats.map(toolRow).join("") + "</div>"
      : "");
    return '<details class="tg-origin" data-origin="' + key + '"' + (o ? " open" : "") + ">" +
      // 6142e7117962: the explanation rides in the tooltip; the summary stays one short line
      // (`Built-in (87)`), so the panel is a list, not a wall of prose.
      '<summary class="remaining tg-origin-sum" title="' + esc(note) + '"><b>' + esc(title) +
        "</b> (" + count + ")</summary>" + inner + "</details>";
  }).join("");
  const _onN = tools.filter(t => t.enabled !== false).length;
  // HA-5 (lot H): the footprint rides this SAME /api/tools payload. It is an inline
  // LINK inside the enabled counter, not a fifth button: the bar must not grow a row
  // on a phone (graphics rule 5); the names cost nothing until clicked.
  const _fp = (d && d.footprint) || null;
  const _fpN = _fp ? (_fp.never_used || []).length : 0;
  const _fpBtn = _fpN
    ? ' · <button class="lnk" data-footprint aria-controls="toolsFootprint" aria-expanded="false" title="enabled tools never called in the last ' +
      esc(String(_fp.days)) + " days (" + esc(String(_fp.runs)) + " runs) — they cost " +
      esc(String(_fp.never_used_index_chars)) + ' characters of the model-facing index on every turn">' +
      _fpN + " unused</button>"
    : "";
  el.innerHTML = policyCard + kindsCard + (tools.length
    ? '<div class="tools-head">' +
        '<input id="toolsFilter" class="inp" type="search" autocomplete="off" spellcheck="false" ' +
          'aria-label="filter tools" placeholder="filter tools by name or description…" value="' +
          _attr(_toolsQuery) + '">' +
        '<span class="remaining tools-head-note">Per-tool policy — click to cycle: <b>auto</b> · <b>required</b> · <b>denied</b>' +
          (globalAuto ? ' · <b style="color:var(--err)">global FULL: every tool is auto (never ask)</b>' : '') +
        "</span>" +
        '<span class="remaining" id="toolsMatch" role="status" aria-live="polite"></span>' +
        '<span class="remaining">' + _onN + "/" + tools.length + " enabled" + _fpBtn + "</span>" +
        '<button class="ghost" data-goperms title="hard blocks, always-ask rules and the tools that are OFF live in their own page">🛡 permissions</button>' +
        '<button class="ghost" data-bulk="enable" title="enable EVERY tool (native + external MCP) in one request">enable all</button>' +
        '<button class="ghost" data-bulk="disable" title="disable every tool (native + external MCP)">disable all</button>' +
      "</div>" +
      '<div id="toolsFootprint" class="card" hidden></div>' +
      '<div id="toolAdv"></div>' +
      '<div id="toolsBody">' + tree +
        '<div id="toolsNoMatch" class="remaining" hidden>No tool matches that search.</div></div>'
    : '<div class="remaining">no tools</div>');
  const _fpEl = el.querySelector("button[data-footprint]");
  if (_fpEl) _fpEl.onclick = () => {
    const box = el.querySelector("#toolsFootprint");
    if (!box) return;
    if (!box.hidden) { box.hidden = true; _fpEl.setAttribute("aria-expanded", "false"); return; }
    const names = (_fp && _fp.never_used) || [];
    box.innerHTML = '<div class="remaining"><b>' + names.length +
      "</b> enabled and never called in " + esc(String(_fp.days)) + " days · <b>" +
      esc(String(_fp.never_used_index_chars)) + "</b> characters of the index on every turn</div>" +
      '<div class="remaining" style="word-break:break-word">' + names.map(esc).join(" · ") + "</div>";
    box.hidden = false;
    _fpEl.setAttribute("aria-expanded", "true");
  };
  el.querySelectorAll("button[data-pol]").forEach(b =>
    b.onclick = () => scheduleApprovalSave(el, b.dataset.val));
  el.querySelectorAll("button[data-ap]").forEach(b =>
    b.onclick = () => {
      // JAG-498: read the STORED value from the data-* attribute (the visible
      // label may carry a `FULL ⇒ auto` note, so textContent is no longer the
      // policy). data-cur holds the raw per-tool value.
      const cur = b.dataset.cur;
      const next = nextApprovalKind(cur);
      api("POST", "/api/tools", { tool: b.dataset.ap, approval: next })
        .then(() => api("GET", "/api/tools")).then(d2 => renderTools(el, d2));
    });
  el.querySelectorAll("button[data-tool]").forEach(b =>
    b.onclick = () => api("POST", "/api/tools", { tool: b.dataset.tool, enabled: b.dataset.on !== "true" })
      .then(() => api("GET", "/api/tools")).then(d2 => renderTools(el, d2)));
  // 2026-11-05: hard blocks, always-ask rules and OFF tools are their own page.
  el.querySelectorAll("button[data-goperms]").forEach(b =>
    b.onclick = () => settingsCategory("permissions"));
  // JAG-536: the matrix-only uninstall door.
  el.querySelectorAll("button[data-mtxrm]").forEach(b =>
    b.onclick = () => uninstallMatrixTool(b.dataset.mtxrm, el));
  // JAG-498: collapse/expand a NAMESPACE group; the state is remembered across
  // renders and page loads (localStorage).
  el.querySelectorAll("[data-group]").forEach(g =>
    g.querySelector(".tg-head").onclick = (e) => {
      if (e.target.closest("button")) return;   // the group buttons keep their job
      const body = g.querySelector(".tg-body"), caret = g.querySelector(".tg-caret");
      const isOpen = body.style.display !== "none";
      body.style.display = isOpen ? "none" : "block";
      if (caret) caret.textContent = isOpen ? "▸" : "▾";
      _open[g.dataset.group] = !isOpen;
      try { localStorage.setItem("longrun:toolGroups", JSON.stringify(_open)); } catch (_e) { /* private mode */ }
    });
  // JAG-511: remember which ORIGIN sections are open.
  // 2026-11-16: the tools filter opens a section to reveal its matches; that is a
  // view state, not the operator's choice, so it must not overwrite the stored flag.
  let _suppressToolOpenPersist = false;
  el.querySelectorAll("details.tg-origin").forEach(d =>
    d.addEventListener("toggle", () => {
      if (_suppressToolOpenPersist) return;
      _openO[d.dataset.origin] = d.open;
      try { localStorage.setItem("longrun:toolOrigins", JSON.stringify(_openO)); } catch (_e) { /* private mode */ }
    }));
  // JAG-498: set ONE approval policy for EVERY tool of the group (one request).
  el.querySelectorAll("button[data-gap]").forEach(b =>
    b.onclick = () => {
      const cur = b.dataset.gcur;
      const next = nextApprovalKind(cur);
      const names = (groups.get(b.dataset.gap) || []).map(t => t.name || t.id);
      api("POST", "/api/tools", { tools: names, approval: next })
        .then(() => api("GET", "/api/tools")).then(d2 => renderTools(el, d2));
    });
  // JAG-498: enable/disable the WHOLE group in one request.
  el.querySelectorAll("button[data-gbulk]").forEach(b =>
    b.onclick = () => {
      const names = (groups.get(b.dataset.gbulk) || []).map(t => t.name || t.id);
      api("POST", "/api/tools", { tools: names, enabled: b.dataset.gon !== "1" })
        .then(() => api("GET", "/api/tools")).then(d2 => renderTools(el, d2));
    });
  // JAG-463: ONE request enables/disables EVERY tool (native + external MCP).
  el.querySelectorAll("button[data-bulk]").forEach(b =>
    b.onclick = () => api("POST", "/api/tools",
      b.dataset.bulk === "enable" ? { enable_all: true } : { disable_all: true })
      .then(() => api("GET", "/api/tools")).then(d2 => renderTools(el, d2)));
  // JAG-451: cycle a category approval policy: auto -> required -> denied -> auto.
  el.querySelectorAll("button[data-kind]").forEach(b =>
    b.onclick = () => {
      const cur = b.textContent.replace("⟳", "").trim();
      const next = nextApprovalKind(cur);
      api("POST", "/api/tools", { approvals: { kinds: { [b.dataset.kind]: next } } })
        .then(() => api("GET", "/api/tools")).then(d2 => renderTools(el, d2));
    });
  /* 2026-11-16 (operator): the Tools page had no way to find one tool among the
     hundreds. The filter is client-side and hides ONLY what the tree already shows:
     a row survives when the query matches its name/description/origin/access, a
     namespace and an origin section disappear when nothing inside them matches, and
     a collapsed group is opened so its matches are actually visible (the open state
     is restored when the query is cleared, and never persisted). */
  const _applyToolsFilter = (raw) => {
    const body = el.querySelector("#toolsBody");
    if (!body) return;
    const query = String(raw || "").trim().toLowerCase();
    const words = query ? query.split(/\s+/).filter(Boolean) : [];
    const active = words.length > 0;
    let shown = 0;
    body.querySelectorAll(".tool-row").forEach(row => {
      const hay = row.dataset.hay || "";
      const hit = !active || (words.length === 1
        ? _toolSearchScore(row.dataset.name, hay, query) > 0
        : words.every(w => hay.includes(w)));
      row.hidden = !hit;
      if (hit) shown++;
    });
    body.querySelectorAll(".card[data-group]").forEach(card => {
      const tb = card.querySelector(".tg-body"), caret = card.querySelector(".tg-caret");
      const any = Array.from(card.querySelectorAll(".tool-row")).some(r => !r.hidden);
      card.hidden = !any;
      if (!tb) return;
      if (active) {
        if (tb.dataset.searchWas === undefined) tb.dataset.searchWas = tb.style.display === "none" ? "0" : "1";
        tb.style.display = "block";
        if (caret) caret.textContent = "▾";
      } else if (tb.dataset.searchWas !== undefined) {
        const was = tb.dataset.searchWas === "1";
        tb.style.display = was ? "block" : "none";
        if (caret) caret.textContent = was ? "▾" : "▸";
        delete tb.dataset.searchWas;
      }
    });
    body.querySelectorAll("details.tg-origin").forEach(det => {
      const any = Array.from(det.querySelectorAll(".tool-row")).some(r => !r.hidden);
      det.hidden = !any;
      if (active) {
        if (det.dataset.searchWas === undefined) det.dataset.searchWas = det.open ? "1" : "0";
        if (!det.open) { _suppressToolOpenPersist = true; det.open = true; _suppressToolOpenPersist = false; }
      } else if (det.dataset.searchWas !== undefined) {
        const was = det.dataset.searchWas === "1";
        if (det.open !== was) { _suppressToolOpenPersist = true; det.open = was; _suppressToolOpenPersist = false; }
        delete det.dataset.searchWas;
      }
    });
    body.querySelectorAll("[data-flat]").forEach(w => {
      const any = Array.from(w.querySelectorAll(".tool-row")).some(r => !r.hidden);
      const note = w.querySelector("[data-flatnote]");
      if (note) note.hidden = active && !any;
    });
    const none = body.querySelector("#toolsNoMatch");
    if (none) none.hidden = !active || shown > 0;
    const match = el.querySelector("#toolsMatch");
    if (match) match.innerHTML = active
      ? "<b>" + shown + "</b> of " + body.querySelectorAll(".tool-row").length +
        " tools match “" + esc(query) + "”" : "";
  };
  const _toolsFilter = el.querySelector("#toolsFilter");
  if (_toolsFilter) {
    _toolsFilter.oninput = () => { _toolsQuery = _toolsFilter.value; _applyToolsFilter(_toolsQuery); };
    _toolsFilter.onkeydown = (e) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      _toolsFilter.value = ""; _toolsQuery = "";
      _applyToolsFilter("");
    };
    _applyToolsFilter(_toolsQuery);   // a re-render keeps the filter the operator typed
  }
  // JAG-488: save the sandbox block and re-probe (the pill updates on the next poll).
  gateEnroll(sandboxEl.querySelector("#sbxCard"));   // JAG-496: the sandbox form keeps Save dimmed until edited
  const sbSave = sandboxEl.querySelector("#sbxSave");
  if (sbSave) sbSave.onclick = async () => {
    const val = id => { const n = sandboxEl.querySelector(id); return n ? n.value : ""; };
    const body = { sandbox: {
      backend: val("#sbxBackend"), image: val("#sbxImage"),
      network: !!(sandboxEl.querySelector("#sbxNetwork") || {}).checked,
      timeout_secs: parseInt(val("#sbxTimeout"), 10),
      memory_mb: parseInt(val("#sbxMem"), 10),
      pids_limit: parseInt(val("#sbxPids"), 10),
      cpus: parseFloat(val("#sbxCpus")),
      workspace: val("#sbxWorkspace"),
    } };
    const m = sandboxEl.querySelector("#sbxMsg");
    const r = await api("POST", "/api/tools", body);
    if (!r || !r.ok) { if (m) m.textContent = "not saved — " + ((r && r.error) || "?"); return; }
    const pr = r.probe || {};
    if (m) m.textContent = pr.error ? ("saved, but: " + pr.error)
      : ("saved — backend " + (pr.backend || "?") + (pr.isolated ? " (isolated)" : " (host)"));
    const d2 = await api("GET", "/api/tools");
    renderTools(el, d2);
  };
  const apOutside = el.querySelector("#apOutside");
  if (apOutside) apOutside.onchange = () => scheduleApprovalSave(el);
  const apTimeout = el.querySelector("#apTimeout");
  if (apTimeout) {
    apTimeout.oninput = () => scheduleApprovalSave(el);
    apTimeout.onchange = () => scheduleApprovalSave(el);
  }
  const apMtxCb = el.querySelector("#apMatrixPromote");
  if (apMtxCb) apMtxCb.onchange = () => scheduleApprovalSave(el);
  const apMtxEn = el.querySelector("#apMatrixEnabled");
  if (apMtxEn) apMtxEn.onchange = () => scheduleApprovalSave(el);
  // 2026-11-17: the SECOND document check is a control of this card like any
  // other — un-wired it was decorative.
  const apAutoDocs = el.querySelector("#apAutoDocs");
  if (apAutoDocs) apAutoDocs.onchange = () => scheduleApprovalSave(el);
  const apNucUnlock = el.querySelector("#apNucleousUnlock");
  if (apNucUnlock) apNucUnlock.onchange = async () => {
    if (apNucUnlock.checked && !(await uiConfirm(
      "Unlock writes into the Nucleous?",
      "This unlocks src/longrun, webui, config, deploy, tests, docs, .longrun, "
      + "Global_rules.md / Project_rules.md, AGENTS.md.\n"
      + "The shell write-target gate, fs.write / fs.edit and the tamper-restore all stand down, "
      + "so the agent can rewrite the harness itself mid-run.",
      { okLabel: "enable", danger: true }))) {
      apNucUnlock.checked = false;
      return;
    }
    scheduleApprovalSave(el);
  };
  // JAG-491: per-tool ADVANCED policy (roots / deny / allow_hosts / auto_approve).
  el.querySelectorAll("button[data-adv]").forEach(b =>
    b.onclick = () => _toolAdvanced(el, b.dataset.adv, tools, b));
}

function _toolAdvanced(el, name, tools, btn) {
  const box = el.querySelector("#toolAdv");
  if (!box) return;
  const t = (tools || []).find(x => x.name === name) || {};
  const ta = (id, label, arr, hint) =>
    '<label style="width:100%"><span class="remaining">' + esc(label) + " — " + esc(hint) +
    '</span><textarea id="' + id + '" rows="2" spellcheck="false" ' +
    'style="width:100%;font-family:ui-monospace,monospace;font-size:12px">' +
    esc((arr || []).join("\n")) + "</textarea></label>";
  box.className = "card";
  box.innerHTML = '<div style="font-weight:600;margin-bottom:6px">⚙ ' + esc(name) +
    " · advanced policy</div>" +
    '<div class="remaining" style="margin-bottom:6px">One entry per line. Empty = the shipped default.</div>' +
    ta("advRoots", "roots", t.roots, "filesystem roots this tool may touch") +
    ta("advAuto", "auto_approve", t.auto_approve, "regexes approved without asking") +
    ta("advDeny", "deny", t.deny, "regexes never executed") +
    ta("advHosts", "allow_hosts", t.allow_hosts, "hosts http/browser may reach") +
    '<div class="u-df u-g6 u-mt6"><button class="ghost config-save" id="advSave" disabled title="no changes to save">save</button>' +
    '<button class="ghost" id="advClose">close</button></div>' +
    '<div class="remaining" id="advMsg"></div>';
  // 2026-12-11 (operator: "that gear button do nothing"): the editor used to sit at the
  // TOP of the panel, so on a 365-tool list a click deep in the list opened it tens of
  // thousands of pixels above the viewport — it looked dead. Anchor it under the row
  // that was clicked and bring it into view.
  const row = btn && btn.closest(".tool-row");
  if (row) {
    const desc = row.nextElementSibling;
    (desc && desc.classList.contains("remaining") ? desc : row).after(box);
    box.scrollIntoView({ block: "nearest" });
  }
  gateEnroll(box);   // JAG-496: an untouched advanced policy cannot be saved
  const lines = id => box.querySelector("#" + id).value.split("\n").map(s => s.trim()).filter(Boolean);
  box.querySelector("#advClose").onclick = () => { box.innerHTML = ""; box.className = ""; };
  box.querySelector("#advSave").onclick = async () => {
    const msg = box.querySelector("#advMsg");
    const r = await api("POST", "/api/tools", { tool: name,
      roots: lines("advRoots"), auto_approve: lines("advAuto"),
      deny: lines("advDeny"), allow_hosts: lines("advHosts") });
    if (!r || !r.ok) { if (msg) msg.textContent = "not saved — " + ((r && r.error) || "?"); return; }
    if (msg) msg.textContent = "saved";
    if (typeof toast === "function") toast(name + ": policy saved", "ok");
    renderTools(el, await api("GET", "/api/tools"));
  };
}

/* 2026-11-05 (operator: "Build permission page out of the tools e approval. Search
   diff of line between permission and approvals") — ONE page for the rules that
   decide what may EVER run, kept apart from Tools & approvals (which decides WHEN
   a human is asked) and from the right-hand Approvals panel (the cards waiting for
   you right now):

     · Hard blocks — matched against the call's subject and refused BEFORE any
       approval exists; approval mode FULL never lifts them.
     · Always ask — matched subjects that reach a human even in FULL (e.g. git push).
     · OFF tools — opt-in external tools that exist but are not enabled.

   Every control writes POST /api/tools, the same endpoint the ⚙ advanced editor
   uses: one truth about the policy, three views of it. */
function renderPermissions(el, d) {
  const tools = (d && d.tools) || d || [];
  if (!Array.isArray(tools)) { json_pre(el, d); return; }
  const pol = (d && d.policy) || {};
  const mode = String(pol.mode || "normal");
  // 2026-11-18 round 69: every rule shows its EVIDENCE, read from the SAME
  // /api/tools payload (`rule_firings` — no second fetch, no mirror). A rule that
  // fired is measured; one that never fired but names a proof is tested; one with
  // neither is the residue the operator audits or retires.
  const cov = (d && d.rule_firings) || {};
  const firedOf = cov.firings || {};
  const proofsOf = cov.never_fired_proof || {};
  const unprovenSet = new Set(cov.never_fired_unproven || []);
  const ev = (name, key, rule) => {
    const k = name + ":" + key + ":" + rule;
    const hit = firedOf[k];
    // 2026-11-18 round 79: the ledger keeps the refused input, so the evidence
    // tooltip names the call the rule actually blocked instead of only a count.
    const blk = hit && (hit.samples || []).length
      ? " — e.g. blocked: " + String(hit.samples[hit.samples.length - 1]) : "";
    if (hit && hit.n) return `<span class="perm-ev" title="fired ${hit.n} time(s) — measured${esc(blk)}"
      aria-label="fired ${hit.n} times${esc(blk)}">✓${hit.n > 1 ? hit.n : ""}</span>`;
    if (proofsOf[k]) return `<span class="perm-ev never" title="never fired — proven by ${esc(proofsOf[k])}"
      aria-label="never fired, proven by ${esc(proofsOf[k])}">◌</span>`;
    if (unprovenSet.has(k)) return `<span class="perm-ev unproven" title="never fired and no test proves it — audit or retire it"
      aria-label="never fired, unproven">◌!</span>`;
    return "";
  };
  const collect = key => {
    const out = [];
    tools.forEach((t, i) => (t[key] || []).forEach((rule, j) =>
      out.push({ i, j, key, name: String(t.name || "?"), rule: String(rule) })));
    return out;
  };
  // D-12 (operator, 2026-11-05: "i can delete hard blocks but never set them again
  // to defaults! if i delete a line of the defaults it can be put again, not lost
  // forever"): a shipped rule the operator removed is still known — the catalogue
  // sends `deny_default` / `always_ask_default` from config/tools.yaml — so it is
  // listed as recoverable instead of vanishing.
  const missing = key => {
    const out = [];
    tools.forEach((t, i) => {
      const cur = t[key] || [];
      (t[key + "_default"] || []).forEach(rule => {
        if (cur.indexOf(String(rule)) < 0) {
          out.push({ i, key, name: String(t.name || "?"), rule: String(rule) });
        }
      });
    });
    return out;
  };
  const list = (items, key, empty) => items.length ? items.map(r =>
    `<div class="perm-row">
       <span class="perm-name" title="${esc(r.name)}">${esc(r.name)}</span>
       ${ev(r.name, key, r.rule)}
       <code class="perm-rule" title="${esc(r.rule)}">${esc(r.rule)}</code>
       <button class="ghost" data-permrm="${key}:${r.i}:${r.j}" aria-label="remove rule" title="remove this rule">✕</button>
     </div>`).join("") : `<div class="remaining">${empty}</div>`;
  const recover = (items, key) => !items.length ? "" :
    `<details class="perm-miss">
       <summary class="remaining">${items.length} shipped default(s) removed — put them back</summary>
       ${items.map(r =>
         `<div class="perm-row">
            <span class="perm-name" title="${esc(r.name)}">${esc(r.name)}</span>
            <code class="perm-rule" title="${esc(r.rule)}">${esc(r.rule)}</code>
            <button class="ghost" data-permrest="${r.i}:${key}" data-rule="${esc(r.rule)}"
              aria-label="restore this default" title="put this shipped rule back">↺</button>
          </div>`).join("")}
       <div class="perm-row">
         <span class="remaining">all of them at once:</span>
         <button class="ghost" data-permreset="${key}" aria-label="restore shipped defaults"
           title="restore the shipped list of every tool above">↺ all</button>
       </div>
     </details>`;
  const off = tools.map((t, i) => ({ i, t })).filter(x => x.t.enabled === false);
  // 2026-11-18 round 80: the SAME ledger also stages undeclared arguments (R4): a
  // call carrying one still RUNS today, with the argument dropped, and the counter
  // is the evidence that decides whether the refusal may ship. The page showed the
  // rules and never this half, so 14 recorded events were invisible (live payload,
  // 2026-11-18). It is history as much as evidence: an entry naming a field the tool
  // accepts today is what the staging caught before the schema learned it.
  const unArg = Object.entries(cov.unknown_args || {}).map(([k, v]) => {
    const at = k.indexOf(":unknown_arg:");
    return { tool: at < 0 ? k : k.slice(0, at),
             what: at < 0 ? "" : k.slice(at + ":unknown_arg:".length),
             // Round 81: the record keeps the call that carried the argument.
             sample: ((v && v.samples) || []).slice(-1)[0] || "",
             n: Number((v && v.n) || 0) };
  }).sort((a, b) => b.n - a.n || a.tool.localeCompare(b.tool));
  // Round 82 (A54 reproduction, 2026-11-18: 16 entries, the two with a call at n=1,
  // both cut by the cap): a row that names a call is the evidence the block exists
  // for, so it is selected FIRST; the remaining slots go to the busiest count-only
  // rows. Selection, not sort order: the earlier fix put the evidence last and then
  // sliced it away again.
  const unShown = unArg.filter(u => u.sample)
    .concat(unArg.filter(u => !u.sample)).slice(0, 10);
  const unArgBlock = !unArg.length ? "" : `<details class="card perm-card">
       <summary class="remaining">${unArg.length} undeclared-argument event(s) recorded — staged, not refused</summary>
       <div class="remaining perm-legend">Each row is a call that <b>ran</b> with an argument its tool does not
         declare: the argument is dropped, the call goes on. These counters decide whether the
         unknown-argument refusal may ship; a row naming a field the tool accepts today is history.</div>
       ${unShown.map(u => `<div class="perm-row">
         <span class="perm-name" title="${esc(u.tool)}">${esc(u.tool)}</span>
         <span class="perm-ev" title="recorded ${u.n} time(s) — the call ran"
           aria-label="recorded ${u.n} times">×${u.n}</span>
         <code class="perm-rule" title="${esc(u.what)}${u.sample ? esc(" — e.g. call: " + u.sample) : ""}">${esc(u.what)}</code>
       </div>`).join("")}
       ${unArg.length > unShown.length ? `<div class="remaining">… and ${unArg.length - unShown.length} more — the full list is
         <code>GET /api/tools</code> → <code>rule_firings.unknown_args</code></div>` : ""}
     </details>`;
  // The same ledger, summed: what the page is about to show rule by rule. Absent
  // on a build without the ledger — say so instead of printing zeros.
  const nConf = Number(cov.configured_rules);
  const nNever = (cov.never_fired || []).length;
  const nUn = (cov.never_fired_unproven || []).length;
  const cover = Number.isFinite(nConf)
    ? `<div class="remaining perm-cover" id="permCoverage">
         <span>${nConf} rule(s)</span>
         <span class="perm-ev" title="this rule has fired — a measurement" aria-label="rules that fired">✓ ${Number(cov.fired_rules) || 0} fired</span>
         <span class="perm-ev never" title="never fired, but a test proves the rule" aria-label="rules never fired but proven">◌ ${nNever} never (${Math.max(0, nNever - nUn)} proven)</span>
         <span class="perm-ev unproven" title="never fired and no test proves it — audit or retire each one" aria-label="rules never fired and unproven">◌! ${nUn} unproven</span>
         <span class="perm-ev" title="a rule the ledger still remembers that the policy no longer has" aria-label="retired rules still in the ledger">∅ ${(cov.retired_rules || []).length} retired</span>
       </div>`
    : `<div class="remaining" id="permCoverage">no rule-firing ledger on this build — each rule's evidence appears after its first match</div>`;
  el.innerHTML =
    `<div class="card perm-card">
       <div class="set-t">🛡 Permissions · what may run at all</div>
       <div class="remaining perm-legend">Permissions are checked <b>before</b> approvals. A hard block never
         runs; an always-ask rule reaches you even with approval mode <b>${esc(mode)}</b>. The decisions waiting
         for you right now are in the Approvals panel, not here.</div>
       ${cover}
     </div>
     <h2>Hard blocks · refused, never executed</h2>
     <div class="card perm-card">${list(collect("deny"), "deny", "no hard blocks")}${recover(missing("deny"), "deny")}</div>
     <h2>Always ask · reaches you even in FULL</h2>
     <div class="card perm-card">${list(collect("always_ask"), "always_ask", "no always-ask rule")}${recover(missing("always_ask"), "always_ask")}</div>
     ${unArgBlock}
     <h2>Add a rule</h2>
     <div class="card perm-card">
       <div class="perm-add">
         <select id="permKind" class="inp" aria-label="rule type">
           <option value="deny">hard block — never runs</option>
           <option value="always_ask">always ask — even in FULL</option>
         </select>
         <select id="permTool" class="inp" aria-label="tool">
           ${tools.map((t, i) => `<option value="${i}">${esc(String(t.name || "?"))}</option>`).join("")}
         </select>
         <input id="permRule" class="inp" placeholder="regex, e.g. ^push" aria-label="rule">
         <button class="ghost" id="permAdd" aria-label="add rule" title="add this rule">+ add</button>
       </div>
       <div class="remaining" id="permMsg" role="status" aria-live="polite"></div>
     </div>
     <details class="card perm-card"><summary class="remaining">${off.length} tool(s) OFF (opt-in)</summary>
       <div class="remaining perm-legend">An external MCP tool is opt-in: it stays OFF until it is listed in the
         policy. Enabling it here writes the same setting as Tools &amp; approvals.</div>
       <div class="perm-off">${off.map(x =>
         `<button class="ghost" data-permon="${x.i}" title="enable ${esc(String(x.t.name || "?"))}">⏻ ${esc(String(x.t.name || "?"))}</button>`).join(" ")
         || '<span class="remaining">every tool is ON</span>'}</div>
     </details>`;
  const reload = async () => renderPermissions(el, await api("GET", "/api/tools"));
  el.querySelectorAll("button[data-permrm]").forEach(b => b.onclick = async () => {
    const parts = String(b.dataset.permrm).split(":");
    const key = parts[0], t = tools[Number(parts[1])] || {};
    const body = { tool: t.name };
    body[key] = (t[key] || []).filter((_, j) => j !== Number(parts[2]));
    const r = await api("POST", "/api/tools", body);
    const m = el.querySelector("#permMsg");
    if (!r || !r.ok) { if (m) m.textContent = "not saved — " + ((r && r.error) || "?"); return; }
    reload();
  });
  el.querySelectorAll("button[data-permrest]").forEach(b => b.onclick = async () => {
    const parts = String(b.dataset.permrest).split(":");
    const t = tools[Number(parts[0])] || {}, key = parts[1];
    const body = { tool: t.name };
    body[key] = (t[key] || []).concat([String(b.dataset.rule)]);
    const r = await api("POST", "/api/tools", body);
    const m = el.querySelector("#permMsg");
    if (!r || !r.ok) { if (m) m.textContent = "not restored — " + ((r && r.error) || "?"); return; }
    reload();
  });
  el.querySelectorAll("button[data-permreset]").forEach(b => b.onclick = async () => {
    const key = String(b.dataset.permreset || "deny");
    const byTool = {};
    missing(key).forEach(r => { byTool[r.i] = 1; });
    const m = el.querySelector("#permMsg");
    for (const i of Object.keys(byTool)) {
      const r = await api("POST", "/api/tools", { tool: (tools[Number(i)] || {}).name, reset: [key] });
      if (!r || !r.ok) { if (m) m.textContent = "not restored — " + ((r && r.error) || "?"); return; }
    }
    reload();
  });
  el.querySelectorAll("button[data-permon]").forEach(b => b.onclick = async () => {
    const t = tools[Number(b.dataset.permon)] || {};
    await api("POST", "/api/tools", { tool: t.name, enabled: true });
    reload();
  });
  const add = el.querySelector("#permAdd");
  if (add) add.onclick = async () => {
    const kind = String((el.querySelector("#permKind") || {}).value || "deny");
    const sel = el.querySelector("#permTool"), inp = el.querySelector("#permRule");
    const t = tools[Number(sel && sel.value)] || {};
    const rule = String((inp && inp.value) || "").trim();
    const m = el.querySelector("#permMsg");
    if (!rule) { if (m) m.textContent = "write the regex first"; return; }
    const cur = t[kind] || [];
    if (cur.indexOf(rule) >= 0) { if (m) m.textContent = "already there"; return; }
    const body = { tool: t.name };
    body[kind] = cur.concat([rule]);
    const r = await api("POST", "/api/tools", body);
    if (!r || !r.ok) { if (m) m.textContent = "not saved — " + ((r && r.error) || "?"); return; }
    reload();
  };
}

function renderSelf(el, d) {
  if (!d || typeof d !== "object") { json_pre(el, d); return; }
  const rows = [];
  const pick = (k, label) => { if (d[k] != null && d[k] !== "") rows.push([label, d[k]]); };
  pick("name", "name"); pick("version", "version"); pick("repo_path", "repo"); pick("data_dir", "data");
  pick("router", "router"); pick("port", "port");
  if (d.service && d.service.restart_cmd) rows.push(["restart", d.service.restart_cmd]);
  // 6142e7117962: label and value share ONE line (every row used to cost two), and the
  // author is the handle only — the operator asked for `@jagones84` as a link,
  // not a full name he does not use anywhere else.
  el.innerHTML = rows.map(([l, v]) =>
    '<div class="self-row"><span class="remaining">' + esc(l) + '</span>' +
    '<code title="' + _attr(String(v)) + '">' + esc(v) + "</code></div>").join("") +
    '<div class="remaining u-mt6"><a href="https://github.com/jagones84" target="_blank" ' +
    'rel="noopener noreferrer">@jagones84</a></div>';
}

function renderProviders(el, d) {
  const provs = (d && d.providers) || [];
  if (!Array.isArray(provs) || !provs.length) { json_pre(el, d); return; }
  el.innerHTML = provs.filter(Boolean).map(p => {
    const models = (p.models || []).map(m => m && m.loaded ? `<b>${esc(m.id)}</b>` : esc(m && m.id)).join(", ");
    return `<div class="card" style="padding:6px 8px;margin-bottom:6px"><div style="font-weight:600">${esc(p.name || p.id || "?")}</div>` +
      `<div class="remaining">${esc(p.base_url || "")}</div>` +
      (models ? `<div class="remaining" style="word-break:break-all">${models}</div>` : "") + `</div>`;
  }).join("");
}

/* ---- JAG-108: user-managed external MCP servers (engine = server /api/mcp/*) ---- */
/* JAG-150: catalog of known servers = the "marketplace" other harnesses ship.
   Entries without `needs` install in one click; the others prefill the form so
   the user only fills the missing path/token. */
let _mcpRuntime = {};   // JAG-464: {npx:false, ...} — which launchers exist on the host
const MCP_CATALOG = [
  { name: "filesystem", transport: "stdio", command: "npx",
    args: ["-y", "@modelcontextprotocol/server-filesystem"],
    desc: "Read/write files in local folders",
    needs: "append the folder path to the args" },
  { name: "github", transport: "http", url: "https://api.githubcopilot.com/mcp/",
    headers: { Authorization: "Bearer ${GITHUB_TOKEN}" },
    desc: "Official GitHub MCP server — issues, PRs, repos, Actions, code search",
    needs: "set GITHUB_TOKEN in Settings > Keys first" },
  { name: "memory", transport: "stdio", command: "npx",
    args: ["-y", "@modelcontextprotocol/server-memory"],
    desc: "Persistent knowledge-graph memory (entities + relations)" },
  { name: "sequential-thinking", transport: "stdio", command: "npx",
    args: ["-y", "@modelcontextprotocol/server-sequential-thinking"],
    desc: "Dynamic step-by-step reasoning" },
  { name: "context7", transport: "stdio", command: "npx",
    args: ["-y", "@upstash/context7-mcp"],
    desc: "Up-to-date library and framework documentation" },
  { name: "playwright", transport: "stdio", command: "npx",
    args: ["-y", "@playwright/mcp@latest"],
    desc: "Browser automation (Playwright)" },
  { name: "everything", transport: "stdio", command: "npx",
    args: ["-y", "@modelcontextprotocol/server-everything"],
    desc: "Demo server exposing every MCP primitive" },
];
function renderMcpCatalog() {
  const box = $("mcpCatalog"); if (!box) return;
  const rt = _mcpRuntime || {};
  box.innerHTML = "";
  MCP_CATALOG.forEach((p, i) => {
    const row = document.createElement("div");
    row.className = "card";
    row.style.cssText = "padding:6px 8px;margin-bottom:6px;display:flex;gap:8px;align-items:center";
    const info = document.createElement("div"); info.style.cssText = "flex:1;min-width:0";
    const t = document.createElement("div"); t.style.fontWeight = "600"; t.textContent = p.name;
    const s = document.createElement("div"); s.className = "remaining"; s.style.wordBreak = "break-all";
    const _noLaunch = !!p.command && rt[p.command] === false;
    s.textContent = p.desc + (p.needs ? (" · requires: " + p.needs) : "")
      + (_noLaunch ? (" · ⚠ no " + p.command + " on this host — install it first") : "");
    if (_noLaunch) s.style.color = "var(--warn)";
    info.append(t, s);
    const b = document.createElement("button"); b.className = "ghost";
    b.textContent = "＋ add";
    // JAG-464: never offer a one-click install whose launcher is missing — it would
    // just add ANOTHER permanently-red row.
    b.disabled = _noLaunch;
    if (_noLaunch) b.title = p.command + " is not installed on this host";
    b.onclick = () => mcpAddPreset(i);
    row.append(info, b);
    box.appendChild(row);
  });
}
function mcpPresetSnippet(p) {
  const s = (p.transport === "http")
    ? { url: p.url || "" }
    : { command: p.command || "", args: p.args || [] };
  // JAG-161: remote presets (e.g. GitHub) carry auth headers with ${VAR} refs.
  if (p.transport === "http" && p.headers) s.headers = p.headers;
  const obj = { mcpServers: {} }; obj.mcpServers[p.name] = s;
  return JSON.stringify(obj, null, 2);
}
function mcpOpenSnippet(text, hint) {
  $("mcpJsonWin").hidden = false;
  $("mcpJsonText").value = text || "";
  $("mcpJsonMsg").textContent = hint || "";
  $("mcpJsonText").focus();
}
function mcpPrefill(i) {
  const p = MCP_CATALOG[i];
  let snip = mcpPresetSnippet(p);
  // JAG-464: Longrun does not provide MCP Roots, so filesystem needs an explicit
  // allowed directory before tools/list can succeed.
  if (p.name === "filesystem") {
    snip = JSON.stringify({ mcpServers: { filesystem: {
      command: "npx",
      args: ["-y", "@modelcontextprotocol/server-filesystem", "<absolute-allowed-directory>"] } } }, null, 2);
  }
  const hint = p.name === "filesystem"
    ? "replace the directory placeholder with a folder you explicitly want to expose"
    : (p.needs ? ("to complete · " + p.needs) : "");
  mcpOpenSnippet(snip, hint);
}
async function mcpAddPreset(i) {
  const p = MCP_CATALOG[i];
  if (p.needs) { mcpPrefill(i); return; }   // needs a token/path → complete the snippet
  $("mcpResult").textContent = "installing " + p.name + "…";
  const r = await api("POST", "/api/mcp/clients", mcpJsonSpec(p.name, p));
  $("mcpResult").textContent = r.error ? ("error: " + r.error) : ("installed: " + p.name);
  if (!r.error) loadMcpClients();
}
/* JAG-158: open the local mcp.json in the editor (hand-edit), else the JSON modal. */
async function openMcpFile() {
  try {
    const r = await api("POST", "/api/mcp/local-file", {});
    const p = r && r.path;
    if (p && window.SparkEditor) {
      if (SparkEditor.ensureOpen) SparkEditor.ensureOpen();
      SparkEditor.open(p);
      return;
    }
  } catch (e) { /* fall through */ }
  openMcpJson();
}
async function loadMcpClients() {
  try {
    const d = await api("GET", "/api/mcp/clients");
    const cs = d.clients || {};
    _mcpRuntime = d.runtime || {};   // JAG-464: npx/uvx/node presence on the host
    if (typeof renderMcpCatalog === "function") renderMcpCatalog();
    const names = Object.keys(cs);
    const broken = names.filter(n => {
      const c = cs[n] || {};
      // JAG-464: flag client errors, missing launchers, and connected servers with no tools.
      return c.enabled && (c.error || c.launcher_ok === false
        || (c.connected && !(c.tools > 0)));
    });
    $("mcpSummary").textContent = names.length + " configured · "
      + (d.external_tools || 0) + " external tools"
      + (broken.length ? (" · ⚠ " + broken.length + " not working") : "");
    const box = $("mcpList"); box.innerHTML = "";
    if (!names.length) {
      const e = document.createElement("div"); e.className = "remaining";
      e.textContent = "no MCP server configured"; box.appendChild(e); return;
    }
    names.forEach(n => {
      const c = cs[n];
      const row = document.createElement("div");
      row.className = "card";
      row.style.cssText = "padding:6px 8px;margin-bottom:6px;display:flex;gap:8px;align-items:center";
      const dot = document.createElement("span");
      dot.textContent = c.connected ? "●" : (c.enabled ? "◐" : "○");
      const info = document.createElement("div"); info.style.cssText = "flex:1;min-width:0";
      const title = document.createElement("div"); title.style.fontWeight = "600"; title.textContent = n;
      const sub = document.createElement("div"); sub.className = "remaining"; sub.style.wordBreak = "break-all";
      const _empty = !(c.tools > 0);
      const _zero = c.connected && _empty;
      const _zeroHint = n.toLowerCase() === "filesystem"
        ? "connected but exposes 0 tools — check its allowed-directory argument and server logs"
        : "connected but exposes 0 tools — inspect server capabilities and logs";
      const _filesystemListFailure = n.toLowerCase() === "filesystem" && _empty
        && String(c.error || "").startsWith("tools/list");
      const _errorHint = c.error
        ? (c.error + (_filesystemListFailure
          ? " — check its allowed-directory argument and server logs" : ""))
        : "";
      const _hint = c.error ? (" · ⚠ " + _errorHint)
        : (c.launcher_ok === false ? (" · ⚠ " + (c.command || "command") + " is not installed on this host")
           : (_zero ? (" · ⚠ " + _zeroHint) : ""));
      // Provenance: an installed server carries the marketplace RECORD's label;
      // a pasted one has none and gets no badge.
      const _where = c.market
        ? '<span class="sk-badge sk-market" title="' +
          esc("catalogue: " + (c.market.origin || "")) + '">' +
          esc(c.market.origin_label || "marketplace") + "</span>"
        : "";
      // A server installed as a plugin member names its plugin, so the row says
      // where the server came from even though its owner is the MCP document.
      const _from = (c.market && c.market.plugin) ? esc("from " + c.market.plugin + " · ") : "";
      sub.innerHTML = _where + (_where ? " · " : "") + _from +
        esc((c.transport === "stdio"
        ? ((c.command || "") + " " + ((c.args || []).join(" ")))
        : (c.url || "")) + " · " + (c.tools || 0) + " tool" + _hint);
      if (_hint) sub.style.color = "var(--warn)";
      info.append(title, sub);
      const edit = document.createElement("button"); edit.className = "ghost"; edit.textContent = "✎";
      edit.onclick = () => editMcp(n);
      // JAG-536: the door to POST /api/mcp/clients/test — connect once WITHOUT
      // saving and report the tools the server really exposes.
      const test = document.createElement("button"); test.className = "ghost"; test.textContent = "⚡";
      test.title = "test this server: connect once WITHOUT saving and report the tools it exposes";
      test.onclick = () => testMcpClient(n, c);
      const del = document.createElement("button"); del.className = "ghost"; del.innerHTML = uiIcon("trash");
      del.onclick = () => removeMcpClient(n);
      row.append(dot, info, edit, test, del);
      box.appendChild(row);
    });
  } catch (e) { $("mcpSummary").textContent = "error: " + e; }
}
/* JAG-158: the row "✎" opens the local mcp.json in the editor (no more form). */
function editMcp() { openMcpFile(); }
async function removeMcpClient(name) {
  if (!(await confirmDelete("remove MCP server '" + name + "'?"))) return;
  const r = await api("POST", "/api/mcp/clients/remove", { name: name });
  $("mcpResult").textContent = r.ok ? ("removed: " + name) : "error";
  loadMcpClients();
}
/* JAG-536: validate a server BEFORE saving it — connect once, read the tool list,
   drop the connection. The spec is the stored one, so this tests what is live. */
async function testMcpClient(name, spec) {
  const box = $("mcpResult");
  box.textContent = "testing " + name + "…";
  try {
    const r = await api("POST", "/api/mcp/clients/test", Object.assign({ name: name }, spec || {}));
    if (r && r.ok) {
      const names = r.tools || [];
      box.textContent = "✓ " + name + " — " + (r.count || 0) + " tool(s), connection only "
        + "(tools not executed)"
        + (names.length ? ": " + names.slice(0, 8).join(", ") + (names.length > 8 ? " …" : "") : "");
    } else {
      box.textContent = "✗ " + name + " — " + ((r && r.error) || "test failed");
    }
  } catch (e) { box.textContent = "✗ " + name + " — " + e; }
}
async function reloadMcp() {
  $("mcpResult").textContent = "reloading…";
  try {
    const r = await api("POST", "/api/mcp/reload", {});
    $("mcpResult").textContent = "reloaded " + Object.keys(r.clients || {}).length + " clients";
    loadMcpClients();
  } catch (e) { $("mcpResult").textContent = "error: " + e; }
}
/* JAG-152: expose the final `mcpServers` JSON (read/copy it, or paste your own
   and import it) — Trae-style "configure manually". */
function mcpClientsToJson(cls) {
  const out = {};
  Object.keys(cls || {}).forEach(n => {
    const c = cls[n] || {};
    if (c.transport === "http") {
      out[n] = { url: c.url || "" };
      if (c.headers && Object.keys(c.headers).length) out[n].headers = c.headers;
    } else {
      out[n] = { command: c.command || "", args: Array.isArray(c.args) ? c.args : [] };
      if (c.env && Object.keys(c.env).length) out[n].env = c.env;
    }
  });
  return out;
}
function mcpJsonSpec(name, s) {
  s = s || {};
  if (s.url || s.serverUrl || s.type === "http" || s.transport === "http") {
    const spec = { name: name, enabled: true, transport: "http", url: s.url || s.serverUrl || "" };
    if (s.headers && typeof s.headers === "object") spec.headers = s.headers;
    return spec;
  }
  const args = Array.isArray(s.args) ? s.args : (s.args ? String(s.args).split(/\s+/) : []);
  const spec = { name: name, enabled: true, transport: "stdio", command: s.command || "", args: args };
  if (s.env && typeof s.env === "object") spec.env = s.env;
  return spec;
}
async function openMcpJson() {
  const ta = $("mcpJsonText"), msg = $("mcpJsonMsg");
  msg.textContent = ""; ta.value = "loading…"; $("mcpJsonWin").hidden = false;
  try {
    const d = await api("GET", "/api/mcp/clients");
    ta.value = JSON.stringify({ mcpServers: mcpClientsToJson(d.clients || {}) }, null, 2);
  } catch (e) { ta.value = ""; msg.textContent = "error: " + e; }
  gateEnroll($("mcpJsonWin"));   // JAG-496: confirm stays blocked until the pasted text differs
  ta.focus();
}
function closeMcpJson() { $("mcpJsonWin").hidden = true; }
async function copyMcpJson() {
  const ta = $("mcpJsonText"), msg = $("mcpJsonMsg"), v = ta.value || "";
  try { await navigator.clipboard.writeText(v); }
  catch (e) { ta.select(); document.execCommand("copy"); }
  msg.textContent = "copied ✓ (" + v.length + " chars)";
}
async function applyMcpJson() {
  const msg = $("mcpJsonMsg"); let obj;
  try { obj = JSON.parse($("mcpJsonText").value || "{}"); }
  catch (e) { msg.textContent = "invalid JSON: " + e.message; return; }
  const servers = (obj && obj.mcpServers) ? obj.mcpServers : obj;
  if (!servers || typeof servers !== "object" || Array.isArray(servers)) { msg.textContent = "expected an object { mcpServers: { … } }"; return; }
  const names = Object.keys(servers);
  if (!names.length) { msg.textContent = "no server to apply"; return; }
  msg.textContent = "applying " + names.length + "…";
  let ok = 0; const fail = [];
  for (const n of names) {
    try {
      const r = await api("POST", "/api/mcp/clients", mcpJsonSpec(n, servers[n]));
      if (r && r.error) fail.push(n + ": " + r.error); else ok++;
    } catch (e) { fail.push(n + ": " + e); }
  }
  await loadMcpClients();
  msg.textContent = "applied " + ok + "/" + names.length + (fail.length ? (" · errors → " + fail.join("; ")) : " · ok");
  if (!fail.length) setTimeout(closeMcpJson, 800);
}

/* ---- JAG-109: skills panel + '/' autocomplete (engine = /api/skills) ---- */
let _skillsCache = [];
/* 2026-11-22: WHEN the cache was filled, so a snapshot can go stale. `/skills`
   used to answer "no skills installed" from the boot-time list forever (see
   openSkillMenu); the picker now refreshes an empty/old cache before rendering. */
let _skillsLoadedAt = 0;
let _skillsSyncing = false;
const SKILLS_CACHE_TTL_MS = 30000;
function _skillsStale() {
  return !(_skillsCache || []).length ||
    (Date.now() - _skillsLoadedAt) > SKILLS_CACHE_TTL_MS;
}
/* HA-2 (lot H): the reachability block from the SAME /api/skills payload. Kept
   beside the cache so a re-render (filter typing) does not refetch. */
let _skillsDiscovery = null;
function _skillSearchScore(skill, query) {
  const name = String(skill.name || "").toLowerCase();
  const title = String(skill.title || "").toLowerCase();
  const desc = String(skill.description || "").toLowerCase();
  const extra = (String(skill.category || "") + " " + String(skill.path || "")).toLowerCase();
  if (!query) return 1;
  // SL-4: exact > prefix > contains — the three-level rank the frontier slash
  // panels use (a query that IS the name must never sort below a longer name that
  // merely starts with it).
  if (name === query) return 5;
  if (name.startsWith(query)) return 4;
  if (name.includes(query)) return 3;
  if (title.includes(query)) return 2;
  if (desc.includes(query) || extra.includes(query)) return 1;
  return 0;
}
function _rankSkills(skills, query) {
  return (skills || []).map(s => ({ s, k: _skillSearchScore(s, query) }))
    .filter(x => x.k > 0)
    .sort((a, b) => (b.k - a.k) || String(a.s.name).localeCompare(String(b.s.name)));
}
function renderSkills() {
  const box = $("skillsList"), summary = $("skillsSummary");
  if (!box || !summary) return;
  // Perf (2026-12-08): the Settings window is HIDDEN at boot, yet loadSkills() runs then
  // and used to build 400+ skill rows (3k+ nodes) into it — ~71% of the page's DOM for a
  // window nobody opened. Skip the DOM build while the window is closed; opening
  // Settings ▸ Skills runs loadSkills() again, reaching here with the window visible.
  const _sw = $("settingsWin");
  if (_sw && _sw.hidden) return;
  const query = String(($("skillsFilter") && $("skillsFilter").value) || "").trim().toLowerCase();
  const ranked = _rankSkills(_skillsCache, query);
  const matches = ranked.map(x => x.s);
  // JAG-511: four provenance buckets, and NOTHING is called "built-in" any more.
  // The folders under skills/<category>/ ship with the repo but are operator-added
  // content, not harness built-ins — they are "registered". Only the two machine
  // buckets (skills/created and .Matrix/skills) are generated, and Matrix is a
  // SEPARATE zone because it lives outside the Nucleous.
  const auto = matches.filter(s => s.auto && !s.matrix && !s.market);
  const matrix = matches.filter(s => s.matrix && !s.market);
  const local = matches.filter(s => s.local && !s.market);
  // A skill installed from a catalogue: `/api/skills` joins the marketplace RECORD,
  // so this bucket says WHICH catalogue (Bundled, ClawHub, your own URL…). Without
  // the join a ClawHub skill looked exactly like an operator upload.
  const market = matches.filter(s => s.market);
  const core = matches.filter(s => !s.auto && !s.local && !s.matrix && !s.market);
  summary.innerHTML = query
    ? "<b>" + matches.length + "</b> of " + _skillsCache.length + " skills match “" + esc(query) + "”"
    : _skillsCache.length + " skills · <b>" + auto.length + "</b> self-generated · " +
      matrix.length + " matrix · " + local.length + " uploaded · " +
      market.length + " marketplace · " + core.length + " registered";
  // HA-2 (lot H): one suffix, only when something is wrong: a skill whose
  // description never surfaces it is invisible while idle. Names on click.
  if (_skillsDiscovery) {
    const _no = (_skillsDiscovery.never_opened || []).length;
    const _nd = (_skillsDiscovery.missing_description || []).length;
    if (_no || _nd) {
      summary.innerHTML += ' · <span style="cursor:help" title="' +
        esc(_no + " skill(s) never opened (shared attribution ledger)" +
            (_nd ? "; " + _nd + " without a description, so nothing can rank them" : "") +
            " — read-only advice, nothing is disabled") + '">never opened ' + _no +
        (_nd ? " · no description " + _nd : "") + "</span>";
    }
  }
  box.innerHTML = "";
  if (query && !matches.length) {
    box.innerHTML = '<div class="remaining">No skills match “' + esc(query) + '”.</div>';
    return;
  }
  const rowEl = s => {
    const row = document.createElement("div");
    row.className = "card skillrow";
    row.style.cssText = "padding:6px 8px;margin-bottom:6px;display:flex;gap:8px;align-items:center";
    row.title = "click to open " + (s.path || "SKILL.md") + " in the editor";
    row.onclick = () => openSkillInEditor(s.name);
    // 2026-11-01: the coloured provenance dot said what the badge below already
    // says (four buckets), so it was a second truth AND the only saturated pixel
    // in the row. The badge carries it.
    const info = document.createElement("div"); info.style.cssText = "flex:1;min-width:0";
    const t = document.createElement("div"); t.style.fontWeight = "600"; t.textContent = s.name;
    const badge = s.market ? '<span class="sk-badge sk-market"' +
        (s.market.plugin ? ' title="' + esc("installed by plugin " + s.market.plugin) + '"' : "") +
        ">" + esc(s.market.origin_label || "marketplace") + '</span>'
      : (s.matrix ? '<span class="sk-badge sk-matrix">matrix</span>'
        : (s.auto ? '<span class="sk-badge sk-auto">self-generated</span>'
          : (s.local ? '<span class="sk-badge sk-user">uploaded</span>' : '<span class="sk-badge sk-core">registered</span>')));
    const sub = document.createElement("div"); sub.className = "remaining";
    sub.innerHTML = badge + esc(s.category || "") + " · " + esc(s.title || "") +
      (s.market && s.market.plugin ? ' · <b>from ' + esc(s.market.plugin) + "</b>" : "") +
      (s.path ? ' · <code>' + esc(s.path) + "</code>" : "");
    info.append(t, sub);
    const ins = document.createElement("button"); ins.className = "ghost"; ins.textContent = "/";
    ins.title = "use in chat";
    ins.onclick = e => { e.stopPropagation(); $("inp").value = "/" + s.name + " "; $("inp").focus(); };
    row.append(info, ins);
    if (s.local || s.market) {
      const del = document.createElement("button"); del.className = "ghost"; del.innerHTML = uiIcon("trash");
      del.onclick = async e => {
        e.stopPropagation();
        // A marketplace skill has a RECORD; removing only the files would leave
        // it behind as drift, so the record owns the removal (`?files=1`).
        // A skill that came with a PLUGIN is a member: the plugin is the unit, so
        // the confirm says so and the whole bundle goes.
        const plug = s.market && s.market.plugin;
        const ask = plug
          ? "remove skill '" + s.name + "'?\n\nIt came with plugin '" + plug +
            "': the WHOLE plugin is uninstalled, with its other skills and MCP servers."
          : "remove skill '" + s.name + "'?";
        if (!(await confirmDelete(ask))) return;
        if (s.market) await api("DELETE", "/api/market/installed/" + encodeURIComponent(s.market.id) + "?files=1");
        else await api("DELETE", "/api/skills/" + encodeURIComponent(s.name));
        loadSkills();
      };
      row.appendChild(del);
    }
    return row;
  };
  // JAG-511: collapsible sections (they are long lists; the operator asked for the
  // same fold/unfold behaviour the tool groups already have). Open state persists.
  let _open = {};
  try { _open = JSON.parse(localStorage.getItem("longrun:skillSections") || "{}") || {}; }
  catch (_e) { _open = {}; }
  const section = (key, title, list, note, openByDefault) => {
    if (query && !list.length) return;
    const open = (_open[key] === undefined) ? !!openByDefault : !!_open[key];
    const det = document.createElement("details");
    det.className = "sk-sec";
    det.open = open;
    det.innerHTML = '<summary class="remaining sk-sec-sum"><b>' + esc(title) + "</b> (" +
      list.length + ")" + (note ? " — " + esc(note) : "") + "</summary>";
    det.addEventListener("toggle", () => {
      _open[key] = det.open;
      try { localStorage.setItem("longrun:skillSections", JSON.stringify(_open)); } catch (_e) { /* ignore */ }
    });
    box.appendChild(det);
    if (!list.length) {
      const e = document.createElement("div"); e.className = "remaining u-mt4";
      e.textContent = key === "auto"
        ? "none — the harness has not mined + promoted any skill yet" : "none";
      det.appendChild(e);
      return;
    }
    list.forEach(s => det.appendChild(rowEl(s)));
  };
  section("market", "From the marketplace", market, "installed from a catalogue (bundled, or a synced registry)", true);
  section("auto", "Self-generated", auto, "mined by the harness and promoted into skills/created/", true);
  section("matrix", "Matrix", matrix, "live zone outside the Nucleous (<matrix dir>/skills) — promote to make it permanent", true);
  section("local", "Uploaded", local, "installed from a zip by you", true);
  section("core", "Registered", core, "skill folders present on disk (skills/<category>/)", false);
}
async function loadSkills() {
  _skillsSyncing = true;
  try {
    const d = await api("GET", "/api/skills");
    _skillsCache = d.skills || [];
    _skillsLoadedAt = Date.now();
    _skillsDiscovery = d.discovery || null;   // HA-2: same payload, no second call
    const search = $("skillsFilter");
    if (search) search.oninput = renderSkills;
    renderSkills();
    _renderCmdChips();   // the cache just arrived — re-grade any /skill already typed
  } catch (e) { $("skillsSummary").textContent = "error: " + e; }
  finally { _skillsSyncing = false; }
}
/* JAG-403e: a skill opens in the FILE EDITOR (like any other file), not a
   separate modal window. */
async function openSkillInEditor(name) {
  try {
    const d = await api("GET", "/api/skills/" + encodeURIComponent(name));
    if (!d || d.error || !d.name) { toast("cannot open skill: " + ((d && d.error) || name)); return; }
    openInEditor(d.abspath || d.path, { mode: "code" });
  } catch (e) { toast("error: " + e); }
}
async function installSkillZip() {
  const f = $("skillZip").files && $("skillZip").files[0];
  if (!f) { $("skillResult").textContent = "choose a .zip file"; return; }
  const qs = new URLSearchParams();
  if ($("skillName").value.trim()) qs.set("name", $("skillName").value.trim());
  if ($("skillOverwrite").checked) qs.set("overwrite", "1");
  $("skillResult").textContent = "uploading…";
  const r = await fetch("/api/skills/install?" + qs.toString(), {
    method: "POST",
    headers: { ...authHeaders(), "Content-Type": "application/zip" },
    body: f
  }).then(x => x.json()).catch(e => ({ error: String(e) }));
  $("skillResult").textContent = r.error ? ("error: " + r.error) : ("installed: " + r.name);
  if (!r.error) { loadSkills(); loadCtx(); }
}
/* ---- providers (JAG-112) ---- */
let _provCache = [];
/* JAG-536: POST /api/providers/reload — re-read the provider list + the model
   catalog from config and the live router. The door that was missing here. */
async function reloadProviders() {
  $("provResult").textContent = "reloading providers…";
  try {
    const r = await api("POST", "/api/providers/reload", {});
    await loadProviders();
    await loadModels();
    $("provResult").textContent = (r && r.error) ? ("error: " + r.error)
      : ("reloaded — " + _provCache.length + " provider(s)");
  } catch (e) { $("provResult").textContent = "error: " + e; }
}
async function loadProviders() {
  try {
    const d = await api("GET", "/api/providers");
    _provCache = d.providers || [];
    $("provSummary").textContent = _provCache.length + " provider · " +
      _provCache.reduce((n, p) => n + (p.models || []).length, 0) + " models · default: " +
      (d.default || "—");
    const box = $("provList"); box.innerHTML = "";
    _provCache.forEach(p => {
      const row = document.createElement("div");
      row.className = "prov-row";
      const head = document.createElement("div");
      head.style.cssText = "display:flex;gap:8px;align-items:center;cursor:pointer";
      head.title = "expand / collapse the model list";
      const caret = document.createElement("span"); caret.textContent = "▸";
      caret.style.cssText = "flex:0 0 auto;width:12px;text-align:center;color:var(--dim)";
      const dot = document.createElement("span");
      dot.textContent = p.reachable === false ? "⊘" : (p.configured === false ? "◐" : "●");
      dot.title = p.reachable === false ? "configured, endpoint unreachable"
        : (p.configured === false ? "no key" : "configured");
      const name = document.createElement("div"); name.style.cssText = "flex:1;min-width:0";
      const t = document.createElement("div"); t.style.fontWeight = "600";
      t.textContent = p.id + (p.local ? " · local" : "");
      const sub = document.createElement("div"); sub.className = "remaining";
      sub.textContent = (p.name || "") + " · " + (p.kind || "") + " · " + (p.base_url || "") +
        (p.configured === false ? " · no key" : (p.reachable === false ? " · unreachable" : "")) +
        "  (" + (p.models || []).length + " models)";
      name.append(t, sub);
      const test = document.createElement("button"); test.className = "ghost"; test.textContent = "test";
      test.title = "probe this provider now (GET /models with its key) and report OK or the reason";
      test.onclick = async () => {
        /* evo/webui-panels: the verdict line now lives below the list (always
           visible) and the probe can never leave it on "testing…" — a fetch
           throw used to skip the second write, so the click read as dead. */
        test.disabled = true;
        try {
          $("provResult").textContent = p.id + " · testing…";
          $("provResult").textContent = p.id + " · " + (await _provTestText(p.id));
        } catch (e) {
          $("provResult").textContent = p.id + " · FAIL · " + String((e && e.message) || e);
        } finally {
          test.disabled = false;
        }
      };
      const edit = document.createElement("button"); edit.className = "ghost"; edit.textContent = "✎";
      edit.title = "edit this provider — loads it into the form above the list";
      edit.setAttribute("aria-label", "edit provider " + p.id);
      edit.onclick = () => editProvider(p);
      const del = document.createElement("button"); del.className = "ghost"; del.innerHTML = uiIcon("trash");
      del.title = "remove this provider from config/providers.yaml";
      del.setAttribute("aria-label", "remove provider " + p.id);
      del.onclick = async () => {
        if (!(await confirmDelete("remove provider '" + p.id + "'?"))) return;
        try {
          const r = await api("DELETE", "/api/providers?id=" + encodeURIComponent(p.id));
          $("provResult").textContent = r.error ? ("error: " + r.error) : ("removed: " + p.id);
          loadProviders();
        } catch (e) {
          $("provResult").textContent = "error: " + String((e && e.message) || e);
        }
      };
      head.append(caret, dot, name, test, edit, del);
      // JAG-398: providers start COLLAPSED — click the row to reveal its models.
      const modelsBox = document.createElement("div");
      modelsBox.className = "prov-models";
      modelsBox.hidden = true;
      (p.models || []).forEach(m => {
        const ml = document.createElement("div");
        ml.className = "remaining";
        ml.style.cssText = "display:flex;gap:6px;align-items:center;margin-top:4px";
        const mid = document.createElement("span"); mid.style.flex = "1";
        mid.textContent = "• " + m.id + (m.context_length ? (" (" + m.context_length + ")") : "");
        const setdef = document.createElement("button"); setdef.className = "ghost"; setdef.textContent = "★";
        setdef.title = "set as default";
        setdef.onclick = async () => {
          try {
            const r = await api("POST", "/api/providers/default", { ref: m.ref });
            $("provResult").textContent = r.error ? ("error: " + r.error) : ("default: " + m.ref);
            loadProviders();
          } catch (e) {
            $("provResult").textContent = "error: " + String((e && e.message) || e);
          }
        };
        const rmdel = document.createElement("button"); rmdel.className = "ghost"; rmdel.textContent = "✕";
        rmdel.title = "remove model";
        rmdel.onclick = async () => {
          try {
            const r = await api("DELETE", "/api/providers/models?provider=" +
              encodeURIComponent(p.id) + "&model=" + encodeURIComponent(m.id));
            $("provResult").textContent = r.error ? ("error: " + r.error) : ("model removed: " + m.id);
            loadProviders();
          } catch (e) {
            $("provResult").textContent = "error: " + String((e && e.message) || e);
          }
        };
        ml.append(mid, setdef, rmdel);
        modelsBox.appendChild(ml);
      });
      head.onclick = (e) => {
        if (e.target.closest("button")) return;   // edit/delete keep their own action
        modelsBox.hidden = !modelsBox.hidden;
        caret.textContent = modelsBox.hidden ? "▸" : "▾";
      };
      row.appendChild(head);
      row.appendChild(modelsBox);
      box.appendChild(row);
    });
  } catch (e) { $("provSummary").textContent = "error: " + e; }
}
function editProvider(p) {
  $("provId").value = p.id || "";
  $("provName").value = p.name || "";
  $("provKind").value = p.kind || "openai";
  $("provUrl").value = p.base_url || "";
  $("provKeyEnv").value = p.key_env || "";
  $("provLocal").checked = !!p.local;
  $("provModels").value = (p.models || []).map(m => m.id + (m.context_length ? (":" + m.context_length) : "")).join(", ");
  $("provResult").textContent = "editing '" + p.id + "' — press save provider";
  // 2026-11-05: the editor is COLLAPSED inside the providers card, so editing a
  // row must reveal it — otherwise the click looked like it did nothing.
  const card = $("provCard");
  if (card) { card.open = true; card.scrollIntoView({ block: "nearest" }); }
  gateEnroll($("provCard"));   // JAG-496: baseline = the provider just loaded
}
/* JAG-512: what is ACTUALLY loaded right now (GET /api/hooks) — the form below only
   shows the editable table, which cannot tell the operator whether an overlay is
   shadowing the shipped file. */
async function loadHooksLive() {
  const box = $("hooksLive");
  if (!box) return;
  try {
    const d = await api("GET", "/api/hooks");
    const hs = d.hooks || [];
    const byEv = {};
    hs.forEach(h => { byEv[h.event] = (byEv[h.event] || 0) + 1; });
    const src = d.config || "";
    const overlayWin = String(src).indexOf("hooks.overlay") !== -1;
    const evLine = ["PreToolUse", "PostToolUse", "Stop"]
      .map(e => "<b>" + e + "</b> " + (byEv[e] || 0)).join(" · ");
    box.innerHTML =
      // 6142e7117962: the source line joined the header — `config/hooks.yaml (shipped)` or
      // `hooks.overlay.yaml (overlay)` right of the counts, full path in the tooltip.
      '<div class="u-df u-aic u-g8 u-fww"><b>' + hs.length + ' hook(s) loaded</b>' +
      '<span class="remaining u-f1">' + evLine + "</span>" +
      (src ? '<span class="remaining" title="' + _attr(src) + '">' +
        esc(String(src).split("/").slice(-1)[0]) + (overlayWin ? " · overlay wins" : " · shipped") +
        "</span>" : "") +
      '<button class="ghost" data-call="loadHooksLive" title="re-read the effective hook list">↻</button></div>' +
      (hs.length ? '<div class="u-mt6" style="font-size:11px;font-family:ui-monospace,monospace">' +
        hs.map(h => '<div class="remaining">' + esc(h.event) + " · " + esc(h.matcher || "(any)") +
          " · exit " + (h.block_on_fail ? "≠0 blocks" : "2 blocks") + " · " +
          esc(String(h.command).slice(0, 70)) + "</div>").join("") + "</div>"
        : '<div class="remaining u-mt6">no hook is active — every tool call runs bare</div>');
  } catch (e) { box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function loadRuntime() {
  const d = await api("GET", "/api/tools");
  const r = (d && d.runtime) || {};
  if ($("rtKgMax")) $("rtKgMax").value = r.keepgoing_max ?? 16;
  if ($("rtNoProg")) $("rtNoProg").value = r.no_progress_rounds ?? 2;
  if ($("rtBlkRep")) $("rtBlkRep").value = r.blocked_repeat_cap ?? 2;
  if ($("rtRepSuc")) $("rtRepSuc").value = r.repeat_success_cap ?? 3;
  if ($("rtFailRep")) $("rtFailRep").value = r.failed_repeat_cap ?? 3;
  if ($("rtModelErr")) $("rtModelErr").value = r.model_error_retries ?? 2;
  if ($("rtGoalUnv")) $("rtGoalUnv").value = r.goal_unverified_rounds ?? 4;
  if ($("rtWall")) $("rtWall").value = r.max_wall_secs ?? 7200;
  if ($("rtDepth")) $("rtDepth").value = r.subagent_max_depth ?? 3;
  if ($("rtParallel")) $("rtParallel").value = r.max_parallel_tools ?? 8;
  if ($("rtAuto")) $("rtAuto").checked = (r.autocontinue !== false);   // JAG-171
  if ($("rtKgMax")) gateEnroll($("rtKgMax").closest(".card"));   // JAG-496
}
async function saveRuntime() {
  await api("POST", "/api/tools", { runtime: {
    keepgoing_max: numField("rtKgMax", 16),
    no_progress_rounds: numField("rtNoProg", 2),
    blocked_repeat_cap: numField("rtBlkRep", 2),
    repeat_success_cap: numField("rtRepSuc", 3),
    failed_repeat_cap: numField("rtFailRep", 3),
    model_error_retries: numField("rtModelErr", 2),
    goal_unverified_rounds: numField("rtGoalUnv", 4),
    max_wall_secs: numField("rtWall", 7200),
    subagent_max_depth: numField("rtDepth", 3),
    max_parallel_tools: numField("rtParallel", 8),
    autocontinue: !!(($("rtAuto") || {}).checked),   // JAG-171
  }});
  who("ai", "✓ runtime updated");
  if ($("rtKgMax")) gateEnroll($("rtKgMax").closest(".card"));   // JAG-496: re-base after a save
}
async function loadVerifier() {
  const d = await api("GET", "/api/tools");
  const v = (d && d.verifier) || {};
  if ($("vfOn")) $("vfOn").checked = !!v.enabled;
  if ($("vfCmd")) $("vfCmd").value = v.command || "";
  if ($("vfTimeout")) $("vfTimeout").value = v.timeout_secs ?? 120;
  if ($("vfPaths")) $("vfPaths").value = (v.paths || []).join(", ");
  if ($("vfOn")) gateEnroll($("vfOn").closest(".card"));   // JAG-496
}
async function saveVerifier() {
  const paths = ($("vfPaths").value || "").split(",").map(s => s.trim()).filter(Boolean);
  await api("POST", "/api/tools", { verifier: {
    enabled: !!$("vfOn").checked,
    command: $("vfCmd").value,
    timeout_secs: numField("vfTimeout", 120),
    paths: paths,
  }});
  who("ai", "✓ verifier updated");
  if ($("vfOn")) gateEnroll($("vfOn").closest(".card"));   // JAG-496: re-base after a save
}
async function loadBudget() {
  const d = await api("GET", "/api/tools");
  const b = (d && d.budget) || {};
  if ($("bdMax")) $("bdMax").value = b.max_tokens_per_run ?? 0;
}
async function saveBudget() {
  await api("POST", "/api/tools", { budget: {
    max_tokens_per_run: numField("bdMax", 0),
  }});
  who("ai", "✓ run budget updated");
}
async function loadBestofn() {
  const d = await api("GET", "/api/tools");
  const b = (d && d.bestofn) || {};
  if ($("bnOn")) $("bnOn").checked = !!b.enabled;
  if ($("bnN")) $("bnN").value = b.n ?? 1;
  if ($("bnMin")) $("bnMin").value = b.min_score ?? 0;
  if ($("bnOn")) gateEnroll($("bnOn").closest(".card"));   // JAG-496
}
async function saveBestofn() {
  await api("POST", "/api/tools", { bestofn: {
    enabled: !!$("bnOn").checked,
    n: numField("bnN", 1),
    min_score: numField("bnMin", 0),
  }});
  who("ai", "✓ best-of-N updated");
  if ($("bnOn")) gateEnroll($("bnOn").closest(".card"));   // JAG-496: re-base after a save
}
async function loadGoalVerify() {
  const d = await api("GET", "/api/tools");
  const x = (d && d.goal_verify) || {};
  if ($("gvAcc")) $("gvAcc").checked = x.acceptance !== false;
  if ($("gvJudge")) $("gvJudge").checked = !!x.judge;
  if ($("gvModel")) $("gvModel").value = x.judge_model || "";
  if ($("gvRounds")) $("gvRounds").value = x.max_auto_rounds || 10;
}
async function saveGoalVerify() {
  await api("POST", "/api/tools", { goal_verify: {
    acceptance: !!($("gvAcc") || {}).checked,
    judge: !!($("gvJudge") || {}).checked,
    judge_model: ($("gvModel") || {}).value || "",
    max_auto_rounds: Math.max(1, Math.min(100,
      Number(($("gvRounds") || {}).value) || 10)),
  }});
  who("ai", "✓ goal verification updated");
}
async function loadTurnVerify() {
  const d = await api("GET", "/api/tools");
  const x = (d && d.turn_verify) || {};
  if ($("tvOn")) $("tvOn").checked = x.enabled !== false;
  if ($("tvMax")) $("tvMax").value = (x.max_rounds ?? 2);
  if ($("tvRemains")) $("tvRemains").checked = !!x.remains_loop;
  if ($("tvRemainsMax")) $("tvRemainsMax").value = (x.remains_max_rounds ?? 3);
  const sel = $("tvModel");
  if (sel) {
    const cur = x.model || "";
    if (cur && ![...sel.options].some(o => o.value === cur)) {
      sel.insertAdjacentHTML("afterbegin", '<option value="' + _attr(cur) + '">' + esc(cur) + '</option>');
    }
    if (cur) sel.value = cur;
  }
}
/* 2026-12-30 (operator: *"I think it resets to off automatically on restart; it doesn't
   remember the last state?"*): a PARTIAL save. The backend (`api_v02.py` turn_verify)
   already merges per key, so this card must send ONLY the field the operator just
   changed (`this` — the delegated data-change dispatcher applies the handler to the
   control that fired). Sending all five from the DOM re-wrote `remains_loop` from a
   checkbox whose state could be stale (the card is only filled by loadTurnVerify on
   the Models panel), which is exactly how a save of max-rounds silently flipped the
   loop off. `this` may be undefined when called programmatically — then nothing is
   sent rather than a guessed full block. */
const _TV_FIELDS = {
  tvOn: () => !!($("tvOn") || {}).checked,
  tvModel: () => ($("tvModel") || {}).value || "",
  tvMax: () => parseInt(($("tvMax") || {}).value, 10) || 0,
  tvRemains: () => !!($("tvRemains") || {}).checked,
  tvRemainsMax: () => parseInt(($("tvRemainsMax") || {}).value, 10) || 0,
};
const _TV_KEYS = { tvOn: "enabled", tvModel: "model", tvMax: "max_rounds",
                   tvRemains: "remains_loop", tvRemainsMax: "remains_max_rounds" };
async function saveTurnVerify() {
  const id = this && this.id;
  const key = _TV_KEYS[id];
  if (!key) { const el = $("tvResult"); if (el) el.textContent = "turn verifier: pick a field to save"; return; }
  await api("POST", "/api/tools", { turn_verify: { [key]: _TV_FIELDS[id]() } });
  const el = $("tvResult"); if (el) el.textContent = "\u2713 turn verifier updated";
}
async function loadDifficulty() {
  const d = await api("GET", "/api/tools");
  const x = (d && d.difficulty) || {};
  if ($("dfOn")) $("dfOn").checked = x.enabled !== false;
  if ($("dfEasy")) $("dfEasy").value = x.easy_n ?? 1;
  if ($("dfMed")) $("dfMed").value = x.medium_n ?? 2;
  if ($("dfHard")) $("dfHard").value = x.hard_n ?? 3;
  if ($("dfMedAt")) $("dfMedAt").value = x.medium_at ?? 0.35;
  if ($("dfHardAt")) $("dfHardAt").value = x.hard_at ?? 0.65;
  if ($("dfOn")) gateEnroll($("dfOn").closest(".card"));   // JAG-496
}
async function saveDifficulty() {
  await api("POST", "/api/tools", { difficulty: {
    enabled: !!$("dfOn").checked,
    easy_n: numField("dfEasy", 1),
    medium_n: numField("dfMed", 2),
    hard_n: numField("dfHard", 3),
    medium_at: numField("dfMedAt", 0.35),
    hard_at: numField("dfHardAt", 0.65),
  }});
  who("ai", "✓ difficulty updated");
  if ($("dfOn")) gateEnroll($("dfOn").closest(".card"));   // JAG-496: re-base after a save
}
async function loadSelfevolve() {
  const d = await api("GET", "/api/tools");
  const x = (d && d.skills_miner) || {};
  if ($("seMinLen")) $("seMinLen").value = x.min_len ?? 2;
  if ($("seMinCount")) $("seMinCount").value = x.min_count ?? 3;
  if ($("seMaxLen")) $("seMaxLen").value = x.max_len ?? 6;
  if ($("seCat")) $("seCat").value = x.category || "auto";
  if ($("seMinLen")) gateEnroll($("seMinLen").closest(".card"));   // JAG-496
}
async function saveSelfevolve() {
  await api("POST", "/api/tools", { skills_miner: {
    min_len: numField("seMinLen", 2),
    min_count: numField("seMinCount", 3),
    max_len: numField("seMaxLen", 6),
    category: $("seCat").value,
  }});
  who("ai", "✓ skills_miner updated");
  if ($("seMinLen")) gateEnroll($("seMinLen").closest(".card"));   // JAG-496: re-base after a save
}
async function loadReasoning() {
  const d = await api("GET", "/api/tools");
  const x = (d && d.reasoning) || {};
  if ($("reOn")) $("reOn").checked = !!x.enabled;
  if ($("reEffort") && x.effort) $("reEffort").value = x.effort;
  if ($("reFormat")) $("reFormat").value = x.format || "auto";
}
async function saveReasoning() {
  const r = await api("POST", "/api/tools", { reasoning: {
    enabled: !!$("reOn").checked,
    effort: $("reEffort").value,
    format: $("reFormat") ? $("reFormat").value : "auto",
  }});
  if ($("reResult")) $("reResult").textContent = r && r.error ? ("error: " + r.error)
    : (($("reOn").checked) ? ("on · " + $("reEffort").value) : "off");
  who("ai", "✓ thinking effort updated");
}
async function saveProvider() {
  const id = $("provId").value.trim();
  if (!id) { $("provResult").textContent = "id required"; return; }
  $("provAuthRecovery").hidden = true;
  const body = { id, kind: $("provKind").value || "openai", local: $("provLocal").checked };
  if ($("provName").value.trim()) body.name = $("provName").value.trim();
  if ($("provUrl").value.trim()) body.base_url = $("provUrl").value.trim();
  if ($("provKeyEnv").value.trim()) body.api_key_env = $("provKeyEnv").value.trim();
  const models = $("provModels").value.split(",").map(s => s.trim()).filter(Boolean).map(s => {
    const mm = s.match(/^(.*):(\d+)$/);
    return mm ? { id: mm[1].trim(), context_length: parseInt(mm[2], 10) } : { id: s };
  });
  if (models.length) body.models = models;
  const r = await api("POST", "/api/providers", body);
  if (r.error && /unauthorized|401|forbidden/i.test(String(r.error))) {
    _saveProviderDraft();
    $("provResult").textContent = "Provider was not saved.";
    $("provAuthRecovery").hidden = false;
    return;
  }
  $("provResult").textContent = r.error ? ("error: " + r.error) : ("saved: " + r.id);
  if (!r.error) {
    try { sessionStorage.removeItem("sf_provider_draft"); } catch (e) {}
    await loadProviders();
    await loadModels();
    gateEnroll($("provCard"));   // JAG-496: re-base after a save
    // v654: a save is not proof the provider works — probe it at once and say
    // OK (with the model count) or the reason it failed.
    $("provResult").textContent = "saved: " + r.id + " · testing…";
    $("provResult").textContent = "saved: " + r.id + " · " + (await _provTestText(r.id));
  }
}
/* v654: the ONE line the provider tester prints, used by the save path and by
   the per-provider button, so both read the same. Never throws — a probe that
   threw used to leave the button on "testing…" (no result in the WebUI). */
async function _provTestText(id) {
  try {
    const t = await api("POST", "/api/providers/test", { id });
    return t && t.ok ? _probeVerdict(true, (t.models || 0) + " models")
      : _probeVerdict(false, "", (t && t.error) || "no answer");
  } catch (e) {
    return _probeVerdict(false, "", String((e && e.message) || e));
  }
}
/* v655: ONE test button for every LLM picker in Settings ▸ Models, next to the
   embedding test — one builder, one handler, three mounts (no duplicated wiring).
   The probe is a REAL chat completion (max_tokens=1) on the selected ref, so the
   verdict is "OK · 1.2s" or "FAIL · <reason>", the same shape as the provider
   probe. */
function _llmTestBtn(getRef, out) {
  const b = document.createElement("button");
  b.className = "ghost";
  b.textContent = "test";
  b.title = "one real 1-token chat completion on this model — OK with the latency, or the reason it failed";
  b.onclick = async () => {
    const ref = getRef();
    if (!ref) { out.textContent = "no model selected"; return; }
    b.disabled = true;
    try {
      out.textContent = _modelShort(ref) + " · testing…";
      out.textContent = _modelShort(ref) + " · " + (await _modelTestText(ref));
    } catch (e) {
      out.textContent = _modelShort(ref) + " · FAIL · " + String((e && e.message) || e);
    } finally {
      b.disabled = false;
    }
  };
  return b;
}
/* v657: one verdict shape for every probe — `OK · <detail>` or `FAIL · <reason>`;
   the embedding test and the model test buttons spoke the same dialect by hand. */
function _probeVerdict(ok, okText, errText) {
  return ok ? ("OK · " + okText) : ("FAIL · " + (errText || "no answer"));
}
async function _modelTestText(ref) {
  try {
    const t = await api("POST", "/api/models/test", { ref });
    return t && t.ok ? _probeVerdict(true, ((t.latency_ms || 0) / 1000).toFixed(1) + "s")
      : _probeVerdict(false, "", (t && t.error) || "no answer");
  } catch (e) {
    return _probeVerdict(false, "", String((e && e.message) || e));
  }
}
function initLlmTestBtns() {
  ["compactionModel", "architectModel", "researchModelSettings"].forEach(id => {
    const sel = $(id);
    if (!sel || sel.parentNode.querySelector("[data-llm-test=" + id + "]")) return;
    const out = $(id + "Out") || $(id.replace("Model", "Result"));
    if (!out) return;
    const btn = _llmTestBtn(() => sel.value, out);
    btn.dataset.llmTest = id;
    sel.parentNode.insertBefore(btn, sel.nextSibling);
  });
}
function _saveProviderDraft() {
  try {
    sessionStorage.setItem("sf_provider_draft", JSON.stringify({
      id: $("provId").value,
      name: $("provName").value,
      kind: $("provKind").value,
      url: $("provUrl").value,
      keyEnv: $("provKeyEnv").value,
      models: $("provModels").value,
      local: $("provLocal").checked,
    }));
  } catch (e) { /* the form remains available until this page reloads */ }
}
function _restoreProviderDraft() {
  let draft;
  try {
    draft = JSON.parse(sessionStorage.getItem("sf_provider_draft") || "null");
  } catch (e) {
    try { sessionStorage.removeItem("sf_provider_draft"); } catch (_) {}
    return;
  }
  if (!draft || typeof draft !== "object") return;
  $("provId").value = draft.id || "";
  $("provName").value = draft.name || "";
  $("provKind").value = draft.kind || "openai";
  $("provUrl").value = draft.url || "";
  $("provKeyEnv").value = draft.keyEnv || "";
  $("provModels").value = draft.models || "";
  $("provLocal").checked = !!draft.local;
  const form = $("provId").closest("details");
  if (form) form.open = true;
  $("provResult").textContent = "Provider was not saved. Unsaved provider draft restored; check the Longrun token, then save again.";
  $("provAuthMessage").textContent = "Draft restored. Confirm the browser token in Settings → Keys, then save the provider again.";
  $("provAuthRecovery").hidden = false;
  gateEnroll($("provCard"));   // JAG-496: the restored draft is the new baseline
}
/* ---- keys (JAG-113/161): which env NAMES are needed, if set, and SET them ---- */
function _keyDescriptions() {
  try { return JSON.parse(localStorage.getItem("sf_key_descriptions") || "{}"); }
  catch (e) { return {}; }
}
function _keyAuthMessage() {
  return "Longrun rejected the saved token. Enter the active server token above, click save, then return to Keys.";
}
function showNewKey() {
  const form = $("customKeyForm");
  if (form) form.hidden = false;
  $("customKeyName").focus();
}
async function loadKeys() {
  const box = $("keysList");
  const status = $("keysStatus");
  if (!box) return;
  try {
    const d = await api("GET", "/api/keys");
    if (d.error) {
      $("keysSummary").textContent = "Key list unavailable";
      status.textContent = /unauthorized|401|forbidden/i.test(d.error)
        ? _keyAuthMessage() : ("Could not load keys: " + d.error);
      box.innerHTML = "";
      $("customKeyForm").hidden = false;
      return;
    }
    const rows = d.keys || [];
    $("keysSummary").textContent = rows.length + " keys · " +
      rows.filter(k => k.set).length + " set";
    status.textContent = "";
    if ($("keysFile")) {
      $("keysFile").innerHTML = "Values are never in the repo: they are written to the gitignored " +
        "<code>.env</code>. Providers and MCP reference a key by NAME only.";
    }
    box.innerHTML = "";
    if (!rows.length) {
      box.innerHTML = '<div class="remaining">No configured keys yet. Use the button above to add one.</div>';
      return;
    }
    const descriptions = _keyDescriptions();
    rows.sort((a, b) => {
      if (a.env === "OPENROUTER_API_KEY") return -1;
      if (b.env === "OPENROUTER_API_KEY") return 1;
      return a.env.localeCompare(b.env);
    });
    rows.forEach(k => {
      const row = document.createElement("div");
      // 2026-11-16 (operator): the key rows use the settings design layer's classes —
      // no per-row inline styles (they were the reason this sheet looked unlike the
      // rest). Every subsheet shares the same card/controls grammar.
      row.className = "card keycard" + (k.set ? " on" : "");
      const head = document.createElement("div");
      head.className = "kc-h";
      const dot = document.createElement("span");
      dot.className = "kc-dot"; dot.setAttribute("aria-hidden", "true");
      const info = document.createElement("div"); info.className = "kc-info";
      const t = document.createElement("div"); t.className = "kc-name"; t.textContent = k.env;
      const sub = document.createElement("div"); sub.className = "remaining";
      sub.textContent = descriptions[k.env] || k.description || "Custom environment variable";
      info.append(t, sub);
      const st = document.createElement("span");
      st.className = "kc-state" + (k.set ? " on" : "");
      st.textContent = k.set ? "set" : "missing";
      head.append(dot, info, st);
      const edit = document.createElement("form");
      edit.className = "kc-edit";
      const inp = document.createElement("input");
      inp.type = "password"; inp.className = "inp";
      inp.name = k.env;
      inp.setAttribute("aria-label", "Value for " + k.env);
      inp.placeholder = k.set ? "•••••••• (stored — use reveal)" : "new value…";
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") setKey(k.env, inp.value, saveBtn); });
      const saveBtn = document.createElement("button");
      saveBtn.className = "ghost"; saveBtn.type = "submit"; saveBtn.textContent = "set";
      edit.onsubmit = (e) => { e.preventDefault(); setKey(k.env, inp.value, saveBtn); };
      edit.append(inp, saveBtn);
      if (k.set) {
        // JAG-163: the stored value is masked (••••); the eye reveals it and ⧉
        // copies it on demand (fetched from /api/keys/reveal, never listed).
        const eye = document.createElement("button");
        eye.className = "ghost"; eye.type = "button"; eye.innerHTML = uiIcon("eye"); eye.title = "show / hide value";
        eye.onclick = () => revealKey(k.env, inp, eye);
        const cp = document.createElement("button");
        cp.className = "ghost"; cp.type = "button"; cp.textContent = "⧉"; cp.title = "copy value";
        cp.onclick = () => copyKeyValue(k.env, cp);
        const clr = document.createElement("button");
        clr.className = "ghost"; clr.type = "button"; clr.textContent = "clear";
        clr.onclick = () => setKey(k.env, "", clr);
        edit.append(eye, cp, clr);
      }
      row.append(head, edit);
      box.appendChild(row);
    });
  } catch (e) {
    $("keysSummary").textContent = "Key list unavailable";
    status.textContent = "Could not load keys: " + e;
    $("customKeyForm").hidden = false;
  }
}
async function addCustomKey() {
  const name = $("customKeyName").value.trim().toUpperCase();
  const description = $("customKeyDescription").value.trim();
  const value = $("customKeyValue").value;
  const button = $("addCustomKey");
  const status = $("keysStatus");
  if (!/^[A-Z_][A-Z0-9_]*$/.test(name)) {
    status.textContent = "Use a valid environment-variable name, such as OPENROUTER_API_KEY.";
    $("customKeyName").focus();
    return;
  }
  if (!value) {
    status.textContent = "Enter a secret value before saving.";
    $("customKeyValue").focus();
    return;
  }
  if (description) {
    const descriptions = _keyDescriptions();
    descriptions[name] = description;
    localStorage.setItem("sf_key_descriptions", JSON.stringify(descriptions));
  }
  if (await setKey(name, value, button)) {
    $("customKeyName").value = "";
    $("customKeyDescription").value = "";
    $("customKeyValue").value = "";
  }
}
async function setKey(name, value, btn) {
  const prev = btn.textContent; btn.textContent = "…";
  try {
    const r = await api("POST", "/api/keys", { name: name, value: value });
    if (r.error) {
      $("keysStatus").textContent = /unauthorized|401|forbidden/i.test(r.error)
        ? _keyAuthMessage() : ("Could not save key: " + r.error);
      if (/unauthorized|401|forbidden/i.test(r.error)) $("customKeyForm").hidden = false;
      btn.textContent = "err"; setTimeout(() => { btn.textContent = prev; }, 1200);
      return false;
    }
    if (name === "LONGRUN_TOKEN") {
      setTOKEN((value || "").trim() || null);
      if (TOKEN) localStorage.setItem("sf_token", TOKEN);
      else localStorage.removeItem("sf_token");
    }
    $("keysStatus").textContent = "Saved " + name + " to the server's gitignored .env.";
    await loadKeys();
    scheduleDiagnosticsRefresh();
    return true;
  } catch (e) {
    $("keysStatus").textContent = "Could not save key: " + e;
    btn.textContent = "err"; setTimeout(() => { btn.textContent = prev; }, 1200);
    return false;
  }
}
/* JAG-163: reveal/copy a stored value on demand (never listed in /api/keys). */
async function revealKey(name, inp, btn) {
  if (inp.type === "text") { inp.type = "password"; btn.innerHTML = uiIcon("eye"); return; }
  try {
    const r = await api("POST", "/api/keys/reveal", { name: name });
    if (r.error) return;
    inp.value = r.value || ""; inp.type = "text"; btn.textContent = "🙈";
  } catch (e) {}
}
async function copyKeyValue(name, btn) {
  try {
    const r = await api("POST", "/api/keys/reveal", { name: name });
    if (r.error) return;
    copyBtn(btn, r.value || "");
  } catch (e) {}
}
/* ---- rules + workspace (JAG-114/115): global / project + per-session folder ---- */
let _rulePathGlobal = null;
function openRule(scope) {
  if (scope === "global" && _rulePathGlobal && window.SparkEditor) window.SparkEditor.open(_rulePathGlobal);
}
/* ROUND 179: the project scope is a FOLDER — the path opens it in the editor tree,
   and every `.md` inside is a row of its own (Trae's Rules list). */
async function openRulesDir(dir) {
  if (!dir) return;
  try { openPanel("files", { scroll: false }); } catch (e) {}
  const ed = window.SparkEditor;
  if (!ed) return;
  // A54 B-1: `ensureOpen` respects a remembered close and never opens under 1024 px,
  // so on a phone the folder link did nothing. An explicit click is an explicit open.
  if (ed.showDock) ed.showDock();
  else if (ed.ensureOpen) await ed.ensureOpen();
  if (ed.revealInTree) ed.revealInTree(dir);
}
function _rulesProjectRows(rows) {
  const box = $("rulesProjectList");
  if (!box) return;
  const base = ($("wsPath").value || "").replace(/\/+$/, "");
  const rel = p => (base && p.startsWith(base + "/")) ? p.slice(base.length + 1) : p;
  box.innerHTML = (rows || []).length ? rows.map(r =>
    '<div class="rule-row">'
    + '<button type="button" class="rfile" data-rulepath="' + esc(r.path)
    + '" title="open ' + esc(r.path) + ' in the editor">'
    + '<span class="rule-txt"><span class="rfile-n">' + esc(r.name) + '</span>'
    + '<span class="rfile-sub">' + esc(rel(r.path)) + '</span></span></button>'
    + (r.fixed
        ? '<span class="rule-fixed" title="harness overlay — always loaded">always</span>'
        : '<label class="rule-aa" title="load this rule in every message"><input type="checkbox"'
          + ' data-rulealways="' + esc(r.path) + '"' + (r.always_apply ? " checked" : "")
          + "> always apply</label>")
    + "</div>").join("") : '<div class="remaining">no .md in this folder</div>';
  box.querySelectorAll("[data-rulepath]").forEach(b => {
    b.onclick = () => openInEditor(b.dataset.rulepath);
  });
  box.querySelectorAll("[data-rulealways]").forEach(chk => {
    chk.onchange = async () => {
      const body = { scope: "project", path: chk.dataset.rulealways, always_apply: chk.checked };
      if (sessionId) body.session = sessionId;
      const r = await api("POST", "/api/rules", body);
      if (r.error) {
        chk.checked = !chk.checked;
        if (typeof toast === "function") toast("rule switch: " + r.error, "err");
        return;
      }
      loadRules();
      if (typeof loadRulesPanel === "function") loadRulesPanel();   // the RH list follows
    };
  });
}
async function loadRules() {
  try {
    const qs = sessionId ? ("?session=" + encodeURIComponent(sessionId)) : "";
    const d = await api("GET", "/api/rules" + qs);
    const g = d.global || {}, p = d.project || {};
    _rulePathGlobal = g.path || null;
    $("wsPath").value = d.workspace || "";
    gateEnroll($("wsCard"));   // JAG-496: this is the baseline the workspace Save compares against
    _isum("sWorkspace", _base(d.workspace), "");
    $("rulesGlobalPath").textContent = "file: " + (g.path || "—") + (g.exists ? "" : " (does not exist)");
    // ROUND 178 (A54): the global editor shows the file's OWN bytes (`file_text`), never
    // the composed corpus (`text` = harness AGENTS.md + user Global_rules.md).
    $("rulesGlobalText").value = g.file_text || "";
    gateEnroll($("rulesGlobalCard"));     // JAG-496: Global_rules.md Save follows the shared dirty-gate
    // K-5: the ONE remaining rules ✨ (registry surface `rules.global`) drafts into the
    // global field; project rules are FILES, so no generated field exists for them.
    [["rulesGlobalCard", "rulesGlobalText", "rules.global"]].forEach(([cid, tid, sid]) => {
      const c = $(cid), ta = $(tid);
      if (c && ta) mountSparkle(c, sid, { field: ta });
    });
    // The resolver supplies the single allowed workspace `.longrun/rules/` folder;
    // render the API list so the UI follows its source of truth.
    const _dirs = (p.dirs && p.dirs.length) ? p.dirs : [p.rules_dir].filter(Boolean);
    const _rp = $("rulesProjectPath");
    _rp.innerHTML = _dirs.length
      ? _dirs.map(dd => '<button type="button" class="lnk rule-dir" data-rulesdir="' + esc(dd)
          + '" title="open the rules folder in the editor">' + esc(dd) + "</button>").join("")
      : '<span class="remaining">no rules folder</span>';
    _rp.querySelectorAll("[data-rulesdir]").forEach(b => {
      b.onclick = () => openRulesDir(b.dataset.rulesdir);
    });
    _rulesProjectRows(p.all_rows || []);
    // HA-1 (lot H): the doctor travels in this SAME payload (`audit`). A clean corpus
    // renders NOTHING (the card is hidden), so advice never costs space until it exists.
    const _a = d.audit || {};
    const _dc = $("rulesDoctorCard"), _db = $("rulesDoctor");
    if (_dc && _db) {
      const _n = Number(_a.total || 0);
      _dc.hidden = !_n;
      if (_n) {
        const _cnt = _a.counts || {};
        const _head = "<b>" + _n + (_n === 1 ? " finding" : " findings") + "</b> · " +
          Object.keys(_cnt).filter(k => _cnt[k])
            .map(k => esc(k.replace(/_/g, " ")) + " " + _cnt[k]).join(" · ");
        const _frows = (_a.findings || []).map(f =>
          "<div>" + esc((f.severity || "") + " · " + (f.scope || "") + " · " +
            (f.file || "") + (f.line ? ":" + f.line : "") + " — " + (f.message || "")) + "</div>");
        _db.innerHTML = _head + (_frows.length
          ? '<details class="u-mt4"><summary class="remaining">show ' + _frows.length + "</summary>" +
            _frows.join("") + "</details>"
          : "");
      }
    }
  } catch (e) { if (typeof toast === "function") toast("rules load error: " + e, "err"); }
}
async function saveRules(scope) {
  const ta = $("rulesGlobalText");
  if (scope !== "global" || !ta) return;   // ROUND 179: project rules are FILES, not a field
  const content = ta.value;
  const body = { scope, content };
  if (sessionId) body.session = sessionId;
  const r = await api("POST", "/api/rules", body);
  $("rulesResult").textContent = r.error ? ("error: " + r.error) : ("saved (" + scope + "): " + (r.path || ""));
  if (!r.error) loadRules();
}
async function setWorkspace() {
  const path = $("wsPath").value.trim();
  if (!path) { if (typeof toast === "function") toast("folder path required", "err"); return; }
  const body = { path };
  if ($("wsDefault").checked || !sessionId) { /* default globale */ }
  else { body.session = sessionId; }
  const r = await api("POST", "/api/workspace", body);
  if (typeof toast === "function") {
    toast(r.error ? ("workspace error: " + r.error)
                  : ("workspace " + (r.scope === "session" ? "session" : "default") + ": " + (r.workspace || "")),
          r.error ? "err" : "ok");
  }
  if (!r.error) { _afterWorkspaceChange(); }
}
/* JAG-501: a workspace change re-roots EVERY browser at once — the Files panel
   (right rail), the pending-changes list, the editor tree and the Codebase badge.
   The manual ↻ buttons stay, but only for a forced re-read: the normal path is
   this automatic refresh. */
function _afterWorkspaceChange() {
  loadRules(); loadSessions();
  const filesSec = document.querySelector('#inspector section[data-insp="files"]');
  if (filesSec && filesSec.classList.contains("insp-open")) { loadEdits(); }
  if (window.SparkEditor && window.SparkEditor.reloadTree) window.SparkEditor.reloadTree();
  try { cbStatus(); } catch (e) {}
  // 2026-11-29 (operator): Source Control follows the WORKSPACE too, not only the session
  // — the stored selection named checkouts of the old folder, so it is dropped and the
  // panel re-reads this workspace's repositories.
  _gitForgetSession();
  if (_gitOpen()) loadGit();
}
/* SL-3: the `/` command registry lives with the COMPOSER (see above `send()`): the
   menu, the composer chips and the send-time interception all read that ONE table. */
let _slashItems = [], _slashHi = 0;   // JAG-398: keyboard-navigable slash menu
function _paintSlashHi() {
  _slashItems.forEach((it, i) => {
    it.el.classList.toggle("hl", i === _slashHi);
    try { it.el.setAttribute("aria-selected", i === _slashHi ? "true" : "false"); } catch (_) {}
  });
  const cur = _slashItems[_slashHi];
  if (cur && cur.el.scrollIntoView) cur.el.scrollIntoView({ block: "nearest" });
}
/* 2026-12-03 (operator: "slash command in the msg chat box opens a menu too high, not
   correspondent and visible wrt the window page, whatever the window height"): the
   menu used to hang off the COMPOSER CARD's top and grow to 46vh. With a chips / queue /
   goal strip above the text box that left it ~90px away from the line being typed, and on
   a short window its top ran past the page. It is now pinned to the INPUT box and its
   height is the space that actually exists above it — always attached, always inside the
   window (the list scrolls, the footer stays). */
function _placeSlashMenu() {
  const box = $("slashMenu"), inp = $("inp"), comp = $("composer");
  if (!box || !inp || !comp || box.hidden) return;
  // a rect is VISUAL px, while the absolute child is laid out in the composer's
  // (zoomed) padding box — the same trap every popover here pays for once.
  const z = (typeof _pageScale === "function") ? _pageScale() : 1;
  const cr = comp.getBoundingClientRect(), ir = inp.getBoundingClientRect();
  if (!cr.height || !ir.height) return;
  const gap = 6;
  box.style.left = ((ir.left - cr.left) / z) + "px";
  box.style.right = ((cr.right - ir.right) / z) + "px";
  box.style.bottom = ((cr.bottom - ir.top) / z + gap) + "px";
  // the window edge it must not cross: the fixed header when there is one, else 8px
  const head = document.querySelector("header");
  const hr = head && head.getBoundingClientRect();
  const topLimit = (hr && hr.height && hr.bottom < ir.top) ? hr.bottom : 8;
  const avail = (ir.top - topLimit) / z - gap - 8;
  const cap = Math.round((window.innerHeight / z) * 0.46);
  box.style.maxHeight = Math.max(80, Math.min(avail, cap)) + "px";
}
/* a81b48468504: installed plugin bundles, filtered like a command row. */
function _slashPluginHits(q) {
  const all = _SLASH_PLUGINS || [];
  if (!q) return all.slice();
  return all.filter(p => [p.id, p.name, p.title, p.description]
    .some(v => String(v || "").toLowerCase().includes(q)));
}
function _slashPluginById(id) {
  return (_SLASH_PLUGINS || []).find(p => String(p.id || "") === String(id || "")) || null;
}
/* A plugin row opens its MEMBER SUBMENU: replace the current token with "/" and
   re-render the same menu in plugin mode (no modal, no second surface). */
function _openPluginMenu(p) {
  const inp = $("inp"); if (!inp || !p) return;
  const v = inp.value || "";
  const caret = (inp.selectionStart == null) ? v.length : inp.selectionStart;
  const upto = v.slice(0, caret);
  const hit = Math.max(upto.lastIndexOf(" /"), upto.lastIndexOf("\n/"),
                       upto.startsWith("/") ? 0 : -1);
  const tokenStart = hit < 0 ? -1 : (upto.charAt(hit) === "/" ? hit : hit + 1);
  if (tokenStart >= 0) {
    inp.value = v.slice(0, tokenStart) + "/" + v.slice(caret);
    try { inp.setSelectionRange(tokenStart + 1, tokenStart + 1); } catch (_) {}
  }
  _setSlashPluginOnly(p.id);
  _setSlashPluginsOnly(true);
  _setSlashSkillsOnly(false);
  inp.focus();
  skillsAutocomplete();
  _renderCmdChips();
}
function skillsAutocomplete() {
  const inp = $("inp"); if (!inp) return;
  const box = $("slashMenu");
  _slashItems = []; _slashHi = 0;
  const v = inp.value || "";
  // JAG-513: the menu opens for a "/" ANYWHERE in the composer. It used to require
  // the WHOLE input to be a lone command (`v.startsWith("/") && !v.includes(" ")`),
  // so "/" typed after a word — the normal way to say "this word is a skill" —
  // did nothing at all. Locate the slash token that contains the caret instead:
  // it starts at a "/" that begins the text or follows whitespace.
  const caret = (inp.selectionStart == null) ? v.length : inp.selectionStart;
  const upto = v.slice(0, caret);
  const hit = Math.max(upto.lastIndexOf(" /"), upto.lastIndexOf("\n/"),
                       upto.startsWith("/") ? 0 : -1);
  const tokenStart = hit < 0 ? -1 : (upto.charAt(hit) === "/" ? hit : hit + 1);
  const raw = tokenStart < 0 ? "" : upto.slice(tokenStart + 1);
  if (tokenStart < 0 || /[\s]/.test(raw)) {
    box.hidden = true;
    _setSlashSkillsOnly(false); _setSlashPluginsOnly(false); _setSlashPluginOnly(null);
    return;
  }
  // Replacing the TOKEN (not the whole input) keeps the rest of the message.
  const _apply = (text) => {
    const before = v.slice(0, tokenStart), after = v.slice(caret);
    inp.value = before + text + after;
    const pos = (before + text).length;
    try { inp.setSelectionRange(pos, pos); } catch (_) {}
    box.hidden = true; inp.focus();
    _slashItems = []; _slashHi = 0;
    _setSlashSkillsOnly(false); _setSlashPluginsOnly(false); _setSlashPluginOnly(null);
    // the value changed WITHOUT an input event, so the composer chips would keep
    // showing the token that was just replaced (a stale "/sk" pill).
    _renderCmdChips(); refreshSendBtn();
  };
  const q = raw.toLowerCase();
  const _plugin = _slashPluginOnly ? _slashPluginById(_slashPluginOnly) : null;
  const _skillsMode = _slashSkillsOnly || !!_plugin;
  // 2026-11-29 (operator: `/plugins` listed the command menu): `/plugins` is a
  // submenu opener exactly like `/skills` — it lists ONLY plugin bundles (and its
  // empty state says "no installed plugins"), instead of falling through to the
  // command list because `plugs` was empty.
  const _pluginsMode = _slashPluginsOnly && !_plugin;
  // a81b48468504: the sections, in the frontier order the operator asked for:
  // plugins -> commands -> skills. `/skills` and `/plugins` are submenu openers.
  const cmds = (_skillsMode || _pluginsMode) ? [] : _slashCmdHits(q);
  const plugs = _skillsMode ? [] : _slashPluginHits(q);
  // JAG-465: the picker only ever offered the first EIGHT skills whose NAME started
  // with the query, so with 174 installed skills most of them were unreachable from
  // `/` (the operator counted 30 shown out of 174). Search the WHOLE catalogue — by
  // name, title and description — rank prefix matches first, and cap only the RENDER
  // (the popup scrolls) while reporting how many matched.
  // SL-2: with NO query the catalogue is NOT dumped — "/" alone opens the COMMAND
  // menu (the submenu opener); skills appear the moment the query filters them.
  const _skills = _skillsCache || [];
  let _matched;
  if (_plugin) {
    _matched = (_plugin.members || []).filter(m => m && m.kind === "skill")
      .filter(m => !q || [m.name, m.title, m.description]
        .some(x => String(x || "").toLowerCase().includes(q)))
      .map(m => ({ s: { name: m.name, title: m.title, description: m.description,
                         missing: !!m.missing, fromPlugin: _plugin.name } }));
  } else if (_pluginsMode) {
    _matched = [];   // `/plugins` is the plugin list only — never the skill catalogue
  } else if (q) {
    _matched = _rankSkills(_skills, q);
  } else {
    _matched = _slashSkillsOnly ? _skills.map(s => ({ s })) : [];
  }
  const _SLASH_CAP = 60;
  const hits = _matched.slice(0, _SLASH_CAP).map(x => x.s);
  const _more = Math.max(0, _matched.length - hits.length);
  const _members = _plugin ? (_plugin.members || []).filter(m => m && m.kind !== "skill") : [];
  if (!plugs.length && !cmds.length && !hits.length && !_plugin) {
    // An explicit `/skills` picker with a refresh in flight is NOT "none
    // installed" — that was the exact lie the operator hit, fired while the
    // catalogue was still arriving. Keep the skills mode so the refresh can
    // render the real list when it lands.
    if (_slashSkillsOnly && _skillsSyncing && !(_skillsCache || []).length) {
      box.innerHTML = '<div class="slashempty">loading skills…</div>';
      box.hidden = false;
      return;
    }
    if (q) {
      box.innerHTML = '<div class="slashempty">no command, plugin or skill matches “' +
        esc(raw) + '”</div>';
      box.hidden = false;
    } else if (_slashPluginsOnly) {
      box.innerHTML = '<div class="slashempty">no installed plugins — open the Marketplace to add one</div>';
      box.hidden = false;
    } else if (_slashSkillsOnly) {
      box.innerHTML = '<div class="slashempty">no skills installed</div>';
      box.hidden = false;
    } else {
      box.hidden = true;
    }
    _placeSlashMenu();
    _setSlashSkillsOnly(false); _setSlashPluginsOnly(false); _setSlashPluginOnly(null);
    return;
  }
  box.innerHTML = "";
  const addRow = (label, hint, icon, onPick, onComplete, key, cls) => {
    const li = document.createElement("div");
    li.className = "slashrow" + (cls ? " " + cls : "");
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", "false");
    li.innerHTML = '<span class="slashico" aria-hidden="true">' + (icon ? iconHTML(icon) : esc("/")) + "</span>" +
      '<span class="slashmain"><b>' + esc(label) + "</b>" +
      (hint ? '<span class="slashhint">' + esc(hint) + "</span>" : "") + "</span>" +
      '<span class="slashkey">' + esc(key || "") + "</span>";
    if (cls && cls.indexOf("muted") >= 0) {
      li.onclick = null;
    } else {
      li.onclick = onPick;
    }
    li.onmouseenter = () => { _slashHi = _slashItems.findIndex(x => x.el === li); _paintSlashHi(); };
    box.appendChild(li);
    _slashItems.push({ el: li, pick: onPick, complete: onComplete || onPick });
  };
  const addSection = (label) => {
    const h = document.createElement("div");
    h.className = "slashsec"; h.textContent = label; box.appendChild(h);
  };
  if (_plugin) {
    addSection("plugin · " + (_plugin.title || _plugin.name));
    addRow("/plugin:" + _plugin.name,
      "use the whole plugin — its member manifest goes to the model",
      _plugin.icon || uiIcon("box"), () => _apply("/plugin:" + _plugin.name + " "),
      () => _apply("/plugin:" + _plugin.name + " "), "↵");
    if (hits.length) {
      addSection("skills");
      hits.forEach(s => {
        const _missing = !!s.missing;
        addRow("/" + s.name, (s.title || s.description || "") + (_missing ? " · missing" : ""),
          skillGlyph(s.name), () => { if (!_missing) _apply("/" + s.name + " "); },
          () => { if (!_missing) _apply("/" + s.name + " "); }, "↵",
          _missing ? "muted" : "");
      });
    }
    if (_members.length) {
      addSection("other members");
      _members.forEach(m => addRow(m.name,
        (m.kind || "member") + " · open it in Settings",
        uiIcon("plug"), null, null, "", "muted"));
    }
  } else {
    if (plugs.length) {
      addSection("plugins");
      plugs.forEach(p => addRow(p.title || p.name, p.description || "", p.icon || uiIcon("box"),
        () => _openPluginMenu(p), () => _apply("/plugin:" + p.name + " "), "plugin"));
    }
    if (cmds.length) {
      addSection("commands");
      // SL-1: a UI command RUNS — it is not a message. `/skills` opens the real skill
      // picker; it used to call openPanel("skills"), which resolved to a
      // `#inspector section[data-insp="skills"]` that DOES NOT EXIST: a silent no-op,
      // which is exactly why the operator reported "/skill does nothing".
      // SL-4: Tab completes the token (`/<id> `) without running the command.
      // NOTE: `insert` is `""` for a command that CONSUMES its token (`/skills` opens a
      // picker — the token must vanish), so it can never be tested with `||`: an empty
      // insert is a real value, not a missing one.
      cmds.forEach(c => addRow("/" + c.id, c.hint, c.icon,
        () => { _apply(c.insert === undefined ? "/" + c.id + " " : c.insert); if (c.run) { _echoUiCommand(c.id); c.run(); } },
        () => _apply("/" + c.id + " "), "↵"));
    }
    if (hits.length) {
      addSection("skills · " + hits.length + (_more ? " of " + _matched.length : ""));
      hits.forEach(s => addRow("/" + s.name, s.title || s.description || "", skillGlyph(s.name), () => {
        _apply("/" + s.name + " ");
      }, null, "↵"));
    }
  }
  const foot = document.createElement("div");
  foot.className = "slashfoot";
  foot.textContent = "↑↓ move · ⇥ complete · ↵ run · esc close";
  box.appendChild(foot);
  _slashHi = Math.min(_slashHi, Math.max(0, _slashItems.length - 1));
  _paintSlashHi();
  box.hidden = false;
  _placeSlashMenu();
}

// M3: module exports
export { _skipDeleteConfirm, _uiDlgBusy, uiDialog, uiAsk, uiConfirm, confirmDelete, json_pre, scheduleApprovalSave, uninstallMatrixTool, _toolsQuery, _toolSearchScore, renderTools, _toolAdvanced, renderPermissions, renderSelf, renderProviders, _mcpRuntime, MCP_CATALOG, renderMcpCatalog, mcpPresetSnippet, mcpOpenSnippet, mcpPrefill, mcpAddPreset, openMcpFile, loadMcpClients, editMcp, removeMcpClient, testMcpClient, reloadMcp, mcpClientsToJson, mcpJsonSpec, openMcpJson, closeMcpJson, copyMcpJson, applyMcpJson, _skillsCache, _skillsLoadedAt, _skillsSyncing, SKILLS_CACHE_TTL_MS, _skillsStale, _skillsDiscovery, _skillSearchScore, _rankSkills, renderSkills, loadSkills, openSkillInEditor, installSkillZip, _provCache, reloadProviders, loadProviders, editProvider, loadHooksLive, loadRuntime, saveRuntime, loadVerifier, saveVerifier, loadBudget, saveBudget, loadBestofn, saveBestofn, loadGoalVerify, saveGoalVerify, loadTurnVerify, saveTurnVerify, loadDifficulty, saveDifficulty, loadSelfevolve, saveSelfevolve, loadReasoning, saveReasoning, saveProvider, _provTestText, _llmTestBtn, _probeVerdict, _modelTestText, initLlmTestBtns, _saveProviderDraft, _restoreProviderDraft, _keyDescriptions, _keyAuthMessage, showNewKey, loadKeys, addCustomKey, setKey, revealKey, copyKeyValue, _rulePathGlobal, openRule, openRulesDir, _rulesProjectRows, loadRules, saveRules, setWorkspace, _afterWorkspaceChange, _slashItems, _slashHi, _paintSlashHi, _placeSlashMenu, _slashPluginHits, _slashPluginById, _openPluginMenu, skillsAutocomplete, _setSlashHi};

// M3: globals for inline handlers / classic assets
window.addCustomKey = addCustomKey;
window.uiConfirm = uiConfirm;

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setSlashHi(v) { _slashHi = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { addCustomKey, applyMcpJson, closeMcpJson, copyMcpJson, installSkillZip, loadHooksLive, openMcpFile, openMcpJson, openRule, reloadMcp, reloadProviders, saveBestofn, saveBudget, saveDifficulty, saveGoalVerify, saveProvider, saveReasoning, saveRules, saveRuntime, saveSelfevolve, saveTurnVerify, saveVerifier, setWorkspace, showNewKey });
