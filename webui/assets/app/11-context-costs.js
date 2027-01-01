/* v1.6.3 (JAG-55): splits a trailing "think: …" block out of a reply. */

// M3: cross-module imports
import { $, TOKEN, sessionId, costRoleBlockHTML } from './01-core.js';
import { copyRulesPath, who } from './03-pwa.js';
import { _attachments } from './05-transcript.js';
import { copyText, toast } from './06-composer.js';
import { _openAttachment, api, send } from './08-slash-send.js';
import { _ctxDisplay, _ctxPct, _repaintCtx, _setCmpRing, loadSessions, _setCtxPct, _setCtxDisplay} from './09-sessions.js';
import { currentModel } from './14-models-approvals.js';
import { _ctxOver, _setCtxOver} from './15-feed.js';
import { confirmDelete } from './16-tools-panels.js';
import { mountSparkle, openSettings } from './17-settings-window.js';
import { esc } from './19-knowledge-docs.js';
import { _attr } from './20-git.js';
import { _isImage, openInEditor } from './21-diff-markdown.js';

function splitThinkTail(content) {
  const src = content || "";
  const t = src.replace(/^\s+/, "");
  const sep = "\nthink: ";
  const i = t.indexOf(sep);
  if (i >= 0) return [t.slice(0, i), t.slice(i + sep.length)];
  if (t.indexOf("think: ") === 0) return ["", t.slice(7)];
  return [src, ""];
}

/* ---- context / compaction ---- */
function ctxNa(reason) {
  // v1.6.3 (JAG-55): no session (or a session the server cannot measure) → the
  // indicator must read n/d, never a fake "budget 6000 / 0 messages".
  // JAG-415: the Context inspector section is gone, so panel updates are optional.
  const _p = $("ctxPct"); if (_p) _p.textContent = "–";
  const _s = $("ctxState");
  if (_s) { _s.textContent = reason || "n/d"; _s.className = "ctxstate"; }
  const _t = $("ctxTok"); if (_t) _t.textContent = "n/d";
  const _m = $("ctxMsgs"); if (_m) _m.textContent = reason || "no session";
  const _b = $("ctxBudget");
  if (_b) { _b.textContent = "n/d"; _b.className = ""; _b.style.color = "var(--dim)"; }
  _isum("sContext", "");
  const _bar = $("ctxBar");
  if (_bar) { _bar.style.width = "0%"; _bar.style.minWidth = "0px"; _bar.className = ""; }
  _setCtxPct(null);
  _setCmpRing(null);   // 2026-11-21: no session's saturation — never the previous one's
}
/* JAG-361: this panel shows the full prompt stack for a session:
   (1) ROLE.md — per-session, editable here (same as the AGENTS panel PROMPT button)
   (2) Global_rules.md — read-only reference, edit in Settings > Rules
   (3) Project_rules.md — read-only reference, edit in Settings > Rules
   The identity and policy sections (server.py constants) are code, not files. */
async function loadRole() { return loadRulesPanel(); }   // JAG-361: kept as an alias
async function loadRulesPanel() {
  const box = $("rulesList"); if (!box) return;
  const params = new URLSearchParams();
  if (sessionId) params.set("session", sessionId);
  let d = null, role = null;
  try { d = await api("GET", "/api/rules?" + params.toString()); } catch (e) { d = null; }
  if (sessionId) {
    try { role = await api("GET", "/api/roles?session=" + encodeURIComponent(sessionId)); }
    catch (e) { role = null; }
  }
  if (!d) { box.innerHTML = '<div class="remaining">rules unavailable</div>'; return; }
  // JAG-362: show WHO this session is. The role text below is that agent's
  // ROLE.md (the `agent-role` prompt section); the rules rows under it are the
  // standing rules. This is the one place the whole prompt stack is visible.
  let who = null;
  try {
    const ags = await api("GET", "/api/agents");
    const list = Array.isArray(ags) ? ags : ((ags && ags.agents) || []);
    who = list.find ? (list.find(a => a && a.session === sessionId) || null) : null;
  } catch (e) { who = null; }
  const wbox = $("rulesWho");
  if (wbox) {
    // 2026-11-01: the row's summary already names the role — repeating the same
    // id/name here printed "A139 A139" twice on one screen.
    const _nm = (who && who.name && who.name !== who.id) ? who.name : "";
    wbox.textContent = who
      ? ((who.id || "") + (_nm ? " \u00b7 " + _nm : "")
         + (who.role ? " \u00b7 " + who.role : ""))
      : "ad-hoc session (no agent)";
    wbox.className = "rwho" + (who ? " agent" : "");
  }
  _isum("sRoles", who ? (who.role || who.name || who.id || "") : "ad-hoc", who ? "ok" : "");
  const rows = [];
  if (sessionId) rows.push(_rulesRow("role", "session role", (role && role.path) || "(no session)",
                                     (role && role.text) || "", "ROLE.md", !!(role && role.text), true));
  else rows.push('<div class="remaining">open a session to see its ROLE.md</div>');
  // JAG-2.8: show global and project Global_rules.md / Project_rules.md as read-only reference —
  // they apply to this session but are edited in Settings > Rules.
  if (d.global && d.global.path) {
    rows.push(_rulesRefRow("global", "global rules", d.global));
  }
  if (d.project && d.project.path) {
    rows.push(_rulesRefRow("project", "project rules", d.project, d.workspace));
  }
  // Preserve open <details> + scroll across rebuilds (roles.update /
  // architect.done / save): innerHTML recreates every row, so a save used to
  // collapse the very section the operator was editing (2026-12-16).
  const _prevOpen = {};
  box.querySelectorAll("details.rulesrc").forEach(d => {
    const ta = d.querySelector("textarea[id]");
    if (ta) _prevOpen[ta.id] = d.open;
  });
  const _prevScrolls = {};
  box.querySelectorAll("textarea[id]").forEach(ta => { _prevScrolls[ta.id] = {top: ta.scrollTop, s: ta.selectionStart, e: ta.selectionEnd}; });
  const _boxScroll = box.scrollTop;
  box.innerHTML = rows.join("");
  if (_boxScroll) box.scrollTop = _boxScroll;
  Object.keys(_prevScrolls).forEach(id => {
    const ta = document.getElementById(id);
    if (ta) { ta.scrollTop = _prevScrolls[id].top;
      try { if (_prevScrolls[id].s != null) ta.setSelectionRange(_prevScrolls[id].s, _prevScrolls[id].e); } catch (_) {} }
  });
  // Re-open the sections that were open before the rebuild (save keeps its
  // editor visible instead of collapsing it).
  box.querySelectorAll("details.rulesrc").forEach(d => {
    const ta = d.querySelector("textarea[id]");
    if (ta && _prevOpen[ta.id]) d.open = true;
  });
  // ROUND 177: one link per loaded project rule file — the click opens the REAL file in
  // the editor dock (`openInEditor`), so the panel never shows a stale copy of it.
  box.querySelectorAll("[data-rulepath]").forEach(b => {
    b.onclick = () => openInEditor(b.dataset.rulepath);
  });
  // The folder line COPIES its path: the editor tree is rooted at the session
  // workspace, so a folder outside it can never be revealed — a copy always works.
  box.querySelectorAll("[data-rulespath]").forEach(b => {
    b.onclick = () => copyRulesPath(b.dataset.rulespath);
  });
  // K-5: the ✨ of THIS session's ROLE.md — bound to the field above, so one click
  // drafts the brief with the agent's real identity/team/reporting line as context.
  // The ✨ rides the PATH row (right of the path, beside `save`) instead of taking
  // a row of its own below the editor.
  const _roleTa = $("rule_role");
  if (_roleTa && _roleTa.parentElement) {
    const _pathRow = _roleTa.parentElement.querySelector(".rpath");
    const _genOpts = { field: _roleTa, context: () => ({ agent: sessionId, session: sessionId }) };
    if (_pathRow) _genOpts.before = "#rule_role_save";
    mountSparkle(_pathRow || _roleTa.parentElement, "agent.role", _genOpts);
  }
}
/* JAG-2.8: read-only reference row for global/project Global_rules.md / Project_rules.md.
   ROUND 177 (operator): the PROJECT scope is no longer one editable file — every `.md`
   of the project rules folders is loaded (Trae parity), so the row is a LIST of links,
   one per file, and a click opens it in the editor. Edited in the code editor, not in a
   second textarea that would only own one of the files. */
function _rulesRefRow(kind, label, src, wsBase) {
  const id = "rule_" + kind;
  const chars = src.chars || 0;
  const ok = src.exists && chars > 0;
  const _kb = n => n >= 1024 ? (n / 1024).toFixed(1) + " KB" : (n || 0) + " B";
  if (kind === "project" || (kind === "global" && (src.file_rows || []).length)) {
    const rows = src.file_rows || (src.files || []).map(p =>
      ({path: p, name: String(p).split("/").pop(), chars: 0}));
    // Project files come only from workspace `.longrun/rules/*.md`; the GLOBAL scope
    // is the harness default `<repo>/AGENTS.md` plus the user's `Global_rules.md`
    // (optional). Keep rendering folders supplied by the rules API so this panel
    // stays aligned with the resolver if its presentation changes.
    const base = String(wsBase || "").replace(/\/+$/, "");
    // The folder line COPIES its path. It used to reveal the folder in the editor
    // tree, but the tree is rooted at the session workspace, so `~/.longrun/config`
    // could never be revealed and the click did nothing (operator). A copy works for
    // every folder; the FILE rows below still open in the editor.
    const short = p => {
      const s = String(p || "");
      if (!s) return "";
      if (base && s === base) return "(workspace root)";
      if (base && s.startsWith(base + "/")) return s.slice(base.length + 1);
      return s.replace(/^\/home\/[^/]+/, "~");
    };
    const dirs = (src.dirs && src.dirs.length) ? src.dirs
      : (kind === "global"
          ? [...new Set(rows.map(r => r.dir).filter(Boolean))]
          : [src.rules_dir || src.path].filter(Boolean));
    return '<details class="rulesrc" open>'
      + '<summary><b>' + esc(label) + '</b><span class="rbadge' + (rows.length ? " ok" : "") + '">'
      + esc(rows.length + (rows.length === 1 ? " file" : " files") + " · " + _kb(chars)) + '</span></summary>'
      + dirs.map(d => '<div class="rpath" title="' + esc(d) + ' — click to copy this folder">'
          + '<button type="button" class="lnk" data-rulespath="' + _attr(d) + '" '
          + 'title="copy this folder path">' + esc(short(d)) + '</button></div>').join("")
      + '<div class="rlist">' + rows.map(r =>
          '<button type="button" class="rfile" data-rulepath="' + _attr(r.path) + '" '
          + 'title="open ' + _attr(r.path) + ' in the editor">'
          + '<span class="rule-txt"><span class="rfile-n">' + esc(r.name) + '</span>'
          + '<span class="rfile-sub">' + esc(short(r.dir)) + '</span></span>'
          + '<span class="remaining">' + esc(_kb(r.chars)) + '</span></button>').join("")
      + '</div></details>';
  }
  return '<details class="rulesrc">'
    + '<summary><b>' + esc(label) + '</b><span class="rbadge' + (ok ? " ok" : "") + '">'
    + esc(src.exists ? (chars + " chars") : "does not exist") + '</span></summary>'
    + '<div class="rpath" title="' + esc(src.path) + '">' + esc(src.path) + '</div>'
    + '<textarea class="inp" id="' + id + '" readonly style="width:100%;min-height:80px;font-size:12px;'
    + 'font-family:ui-monospace,monospace;opacity:0.7">' + esc(src.text || "") + '</textarea>'
    + '<div class="rrow"><span class="remaining">read-only here — edit in '
    + '<a href="#" onclick="openSettings(\'rules\');return false">Settings → Rules</a></span></div></details>';
}
function _rulesRow(kind, label, path, text, filesNote, ok, open) {
  const id = "rule_" + kind;
  // fde2a0233cae: the full-width `save` button under the editor was a second row of chrome.
  // It is now a link on the path row (right side), highlighted while the buffer is
  // dirty — same id, same handler, no extra height.
  return '<details class="rulesrc"' + (open ? " open" : "") + '>'
    + '<summary><b>' + esc(label) + '</b><span class="rbadge' + (ok ? " ok" : "") + '">'
    + esc(filesNote) + '</span></summary>'
    + '<div class="rpath"><span title="' + esc(path) + '">' + esc(path) + '</span>'
    + '<button type="button" class="lnk" id="' + id + '_save" onclick="saveRuleSource(\'' + kind
    + '\')" title="write this file to disk now">save</button></div>'
    + '<textarea class="inp" id="' + id + '" oninput="markRuleDirty(\'' + kind + '\')" style="width:100%;min-height:120px;font-size:12px;'
    + 'font-family:ui-monospace,monospace">' + esc(text) + '</textarea>'
    + '<div class="rrow"><span class="remaining" id="' + id + '_res"></span></div></details>';
}
function markRuleDirty(kind) { const b = $("rule_" + kind + "_save"); if (b) b.classList.add("dirty"); }
async function saveRuleSource(kind) {
  const el = $("rule_" + kind); if (!el) return;
  const res = $("rule_" + kind + "_res");
  const text = el.value;
  let r = null;
  try {
    if (kind === "role") {
      if (!sessionId) { toast("open a session first"); return; }
      r = await api("POST", "/api/roles", { session: sessionId, text: text });
    } else {
      r = await api("POST", "/api/rules", { scope: kind, content: text, session: sessionId });
    }
  } catch (e) { r = { ok: false, error: String(e) }; }
  const ok = !!(r && r.ok);
  if (res) { res.textContent = ok ? "saved" : ((r && r.error) || "save failed");
             res.style.color = ok ? "var(--ok)" : "var(--err)"; }
  if (ok) toast(kind + " rules saved");
  if (ok) loadRulesPanel();
}

/* The ONE "restore default ROLE.md" action, used by the session ⋮ menu (the Orbit
   agents panel calls the SAME `/api/roles/restore` endpoint — no second truth). Only a
   session whose repo ships a seed (the residents: architect, telegram) has a default;
   the API refuses the rest with a clear reason, shown as a toast, never a silent wipe. */
async function restoreRoleDefault(sid) {
  if (!sid) { toast("open a session first"); return; }
  let r = null;
  try { r = await api("POST", "/api/roles/restore", { session: sid }); }
  catch (e) { r = { ok: false, error: String(e) }; }
  if (r && r.ok) { toast("ROLE.md restored to the shipped default"); loadRulesPanel(); }
  else { toast("restore failed: " + ((r && r.error) || "no default for this session")); }
}

async function loadCtx() {
  if (!sessionId) { _setCtxOver(false); ctxNa("no session"); loadCtxItems(); return; }
  const sid = sessionId;   // JAG-214: guard against an out-of-order response
  loadCtxItems();          // JAG-267: keep the category breakdown in sync
  const params = new URLSearchParams();
  params.set("session", sid);
  if (TOKEN) params.set("token", TOKEN);
  // JAG-258: measure against the SAME model this turn will use. Without it the
  // server fell back to whatever model the router had loaded, so the bar showed
  // a different budget than auto-compaction and lied about saturation.
  if (currentModel()) params.set("model", currentModel());
  try {
    const c = await api("GET", "/api/context?" + params.toString());
    if (sessionId !== sid) return;   // a newer session switch already ran
    // JAG-431r4: `api()` resolves 4xx/5xx as {error} (it does NOT throw), so an
    // errored context read must reset the meter here too — otherwise the PREVIOUS
    // session's % stayed on screen (the same failure the catch block guards).
    if (c.error) { _setCtxOver(false); ctxNa("n/d"); return; }
    if (c.available === false) { _setCtxOver(false); ctxNa("session not found"); return; }
    _setCtxOver(!!c.over_threshold);
    const d = c.display || {};
    const state = d.state || "na";
    // JAG-415: the Context inspector section was removed (the % now lives only in
    // the topbar ring), so every panel update below is optional.
    const _pct = $("ctxPct"); if (_pct) _pct.textContent = (d.pct != null ? d.pct : 0) + "%";
    const _tok = $("ctxTok"); if (_tok) _tok.textContent = d.tokens || "n/d";
    const _msgc = $("ctxMsgs"); if (_msgc) _msgc.textContent = d.messages || "n/d";
    const _bud = $("ctxBudget");
    if (_bud) { _bud.textContent = d.budget || "n/d"; _bud.style.color = state === "over" ? "var(--err)" : "var(--dim)"; }
    _isum("sContext", (d.pct != null ? d.pct : 0) + "% \u00b7 " + (d.tokens || "?") + "/" + (d.budget || "?"),
          state === "over" ? "hot" : (state === "near" ? "warn" : ""));
    const st = $("ctxState");
    if (st) { st.textContent = state === "over" ? "above threshold"
      : state === "near" ? "near threshold" : "normal";
      st.className = "ctxstate " + state; }
    const bar = $("ctxBar");
    if (bar) { bar.style.width = (d.bar_pct != null ? d.bar_pct : 0) + "%";
      bar.style.minWidth = (d.bar_pct > 0 ? 6 : 0) + "px";
      bar.className = d.bar_hot ? "hot" : (state === "near" ? "near" : ""); }
    // JAG-359: the topbar ctx indicator is a small ring + % (red from 70% up); the
    // full "used / budget · %" string moves to the tooltip instead of the label.
    // 2026-12-08: the RAIL row must draw the SAME arc as this ring, so the live value is
    // the RAW percentage (`c.pct`) — the rounded `display.pct` is only the printed text.
    const pct = (c.pct != null ? c.pct : 0);
    _setCtxPct(pct, sid);
    _setCtxDisplay(d);   // 2026-11-20: the click-popover reads these same numbers
    // 2026-12-05 (operator: "gli indicatori di context non si aggiornano nella webui,
    // devo fare reload"): this used to repaint ONLY the composer ring. The rail's
    // active row keeps whatever snapshot `loadSessions()` gave it, and that runs on a
    // session change — never on a context poll — so the two rings disagreed and the
    // left one looked frozen. `_repaintCtx()` paints BOTH, in place, without rebuilding
    // the rail; its guard short-circuits when the number did not move, so an idle poll
    // costs one string compare.
    _repaintCtx();
  } catch {
    // JAG-238: a failed /api/context (network, or a session it cannot read) must
    // NOT leave the PREVIOUS session's meter on screen — that made a small chat
    // look saturated at the old session's %. Reset to n/d instead.
    if (sessionId === sid) ctxNa("n/d");
  }
}
/* JAG-267: Context-panel breakdown — skills / rules / web / files / other for the
 * CURRENT session only. Derived server-side from what is still in context, so it
 * resets by itself after compaction; the client never mixes two sessions. */
let _ctxItems = null, _ctxCat = null, _ctxTokens = null, _ctxMeta = null, _ctxBreakdown = null, _ctxMemUse = null;
/* 2026-11-22: the host of the `/context` window, when it is open. `null` = only the
   inspector section is a home; the renderer is the same one either way. */
let _ctxHost = null;
function _pendingCtxItems() {
  return _attachments.map(a => {
    const value = String(a.value || "");
    const path = value.startsWith("file: ") ? value.slice(6).trim() : "";
    return { label: a.label || path || "pasted text", path, pending: true };
  });
}
function _renderPendingCtxItems() {
  if (_attachments.length) _ctxCat = "pending";
  renderCtxItems();
}
/* 2027-01-01 (autodebug 20270101-0110, second measure): `_ctxItems` being null
   covers THREE different causes, and the renderer printed one string for all of
   them. Measured live (authenticated CDP, session `telegram`): block
   `/api/context/items` and the panel reads `no context yet` (43 chars, 0 chips)
   while the rail keeps drawing `30% · 313.9k tok` from `/api/context` — exactly
   the reported symptom. The failure was swallowed (`r = null`), so the user was
   told the SESSION was empty when only the READ had failed. */
let _ctxItemsErr = null;   // null | "error" — why _ctxItems is null with a session set
async function loadCtxItems() {
  const box = $("ctxCats"); if (!box) return;
  if (!sessionId) {
    _ctxItems = null; _ctxCat = null; _ctxTokens = null; _ctxMeta = null; _ctxBreakdown = null; _ctxMemUse = null;
    _ctxItemsErr = null;
    renderCtxItems(); return;
  }
  const sid = sessionId;
  const params = new URLSearchParams();
  params.set("session", sid);
  if (TOKEN) params.set("token", TOKEN);
  let r = null;
  try { r = await api("GET", "/api/context/items?" + params.toString()); } catch (e) { r = null; }
  if (sessionId !== sid) return;   // a newer session switch already ran
  // `api()` resolves 4xx/5xx as {error} and a dropped connection lands in the
  // catch above, so BOTH arrive here as a falsy/incomplete `r`: one cause, one flag.
  const ok = r && r.available !== false && !r.error;
  // two DIFFERENT causes: a failed read is retryable, `available:false` is a
  // definitive answer about this session — never one message for both.
  _ctxItemsErr = ok ? null : (r && r.available === false ? "unavailable" : "error");
  _ctxItems = ok ? (r.categories || {}) : null;
  _ctxTokens = ok ? (r.tokens || {}) : null;
  _ctxBreakdown = ok ? (r.breakdown || []) : null;
  _ctxMemUse = ok ? (r.memory_use || null) : null;
  // 2026-12-20: ONE total on this surface — `tokens_total`, the sum the
  // breakdown slices add up to. `used_tokens` is the meter's last-call
  // count and can differ; showing both made the panel not add up.
  _ctxMeta = ok && r.budget_tokens
    ? { pct: r.pct, used: (r.tokens_total != null ? r.tokens_total : r.used_tokens),
        budget: r.budget_tokens,
        cached: r.cached_tokens || 0, cache: r.cache_hit_pct || 0 }
    : null;
  // the inspector's big % is THIS pct (one decimal) — the meter endpoint
  // rounds to an integer and the two disagreed on screen (11% vs 10.7%).
  if (_ctxMeta) { const _ip = $("ctxPct"); if (_ip) _ip.textContent = _ctxMeta.pct + "%"; }
  renderCtxItems();
  // the `/context` window, when it is open, is a SECOND home of the same renderer
  if (_ctxHost && document.body.contains(_ctxHost)) renderCtxItems(_ctxHost);
}
function _fmtTok(n) { n = n || 0; return n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n); }
/* Per-item token number, right side of every context row (the backend stamps
   tokens + pct on EVERY item — rules, files, skills, web, tool output). */
function _tokSpan(it) {
  if (!it || it.tokens === undefined) return "";
  return ` <span class="cn ctok" title="tokens this item occupies in context">${_fmtTok(it.tokens)} tok${it.pct !== undefined ? " · " + it.pct + "%" : ""}</span>`;
}
/* JAG-355: donut for the context composition. r is chosen so the circumference is
   exactly 100, so each stroke-dasharray value IS the segment percentage. */
const CTX_COLS = ["#c47a3a", "#6f8fa8", "#5a9a78", "#b8862f", "#b06a7c", "#4f9a6a",
                  "#8b90b8", "#6d8296", "#8a8a3f", "#c06a5a", "#8a94a8", "#4a5568"];
/* JAG-364: short labels for the context breakdown bars (the full label stays in the
   tooltip) — keeps the bars wide instead of the words. */
const CTX_ABBR = {
  "system instructions": "sys instr", "tool schemas": "tools", "rules": "rules",
  "skills": "skills", "plan / task list": "plan", "files (reads)": "files",
  "web / search": "web", "memory": "Memory",
  "other tool output": "tool out", "harness messages": "harness",
  "conversation": "conversation", "measured overhead": "overhead",
};
function _shortLabel(l) {
  return CTX_ABBR[String(l || "").toLowerCase().trim()] || String(l || "");
}
/* 2026-12-25 (operator: "the breakdown's lower level shall be available"):
   EVERY category is itemized now, so every bar has a tab. The chip label per
   category KEY (the breakdown's `key`), and the small tag shown on each row. */
const CTX_CHIP = { system: "System", tools: "Tools", rules: "Rules", skills: "Skills",
  memory: "Memory", plan: "Plan", web: "Web", files: "Files", other: "Tool out",
  harness: "Harness", conversation: "Chat", overhead: "Overhead" };
const CTX_KINDSHORT = { system: "sys", tools: "tool", rules: "rule", skills: "skill",
  memory: "mem", plan: "plan", web: "web", files: "file", other: "out",
  harness: "harn", conversation: "chat", overhead: "ovh" };
function _ctxDonut(bd, base, used) {
  const R = 15.9155, C = 100;
  let off = 0, segs = "";
  // 2026-12-18 (operator): a segment's arc is its share of the context WINDOW
  // (`base`), the SAME base as the headline "context X%" — the coloured wedge
  // is the USED slice, the grey ring is the rest of the window. `used` only
  // labels the centre.
  bd.forEach((x, i) => {
    const pct = (x.tokens / base) * 100;
    const col = CTX_COLS[i % CTX_COLS.length];
    segs += '<circle class="seg" data-i="' + i + '" cx="21" cy="21" r="' + R + '" fill="none" stroke="' + col +
      '" stroke-width="6" stroke-dasharray="' + pct.toFixed(3) + " " + (C - pct).toFixed(3) +
      '" stroke-dashoffset="' + (25 - off).toFixed(3) + '"><title>' + esc(x.label) + ": " +
      _fmtTok(x.tokens) + " tok \u00b7 " + (pct < 10 ? pct.toFixed(1) : Math.round(pct)) + "% of window</title></circle>";
    off += pct;
  });
  return '<svg viewBox="0 0 42 42" role="img" aria-label="context composition">' +
    '<circle cx="21" cy="21" r="' + R + '" fill="none" stroke="var(--line)" stroke-width="6"></circle>' +
    segs +
    '<text class="dc" x="21" y="20.2" text-anchor="middle">' + _fmtTok(used) + "</text>" +
    '<text class="dl" x="21" y="25.4" text-anchor="middle">OF ' + _fmtTok(base) + "</text></svg>";
}
/* 2027-01-01 (autodebug 20270101-0110): an UNSET session is NOT an empty context.
   `loadCtxItems()` short-circuits on a falsy `sessionId` and nulls the data, so the
   renderer printed the SAME 'no context yet' it prints for a session that genuinely
   carries nothing — the operator saw "no context yet" beside a live rail drawing
   36% · 380k tok and could not tell a missing selection from an empty chat. The
   message is chosen here, by its real cause. */
function _ctxEmptyState() {
  if (!sessionId) return "select a session to see its context";
  // a failed read is NOT an empty context: name it, and say what to do.
  if (_ctxItemsErr === "error") return "context breakdown unavailable \u2014 reopen to retry";
  if (_ctxItemsErr === "unavailable") return "context breakdown not available for this session";
  return "no context yet";
}
function renderCtxItems(box) {
  // 2026-11-22 (operator): `/context` opens the SAME breakdown in a window, so the
  // renderer takes its host instead of owning `#ctxCats` — one renderer, two homes,
  // no second copy of the donut/bars/chips.
  box = box || $("ctxCats"); if (!box) return;
  const data = _ctxItems || {};
  const pending = _pendingCtxItems();
  if (!_ctxItems && !pending.length) { box.innerHTML = '<div class="remaining">' + _ctxEmptyState() + '</div>'; return; }
  const order = [...(pending.length ? [["pending", "Pending"]] : [])];
  // one chip per category the breakdown carries, in the same impact order as
  // the bars (fall back to the five original tabs when there is no breakdown)
  const _bkeys = (_ctxBreakdown || []).map(x => x && x.key).filter(Boolean);
  const _seen = {};
  (_bkeys.length ? _bkeys : ["skills", "rules", "web", "files", "other"]).forEach(k => {
    if (k && !_seen[k]) { _seen[k] = 1; order.push([k, CTX_CHIP[k] || k]); }
  });
  const nonEmpty = order.filter(([k]) => (k === "pending" ? pending : data[k] || []).length);
  if (!_ctxCat || !nonEmpty.some(([k]) => k === _ctxCat)) {
    // keep the ORIGINAL default tab (first non-empty of the five classic
    // kinds) — adding the new category chips must not move where the panel
    // opens; only fall back to the impact-ordered first when none of them has
    // items yet.
    const _pref = ["skills", "rules", "web", "files", "other"];
    const _pick = nonEmpty.find(([k]) => _pref.indexOf(k) >= 0) || nonEmpty[0];
    _ctxCat = _pick ? _pick[0] : "skills";
  }
  const cacheSpan = (_ctxMeta && _ctxMeta.cache)
    ? `<span title="prompt tokens served from the provider's prefix (KV) cache on the last call — a share of the USED tokens, not of the window">cache <b>${_ctxMeta.cache}%</b> <span class="cn">of used · ${_fmtTok(_ctxMeta.cached)}</span></span>`
    : "";
  // B-6 (8aa7b92ea3b5): memories injected on the last turn vs how many the answer reused.
  // A state that must be READ to act, so a value with a title — never a bare glyph.
  const memSpan = (_ctxMemUse && _ctxMemUse.injected)
    ? `<span title="memories injected into the last turn's context, and how many the answer actually reused (${_ctxMemUse.unused} unused)">memory <b>${_ctxMemUse.used}/${_ctxMemUse.injected}</b> <span class="cn">used</span></span>`
    : "";
  const head = (_ctxMeta || memSpan)
    ? `<div class="ctxmeter">${_ctxMeta ? `<span>context <b>${_ctxMeta.pct}%</b> <span class="cn">of window</span></span>${cacheSpan}` +
      `<span>${_fmtTok(_ctxMeta.used)} / ${_fmtTok(_ctxMeta.budget)} tok</span>` : ""}${memSpan}</div>`
    : "";
  const bd = _ctxBreakdown || [];
  let bdHtml = "";
  if (bd.length) {
    const used = bd.reduce((a, x) => a + (x.tokens || 0), 0) || 1;
    // 2026-12-18 (operator): every share is of the TOTAL ACHIEVABLE — the model's
    // context WINDOW (`budget`, `_ctxMeta.budget`) — the SAME base as the
    // headline "context X%", so the parts add up to it and no part can read
    // larger than the total. Falls back to the used total when the meter could
    // not read the window.
    const base = (_ctxMeta && _ctxMeta.budget) ? _ctxMeta.budget : used;
    // JAG-364: the breakdown is a list of HORIZONTAL bars, coloured exactly like
    // the donut segments, sorted big -> small, with short labels so the bars get
    // the width instead of the words.
    const items = bd.map((x, i) => ({
      label: x.label, tokens: x.tokens || 0, idx: i, key: x.key,
      pct: (x.tokens || 0) / base * 100,
      col: CTX_COLS[i % CTX_COLS.length],
    })).sort((a, b) => b.tokens - a.tokens);
    const bars = items.map(x =>
      '<div class="bdbar" data-i="' + x.idx + '" data-k="' + esc(x.key || "") + '" title="' + esc(x.label) + " \u00b7 " + _fmtTok(x.tokens) + " tok \u00b7 " + x.pct.toFixed(1) + '% of window \u2014 click to list its items">' +
      '<span class="bl">' + esc(_shortLabel(x.label)) + '</span>' +
      '<span class="bt"><i style="width:' + Math.max(x.pct, 1) + "%;background:" + x.col + '"></i></span>' +
      '<b>' + x.pct.toFixed(1) + '%</b><span class="cn">' + _fmtTok(x.tokens) + "</span></div>").join("");
    bdHtml = '<div class="ctxbdnote cn">breakdown — slices sum to the total used · % of window</div><div class="ctxsplit"><div class="ctxdonut">' + _ctxDonut(bd, base, used) + "</div>" +
             '<div class="ctxbd">' + bars + "</div></div>";
  }
  const chips = nonEmpty.map(([k, label]) => {
    const n = (k === "pending" ? pending : (data[k] || [])).length;
    return `<button class="ctxchip${k === _ctxCat ? " on" : ""}" data-c="${k}">${label}` +
           ` <span class="cn">${n}</span></button>`;
  }).join("");
  const items = _ctxCat === "pending" ? pending : (data[_ctxCat] || []);
  const webUrls = (_ctxCat === "web") ? items.map(it => it && it.url).filter(Boolean) : [];
  const listBar = (_ctxCat === "web" && webUrls.length)
    ? '<div class="ctxlistbar"><span class="ctxlistlab">' + webUrls.length + ' source' + (webUrls.length > 1 ? "s" : "") + '</span>' +
      '<button type="button" class="ctxcopy" id="ctxCopyAll" title="copy all URLs, one per line — ready to paste into NotebookLM or a notes app">⧉ copy all URLs</button></div>'
    : "";
  const rows = items.length ? items.map(it => {
    const label = esc(it.label || it.path || it.url || "");
    if (it.pending && it.path) return `<button type="button" class="ctxitem" data-open="${esc(it.path)}" title="pending attachment — send a message to add it to context"><span class="ctxkind">att</span> <span>${label}</span><span class="cn">pending</span></button>`;
    if (it.pending) return `<div class="ctxitem" title="pending text — send a message to add it to context"><span class="ctxkind">text</span> <span>${label}</span><span class="cn">pending</span></div>`;
    if (it.unitemized) return `<div class="ctxitem" title="carried in context but not split by item — with this row, the list sums exactly to the category total"><span class="ctxkind">ctx</span> <span>${label}</span>${_tokSpan(it)}</div>`;
    if (it.url) return `<div class="ctxitemwrap"><a class="ctxitem" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer" title="${esc(it.url)}"><span class="ctxkind">web</span> <span>${label}</span></a>` +
      `${_tokSpan(it)}<button type="button" class="ctxcopy mini" data-url="${_attr(it.url)}" title="copy this URL">⧉</button></div>`;
    if (it.exists === false && it.path) return `<div class="ctxitem" title="read earlier in this session but no longer on disk: ${esc(it.path)} — its content is still in context"><span class="ctxkind">file</span> <span>${label}</span> <span class="cn">no longer on disk</span>${_tokSpan(it)}</div>`;
    if (it.path) return `<button type="button" class="ctxitem" data-open="${esc(it.path)}" title="open in the editor: ${esc(it.path)}"><span class="ctxkind">file</span> <span>${label}</span>${_tokSpan(it)}</button>`;
    if (_ctxCat === "other" && it.count !== undefined) return `<div class="ctxitem" title="tool output carried in context (not a file, a web page or a skill)"><span class="ctxkind">out</span> <span>${label}</span> <span class="cn">×${it.count}</span>${_tokSpan(it)}</div>`;
    const _tag = CTX_KINDSHORT[it.kind || _ctxCat] || esc(it.kind || _ctxCat);
    return `<div class="ctxitem" title="carried in context — the items of this slice"><span class="ctxkind">${_tag}</span> <span>${label}</span>${_tokSpan(it)}</div>`;
  }).join("") : '<div class="remaining">nothing here</div>';
  if (!nonEmpty.length) {
    box.innerHTML = head + '<div class="remaining" style="margin-top:8px">Nothing is carried in context yet. Files, web pages, skills and tool output appear here as the agent works — empty categories are hidden.</div>';
    return;
  }
  box.innerHTML = head + bdHtml + `<div class="ctxchips">${chips}</div>` + listBar + `<div class="ctxlist">${rows}</div>`;
  const _copyAll = $("ctxCopyAll");
  if (_copyAll) _copyAll.onclick = () => copyText(webUrls.join("\n")).then(
    ok => toast(ok ? (webUrls.length + (webUrls.length > 1 ? " URLs copied" : " URL copied")) : "copy failed", ok ? "ok" : "err"));
  box.querySelectorAll(".ctxcopy[data-url]").forEach(b => b.onclick = (e) => {
    e.preventDefault(); e.stopPropagation();
    copyText(b.getAttribute("data-url")).then(ok => toast(ok ? "URL copied" : "copy failed", ok ? "ok" : "err"));
  });
  box.querySelectorAll(".ctxchip").forEach(b => b.onclick = () => { _ctxCat = b.dataset.c; renderCtxItems(box); });
  // JAG-395: clicking a donut slice highlights the matching bar (and names it).
  box.querySelectorAll(".ctxdonut .seg").forEach(s => s.onclick = () => {
    const i = s.getAttribute("data-i");
    box.querySelectorAll(".ctxbd .bdbar").forEach(b => {
      const on = b.getAttribute("data-i") === i;
      b.classList.toggle("hl", on);
      if (on) b.scrollIntoView({ block: "nearest" });
    });
  });
  // 2026-12-25: a breakdown bar is a TAB too — clicking it lists that slice's
  // items below (every category is itemized now), so the bar and the chip are
  // two doors to the same lower level.
  box.querySelectorAll(".ctxbd .bdbar").forEach(b => b.onclick = () => {
    const k = b.getAttribute("data-k");
    if (!k || !Object.prototype.hasOwnProperty.call(data, k)) return;
    _ctxCat = k; renderCtxItems(box);
  });
  box.querySelectorAll(".ctxitem[data-open]").forEach(b => b.onclick = () =>
    _openAttachment(_isImage(b.getAttribute("data-open")) ? "img" : "file",
                    b.getAttribute("data-open")));
}
/* JAG-355: live cost of the session — a running $ total + one row per API call.
   The server folds the provider's REAL usage into the ledger and pushes a
   `cost.usage` event, so this updates mid-run. Prices are per 1M tokens. */
let _cost = null;
let _costOpen = {};   // JAG-403f: run id -> expanded (survives the live re-render)
function _usd(v) { return v == null ? "\u2014" : ("$" + (v < 0.01 ? v.toFixed(4) : v.toFixed(2))); }
function _shortModel(m) { m = String(m || "?"); return m.length > 26 ? "\u2026" + m.slice(-25) : m; }
/* 2026-12-10 (operator: *"nella scheda su budget vorrei vedere che agente ho
   chiamato … e con che LLM"*): the CALLER of a cost row. A row written by a
   subagent carries `role` (the name from Settings ▸ Subagents, recorded at spawn
   time); a main-turn row carries none and is shown as `main`. The list is never
   hardcoded here — it is whatever the ledger holds. */
function _costRole(r) {
  const role = String((r && r.role) || "").trim();
  return role || "main";
}
function _hhmmss(ts) { try { return new Date((ts || 0) * 1000).toLocaleTimeString(); } catch (e) { return ""; } }
/* JAG-403g: the one-line summary beside an inspector tab (see #inspector .ihd-s). */
function _isum(id, text, cls) {
  const el = $(id); if (!el) return;
  el.textContent = (text == null || text === "") ? "" : String(text);
  el.className = "ihd-s" + (cls ? " " + cls : "");
}
function _base(p) { p = String(p || "").replace(/[\/\\]+$/, ""); const i = Math.max(p.lastIndexOf("/"), p.lastIndexOf("\\")); return i >= 0 ? p.slice(i + 1) : p; }
/* JAG-403f: one row per API call inside an expanded run.
   JAG-560: an attempt can be failed (no money moved) or succeed without the
   provider reporting counters — both are shown instead of being hidden.
   2027-01-02 (operator: "wrapped model unacceptable … one line only per ledger"):
   the row is ONE line — compact tokens ("75.3k→108"), the role chip only for a
   subagent call (the run header already names `main`), cached/latency marked
   `.opt` (dropped in a narrow rail by the container query), full text in title. */
function _costCallsHtml(calls) {
  return calls.map(r => {
    const role = _costRole(r);
    const bad = r.status === "failed"
      ? '<span class="ct" title="' + _attr(r.error || "the call failed") + '">failed</span>'
      : (r.usage_basis === "missing"
        ? '<span class="ct" title="the provider reported no token counters for this call">no usage</span>'
        : "");
    const latTxt = (r.latency_ms != null)
      ? (r.latency_ms >= 1000 ? (r.latency_ms / 1000).toFixed(1) + "s" : r.latency_ms + "ms")
      : "";
    const lat = latTxt ? '<span class="ct opt">' + latTxt + "</span>" : "";
    const roleTag = role === "main" ? ""
      : '<span class="ct cr" title="' + _attr("subagent role: " + role) + '">' + esc(role) + "</span>";
    const inTxt = "in " + _fmtTok(r.prompt) + " \u2192 out " + _fmtTok(r.completion);
    const tokTxt = _fmtTok(r.prompt) + "\u2192" + _fmtTok(r.completion);
    const cw = [];
    if (r.cached) cw.push(_fmtTok(r.cached) + " cached");
    if (r.cache_write) cw.push(_fmtTok(r.cache_write) + " write");
    const cacheTag = cw.length
      ? '<span class="ct opt" title="' + _attr("cached prompt " + _fmtTok(r.cached)
          + " \u00b7 cache write " + _fmtTok(r.cache_write)) + '">' + cw.join(" \u00b7 ") + "</span>"
      : "";
    const costTxt = (r.src === "estimate" ? "\u2248" : "") + _usd(r.usd);
    const full = [role, String(r.model || ""), _hhmmss(r.ts), inTxt,
      cw.length ? cw.join(" \u00b7 ") : "",
      r.status === "failed" ? "failed: " + (r.error || "")
        : (r.usage_basis === "missing" ? "no usage" : ""),
      latTxt, costTxt].filter(Boolean).join(" \u00b7 ");
    // The call time lives in the tooltip only: the run header above already
    // carries the turn's clock, and at a narrow rail the row must keep the model.
    return '<div class="costrow" title="' + _attr(full) + '">' +
      roleTag +
      '<span class="cm" title="' + _attr(r.model || "") + '">' + esc(_shortModel(r.model)) + "</span>" +
      '<span class="ct" title="' + _attr(inTxt + " tokens") + '">' + tokTxt + "</span>" +
      cacheTag + bad + lat +
      '<span class="cu" title="' + (r.src === "provider" ? "exact \u2014 charged by the provider"
        : (r.src === "estimate" ? "estimated from the real token counts \u00d7 rates" : "no price known for this model")) + '">'
        + costTxt + "</span></div>";
  }).join("");
}
/* JAG-403f: one COLLAPSED row per run — its total, call count and model(s). */
function _costRunHtml(g) {
  const open = !!_costOpen[g.key];
  const n = g.calls.length;
  const models = [...new Set(g.calls.map(r => _shortModel(r.model)))];
  // A run's caller is unambiguous in practice (one role spawns one run), so the
  // header names it when every call agrees — the collapsed row then answers
  // "which agent" without expanding.
  const roles = [...new Set(g.calls.map(_costRole))];
  const roleTxt = roles.length === 1 ? roles[0] : (roles.length + " agents");
  const mtxt = g.key === "~norun"
    ? "older calls (no run id)"
    : (models.length === 1 ? models[0] : (models.length + " models"));
  const money = g.usd == null ? (g.unpriced ? "\u2014" : "$0") : _usd(g.usd);
  const unp = g.unpriced ? ' <span class="rn">\u00b7 ' + g.unpriced + " unpriced</span>" : "";
  const failed = g.calls.filter(r => r.status === "failed").length;
  const fail = failed ? ' <span class="rn">\u00b7 ' + failed + " failed</span>" : "";
  return '<div class="runrow">' +
    '<div class="runhd" data-k="' + _attr(g.key) + '" title="' + (open ? "collapse" : "expand") + ' this run \u00b7 ' + _attr(mtxt) + '">' +
      '<span class="caret">' + (open ? "\u25be" : "\u25b8") + "</span>" +
      '<span class="rt">' + esc(_hhmmss(g.ts)) + "</span>" +
      '<span class="rm cr" title="which agent ran this turn">' + esc(roleTxt) + "</span>" +
      '<span class="rm">' + esc(mtxt) + "</span>" +
      '<span class="rn">' + n + " call" + (n === 1 ? "" : "s") + unp + fail + "</span>" +
      '<span class="cu">' + money + "</span>" +
    "</div>" +
    (open ? '<div class="runbody">' + _costCallsHtml(g.calls) + "</div>" : "") +
    "</div>";
}
function renderCosts() {
  const box = $("costList"); if (!box) return;
  const c = _cost;
  const total = $("costTotal"), sub = $("costSub"), metrics = $("costMetrics");
  // 2e1155cf286a: an empty ledger reads on ONE line — "$0 no calls yet" — instead of a
  // card with a row of zeroes plus a second "no calls yet" line under it.
  if (metrics) metrics.hidden = !(c && Number(c.calls || 0) > 0);
  if (!c) { if (total) total.textContent = "$0"; if (sub) sub.textContent = "no calls yet"; _isum("sCost", ""); box.innerHTML = ""; return; }
  const hasPricedCalls = Number(c.priced_calls || 0) > 0;
  const totalText = c.calls ? (hasPricedCalls ? _usd(c.total_usd)
    : (c.unknown_calls ? "\u2014" : "$0")) : "$0";
  if (total) total.textContent = totalText;
  _isum("sCost", c.calls
    ? (totalText + " \u00b7 " + c.calls + " call" + (c.calls === 1 ? "" : "s"))
    : "", c.calls && c.unknown_calls ? "warn" : "");
  // JAG-361: state whether the money is EXACT (the provider reported the charge
  // itself) or estimated from the real token counts x the rate table.
  const _sourceCounts = [];
  if (c.provider_calls) _sourceCounts.push(c.provider_calls + " exact");
  if (c.estimated_calls) _sourceCounts.push(c.estimated_calls + " estimated");
  const _otherPriced = Math.max(0, (c.priced_calls || 0)
    - (c.provider_calls || 0) - (c.estimated_calls || 0));
  if (_otherPriced) _sourceCounts.push(_otherPriced + " legacy priced");
  if (c.unknown_calls) _sourceCounts.push(c.unknown_calls + " unpriced");
  // JAG-560: attempts that failed, or succeeded with no counters, are facts too.
  if (c.failed) _sourceCounts.push(c.failed + " failed");
  if (c.missing_usage) _sourceCounts.push(c.missing_usage + " no usage");
  const _p50 = c.latency_ms_p50 != null
    ? (c.latency_ms_p50 >= 1000 ? (c.latency_ms_p50 / 1000).toFixed(1) + "s"
                                : c.latency_ms_p50 + "ms")
    : "";
  if (_p50) _sourceCounts.push("p50 " + _p50);
  // AISHC-6: WHERE the time went — prefill (ttft) vs the decode rate, from the
  // provider's own `timings` (llama.cpp). Shown only when a provider reported them.
  if (c.ttft_ms_p50 != null) _sourceCounts.push("ttft " + c.ttft_ms_p50 + "ms");
  if (c.tokens_per_sec_p50 != null)
    _sourceCounts.push(c.tokens_per_sec_p50.toFixed(1) + " tok/s");
  // b34eb2491b9b: the ROW shows the number, the PROOF opens on demand — the exact/estimated/
  // unpriced/failed breakdown is the tooltip, not a wrapped second paragraph.
  if (sub) sub.textContent = c.calls
    ? (c.calls + " call" + (c.calls === 1 ? "" : "s") + (_p50 ? " \u00b7 p50 " + _p50 : ""))
    : "no calls yet";
  if (total) total.title = c.calls ? ("billing: " + _sourceCounts.join(" \u00b7 ")) : "";
  if ($("costCalls")) $("costCalls").textContent = (c.calls || 0) + " calls";
  if ($("costIn")) $("costIn").textContent = _fmtTok(c.tokens_in) + " in";
  if ($("costOut")) $("costOut").textContent = _fmtTok(c.tokens_out) + " out";
  if ($("costCached")) {
    $("costCached").textContent = _fmtTok(c.cached) + " cached";
    $("costCached").title = _fmtTok(c.cache_write) + " cache-write tokens";
  }
  // JAG-403h: group the (newest-first) calls by run. A call WITHOUT a run id (older
  // ledger rows, non-turn callers) is folded into ONE bucket — before, each became
  // its own row and 60 single-call rows flooded the panel.
  const groups = [], idx = {};
  (c.recent || []).forEach(r => {
    const key = r.run || "~norun";
    let g = idx[key];
    if (!g) { g = { key: key, calls: [], usd: null, unpriced: 0, ts: r.ts }; idx[key] = g; groups.push(g); }
    g.calls.push(r);
    if (r.usd == null) g.unpriced++; else g.usd = (g.usd || 0) + r.usd;
  });
  // 2026-12-10: the per-AGENT breakdown — role · model · calls · cost — so the
  // operator sees at a glance which subagent he called, WHICH LLM it ran on and
  // what it cost, without expanding every run. The markup is a PURE function in
  // the import-free leaf module (`costRoleBlockHTML`, 01-core.js), so an
  // acceptance test renders the SHIPPED string instead of grepping this source;
  // the roles come from the LEDGER (`by_role`), never a hardcoded list. It reuses
  // the panel's own `.runrow`/`.runhd`/`.rm`/`.rn`/`.cu` vocabulary, and is empty
  // when there is only the main turn (nothing to compare).
  const roleBlock = costRoleBlockHTML(c.by_role, esc, _shortModel);
  box.innerHTML = roleBlock + groups.map(_costRunHtml).join("");
  box.querySelectorAll(".runhd").forEach(h => { if (h.classList.contains("costrolehd")) return; h.onclick = () => { _costOpen[h.dataset.k] = !_costOpen[h.dataset.k]; renderCosts(); }; });
}
async function loadCosts() {
  if (!sessionId) { _cost = null; renderCosts(); return; }
  try { const d = await api("GET", "/api/costs?session=" + encodeURIComponent(sessionId)); if (d && !d.error) _cost = d; }
  catch (e) { _cost = null; }
  renderCosts();
}
/* JAG-536 W5: `POST /api/costs/reset` had NO door — the counters accumulated for
   the life of the session with no way to start a measurement clean. */
async function resetCosts() {
  if (!sessionId) { toast("open a session first"); return; }
  if (!(await confirmDelete("reset the cost ledger of this session?\nThe calls stay spent — only the counters are cleared."))) return;
  let r = {};
  try { r = await api("POST", "/api/costs/reset", { session: sessionId }); } catch (e) { r = { error: String(e) }; }
  if (r && r.error) { toast("✕ " + r.error); return; }
  toast("cost ledger reset");
  loadCosts();
}
/* JAG-536 W5: `POST /api/context/preview` had NO door either — the assembler's own
   dry run (compaction outcome, token totals, memories) was CLI/MCP-only. */
async function ctxPreview() {
  const out = $("ctxPvOut");
  if (!out) return;
  if (!sessionId) { out.textContent = "open a session first"; return; }
  out.textContent = "previewing…";
  let r = {};
  try {
    r = await api("POST", "/api/context/preview",
                  { session: sessionId, message: (($("ctxPvMsg") || {}).value || "").trim() });
  } catch (e) { r = { error: String(e) }; }
  if (r && r.error) { out.textContent = "✕ " + r.error; return; }
  const c = r.compaction || {};
  out.textContent = "";
  const kv = (k, v) => {
    const row = document.createElement("div");
    row.className = "ctxrow";
    const a = document.createElement("span"); a.className = "remaining"; a.textContent = k;
    const b = document.createElement("span"); b.textContent = " " + v;
    row.append(a, b); out.append(row);
  };
  kv("sent", (r.final_messages != null ? r.final_messages : "?") + " msgs · "
    + (r.final_tokens != null ? r.final_tokens : "?") + " tok of "
    + (r.budget_tokens != null ? r.budget_tokens : "?"));
  kv("system prompt", (r.system_prompt_tokens != null ? r.system_prompt_tokens : "?") + " tok");
  kv("transcript", (r.transcript_messages != null ? r.transcript_messages : "?") + " msgs");
  kv("compaction", "kept " + (c.kept != null ? c.kept : 0)
    + " · dropped " + (c.dropped != null ? c.dropped : 0)
    + " · truncated " + (c.truncated != null ? c.truncated : 0)
    + (c.summary ? " · " + c.summary : ""));
  kv("memories", (r.retrieval_hits != null ? r.retrieval_hits : 0) + " injected");
  (r.retrieval_samples || []).forEach(s => {
    const d = document.createElement("div");
    d.className = "remaining";
    d.style.cssText = "margin-top:4px;white-space:pre-wrap;word-break:break-word";
    d.textContent = "· " + String(s || "").slice(0, 160);
    out.append(d);
  });
}
// A turn emits many usage events; rebuilding the whole cost panel on each one janked
// the panel. Coalesce the render (trailing 150 ms so the last event still paints).
let _costRenderT = null;
function _scheduleCostRender() {
  if (_costRenderT != null) return;
  _costRenderT = setTimeout(() => { _costRenderT = null; renderCosts(); }, 150);
}
function costLive(call) {
  if (!call) return;
  if (!_cost) _cost = { calls: 0, tokens_in: 0, tokens_out: 0, cached: 0,
    cache_write: 0, total_usd: 0, unknown_calls: 0, provider_calls: 0,
    estimated_calls: 0, recent: [], priced: false };
  _cost.calls = call.calls || (_cost.calls + 1);
  if (call.total_usd != null) _cost.total_usd = call.total_usd;
  _cost.tokens_in = call.tokens_in != null ? call.tokens_in : (_cost.tokens_in || 0) + (call.prompt || 0);
  _cost.tokens_out = call.tokens_out != null ? call.tokens_out : (_cost.tokens_out || 0) + (call.completion || 0);
  _cost.cached = call.tokens_cached != null
    ? call.tokens_cached : (_cost.cached || 0) + (call.cached || 0);
  _cost.cache_write = call.tokens_cache_write != null
    ? call.tokens_cache_write : (_cost.cache_write || 0) + (call.cache_write || 0);
  _cost.unknown_calls = call.unknown_calls != null
    ? call.unknown_calls : (_cost.unknown_calls || 0) + (call.usd == null ? 1 : 0);
  _cost.provider_calls = call.provider_calls != null
    ? call.provider_calls : (_cost.provider_calls || 0) + (call.src === "provider" ? 1 : 0);
  _cost.estimated_calls = call.estimated_calls != null
    ? call.estimated_calls : (_cost.estimated_calls || 0) + (call.src === "estimate" ? 1 : 0);
  _cost.priced_calls = call.priced_calls != null
    ? call.priced_calls : (_cost.priced_calls || 0) + (call.usd != null ? 1 : 0);
  _cost.recent = [call].concat(_cost.recent || []).slice(0, 60);
  _scheduleCostRender();
}
if ($("costRefresh")) $("costRefresh").onclick = async () => {
  const b = $("costRefresh"); const t = b.textContent;
  b.disabled = true; b.textContent = "\u21bb refreshing\u2026";
  let r = {};
  try { r = await api("POST", "/api/costs/refresh", {}); }
  finally { b.disabled = false; b.textContent = t; }
  // JAG-527: two independent sources — report BOTH, never a vague "done".
  const cloud = (r && r.openrouter) || {}, direct = (r && r.deepseek) || {};
  const bits = [
    cloud.ok ? (cloud.count + " OpenRouter prices cached") : ("OpenRouter: " + (cloud.error || "failed")),
    direct.ok ? ("official table updated (" + ((direct.models || []).length) + " models)")
              : ("official table: " + (direct.error || "failed")),
  ];
  toast(((r && r.ok) ? "\u21bb " : "price refresh failed \u2014 ") + bits.join(" \u00b7 "),
        (r && r.ok) ? "ok" : "warn");
  loadCosts();
};

// M3: module exports
export { splitThinkTail, ctxNa, loadRole, loadRulesPanel, _rulesRefRow, _rulesRow, markRuleDirty, saveRuleSource, loadCtx, _ctxItems, _ctxCat, _ctxTokens, _ctxMeta, _ctxBreakdown, _ctxMemUse, _ctxHost, _pendingCtxItems, _renderPendingCtxItems, loadCtxItems, _fmtTok, CTX_COLS, CTX_ABBR, _shortLabel, _ctxDonut, _ctxEmptyState, _ctxItemsErr, renderCtxItems, _cost, _costOpen, _usd, _shortModel, _hhmmss, _isum, _base, _costCallsHtml, _costRunHtml, renderCosts, loadCosts, resetCosts, ctxPreview, costLive, _setCtxHost};

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setCtxHost(v) { _ctxHost = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { ctxPreview, markRuleDirty, resetCosts, saveRuleSource });
