/* JAG-91/JAG-127: LLM selector — ALL providers' models, grouped, keyboard-navigable,
   persisted in localStorage (ref = "<provider>:<model>"). */

// M3: cross-module imports
import { _markSayWork } from './04-toolcards.js';
import { $, _nodeIds, sessionId, approvalCardHTML } from './01-core.js';
import { _logAppend, _setRailBadge } from './02-chat-todos.js';
import { OPERATOR_SRC, updateJump, who } from './03-pwa.js';
import { toast } from './06-composer.js';
import { api, send } from './08-slash-send.js';
import { _ctxCardHTML, _ctxDisplay, selectSession } from './09-sessions.js';
import { resetChat } from './10-session-actions.js';
import { _ctxHost, _isum, loadCtx, loadCtxItems, renderCtxItems, _setCtxHost} from './11-context-costs.js';
import { compactNow } from './12-settings.js';
import { _commandTarget, goalVisible, goalVerdictOk, loadDocBar, PLAN_MARK, PLAN_WHY } from './13-plan-goal.js';
import { connectFeed } from './15-feed.js';
import { confirmDelete, uiAsk, uiConfirm } from './16-tools-panels.js';
import { _winRestore, dragify, loadRouting, openSettings, scheduleDiagnosticsRefresh } from './17-settings-window.js';
import { _openCtx, _pvCopy, esc, openFile } from './19-knowledge-docs.js';
import { _attr } from './20-git.js';
import { openInEditor } from './21-diff-markdown.js';

let _modelsCache = [];   // flat [{ref,id,provider,pname,local,configured,reachable,available,ctx,loaded}]
let _modelItems = [];    // items currently rendered, in visual order
let _modelHi = 0;        // highlighted index (keyboard)
let _sessModel = {};     // JAG-157: per-session model {sessionId: modelRef}
let _sessTitle = {};     // JAG-479: per-session title, so the runs panel names a row
let _sessPath = {};      // JAG-933: per-session transcript path, as the SERVER reports it
let _sessList = [];      // JAG-479: the last /api/sessions payload (real server truth)

/* JAG-157: a session remembers its own LLM; fall back to the global default. */
function currentModel() { return (sessionId && _sessModel[sessionId]) || localStorage.getItem("sf_model") || ""; }
/* 4aafef005a00: model refs come as `provider:id` AND `provider/model` — the button shows the
   LAST segment only (the provider is in the menu and the tooltip).
   2026-12-13 (operator: *"models ending with :free … are labeled wrong … i read ONLY :free"*):
   the ref grammar is `<provider>:<model_id>` — the FIRST ':' is the provider separator — and
   the model_id may ITSELF carry a variant tag (`z-ai/glm-5.3-flash:batch`,
   `meta/muse-ember-1.1:free`). Splitting on the LAST ':' returned only that TAG (`free`), never
   the model. Drop the provider prefix first (only when it carries no '/', so a BARE
   `org/name:tag` stays intact), then keep the last path segment WITH its tag. */
function _modelShort(ref) {
  const s = String(ref || "");
  const c = s.indexOf(":");
  const rest = (c > 0 && s.slice(0, c).indexOf("/") < 0) ? s.slice(c + 1) : s;
  const j = rest.lastIndexOf("/");
  return j >= 0 ? rest.slice(j + 1) : rest;
}
/* A ref is usable only when the LIVE catalogue still exposes it. The list is
   generic: local providers merge what their server reports, so an installed
   model that was never written into providers.yaml is still selectable. */
function _modelKnown(ref) {
  const value = String(ref || "");
  if (!value) return false;
  return _modelsCache.some(m => m.ref === value || (!value.includes(":") && m.id === value));
}
/* JAG-565: true/false from the declared catalogue, null when unknown (a live
   local model that was never declared). Only an explicit false warns. */
function _modelVision(ref) {
  const value = String(ref || "");
  if (!value) return null;
  const hit = _modelsCache.find(m => m.ref === value || (!value.includes(":") && m.id === value));
  return (hit && typeof hit.vision === "boolean") ? hit.vision : null;
}
function _visionModelHint() {
  const hit = _modelsCache.find(m => m.vision === true && m.available !== false);
  return hit ? _modelShort(hit.ref) : "";
}
let _defaultModelRef = "";
function _fallbackModel() {
  // A model the local router already has LOADED is the only fallback that is
  // callable without a key or credit check, so it wins over a cloud default.
  const warmLocal = _modelsCache.find(m => m.local && m.loaded);
  if (warmLocal) return warmLocal.ref;
  if (_defaultModelRef && _modelKnown(_defaultModelRef)) return _defaultModelRef;
  const cloud = _modelsCache.find(m => m.available && !m.local);
  const any = _modelsCache.find(m => m.available);
  return (cloud || any || {}).ref || "";
}
let _modelFallbackTried = new Set();
/* When a saved model ID disappears (retired vendor ID, removed local model),
   keep the chat usable: switch to an available model AND persist the change.
   Providers that merely lack a key stay selected — that is a key problem, not
   a missing model. */
async function _ensureAvailableModel() {
  if (!sessionId || !_modelsCache.length) return;
  const ref = _sessModel[sessionId];
  if (!ref || _modelKnown(ref)) return;
  const key = sessionId + "|" + ref;
  if (_modelFallbackTried.has(key)) return;
  _modelFallbackTried.add(key);
  const next = _fallbackModel();
  if (!next || next === ref) return;
  // 2026-12-19: a repair belongs to THIS chat; never rewrite the global fallback.
  _sessModel[sessionId] = next;
  modelLabel();
  try {
    await api("POST", "/api/sessions/" + encodeURIComponent(sessionId) + "/model", { model: next });
    toast("Model " + _modelShort(ref) + " is no longer available; switched to "
      + _modelShort(next) + ".", "warn");
  } catch (e) {
    toast("Model " + _modelShort(ref) + " is no longer available; pick another model.", "err");
  }
  scheduleDiagnosticsRefresh();
  renderModelMenu();
}
function modelLabel() {
  const b = $("model-btn"); if (!b) return;
  const n = b.querySelector(".mname") || b;
  const ref = currentModel();
  // 2026-12-16: provenance refinement — the label must say WHY this model is
  // in use; a bare name after a restart was indistinguishable between the
  // routing default, a per-session override and an auto-picked fallback.
  // 2026-12-18: the provenance is a MARK, not a word — a trailing " *" flags the
  // DECLARED default; a per-session pick shows the bare name (no "override").
  // The full explanation stays in the tooltip.
  const override = (sessionId && _sessModel[sessionId]) || "";
  const eff = override || ref || _defaultModelRef || "";
  const isDefault = !!_defaultModelRef && eff === _defaultModelRef;
  n.textContent = eff ? (_modelShort(eff) + (isDefault ? " *" : "")) : "model";
  // the button shows the last segment; the FULL ref stays in the tooltip
  b.title = override
    ? ("session override \u2014 this chat uses " + override
       + " instead of the default; open the model menu and choose 'use default' to clear the override")
    : (eff ? ("default model \u2014 now: " + eff + "; choose the LLM for this chat")
           : "choose the LLM for this chat");
}
async function loadModels() {
  try {
    const d = await api("GET", "/api/models");
    const flat = [];
    (d.providers || []).forEach(p => (p.models || []).forEach(m => flat.push({
      ref: m.ref || (p.id + ":" + m.id), id: m.id, provider: p.id,
      pname: p.name || p.id, local: !!p.local, kind: p.kind || "",
      configured: p.configured !== false,
      reachable: (typeof p.reachable === "boolean") ? p.reachable : null,
      available: p.available !== false,
      ctx: m.context_length || 0, loaded: !!m.loaded, vision: m.vision,
    })));
    _modelsCache = flat;
    _defaultModelRef = d.default && _modelKnown(d.default) ? d.default : "";
    let cur = currentModel();
    if (cur && !_modelKnown(cur)) cur = "";
    // 2026-12-16: NEVER persist an auto-picked fallback (a loaded model, the
    // first of the list, a cloud pick): after a restart it masqueraded as a
    // deliberate choice and the button showed a bare name with no provenance.
    // Only a pre-existing choice, or the API-declared default
    // (_defaultModelRef, from d.default), may be written to sf_model; with
    // neither, sf_model stays empty and modelLabel() presents the declared
    // default as "default \u00b7 <name>".
    if (!cur) cur = _defaultModelRef || "";
    // JAG-157: don't overwrite the global default while a session has its own model.
    if (cur && !(sessionId && _sessModel[sessionId])) localStorage.setItem("sf_model", cur);
    modelLabel(); renderModelMenu();
    _ensureAvailableModel();
  } catch (e) { /* selector must never break the app */ }
}
/* JAG-352: the chat model menu doubles as the compaction-model picker.
   `_mmMode` toggles the two lists; `_compactRef` mirrors the pinned summarizer. */
let _mmMode = "chat", _compactRef = "";
async function loadCompactionRef() {
  try {
    const d = await api("GET", "/api/routing");
    _compactRef = (((d.config || {}).roles || {}).summarizer || {}).model || "";
    renderModelMenu();
  } catch (e) { /* the menu must never break on a routing hiccup */ }
}
async function chooseCompactionModel(ref) {
  _compactRef = ref;
  try {
    await api("POST", "/api/routing", { roles: { summarizer: { model: ref } } });
    toast("compaction model: " + _modelShort(ref));
  } catch (e) { toast("could not save compaction model", "err"); }
  _mmMode = "chat";
  const m = $("modelMenu"); if (m) m.hidden = true;
  if (typeof loadRouting === "function") loadRouting();
  renderModelMenu();
}
/* 2026-12-16: back to the declared default — clears the per-session override
   (the /model endpoint's clear path is an EMPTY model, same endpoint
   chooseModel posts to) and makes the API default the global choice again. */
function useDefaultModel() {
  if (sessionId) {
    _sessModel[sessionId] = "";
    api("POST", "/api/sessions/" + encodeURIComponent(sessionId) + "/model", { model: "" }).catch(() => {});
  }
  if (_defaultModelRef) localStorage.setItem("sf_model", _defaultModelRef);
  else localStorage.removeItem("sf_model");
  modelLabel();
  renderModelMenu();
}
function renderModelMenu(q) {
  // 2026-12-11: a caller-supplied host (the AI Review picker) owns the menu while it is
  // open; the chat menu is the default target. Same builder either way.
  const box = (_mmHost && _mmHost.host) || $("modelMenu"); if (!box) return;
  box.classList.add("model-menu");  // ONE shared surface: chat, review, Orbit
  const compact = _mmMode === "compact";
  const cur = compact ? (_compactRef || "") : ((_mmHost && _mmHost.host) ? (_mmHost.current || "") : currentModel());
  const query = (q || "").toLowerCase();
  box.innerHTML = "";
  if (_mmHost && _mmHost.host) {
    const head = document.createElement("div"); head.className = "mm-head";
    const ttl = document.createElement("span"); ttl.className = "mm-title";
    ttl.textContent = "Choose model";
    const x = document.createElement("button"); x.type = "button";
    x.className = "mm-close"; x.textContent = "✕";
    x.setAttribute("aria-label", "Close model picker");
    x.title = "Close model picker";
    x.onclick = (e) => { e.stopPropagation(); closeModelMenuHost(); };
    head.append(ttl, x); box.appendChild(head);
  }
  if (!compact && !(_mmHost && _mmHost.host)) {
    // 2026-12-16: a status row first — which model is in use, and WHY.
    // 2026-12-18: same mark as the button — a trailing " *" means the DECLARED
    // default; a per-session pick shows the bare name (the word is gone).
    const ovr = (sessionId && _sessModel[sessionId]) || "";
    const eff = ovr || currentModel() || _defaultModelRef || "";
    const st = document.createElement("div");
    st.className = "mm-status";
    st.textContent = eff
      ? (_modelShort(eff) + (eff === _defaultModelRef ? " *" : ""))
      : "model";
    st.title = eff;
    box.appendChild(st);
    if (ovr) {
      const back = document.createElement("div");
      back.className = "mi mm-usedefault";
      back.textContent = "\u21a9 use default" + (_defaultModelRef ? (": " + _modelShort(_defaultModelRef)) : "");
      back.title = "clear the session override and use the default model";
      back.onclick = () => useDefaultModel();
      box.appendChild(back);
    }
  }
  const bar = document.createElement("div");
  bar.className = "mm-bar";
  if (_mmHost && _mmHost.host) bar.style.display = "none";  // non-chat hosts: pure model list
  bar.title = compact ? "back to chat models"
    : "choose the model that summarizes the transcript on compact";
  bar.innerHTML = '<span class="lbl">⛭ compaction</span><span class="val">' +
    esc(_compactRef ? _modelShort(_compactRef) : "auto (by pattern)") + '</span><span class="bg">' +
    (compact ? "← chat models" : "change ▸") + '</span>';
  bar.onclick = (e) => { e.stopPropagation(); _mmMode = compact ? "chat" : "compact"; renderModelMenu(); };
  box.appendChild(bar);
  const inp = document.createElement("input");
  inp.id = "modelSearch"; inp.className = "inp";
  inp.placeholder = (compact ? "search compaction models…  " : "search models…  ") + "(↑↓ · ⏎ · esc)";
  inp.style.cssText = "box-sizing:border-box;width:calc(100% - 16px);margin:2px 8px 6px;padding:6px 8px;font-size:12px";
  inp.value = q || "";
  box.appendChild(inp);
  _modelItems = [];
  const groups = {};
  _modelsCache.forEach(m => {
    if (query && !(m.ref.toLowerCase().includes(query) || m.id.toLowerCase().includes(query))) return;
    const g = groups[m.provider] = groups[m.provider] || { name: m.pname, local: m.local,
      kind: m.kind, configured: m.configured, reachable: m.reachable,
      available: m.available, items: [] };
    g.items.push(m);
  });
  Object.keys(groups)
    .sort((a, b) => (groups[b].local - groups[a].local) || a.localeCompare(b))
    .forEach(pid => {
      const g = groups[pid];
      const h = document.createElement("div"); h.className = "mh";
      // A harness provider is NOT an HTTP endpoint: "no key" / "unreachable" would
      // be false. It is installed (its binary is on PATH) or it is not.
      h.textContent = g.name + (g.kind === "harness"
          ? (g.available ? " · harness" : " · harness (not installed)")
          : ((g.local ? " · local" : "")
             + (g.configured ? "" : " · no key")
             + (g.reachable === false ? " · unreachable" : "")));
      box.appendChild(h);
      g.items.forEach(m => {
        const it = document.createElement("div");
        it.className = "mi" + (m.ref === cur ? " active" : "");
        // 2026-12-19 (operator: the menu highlighted the WRONG model): `paintModelHi`
        // indexed the `.mi` elements of the WHOLE box, but the box also holds the
        // `use default` row and the `no model` line — both `.mi` — so the highlight
        // was shifted by one whenever a session override was set. Tag the MODEL rows
        // so the highlight and the scroll target address ONLY them.
        it.dataset.mref = m.ref;
        const _harness = m.kind === "harness";
        const dot = document.createElement("span");
        dot.textContent = m.loaded ? "●" : (m.reachable === false ? "⊘" : (m.available ? "○" : "⊘"));
        dot.title = _harness ? (m.available ? "installed — picking it runs this session on the CLI" : "not installed (its binary is not on PATH)")
          : (m.reachable === false ? "configured, endpoint unreachable"
             : (m.available ? "available" : "no key"));
        const nm = document.createElement("span");
        // min-width:0 lets the flex item shrink below its content width, so a long
    // model id ELLIPSIZES instead of widening the popover past the viewport.
    nm.style.cssText = "flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
        nm.textContent = _harness ? m.pname : m.id;
        const bg = document.createElement("span"); bg.className = "bg";
        bg.textContent = _harness ? "harness" : (m.loaded ? "loaded" : (m.ctx ? Math.round(m.ctx / 1024) + "k ctx" : ""));
        it.append(dot, nm, bg);
        it.title = _harness ? (m.pname + " — run this session on the external " + m.pname + " CLI") : m.ref;
        it.onclick = () => (compact ? chooseCompactionModel(m.ref) : chooseModel(m.ref));
        it.onmouseenter = () => { _modelHi = _modelItems.indexOf(m); paintModelHi(); };
        _modelItems.push(m);
        box.appendChild(it);
      });
    });
  if (!_modelItems.length) box.insertAdjacentHTML("beforeend", '<div class="mi">no model</div>');
  _modelHi = Math.max(0, _modelItems.findIndex(m => m.ref === cur));
  paintModelHi();
  inp.oninput = () => renderModelMenu(inp.value);
  inp.onkeydown = modelKey;
  inp.focus();
}
function paintModelHi() {
  const box = (_mmHost && _mmHost.host) || $("modelMenu"); if (!box) return;
  // ONE selector for the model rows: the `use default` row and `no model` are also
  // `.mi`, so indexing every `.mi` shifted the highlight off the real current model.
  const els = box.querySelectorAll(".mi[data-mref]");
  els.forEach((el, i) => el.classList.toggle("hl", i === _modelHi));
  const el = els[_modelHi];
  if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
}
function modelKey(e) {
  if (e.key === "ArrowDown") { e.preventDefault(); _modelHi = Math.min(_modelHi + 1, _modelItems.length - 1); paintModelHi(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); _modelHi = Math.max(_modelHi - 1, 0); paintModelHi(); }
  else if (e.key === "Enter") { if (_modelItems[_modelHi]) { e.preventDefault(); const pick = (_mmMode === "compact") ? chooseCompactionModel : chooseModel; pick(_modelItems[_modelHi].ref); } }
  else if (e.key === "Escape") { e.preventDefault(); if (_mmHost && _mmHost.host) closeModelMenuHost(); else { const _b = $("modelMenu"); if (_b) _b.hidden = true; } }
}
function chooseModel(ref) {
  // 2026-12-11: a caller-supplied host (the AI Review picker) is NOT choosing the CHAT
  // model — it collects a reviewer ref. Hand it back and close, leaving sf_model and the
  // session's own model untouched (requirement 3: no behaviour change unless picked).
  if (_mmHost && _mmHost.host) {
    const h = _mmHost;
    closeModelMenuHost();
    if (typeof h.onPick === "function") { try { h.onPick(ref); } catch (e) {} }
    return;
  }
  if (sessionId) {
    // JAG-157: the pick belongs to THIS chat — remember it on the session (server-side).
    _sessModel[sessionId] = ref;
    api("POST", "/api/sessions/" + encodeURIComponent(sessionId) + "/model", { model: ref }).catch(() => {});
  } else {
    // 2026-12-19 (operator): a chat pick must NOT rewrite the global fallback, or every
    // OTHER chat (no model of its own) silently inherits it. With no chat open yet the
    // pick is the choice for the chat about to be created, so it goes to the global.
    localStorage.setItem("sf_model", ref);
  }
  modelLabel();
  scheduleDiagnosticsRefresh();
  const m = $("modelMenu"); if (m) m.hidden = true;
  renderModelMenu();
  // JAG-258: re-measure the context bar against the newly selected model, so the
  // bar and the auto-compaction trigger stay on the same budget.
  loadCtx();
}
/* 2026-11-28: ONE opener for the model picker — the `model-btn` and the `/models`
   slash command both call it, so the two entry points can never drift.
   2026-12-11 (operator: the AI Review button always used the default reviewer —
   there was no way to pick the model): the picker takes an OPTIONAL host. With no
   argument it is exactly the chat picker it always was; given `{host, onPick}` it
   renders the SAME menu — same `renderModelMenu`, same `_modelsCache`, same
   search/keyboard — into that host and hands the picked ref back to `onPick`
   instead of switching the chat model. ONE component, two call sites: nothing is
   duplicated and the chat behaviour is untouched. */
let _mmHost = null;          // {host, onPick} while a NON-chat caller owns the menu
let _mmBackdrop = null;
function closeModelMenuHost() {
  if (_mmBackdrop) { _mmBackdrop.remove(); _mmBackdrop = null; }
  if (_mmHost && _mmHost.host) _mmHost.host.hidden = true;
  _mmHost = null;
}
function openModelMenu(opt) {
  const m = (opt && opt.host) || $("modelMenu");
  if (!m) return;
  // A caller-supplied host is created and removed by the caller; only the chat menu
  // lives in the layout, so only it is the persistent global.
  _mmHost = (opt && opt.host) ? { host: m, onPick: opt.onPick || null, current: opt.current || "" } : null;
  if (_mmBackdrop) { _mmBackdrop.remove(); _mmBackdrop = null; }
  if (_mmHost) {
    _mmBackdrop = document.createElement("div");
    _mmBackdrop.className = "mm-backdrop";
    _mmBackdrop.setAttribute("aria-hidden", "true");
    _mmBackdrop.onclick = () => closeModelMenuHost();
    document.body.appendChild(_mmBackdrop);
  }
  m.hidden = false; _mmMode = "chat"; renderModelMenu();
}
$("model-btn").onclick = (e) => { e.stopPropagation(); const m = $("modelMenu"); const open = m.hidden; m.hidden = !open; if (open) { _mmMode = "chat"; renderModelMenu(); } };
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && _mmHost && _mmHost.host && !_mmHost.host.hidden) { e.preventDefault(); closeModelMenuHost(); }
});
document.addEventListener("click", e => {
  if (_mmHost && _mmHost.host && !_mmHost.host.hidden
      && !_mmHost.host.contains(e.target)
      && !(e.target.closest && e.target.closest("[data-git-review-model]"))) closeModelMenuHost();
  const m = $("modelMenu");
  // JAG-431r4b: the button's label is a <span> — e.target.id is "" when the label
  // is clicked, so this closer ran in the SAME bubble as the opener and instantly
  // re-closed the menu (only the 1-2px padding kept it open). Use closest().
  if (m && !m.hidden && !m.contains(e.target) && !(e.target.closest && e.target.closest("#model-btn"))) m.hidden = true;
});
async function loadStatus() {
  try {
    const s = await api("GET", "/api/status");
    if (s.sandbox) {
      const sb = s.sandbox;
      // JAG-359: a status dot + one short word; the backend detail moves to the tip.
      $("sbxPill").className = "pill sbox" + (sb.isolated ? " ok" : " warn");
      const _st = $("sbxTxt"); if (_st) _st.textContent = sb.isolated ? "sandboxed" : "no sandbox";
      $("sbxPill").title = "sandbox backend: " + sb.backend + " (requested: " +
        (sb.requested || "?") + ")" +
        (sb.isolated ? " — sandboxed (isolated)" : " — host execution, no sandbox");
    }
  } catch { /* /api/status is best-effort: the meter keeps its last value */ }
  if (!loadApprPill._done) { loadApprPill._done = true; loadApprPill(); }
  if (!loadRemainsPill._done) { loadRemainsPill._done = true; loadRemainsPill(); }
  loadHome();
}
/* 5b08529d917d: the approval MODE is a different fact from the sandbox backend and it
   changes rarely, so it is fetched ONCE per page (GET /api/tools carries the live
   policy), never on every status poll. The chip reports the mode; clicking opens the
   APPROVALS inbox (2026-11-21, operator: the chip opened the global Permissions page
   instead of the approvals) — the value stays owned by Settings › Permissions. */
/* 2026-12-18 (operator): on touch the pill is a DIRECT toggle, not a Settings
   shortcut — there is no hover and Settings is buried. Desktop keeps the old click
   (open Settings). The save is the SAME POST /api/tools {approvals:{mode}} the
   Settings seg uses (16-tools-panels scheduleApprovalSave); the server merges a
   partial approvals block, so no other policy field is touched. */
function _apprIsTouch() {
  try {
    return !!(window.matchMedia && (window.matchMedia("(pointer: coarse)").matches ||
      window.matchMedia("(max-width: 900px)").matches));
  } catch (_) { return false; }
}
function _paintApprPill(el, mode) {
  const full = mode === "full";
  el._apprMode = mode;
  el.hidden = false;
  el.className = "pill sbox" + (full ? " warn" : " ok");
  el.textContent = "approvals: " + mode;
  el.dataset.mode = mode;
  el.setAttribute("aria-pressed", full ? "true" : "false");
  el.title = "tool approval mode: " + mode + (full
    ? " — FULL: never ask. Tap to return to normal."
    : " — tap to go FULL (never ask), or open Settings for details");
  // 2026-11-15: on a squeezed bar the chip is only its ✓ glyph, so the name must still
  // say the mode (and keep the visible text as a substring — axe label-content-name).
  el.setAttribute("aria-label", "approvals: " + mode +
    (full ? " — tap to return to normal" : " — tap for FULL, never ask"));
}
async function _apprTouchToggle(el) {
  const cur = String(el._apprMode || el.dataset.mode || "normal");
  const next = cur === "full" ? "normal" : "full";
  if (next === "full") {
    const ok = await window.uiConfirm("FULL — never ask?",
      "Tools will run without asking for approval. Tap again to return to normal.");
    if (!ok) return;
  }
  try {
    const r = await api("POST", "/api/tools", {approvals: {mode: next}});
    if (!r || r.ok === false) throw new Error((r && r.error) || "save failed");
    _paintApprPill(el, String((r.policy && r.policy.mode) || next));
    toast("approval mode: " + next, next === "full" ? "warn" : "ok");
  } catch (e) { toast("approval mode not saved — " + String(e), "err"); }
}
function _bindApprPillTouch(el) {
  if (!el || el._apprTouchBound) return;
  el._apprTouchBound = true;
  // Capture phase: on touch we swallow the click before the data-call dispatcher
  // (document bubble listener) can open Settings. Desktop falls through untouched.
  el.addEventListener("click", (ev) => {
    if (!_apprIsTouch()) return;
    ev.preventDefault(); ev.stopPropagation();
    _apprTouchToggle(el);
  }, true);
}
async function loadApprPill() {
  const el = $("apprPill"); if (!el) return;
  _bindApprPillTouch(el);
  try {
    const r = await api("GET", "/api/tools");
    _paintApprPill(el, String((r && r.policy && r.policy.mode) || "normal"));
  } catch (_) { el.hidden = true; }
}
function _paintRemainsPill(el, enabled) {
  if (!el) return;
  const on = !!enabled;
  el._remainsOn = on;
  el.hidden = false;
  // 2026-12-30 (operator, mobile screenshot: the "remains loop: on/off" TEXT pill must be an
  // ICON like its neighbours, with a mouse-over tooltip that names it): the words are GONE —
  // the button's own SVG is the control, and the STATE is carried by `aria-pressed` (accent
  // fill when on, dim outline when off: app.css `#topbar #remainsPill[aria-pressed="true"]`),
  // the same mark-and-aria contract the approvals chip already uses on a phone. textContent
  // must never be written here or it would delete the glyph.
  el.className = "pill sbox";
  el.setAttribute("aria-pressed", on ? "true" : "false");
  el.setAttribute("aria-label", "remains loop: " + (on ? "on" : "off") + " — click to toggle");
  el.title = "remains loop: " + (on ? "on" : "off") + " — after the final answer, a non-empty REMAINS block starts a new turn on this session (bounded by remains max rounds). Click to toggle.";
}
async function loadRemainsPill() {
  const el = $("remainsPill"); if (!el) return;
  try {
    const r = await api("GET", "/api/tools");
    const x = (r && r.turn_verify) || {};
    _paintRemainsPill(el, !!x.remains_loop);
    if ($("tvRemains")) $("tvRemains").checked = !!x.remains_loop;
    if ($("tvRemainsMax")) $("tvRemainsMax").value = (x.remains_max_rounds ?? 3);
  } catch (_) { _paintRemainsPill(el, false); }
}
async function toggleRemainsLoop() {
  const el = $("remainsPill");
  try {
    const cur = await api("GET", "/api/tools");
    const x = (cur && cur.turn_verify) || {};
    const next = !x.remains_loop;
    // 2026-12-30: PARTIAL save — only remains_loop. Re-posting the whole block read
    // a moment earlier clobbered any concurrent Settings edit (and was one of the
    // paths that silently reset the loop); the backend merges per key.
    const r = await api("POST", "/api/tools", {turn_verify: {
      remains_loop: next,
    }});
    if (!r || r.ok === false) throw new Error((r && r.error) || "save failed");
    const y = (r && r.turn_verify) || {};
    _paintRemainsPill(el, ("remains_loop" in y) ? !!y.remains_loop : next);
    if ($("tvRemains")) $("tvRemains").checked = next;
    toast("remains loop: " + (next ? "on" : "off"), next ? "ok" : "warn");
  } catch (e) { toast("remains loop not saved — " + String(e), "err"); }
}
/* 5b08529d917d: the issue template already ships in the repository; this is the door to
   it from the app (Settings ▸ Info), so a report does not start from a blank page. */
function openIssueTemplate() {
  try { openFile(".github/ISSUE_TEMPLATE/bug_report.md"); }
  catch (_) { toast("open .github/ISSUE_TEMPLATE/bug_report.md from the editor", "warn"); }
}

/* ---- data home (JAG-533) ----
   User state must live OUTSIDE the checkout, so the Info panel shows WHERE it is,
   WARNS when it is still inside the repository, and can move it with a progress
   bar (the move runs server-side; its progress arrives as `home.move` events and
   is also polled, so a reload mid-move still shows the truth). */
let _homePoll = null;
async function loadHome() {
  const box = $("homeSummary"); if (!box) return;
  let d;
  try { d = await api("GET", "/api/home"); } catch (e) { box.textContent = "error: " + e; return; }
  const h = d.home || {}, m = d.move || {};
  box.innerHTML = "";
  const rows = [
    ["data home", h.home], ["source", h.source], ["default", h.default],
    ["config dir", h.config_dir],
    ["data dir", h.data_dir], ["workspaces", h.workspaces_dir],
    ["project state", h.projects_dir], ["self-evolution", h.matrix_dir],
    ["backup folder", h.backup_dir], ["backup file", h.backup_file]
  ];
  rows.forEach(([k, v]) => {
    const line = document.createElement("div");
    line.className = "remaining u-mt4";
    line.textContent = k + ": " + (v || "—");
    line.title = v || "";
    box.appendChild(line);
  });
  const warn = $("homeWarn");
  if (warn) {
    // JAG-534: two ways the data can be somewhere else than the chosen home —
    // still in the checkout (cycle 19), or in the pre-534 XDG/macOS location.
    const stale = h.legacy_in_repo ? h.data_dir : (h.legacy_home_dir || "");
    warn.hidden = !stale;
    warn.textContent = !stale ? "" : (h.legacy_in_repo
      ? "Your data still lives inside the repository (" + h.data_dir + "). A git pull, " +
        "a fresh clone or a container image can replace or expose it — move it below."
      : "Your data is still in the previous location (" + h.legacy_home_dir + ") — " +
        "move it below so everything sits under " + h.home + ".");
  }
  const inp = $("homePath");
  // The field holds the HOME (the folder that will contain data/ and matrix/),
  // never the data dir itself — moving to "<x>/data" would nest "<x>/data/data".
  if (inp && !inp.value) inp.value = h.home || "";
  const bin = $("backupPath");
  if (bin && !bin.value) bin.value = h.backup_dir || "";
  const binfo = $("backupInfo");
  if (binfo) {
    const last = h.backup_last || {};
    // 2026-12-13 (operator): "show the latest backup if correctly done" —
    // size, age AND what a restore would bring back (the WHOLE data folder,
    // top-level names). "Correctly done" = readable tar with the data dir.
    const _entries = Array.isArray(h.backup_entries) ? h.backup_entries : [];
    const _inside = _entries.filter(n => n === "data" || n === "config").length;
    const _ok = last.size && _inside === 2;
    binfo.textContent = !last.size ? "no snapshot yet — the timer writes the first one within 15 minutes"
      : "last snapshot: " + (Number(last.size) / 1048576).toFixed(1) + " MB · "
        + new Date(Number(last.mtime) * 1000).toLocaleString()
        + (_ok ? " ✓ complete (data + config)" : " ⚠ incomplete — check diagnostics")
        + (_entries.length ? " · inside: " + _entries.slice(0, 12).join(", ") + (_entries.length > 12 ? " …" : "") : "");
    binfo.style.color = last.size ? (_ok ? "" : "var(--warn,#e0a400)") : "";
  }
  applyHomeProgress(m);
}
function applyHomeProgress(m) {
  const wrap = $("homeProgWrap"), bar = $("homeProg"), txt = $("homeProgTxt");
  if (!wrap || !bar || !txt) return;
  const moving = m && (m.phase === "scanning" || m.phase === "copying");
  wrap.hidden = !m || m.phase === "idle";
  if (wrap.hidden) { clearInterval(_homePoll); _homePoll = null; return; }
  bar.value = Number(m.pct || 0);
  const mb = n => (Number(n || 0) / 1048576).toFixed(1) + " MB";
  txt.textContent = m.phase === "scanning" ? "measuring…"
    : m.phase === "copying" ? ("copying " + mb(m.done) + " / " + mb(m.total) +
                               " · " + (m.copied || 0) + "/" + (m.files || 0) + " files")
    : m.phase === "copied" ? "verifying…"
    : m.phase === "done" ? ("done — moved to " + (m.target || "") +
                            (m.restart_required ? " · restart to apply" : ""))
    : m.phase === "error" ? ("error: " + (m.error || "unknown")) : "";
  const rb = $("homeRestartBtn");
  if (rb) rb.hidden = !(m.phase === "done" && m.restart_required);
  if (moving && !_homePoll) {
    _homePoll = setInterval(async () => {
      try {
        const d = await api("GET", "/api/home");
        applyHomeProgress(d.move || {});
      } catch (e) { /* transient: the next tick retries */ }
    }, 700);
  }
}
async function homeMove() {
  const inp = $("homePath");
  const path = (inp && inp.value || "").trim();
  if (!path) return;
  if (!(await uiConfirm("Move ALL Longrun data?",
      "To: " + path + "\n\nThe current data is copied, verified, then the old copy is removed. " +
      "Keep the window open: the progress bar shows the copy.",
      { okLabel: "move", danger: true }))) return;
  let r;
  try { r = await api("POST", "/api/home/move", { path: path }); }
  catch (e) { toast("move failed: " + e, "err"); return; }
  if (!r || r.ok === false) { toast("move refused: " + ((r && r.error) || "unknown"), "err"); return; }
  applyHomeProgress({ phase: "scanning", pct: 0 });
}
async function homeRestart() {
  try {
    const r = await api("POST", "/api/home/restart", {});
    if (!r.ok) { toast(r.error || "restart unavailable", "err"); return; }
    setTimeout(() => location.reload(), 3000);
  } catch (e) { toast("restart failed: " + e, "err"); }
}
// 2026-12-13: persist the backup folder in config — the 15-minute timer's
// script reads the same key, so panel and cron can never disagree.
async function homeBackup() {
  const inp = $("backupPath");
  const path = (inp && inp.value || "").trim();
  if (!path) return;
  let r;
  try { r = await api("POST", "/api/home/backup", { path: path }); }
  catch (e) { toast("backup folder failed: " + e, "err"); return; }
  if (!r || r.ok === false) { toast("backup folder refused: " + ((r && r.error) || "unknown"), "err"); return; }
  toast("backup folder saved: " + (r.backup_dir || path));
  loadHome();
}

/* ---- 2026-11-21: the brand menu (⋮ beside LONGRUN), About, Changelog, Status ----
   ONE topbar menu for the lifecycle acts the header had no home for. Placement is a
   body-level fixed popover anchored to the button (like the session ⋮), so the sticky
   topbar can never clip it. The informational surfaces (About · Changelog · Session
   status) share ONE builder (`_infoModal` + `_kvRows`) — no second modal anatomy. */
function _placeBrandMenu() {
  const m = $("brandMenu"), b = $("brandMenuBtn");
  if (!m || !b) return;
  const r = b.getBoundingClientRect();
  const w = m.offsetWidth, h = m.offsetHeight;
  let left = Math.max(6, Math.min(r.left, window.innerWidth - w - 6));
  let top = r.bottom + 4;
  if (top + h > window.innerHeight - 6) top = Math.max(6, r.top - h - 4);
  m.style.left = left + "px";
  m.style.top = top + "px";
}
function toggleBrandMenu() {
  const m = $("brandMenu"), b = $("brandMenuBtn");
  if (!m || !b) return;
  const open = m.hidden;
  m.hidden = !open;                       // measure while visible
  b.setAttribute("aria-expanded", String(open));
  if (open) _placeBrandMenu();
}
function closeBrandMenu() {
  const m = $("brandMenu"), b = $("brandMenuBtn");
  if (m) m.hidden = true;
  if (b) b.setAttribute("aria-expanded", "false");
}
$("brandMenuBtn").onclick = (e) => { e.stopPropagation(); toggleBrandMenu(); };
$("brandMenu").addEventListener("click", () => closeBrandMenu());
document.addEventListener("click", (e) => {
  const m = $("brandMenu");
  if (m && !m.hidden && !(e.target.closest && (e.target.closest("#brandMenu") || e.target.closest("#brandMenuBtn")))) closeBrandMenu();
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeBrandMenu(); });
window.addEventListener("resize", () => { const m = $("brandMenu"); if (m && !m.hidden) _placeBrandMenu(); });

/* ONE shared read-only modal for the small informational surfaces. Content is built
   with the DOM API, so a server string (a commit subject, a path) is never injected
   as HTML. `buildBody` receives the scrollable body node. */
function _infoModal(title, buildBody) {
  const back = document.createElement("div"); back.className = "smback";
  const box = document.createElement("div"); box.className = "smodal uidlg";
  box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true");
  // axe (2026-11-22): a role=dialog without a name is a SERIOUS violation, and every
  // informational window shares this builder — the title IS the name, one attribute.
  box.setAttribute("aria-label", String(title || "info"));
  const hd = document.createElement("div"); hd.className = "pick-hd";
  const t = document.createElement("b"); t.textContent = title;
  const x = document.createElement("button"); x.type = "button"; x.className = "ghost"; x.textContent = "✕";
  x.setAttribute("aria-label", "close");
  hd.append(t, x); box.append(hd);
  const body = document.createElement("div");
  body.style.cssText = "overflow:auto;max-height:62vh";
  box.append(body);
  const close = () => { document.removeEventListener("keydown", onKey, true); back.remove(); box.remove(); };
  const onKey = e => { if (e.key === "Escape") { e.preventDefault(); close(); } };
  x.onclick = close; back.onclick = close;
  document.addEventListener("keydown", onKey, true);
  document.body.append(back, box);
  // 2026-11-22: a spawned info window is movable like every other panel — the SAME
  // `dragify` (one behaviour), placed by its title row.
  try { dragify(hd, box, "sf_win_info"); _winRestore(box, "sf_win_info"); } catch (_) {}
  // `close` is handed to the builder too (2026-11-22): a body action can dismiss its
  // own window without reaching for the ✕. Existing builders ignore the extra arg.
  try { buildBody(body, close); } catch (e) { body.textContent = "error: " + e; }
  return close;
}
function _kvRows(rows) {
  const wrap = document.createElement("div");
  wrap.style.cssText = "display:grid;grid-template-columns:minmax(96px,auto) 1fr;gap:5px 12px;font-size:12px;line-height:1.45";
  (rows || []).forEach(pair => {
    const kk = document.createElement("div"); kk.style.color = "var(--dim)"; kk.textContent = String(pair[0]);
    const vv = document.createElement("div"); vv.style.cssText = "word-break:break-word";
    vv.textContent = (pair[1] == null || pair[1] === "") ? "—" : String(pair[1]);
    wrap.append(kk, vv);
  });
  return wrap;
}
async function _liveTurnsCount() {
  try { const d = await api("GET", "/api/chat/live"); return ((d && d.active) || []).length; }
  catch (e) { return 0; }
}
/* Restart reuses the ONE supervised-restart route Settings ▸ Info already calls
   (POST /api/home/restart); the server refuses when nothing supervises the process. */
async function restartLongrun() {
  closeBrandMenu();
  const live = await _liveTurnsCount();
  const warn = live ? ("\n\n" + live + " turn(s) are running — the restart waits for them to park, then resumes them.") : "";
  const ok = await uiConfirm("Restart Longrun?",
    "The service restarts and comes back. Running turns drain and resume — a restart never kills a live turn." + warn,
    { okLabel: "restart", danger: true });
  if (!ok) return;
  toast("restarting Longrun…", "ok");
  try {
    const r = await api("POST", "/api/home/restart", {});
    if (!r || r.ok === false) { toast("restart unavailable: " + ((r && r.error) || "not supervised"), "err"); return; }
    setTimeout(() => location.reload(), 3500);
  } catch (e) { toast("restart failed: " + e, "err"); }
}
async function reloadInterface() {
  closeBrandMenu();
  // 2026-12-14 (operator: "the tree dots menu to left already shall call
  // backend"): the brand menu's "reload interface" goes through the backend —
  // the SAME `harness.reload` tool an agent calls — instead of a purely local
  // reload. The backend publish refreshes every open page (this one too);
  // the direct reload below is the fallback when the feed frame is missed.
  try {
    await api("POST", "/api/tools/call",
      { tool: "harness", run_id: "ui-reload",
        args: { action: "reload", note: "operator: reload interface (brand menu)" } });
  } catch (e) { /* fall through to the local reload */ }
  location.reload();
}
async function copyDiagnostics() {
  closeBrandMenu();
  let txt = "";
  try { txt = JSON.stringify(await api("GET", "/api/self"), null, 2); }
  catch (e) { txt = "self unavailable: " + e; }
  try {
    await navigator.clipboard.writeText(txt);
    toast("diagnostics copied to the clipboard", "ok");
  } catch (e) {
    await uiAsk({ title: "Diagnostics", hint: "copy manually", multiline: true, rows: 12,
                  value: txt, okLabel: "close", cancelLabel: "close" });
  }
}
async function openAbout() {
  closeBrandMenu();
  let build = "?", self = {};
  try { build = (await api("GET", "/api/build")).build || "?"; } catch (e) {}
  try { self = await api("GET", "/api/self") || {}; } catch (e) {}
  _infoModal("About Longrun", body => body.append(_kvRows([
    ["version", self.version],
    ["build", String(build).slice(0, 40)],
    ["port", self.port || 8790],
    ["repo", self.repo_path],
    ["data home", self.data_home || self.data_dir],
    ["restart", self.service && self.service.restart_cmd],
  ])));
}
async function openChangelog() {
  let d = null;
  try { d = await api("GET", "/api/changelog"); }
  catch (e) { toast("changelog unavailable: " + e, "err"); return; }
  if (!d || d.ok === false) { toast("changelog unavailable", "err"); return; }
  // The CHANGELOG is markdown; the modal is plain text (no HTML injection), so strip the
  // bold/code markers that would otherwise show literally. Underscores are LEFT ALONE —
  // they are file/path characters here (`hazard_notice.py`), not emphasis.
  const plain = t => String(t == null ? "" : t).replace(/\*\*/g, "").replace(/`/g, "");
  /* 2026-12-05 (operator, screenshot of the changelog: *"deve essere un menu con la
     stabile, se ne occupa troppo spazio"*). Three changes, all about giving the
     surface back to the operator:
       1. EVERY release used to be `open = true`, so the modal opened as a wall of
          every item of every release and pushed "recent commits" off the screen.
          Now only the STABLE one opens; the rest are one-line summaries you expand.
       2. The `latest:` banner was a full-width monospace block repeating the head
          commit — information the commits list already carried twice. It is now a
          compact one-line strip, and only when it says something the list does not.
       3. The commits are capped to the newest handful, in a dense list, with a
          "show all" that expands in place — the modal is a SUMMARY, not an archive.
     Everything stays collapsed-by-default, so the operator sees: stable version,
     the releases by name, and the last few commits. Nothing else competes. */
  _infoModal("Changelog", body => {
    const rels = d.releases || [];
    const stable = rels.find(r => /stable|^v?\d+\.\d+\.\d+$/i.test(String(r.title || ""))) || rels[0];
    if (d.head && (d.head.sha || d.head.subject)) {
      const h = document.createElement("div");
      h.style.cssText = "font-size:11px;padding:3px 8px;background:var(--hover);"
        + "border-radius:6px;font-family:var(--mono);color:var(--dim);"
        + "white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
      h.textContent = (d.head.sha || "") + " · " + plain(d.head.subject);
      h.title = h.textContent;
      body.append(h);
    }
    rels.forEach(rel => {
      const sec = document.createElement("details");
      const isStable = stable === rel;
      sec.open = isStable;   // ONE open section — the stable release
      if (isStable) sec.style.marginTop = "8px";
      /* 2026-12-05 (operator, screenshot): the title read
         `[1.2.0] — 2026-11-18 · 2026-11-18 (0)` — the date appears TWICE because the
         CHANGELOG heading already ends with it and `rel.date` appended it again. Print
         the date only when the title does not already carry it. And `(0)` on [1.2.0]
         was an EMPTY release printed as a count, which reads like a defect: an empty
         release says so in words. */
      const _title = plain(rel.title);
      const _hasDate = rel.date && _title.indexOf(rel.date) >= 0;
      const _n = (rel.items || []).length;
      const sum = document.createElement("summary");
      sum.style.cssText = "cursor:pointer;font-weight:600;font-size:12.5px;padding:2px 0";
      sum.textContent = _title
        + ((rel.date && !_hasDate) ? ("  ·  " + rel.date) : "")
        + (isStable ? "   ·  stable" : (_n ? "   (" + _n + ")" : "   ·  empty"));
      sec.append(sum);
      const ul = document.createElement("ul");
      ul.style.cssText = "margin:3px 0 3px 16px;font-size:11.5px;line-height:1.42";
      (rel.items || []).forEach(it => { const li = document.createElement("li"); li.textContent = plain(it.text); ul.append(li); });
      sec.append(ul); body.append(sec);
    });
    if (!rels.length) {
      const p = document.createElement("div"); p.className = "remaining"; p.textContent = "no changelog entries found"; body.append(p);
    }
    if ((d.commits || []).length) {
      const all = d.commits || [];
      const CAP = 6;
      const h2 = document.createElement("div");
      h2.textContent = "recent commits";
      h2.style.cssText = "font-weight:600;margin:10px 0 2px;font-size:12px";
      body.append(h2);
      /* 2026-12-05 (operator, second phone screenshot: *"non riesco a leggere il testo
         dei commit, vedi che non e' wrappato"*). My own first pass set
         `white-space:nowrap` + `text-overflow:ellipsis` on every commit line, so on a
         phone EVERY subject ended in `…` — the operator could read `merge(evo):
         integrate mobile…` and nothing else. A commit subject is PROSE: it wraps. Only
         the sha keeps its nowrap (it is an id, never split). */
      const ul = document.createElement("ul");
      ul.style.cssText = "margin:2px 0 2px 16px;font-size:11px;line-height:1.45;"
        + "font-family:var(--mono);list-style:none;padding:0";
      const draw = n => {
        ul.innerHTML = "";
        all.slice(0, n).forEach(c => {
          const li = document.createElement("li");
          li.style.cssText = "display:flex;gap:6px;align-items:baseline;padding:1px 0";
          const sha = document.createElement("span");
          sha.style.cssText = "flex:0 0 auto;color:var(--muted);white-space:nowrap";
          sha.textContent = c.sha || "";
          const subj = document.createElement("span");
          subj.style.cssText = "flex:1 1 auto;min-width:0;white-space:normal;"
            + "word-break:break-word;overflow-wrap:anywhere";
          subj.textContent = c.subject || "";
          li.append(sha, subj);
          if (c.date) li.title = (c.sha || "") + "  " + (c.subject || "") + "  (" + c.date + ")";
          ul.append(li);
        });
      };
      draw(CAP);
      body.append(ul);
      if (all.length > CAP) {
        const more = document.createElement("button");
        more.className = "ghost";
        more.style.cssText = "font-size:11px;margin:2px 0 0 16px";
        more.textContent = "show all " + all.length + " commits";
        more.onclick = () => { draw(all.length); more.remove(); };
        body.append(more);
      }
    }
  });
}
/* `/status` and the composer's ctx-ring both read the SAME facts: the tool
   `harness.status` (one deterministic read) — the modal never re-derives them. */
async function openSessionStatus(sid) {
  const S = _commandTarget(sid, "status");
  if (!S) return;
  let res = null;
  try {
    const j = await api("POST", "/api/tools/call",
      { tool: "harness", run_id: "ui-status:" + S,
        args: { action: "status", session: S } });
    res = (j && j.result) || j || {};
  } catch (e) { toast("status failed: " + e, "err"); return; }
  if (!res || res.ok === false) {
    toast("status failed: " + ((res && (res.error || res.reason)) || "unknown"), "err"); return;
  }
  if (S !== sessionId) return;   // a switch during the read: do not show another session's card
  _infoModal("Session status", body => {
    const idn = res.identity || {}, ctx = res.context || {}, plan = res.plan || {};
    const ap = res.approvals || {}, ag = res.agent || {}, svc = res.service || {};
    const pct = (ctx.pct == null) ? "—" : (Math.round(ctx.pct * 10) / 10) + "%";
    body.append(_kvRows([
      ["session", idn.id || S],
      ["title", idn.title],
      ["agent", (ag.id || "—") + (ag.name ? (" · " + ag.name) : "")],
      ["teams", (ag.teams || []).join(", ")],
      ["model", idn.model || svc.default_model],
      ["workspace", idn.workspace],
      ["messages", idn.messages],
      ["context", (ctx.tokens_used == null ? "—" : ctx.tokens_used) + " / " +
                  (ctx.max_tokens == null ? "—" : ctx.max_tokens) + "  (" + pct + ")"],
      ["headroom", (ctx.remaining_tokens == null ? "—" : ctx.remaining_tokens + " tokens")],
      ["auto-compact", (ctx.auto_compact_pct == null ? "—" : ctx.auto_compact_pct + "%")],
      ["over threshold", String(ctx.over_threshold)],
      ["plan", (plan.open || 0) + " open / " + (plan.nodes || 0) + " steps"],
      ["plan goal", plan.goal],
      ["approvals here", ap.pending_here],
      ["curated cards", (res.curation && res.curation.curated != null
                         ? res.curation.curated + " / " + res.curation.tool_cards : null)],
      ["turn running", String(res.running)],
      ["service", (svc.name || "longrun") + " " + (svc.version || "?")],
    ]));
    if (res.stdout) {
      const pre = document.createElement("pre");
      pre.style.cssText = "white-space:pre-wrap;font-size:11px;margin-top:8px;color:var(--dim)";
      pre.textContent = res.stdout; body.append(pre);
    }
  });
}

/* 2026-11-22 (operator): `/context` — the session's context, in a window: the SAME card
   the composer popover and the inspector draw (`_ctxCardHTML`, fed by `_ctxDisplay`) and
   the SAME breakdown the inspector renders (`renderCtxItems`), from the SAME readers
   (`loadCtx`, `loadCtxItems`) and the SAME two doors (`compactNow`, the compaction
   policy). One builder, one renderer, one endpoint per number — no second implementation. */
async function openContextDetails(sid) {
  const S = _commandTarget(sid, "context");
  if (!S) return;
  await loadCtx();               // the ring's numbers (`_ctxDisplay`)
  await loadCtxItems();          // the category breakdown
  if (S !== sessionId) return;   // a switch during the read: never show another session's card
  _infoModal("Context · this session", (body, close) => {
    const card = document.createElement("div");
    card.className = "ctxcard";
    card.innerHTML = _ctxCardHTML(_ctxDisplay || {});
    const brk = document.createElement("div");
    brk.className = "ctxmodal";
    body.append(card, brk);
    card.querySelector(".cp-compact").onclick = () => { close(); compactNow(); };
    card.querySelector(".cp-settings").onclick = () => { close(); openSettings("compaction"); };
    card.querySelector(".cp-reset").onclick = () => { close(); resetChat(); };
    _setCtxHost(brk);
    renderCtxItems(brk);
  });
}
/* 2026-11-22 (operator): `/restart` — restart the harness from the composer. It calls
   the SAME tool an agent calls (`harness` → `restart.schedule_restart`), so the UI and
   the model share one door; no session is passed, so no continuation turn is spawned.
   2026-11-25 (operator: *"non sembra succedere nulla con slash restart, neanche un
   messaggio in webui che accerti che il restart command e stato effettivamente mandato
   e recepito nella chat"*): the ONLY feedback used to be a toast, which the reload
   below erases — so a working restart looked exactly like a dead command. The command
   and the service's answer are now two rows IN THE TRANSCRIPT, written before the
   request leaves, so "sent" and "received" are both visible where the operator typed. */
async function restartService(sid) {
  // The reply belongs to the chat the command was typed in (`send()` passes it): if the
  // screen moved meanwhile we still restart (it is global) but never write into a chat
  // the operator did not type in.
  const _sid = sid || sessionId;
  const _here = !!_sid && _sid === sessionId;
  if (_here) who("user", "/restart", null, OPERATOR_SRC);   // 2026-01-01: he typed the command
  // 2026-11-25 (operator's screenshot: "restart accepted" then "it is still the OLD
  // process" while journalctl showed the unit started at 04:15:18): the old proof was
  // "a poll caught a refused connection", and a ~3 s downtime (0.6 s exit + RestartSec)
  // is invisible to a timer that a phone throttles. `/api/build` now carries the ONE
  // cheap identity of the answering process — `started_at` (the epoch `/api/health`
  // counts `uptime_secs` from) — so a value that moved forward IS the restart, and no
  // timer can miss it.
  const _bootOf = (b) => (b && typeof b.started_at === "number") ? b.started_at : null;
  // 2026-11-25: a restart is GLOBAL — it kills every running turn, not only this
  // page's. `inflight.recover` resumes the interrupted work after boot, but the
  // operator must SEE that the command interrupts live work instead of finding
  // out from a transcript that stops mid-answer.
  let _liveNow = [];
  try { const _l = await api("GET", "/api/chat/live"); _liveNow = (_l && _l.active) || []; }
  catch (_) {}
  if (_here && _liveNow.length) {
    const _n = _liveNow.length;
    who("ai", "↻ heads-up: " + _n + " live turn" + (_n === 1 ? "" : "s") +
      " (" + _liveNow.slice(0, 3).join(", ") + (_n > 3 ? ", …" : "") + ") " +
      (_n === 1 ? "is" : "are") + " running — this restart waits for " +
      (_n === 1 ? "it" : "them") + " to park first (a restart never kills a " +
      "live turn); the harness resumes the parked work after the service comes back.");
  }
  let _boot0 = null;
  try { _boot0 = _bootOf(await api("GET", "/api/build")); } catch (_) {}
  let r = {};
  try {
    // 2026-12-08: `force` — the same-build guard refuses an AGENT restart that
    // could load nothing (the running process already serves the checkout). A
    // human pressing /restart wants a clean process, not a code reload.
    const j = await api("POST", "/api/tools/call",
      { tool: "harness", run_id: "ui-restart",
        args: { action: "restart", reason: "operator /restart (webui)", force: true } });
    r = (j && j.result) || j || {};
  } catch (e) {
    if (_here) who("ai", "↻ restart **not delivered** — the request failed: " + e);
    toast("restart failed: " + e, "err"); return;
  }
  if (!r || r.ok === false) {
    const _why = (r && (r.error || r.reason)) || "unknown";
    if (_here) who("ai", "↻ restart **refused** by the service: " + _why);
    toast("restart refused: " + _why, "err"); return;
  }
  if (_here) {
    const _tk = (r.ticket && r.ticket.ts) ? " (ticket at " + new Date(r.ticket.ts * 1000).toLocaleTimeString() + ")" : "";
    who("ai", "↻ restart **accepted** by the service" + _tk +
      " — it exits in under a second and comes back in a few. " +
      "This page stays open and reconnects when the service answers again. " +
      "New interface code is offered separately, so this conversation is not cleared.");
  }
  toast("restart scheduled — this page will reconnect when the service is back", "ok");
  // Wait for the NEW process, then refresh live data in place. The loaded shell stays
  // intact; `/api/build` offers a deliberate reload separately if its code changed.
  // Two signals, either is enough:
  //   · the start time of the answering process (`boot0` baseline) moved forward —
  //     deterministic, and valid even when no poll lands inside the downtime;
  //   · a poll saw the connection refused and then answered again (fallback when the
  //     baseline could not be read).
  const _t0 = Date.now();
  let _down = false;
  const _serviceBack = () => {
    try { localStorage.setItem("lr_restart_at", String(Date.now())); } catch (_) {}
    document.dispatchEvent(new Event("longrun:service-restarted"));
  };
  const _poll = async () => {
    const _el = Date.now() - _t0;
    if (_el > 60000) {
      if (_here) who("ai", "↻ the service did not come back within 60 s — reload this page, then check the restart ticket.");
      toast("the service did not come back — reload this page", "err"); return;
    }
    let h = null, _answered = false;
    try { h = await api("GET", "/api/build"); _answered = true; }
    catch (_) { h = null; }
    const b = _bootOf(h);
    // 2026-12-12 (operator's screenshot: "restart accepted" then "could not read the
    // build identity (502 )", and the page had to be reloaded BY HAND). The WebUI is
    // reached through `tailscale serve` (8444 -> 127.0.0.1:8790), and while the unit is
    // exiting the PROXY answers for the absent service: `HTTP/2 502`, EMPTY body —
    // measured with a dead upstream. That is not the service answering, it is the
    // service being AWAY, i.e. the very window this poll exists to observe. Telling the
    // two apart needs the numeric status: a gateway 5xx means "keep polling".
    const _gw = _answered && b == null
      && [502, 503, 504].indexOf((h && h.http_status) || 0) >= 0;
    if (!_answered) { _down = true; }                // no answer: the process is away
    else if (_gw) { _down = true; }                  // the proxy answered for an absent service
    else if (b == null) {
      // The service itself ANSWERED, but not with its identity (401 after a token
      // rotation, 403, a 500 from its own handler). Saying "did not come back" would be
      // false, and claiming a restart we cannot see would be worse: stop and let the
      // operator reload.
      if (_here) who("ai", "↻ the service answered, but the page could not read the " +
        "build identity (" + ((h && (h.http_status || h.error)) || "no started_at") +
        ") — reload this page; the restart itself was accepted.");
      toast("restart unverified — reload this page", "warn");
      return;
    }
    else if (_boot0 != null) {
      if (b > _boot0 + 1) { _serviceBack(); return; } // a NEW process: the restart really happened
    } else if (_down) { _serviceBack(); return; }     // no baseline: the down/up edge is our proof
    // 2026-12-12: "the SAME process" is a verdict about an answer we READ. Reaching
    // here with `_down` set means the service was away and is answering again — the
    // 60 s deadline is the only limit that applies. With `b` null the line below would
    // have printed `started 01:00`, i.e. warned about a process the page never saw.
    if (!_down && b != null && _el > 20000) {
      if (_here) who("ai", "↻ the service answered with the SAME process (started " +
        new Date(b * 1000).toLocaleTimeString() +
        ") — nothing restarted; see the restart ticket.");
      toast("the service is still the old process — see the restart ticket", "warn");
      try { connectFeed(); } catch (_) {}
      return;
    }
    setTimeout(_poll, 800);
  };
  setTimeout(_poll, 800);
}

/* ---- approvals (v0.2: HITL gate) ----
   ONE inbox: gated tool actions AND improvement proposals. The backend merges
   both queues under /api/approvals; improvement ids are prefixed `imp:`. */
async function loadApprovals() {
  let out;
  // 2026-12-13 (operator): ONE fetch answers pending AND decided — the panel used
  // to ask for `status=pending` only, so a decided approval vanished from the
  // inbox the moment it was decided ("perché non compaiono nel RH panel?").
  // Splitting client-side keeps the scan count identical (one unified_bundle).
  try { out = await api("GET", "/api/approvals?limit=200"); }
  catch (e) { return; }   // polled every 4s: a transient failure must not spam unhandled rejections
  const box = $("approvals"); box.innerHTML = "";
  const rows = out.approvals || [];
  const pend = rows.filter(a => a.status === "pending");
  const dec = rows.filter(a => a.status !== "pending");
  _isum("apprCount", pend.length ? (pend.length + " pending") : "none", pend.length ? "warn" : "");
  _setRailBadge("apprBtn", pend.length);
  if (!pend.length && !dec.length) { box.innerHTML = ""; return; }   // 2e1155cf286a: the header summary says `none`
  pend.forEach(a => {
    const d = document.createElement("div"); d.className = "card";
    // 2026-12-08 (operator's screenshot): the card printed the SAME string three
    // times — `what` (= summary = headline+reason), a `change:` line repeating the
    // headline, a `reason:` line repeating the reason — and cut the reason mid-word
    // (`... Thre`). The markup is now a PURE function of the payload
    // (`approvalCardHTML`, 01-core.js): ONE line per fact, the reason dropped when it
    // only repeats the intent or the change, and `impact` — the line that answers
    // "what does clicking this actually DO" — computed server-side by
    // `registry.delta_impact` from the same `live - remove + add` arithmetic
    // `apply_delta` uses, so the card never asks the operator to do the reasoning.
    // Rendering through the shared function is what makes the acceptance test
    // exercise the SHIPPED markup instead of a copy of it.
    const kind = a.kind === "improvement" ? "improvement" : "tool";
    d.innerHTML = approvalCardHTML(a, esc);
    // 2026-11-21 (operator): a decision belongs to the SESSION that is waiting on it, so
    // the row NAMES that session and jumps to it ("approvals open … the specific session
    // where approval is placed"). A tool gate carries `run_id`; a plan/spec document
    // carries `session`/`session_title` — prefer the explicit session.
    const _asid = String(a.session || "");
    if (_asid) {
      const sBtn = document.createElement("button");
      sBtn.type = "button"; sBtn.className = "lnk";
      sBtn.style.cssText = "margin-top:4px;font-size:11px";
      sBtn.textContent = "→ " + (a.session_title || _asid) + "  (" + _asid + ")";
      sBtn.title = "open this session — where this approval is waiting";
      sBtn.onclick = () => { try { selectSession({ id: _asid, title: a.session_title || _asid }); } catch (e) {} };
      d.appendChild(sBtn);
    }
    const row = document.createElement("div"); row.style.cssText = "display:flex;gap:6px";
    // A plan/spec document is decided like a tool gate: approve releases the write
    // lock, "deny" IS the reject (the file stays on disk). Same inbox, honest verb.
    const denyLabel = a.kind === "document" ? "reject" : "deny";
    const implBtn = (a.kind === "document" && a.can_implement)
      ? `<button class="ghost" style="color:var(--warn,#b26a00)" title="authorise the implementation — opens the write gate">implement</button>`
      : "";
    row.innerHTML = `<button class="ghost" style="color:var(--ok)">approve</button>
                     ${implBtn}
                     <button class="ghost" style="color:var(--err)">${denyLabel}</button>`;
    const feedback = document.createElement("div"); feedback.className = "remaining";
    feedback.setAttribute("role", "status");
    if (a.can_approve === false) {
      row.children[0].disabled = true;
      row.children[0].title = a.blocked_reason || "this request cannot be approved";
      feedback.textContent = a.blocked_reason || "";
    }
    row.children[0].onclick = () => decide(a.id, "approve")
      .catch(e => { feedback.textContent = String(e); });
    // With a document the middle button is ▶ implement; the reject/deny is LAST.
    if (implBtn) {
      row.children[1].onclick = () => decide(a.id, "implement")
        .catch(e => { feedback.textContent = String(e); });
    }
    row.children[row.children.length - 1].onclick = () => decide(a.id, "deny")
      .catch(e => { feedback.textContent = String(e); });
    // 2026-11-16 (operator): right-click on the request offers the same two decisions
    // plus the id — the gesture never adds an action the card does not already own.
    d.oncontextmenu = e => {
      e.preventDefault();
      const items = [];
      if (a.can_approve !== false) items.push({ ic: "✓", label: "Approve",
        act: () => decide(a.id, "approve").catch(err => { feedback.textContent = String(err); }) });
      items.push({ ic: "✕", label: a.kind === "document" ? "Reject" : "Deny",
        act: () => decide(a.id, "deny").catch(err => { feedback.textContent = String(err); }) });
      items.push({ ic: "⧉", label: "Copy the id " + a.id, act: () => _pvCopy(a.id) });
      _openCtx(e.clientX, e.clientY, kind + " · " + (a.tool || ""), items);
    };
    d.appendChild(row); d.appendChild(feedback); box.appendChild(d);
  });
  // ---- decided approvals history (2026-12-13, operator): the mirror of the proposals
  // panel — a decided approval stays visible, read-only, under the pending ones,
  // so the inbox tells the whole story instead of going blank after a decision.
  if (dec.length) {
    const det = document.createElement("details"); det.className = "imp-card";
    det.innerHTML = '<summary class="remaining" style="cursor:pointer">decided (' +
      dec.length + ') — history</summary>';
    const dbox = document.createElement("div"); dbox.className = "imp-ledger";
    dec.forEach(a => {
      const row = document.createElement("div"); row.className = "imp-row";
      const col = a.status === "approved" ? "var(--ok)" : "var(--err)";
      row.innerHTML = "<b>" + esc(a.tool || a.kind || "") + '</b> <span style="color:' + col + '">' +
        esc(a.status || "") + '</span> <span class="remaining">' + esc(a.session_title || a.session || "") + "</span> " +
        esc(String(a.summary || "").slice(0, 120));
      dbox.appendChild(row);
    });
    det.appendChild(dbox); box.appendChild(det);
  }
}
async function decide(id, decision) {
  const r = await api("POST", "/api/approvals/" + id, { decision, by: "webui" });
  if (r && r.error) throw new Error(r.error);
  loadApprovals();
  // A `doc:<sid>` decision is the SAME act as ✓/✕ in the composer bar, so the bar
  // must follow the inbox (and the reverse already refreshes the inbox).
  if (String(id).startsWith("doc:") && typeof loadDocBar === "function") loadDocBar();
  if (typeof loadImprovement === "function") loadImprovement();
  if (typeof loadHarnessCycle === "function") loadHarnessCycle();
  _settleProposalCards(true);   // 19dd19c1c905: the chat card follows the store, not its own buttons
}
/* The single decision inbox lives in the Inspector. Proposals shown in Settings
   link here instead of carrying a second set of buttons. */
function showApprovalsInbox() {
  const sec = document.querySelector('section[data-insp="approvals"]');
  if (sec && !sec.classList.contains("insp-open")) {
    const hd = sec.querySelector(".insp-hd");
    if (hd) hd.click();
  }
  const box = $("approvals");
  if (box) box.scrollIntoView({ block: "center", behavior: "smooth" });
}
/* JAG-318: a true delete for the decided part of the approval queue. */
async function approvalsClear() {
  if (!await confirmDelete("delete all decided approvals?")) return;
  try { await api("DELETE", "/api/approvals"); } catch (e) { /* best effort */ }
  loadApprovals();
}
/* JAG-92: inline approve/deny card in the chat, so approvals are actionable
 * from the PC (not only in the hidden rail panel). */
function approvalCard(d) {
  // JAG-127b: publish() renames a payload `id` to `id_id` (the envelope `id` is
  // the feed sequence), so d.id is a NUMBER, not the approval id — clicking the
  // old card always failed. Use the real approval id.
  const aid = d.id_id || d.id;
  const card = document.createElement("div");
  card.className = "msg ai";
  if (typeof aid === "string" && aid) {
    if (document.querySelector('#log .msg[data-aid="' + aid + '"]')) return;  // 19dd19c1c905: one card per approval
    card.dataset.aid = aid;
  }
  const whoEl = document.createElement("div"); whoEl.className = "who"; whoEl.textContent = "LONGRUN · approval";
  const bub = document.createElement("div"); bub.className = "bubble";
  const title = document.createElement("div"); title.textContent = "🔐 approval needed — " + (d.tool || "tool");
  const sum = document.createElement("div"); sum.style.cssText = "white-space:pre-wrap;word-break:break-all;font-size:12px;color:var(--dim);margin:4px 0";
  sum.textContent = d.summary || "";
  const row = document.createElement("div"); row.style.cssText = "display:flex;gap:6px;margin-top:6px";
  const ok = document.createElement("button"); ok.className = "ghost"; ok.style.color = "var(--ok)"; ok.textContent = "✓ approve";
  const no = document.createElement("button"); no.className = "ghost"; no.style.color = "var(--err)"; no.textContent = "✕ deny";
  const feedback = document.createElement("div"); feedback.className = "remaining";
  feedback.setAttribute("role", "status");
  // 19dd19c1c905: a failed decision used to be an unhandled rejection — the button looked
  // dead and said nothing ("non posso approvare"). Say the reason instead.
  const fail = e => { feedback.textContent = String(e && e.message ? e.message : e); };
  ok.onclick = () => decide(aid, "approve")
    .then(() => { ok.textContent = "✓ approved"; no.remove(); })
    .catch(fail);
  no.onclick = () => decide(aid, "deny")
    .then(() => { no.textContent = "✕ denied"; ok.remove(); })
    .catch(fail);
  row.appendChild(ok); row.appendChild(no);
  bub.appendChild(title); bub.appendChild(sum); bub.appendChild(row); bub.appendChild(feedback);
  card.appendChild(whoEl); card.appendChild(bub);
  // 2026-12-13 (operator): the card used to sink to the END of the thread — it is a
  // `.msg.ai` row, so `_logAppend` classed it as the final ANSWER and routed it
  // outside the turn fold, no matter when the gate fired. A gate is WORK the turn
  // hit mid-flight: mark it so the card folds where the approval happened.
  _markSayWork();
  _logAppend(card); updateJump(); return card;
}
/* JAG-127f: at end of turn, if the persistent plan still has open steps, warn
 * (no auto-continue — the user resumes with the button). */
function planIncomplete(d) {
  const card = document.createElement("div");
  card.className = "msg ai";
  const bub = document.createElement("div"); bub.className = "bubble planwarn";
  const items = (d.items || []).map(x => "<li>" + esc(x) + "</li>").join("");
  const head = document.createElement("div");
  head.innerHTML = `⚠ <b>Plan not finished</b> — ${d.open}/${d.total} step(s) still open:`;
  bub.appendChild(head);
  if (items) { const ul = document.createElement("ul"); ul.innerHTML = items; bub.appendChild(ul); }
  const row = document.createElement("div"); row.style.cssText = "display:flex;gap:6px;margin-top:4px";
  const go = document.createElement("button"); go.className = "ghost"; go.textContent = "▶ continue";
  go.onclick = () => { go.disabled = true; go.textContent = "▶ resumed"; send("Continue: complete the open steps of the plan."); };
  row.appendChild(go); bub.appendChild(row);
  card.appendChild(bub); _logAppend(card); updateJump();
}
/* JAG-129B: il piano puo' proseguire da solo (round multipli) o fermarsi per
 * un motivo esplicito; la checklist viene renderizzata annidata (figli sotto
 * il padre, stile TRAE). */
function planContinuing(d) {
  who("ai", `🔁 continuing on my own — ${d.open}/${d.total} steps open (round ${d.round})`);
}
/* RH-6 (operator, 2026-11-03): "perché parla di goal reached se non ho mai assegnato
   goal in chat? dicesse un'altra frase". `goal_reached` is the loop's INTERNAL token
   for "the task list has nothing left to do" — `keepgoing.decide` returns it in a
   plain chat too — so it must never name a goal the operator never set. */
const STOP_LABEL = { goal_reached: "✓ goal reached", no_progress: "⚠ no progress",
                     budget: "⏱ budget exhausted", blocked: "✕ blocked",
                     user_stop: "⏹ stopped by you", step_budget: "⏱ step budget",
                     open_todos: "⏸ stopped with open steps",
                     /* 2026-12-05: the independent verifier read the final message
                        and found the work unfinished — never shown as "complete". */
                     incomplete: "⚠ incomplete (verifier)",
                     goal_unverified: "⚠ goal not verified",
                     /* 2026-12-12 (operator): a goal turn that ran to
                        keepgoing_max × goal_round_mult rounds stops here — a typed,
                        resumable stop, never the raw token in the footer. */
                     goal_budget: "⏱ goal round budget",
                     /* 2026-12-18: the agent kept re-issuing a FAILED call past the
                        refusal cap and the turn ended instead of nagging (measured:
                        196 directives in one turn). */
                     blocked_repeat: "⏹ stopped re-issuing a failed call",
                     /* 2026-12-20: the agent kept re-issuing a SUCCESSFUL call
                        whose observation never changed, past the repeat cap
                        (measured: 31 identical fs.read calls in one turn). */
                     same_call_repeat: "⏹ stopped re-issuing a successful call",
                     failed_repeat: "⏹ stopped repeating a failing call",
                     /* J16.1: the model/provider call failed past its retries; the
                        run closed with the classified cause, not a silent death. */
                     model_error: "⚠ model call failed" };
function stopLabel(reason, goalTurn) {
  // 46f8c2b9c0e8: goal_reached is also the plain-turn token. Only a GOAL
  // turn (goalTurn === true, stamped on the message meta) may consult the
  // goal verdict; a plain turn always reads work complete. goalTurn
  // undefined (legacy messages) keeps the previous behaviour.
  if (reason === "goal_reached" && goalTurn === false) return "✓ work complete";
  if (reason === "goal_reached" && !goalVisible()) return "✓ work complete";
  // 2026-12-12 (operator): a goal whose INDEPENDENT check did not pass must never read
  // as reached — the footer printed "✓ goal reached" over a "✕ not verified" badge.
  if (reason === "goal_reached" && goalVisible() && !goalVerdictOk()) {
    return "⚠ goal not verified";
  }
  return STOP_LABEL[reason] || reason;
}
function taskTree(nodes) {
  // checklist annidata: i figli (parent) sono indentati sotto il padre (stile TRAE).
  // Gli orfani (parent inesistente) e i possibili cicli non devono sparire:
  // vanno parcheggiati alla radice e renderizzati una sola volta.
  const list = (nodes || []).filter(Boolean);   // JAG-229: guard null entries
  const ids = new Set(list.map(n => n.id));
  const byParent = {};
  list.forEach(n => {
    const p = (n.parent && ids.has(n.parent)) ? n.parent : "_root";
    (byParent[p] ||= []).push(n);
  });
  // 2026-12-10: ONE plan map for both surfaces (defined in 13-plan-goal.js, read
  // here AND by the strip's renderTaskList) — no second copy. The old local copy
  // drifted from the strip's copy once; now a state can never render two glyphs.
  const mark = PLAN_MARK;
  // bba0f231393d: the six states are the whole lifecycle; a row says which one it is in
  // words, and the hover says what that word MEANS (the operator cannot be
  // expected to reconstruct it from the glyph).
  const ST_WHY = PLAN_WHY;
  const one = (n, depth) => {
    // JAG-462: `deps` is model-authored data — it MUST be escaped like every sibling
    // field (id via _attr, label/evidence via esc). It was interpolated raw, so a dep
    // id containing markup rendered executable HTML inside the Plan list (stored XSS).
    const deps = (n.deps || []).length ? ` <span class="dep">⤷ ${esc(n.deps.join(", "))}</span>` : "";
    // 2026-11-01: the row carried THREE counters on the right (📎 evidence, 🔗
    // sources, ⚠ claims) plus a permanent rewind button — the operator read them as
    // unexplained "indici". The breakdown lives in the row's own detail now, and the
    // row keeps ONE chip only when it says something actionable: claims without a
    // source (a real risk) win; otherwise the evidence count; nothing when empty.
    const _evN = (n.evidence || []).length;
    const _refs = (n.evidence || []).reduce((a, e) => a + ((e && e.sources) || []).length, 0);
    const _claims = (n.evidence || []).filter(e => e && e.claim && !e.superseded).length;
    const ev = _claims
      ? ` <span class="ev warn" title="${_claims} of ${_evN} close(s) are CLAIMS with no source reference — click the row for the evidence">\u26a0 ${_claims}</span>`
      : (_evN ? ` <span class="ev" title="${_evN} evidence item(s), ${_refs} with a source reference — click the row for the evidence">\u2713 ${_evN}</span>` : "");

    // ROW ANATOMY (2026-11-29, current; deps moved 2026-12-21): ONE line — `.tmain`
    // (checkbox + label) left, `.tmeta` (status · ids · deps · evidence chip · rewind)
    // right, hover/focus-only so deps never wraps onto its own line on a phone. 670b74bf0bd6 keeps the FULL
    // store id on the chip (J17 / J17.4 — a stripped id answered "job not found").
    const ids = `<span class="tids">${_nodeIds(n)}</span>`;
    // ROUND 2026-11-29: label LEFT (full remaining width), machine signals RIGHT on the
    // SAME line — status badge, ids, the ⚠ claim count and the rewind control. The old
    // two-line stack (meta above, label below, ⚠ on a third line) cost ~68px per todo.
    const meta = `<span class="st ${n.status}" title="${_attr(ST_WHY[n.status] || "")}">${n.status}</span>${ids}${deps}${ev}` +
      `<button class="task-rw" data-rw="${_attr(n.id)}" title="rewind to just before this todo — undo it and everything done after" aria-label="rewind to before this todo">⏮</button>`;
    const _hover = `${n.status} — ${ST_WHY[n.status] || ""}` + (n.id ? ` · id ${n.id}` : "") + ((n.deps || []).length ? ` · deps ${n.deps.join(", ")}` : "") + (_evN ? ` · ${_evN} evidence · ${_refs} source(s)` + (_claims ? ` · ${_claims} claim(s) no source` : "") : "") + (n.reason ? ` · reason: ${n.reason}` : "");
    const body = `<span class="tlabel"><span class="tmark" aria-hidden="true">${mark[n.status] || "○"}</span> ${esc(n.label)}</span>`;
    return `<div class="task" data-id="${_attr(n.id)}" data-st="${_attr(n.status || "todo")}" title="${_attr(_hover)}" style="margin-left:${depth * 14}px">` +
      `<span class="tmain">${body}</span><span class="tmeta">${meta}</span></div>`;
  };
  const seen = new Set();
  const walk = (p, depth) => (byParent[p] || []).map(n => {
    if (seen.has(n.id)) return "";
    seen.add(n.id);
    return one(n, depth) + walk(n.id, depth + 1);
  }).join("");
  let html = walk("_root", 0);
  list.forEach(n => {
    if (!seen.has(n.id)) { seen.add(n.id); html += one(n, 0); }
  });
  return html;
}
async function decideImproveProposal(id, decision) {
  const r = await api("POST", "/api/improve", { id, decision });
  if (!r || !r.ok) throw new Error((r && r.error) || "proposal decision failed");
  return r;
}

/* 19dd19c1c905: a proposal card must answer two questions by itself — WHAT is being
   decided, and is it still decidable. It used to print only
   "improvement proposal · skill", invent two live-looking buttons for a proposal
   that had already been denied, and swallow the failure: the operator answered
   "la lista di approve senza scrivere COSA devo approvare? e inoltre non posso
   approvare". The store (GET /api/improve) is the truth, so the card asks it. */
let _impCache = { t: 0, by: {} };
async function _impStatus(pid, force) {
  if (force || Date.now() - _impCache.t > 3000) {
    const by = {};
    try {
      const r = await api("GET", "/api/improve");
      (r.proposals || []).forEach(p => { if (p && p.id) by[p.id] = p; });
    } catch (e) { /* transient: keep the previous snapshot, retry next call */ }
    _impCache = { t: Date.now(), by };
  }
  return _impCache.by[pid] || null;
}
/* 19dd19c1c905: a decision taken somewhere else (the RH inbox, another tab) must settle
   the chat card too — the card is a VIEW of the store, never a second copy of its
   state. Without this the transcript kept live-looking buttons on a proposal that
   had already been denied. */
async function _settleProposalCards(force) {
  for (const c of [...document.querySelectorAll("#log .msg[data-pid]")]) {
    const pid = c.dataset.pid;
    if (!pid || c.dataset.settled === "1") continue;
    const p = await _impStatus(pid, force);
    const fb = c.querySelector(".remaining");
    if (p && p.status === "pending") continue;
    c.querySelectorAll("button").forEach(b => b.remove());
    if (fb) fb.textContent = p ? ("already " + p.status) : "no longer in the store — nothing to decide";
    c.dataset.settled = "1";
  }
}
function improveCard(d) {
  const pid = d.id_id || d.id;
  const card = document.createElement("div");
  card.className = "msg ai";
  if (typeof pid === "string" && pid) {
    if (document.querySelector('#log .msg[data-pid="' + pid + '"]')) return;  // one card per proposal
    card.dataset.pid = pid;
  }
  const bub = document.createElement("div"); bub.className = "bubble planwarn";
  const head = document.createElement("div");
  head.textContent = "💡 improvement proposal · " + (d.scope || "?") +
    (d.origin ? " · " + d.origin : "");
  const body = document.createElement("div");
  body.style.cssText = "white-space:pre-wrap;word-break:break-word;font-size:12px;color:var(--dim);margin:4px 0";
  const what = String(d.content || "").trim();
  const draft = String(d.target_path || d.path || "").trim();
  body.textContent = what + (draft ? (what ? "\n" : "") + "draft: " + draft : "");
  if (!what && !draft) body.textContent = "this event carries no description — nothing to review";
  const row = document.createElement("div"); row.style.cssText = "display:flex;gap:6px;margin-top:4px";
  const feedback = document.createElement("div"); feedback.className = "remaining";
  feedback.setAttribute("role", "status");
  bub.appendChild(head); bub.appendChild(body);
  if (typeof pid !== "string" || !pid) {
    const go = document.createElement("button"); go.className = "ghost";
    go.textContent = "→ decide in Inspector ▸ Approvals";
    go.onclick = () => showApprovalsInbox();
    row.appendChild(go);
    feedback.textContent = "this notification is not a stored proposal — nothing to approve here";
  } else {
    const ok = document.createElement("button"); ok.className = "ghost"; ok.style.color = "var(--ok)"; ok.textContent = "✓ accept";
    const no = document.createElement("button"); no.className = "ghost"; no.style.color = "var(--err)"; no.textContent = "✕ reject";
    const settle = (p) => {
      // the store decides what is still open — not the buttons we drew
      if (!p) { ok.remove(); no.remove(); feedback.textContent = "no longer in the store — nothing to decide"; return; }
      if (p.status !== "pending") { ok.remove(); no.remove(); feedback.textContent = "already " + p.status; }
    };
    const choose = async decision => {
      ok.disabled = true; no.disabled = true;
      try {
        const r = await decideImproveProposal(pid, decision);
        _impCache.t = 0;
        if (decision === "approve") {
          ok.textContent = "✓ accepted";
          feedback.textContent = r && r.installed_to ? "installed at " + r.installed_to : "approved";
          no.remove();
        } else { no.textContent = "✕ rejected"; feedback.textContent = "rejected"; ok.remove(); }
        card.dataset.settled = "1";
        loadApprovals();
        _settleProposalCards(true);
      } catch (e) {
        feedback.textContent = String(e && e.message ? e.message : e);
        ok.disabled = false; no.disabled = false;
      }
    };
    ok.onclick = () => choose("approve");
    no.onclick = () => choose("deny");
    row.appendChild(ok); row.appendChild(no);
    if (what || draft) _impStatus(pid).then(settle);
    else { ok.disabled = true; no.disabled = true; }
  }
  bub.appendChild(row); bub.appendChild(feedback);
  card.appendChild(bub);
  // JAG-667: `_logAppend(card); scroll()` — the scroll() is the pin-to-bottom path
  // (03-pwa.js:266, `if (_stick && _historyReplaySession !== sessionId) …`), so a
  // proposal card that arrives while the reader is scrolled UP pulled the transcript
  // to the end (the operator's flicker/pointer-jump complaint). The DOM append is
  // legitimate work; the SCROLL decision is owned by the reader's position, which
  // scroll() already evaluates — but during a history REPLAY stick is deliberately
  // frozen, so an early card could flip the reader once replay ended. Do not force
  // the frame's geometry here: append, then updateJump measures once (the same
  // one-measure-per-frame rule the scroll handlers use). The reader at the bottom
  // still follows the new card through _stick; a reader mid-transcript keeps their
  // place.
  _logAppend(card); updateJump();
}

/* JAG-447: the Improvement panel. PERSISTENT (loads from GET /api/improvement),
   so a reload no longer hides pending proposals the way the live-only SSE card
   did. It shows, per proposal: the scope + provenance `origin`, the content, and
   the DIFF that approving would write to the rules file — plus the audit-ledger
   changelog (what the harness wrote on its own) and the memory provenance split
   (auto-generated vs. user-authored). */
/* JAG-450/451: helpers for the Improvement panel — clickable file links + day groups. */
let _impRoot = "";   // absolute DATA HOME from /api/improvement (resolves data/... links)
function _impAbs(p) {
  const path = String(p || "");
  if (!path) return "";
  if (path.charAt(0) === "/") return path;                 // already absolute
  const base = String(_impRoot || "").replace(/\/+$/, "");
  return base ? (base + "/" + path) : path;
}
function _impFileLink(p) {
  const path = String(p || "");
  if (!path) return "";
  return '<a href="#" class="impfile" data-p="' + _attr(_impAbs(path)) + '">' + esc(path) + '</a>';
}
function _impBindLinks(root) {
  (root || document).querySelectorAll("a.impfile").forEach(a => {
    a.onclick = (e) => { e.preventDefault(); e.stopPropagation(); openInEditor(a.dataset.p); };
  });
}
function _impDay(ts) {
  try { return new Date((ts || 0) * 1000).toISOString().slice(0, 10); } catch (e) { return "?"; }
}
function _impByDay(items) {
  // [{day, items}] newest day first, items newest first
  const m = {};
  (items || []).forEach(it => { const d = _impDay(it.ts); (m[d] = m[d] || []).push(it); });
  return Object.keys(m).sort().reverse().map(day => ({ day, items: m[day] }));
}
function _impSection(title, count, open) {
  const det = document.createElement("details"); det.className = "imp-card";
  if (open) det.open = true;
  det.innerHTML = '<summary class="imp-s">' + esc(title) + ' <span class="remaining">(' + count + ')</span></summary>';
  return det;
}
/* JAG-511: the review is a SYNCHRONOUS LLM pass (one call per batch, up to 180 s
   each), so with a bare fetch the panel looked frozen: no spinner, no clock, no
   way to tell "working" from "dead", and a second click fired a second pass. The
   button is now disabled for the duration and the status line carries a live
   elapsed clock plus the batch count, so progress is visible. */
async function runImprovementReview() {
  const msg = $("impReviewMsg");
  const btn = $("impReviewRun");
  if (btn && btn.disabled) return;                 // one pass at a time
  const n = parseInt(($("impReviewLimit") || {}).value || "24", 10) || 24;
  const started = Date.now();
  let tick = null;
  const paint = extra => {
    if (!msg) return;
    const s = Math.round((Date.now() - started) / 1000);
    msg.innerHTML = "⏳ <b>LLM audit running</b> · " + s + "s elapsed" +
      (extra ? " · " + esc(extra) : "") +
      ' · <span class="remaining">one model call per batch of 6 — this can take a few minutes</span>';
  };
  if (btn) { btn.disabled = true; btn.textContent = "⏳ auditing…"; }
  paint("up to " + n + " artifacts");
  tick = setInterval(() => paint("up to " + n + " artifacts"), 1000);
  try {
    const r = await api("POST", "/api/improvement/review", { limit: n });
    clearInterval(tick); tick = null;
    if (!r || !r.ok) {
      if (msg) {
        msg.innerHTML = '✕ <b>review failed</b> — ' + esc((r && r.error) || "no response") +
          (r && r.items && r.items.length ? " (audited " + r.items.length + " before failing)" : "");
      }
      if (typeof toast === "function") toast("backlog review failed", "err");
      return;
    }
    const items = r.items || [];
    const counts = r.counts || {};
    const byVerdict = Object.keys(counts).filter(k => counts[k])
      .map(k => k + " " + counts[k]).join(" · ");
    if (msg) {
      msg.innerHTML = "✓ <b>done</b> — " + items.length + " artifacts audited in " +
        Math.round((Date.now() - started) / 1000) + "s" +
        (r.model ? " with <code>" + esc(r.model) + "</code>" : " (no model reported)") +
        (byVerdict ? " · " + esc(byVerdict) : "") +
        (r.unrated ? " · " + r.unrated + " unrated" : "");
    }
    if (typeof toast === "function") toast("backlog review complete", "ok");
    loadImprovement();
  } catch (e) {
    if (msg) msg.innerHTML = "✕ <b>review failed</b> — " + esc(String(e));
  } finally {
    if (tick) clearInterval(tick);
    if (btn) { btn.disabled = false; btn.textContent = "🧠 review with LLM"; }
  }
}
async function applyImprovementReview() {
  const msg = $("impReviewMsg"), btn = $("impReviewApply");
  if (btn && btn.disabled) return;
  if (btn) { btn.disabled = true; btn.textContent = "⏳ applying…"; }
  try {
    const r = await api("POST", "/api/improvement/review/apply", { min_confidence: 0.7 });
    if (!r || !r.ok) {
      if (msg) msg.innerHTML = '✕ <b>apply failed</b> — ' + esc((r && r.error) || "no response");
      if (typeof toast === "function") toast("review apply failed", "err");
      return;
    }
    const c = r.counts || {};
    if (msg) msg.innerHTML = "✓ <b>applied</b> — " + (r.applied || []).length + " memory item(s) · " +
      "invalidated " + (c.invalidated || 0) + " · superseded " + (c.superseded || 0) +
      " · skipped " + (c.skipped || 0);
    if (typeof toast === "function") toast("review verdicts applied to memory", "ok");
    loadImprovement();
  } catch (e) {
    if (msg) msg.innerHTML = "✕ <b>apply failed</b> — " + esc(String(e));
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "✓ apply to memory"; }
  }
}
/* 11470fa4b9b7: delete the DECIDED proposals. Pending ones survive, and the ledger keeps
   the audit trail, so this is history cleanup, not data loss. */
async function clearDecidedProposals() {
  if (!await confirmDelete("delete the decided proposals? pending ones are kept, and the ledger keeps the audit trail")) return;
  try {
    const r = await api("DELETE", "/api/improvement");
    if (r && r.error) throw new Error(r.error);
    toast("proposals: removed " + ((r && r.removed) || 0) + " decided");
  } catch (e) { toast("clear failed: " + e); }
  loadImprovement();
  loadApprovals();
}
/* H2-7: the recursive harness cycle. Everything here comes from GET
   /api/harness/cycle — the enabled switch, the per-domain library counts and the
   last report. A dry run records ONE session and lists the library hits it would
   read: no model, no probe, no spend. */
async function loadHarnessCycle() {
  const st = $("hcState");
  if (!st) return;
  let d;
  try { d = await api("GET", "/api/harness/cycle"); }
  catch (e) { st.textContent = "error: " + e; return; }
  const isolation = d.isolation || {};
  const ready = d.enabled && isolation.available === true;
  st.textContent = ready ? "· ready" : "· unavailable";
  // 2026-12-10: the session box and `dry run` only produce a record and an (empty)
  // library read while the production probe cannot start, so they are disabled
  // instead of inviting a click that cannot mean anything. The state line explains.
  const ctlIn = $("hcSession"), ctlDry = $("hcDryRun"), why = $("hcWhy");
  if (ctlIn) ctlIn.hidden = !ready;
  if (ctlDry) ctlDry.hidden = !ready;
  if (why) {
    why.textContent = ready ? "" :
      "session + dry run are disabled until the production probe is ready: a dry run " +
      "only records the session and reads the library (nothing here is adopted).";
  }
  const sum = $("hcSummary");
  const cfg = d.config || {};
  // A value the backend did not send is never rendered as "undefined".
  const opt = (label, value, suffix) =>
    (value === undefined || value === null || value === "")
      ? "" : " · " + label + esc(String(value)) + (suffix || "");
  if (sum) sum.innerHTML = "production probe <b>" + (ready ? "ready" : "unavailable") + "</b>" +
    " · " + esc(String(isolation.reason || (ready ? "isolation verified" : "isolation unverified"))) +
    " · dry run available (no model or probe)" +
    " · enable flag " + (d.enabled ? "on" : "off") +
    " · max candidates " + esc(String(cfg.max_candidates)) +
    opt("repeats ", cfg.repeats) +
    " · workspace copy ≤ " + esc(String(cfg.copy_max_mb)) + " MB";
  // Round 171: the ETCSLV self-rating (the survey *Agent Harness for LLM Agents*),
  // read from the backend so a hand-written coverage grid cannot drift. One line;
  // a failure here never breaks the cycle card above.
  try {
    const cov = await api("GET", "/api/harness/coverage");
    if (sum && cov && cov.components) {
      sum.innerHTML += " · ETCSLV " +
        cov.components.map(c => esc(c.id) + " " + esc(c.rating)).join(" · ");
    }
  } catch (e) { /* optional line: the cycle state above already rendered */ }
  const lib = $("hcLib");
  if (lib) {
    const dom = ((d.library || {}).domains) || {};
    const keys = Object.keys(dom);
    const n = (d.library || {}).entries || 0;
    lib.innerHTML = "library: <b>" + esc(String(n)) + "</b> " + (n === 1 ? "entry" : "entries") +
      (keys.length ? " · " + keys.map(k => esc(k) + " (" + esc(String(dom[k])) + ")").join(" · ") : " · empty");
    // 120fe6d79578: does each gate earn its tokens? Measured, not assumed — one
    // `harness.gates` event per gated turn, aggregated over `days`. `observation`
    // and `system` are not interventions (one is a tool result, one the prompt).
    const g = d.gates || {};
    const gk = (g.kinds || []).filter(k => k.kind !== "observation" && k.kind !== "system");
    if (gk.length) {
      lib.innerHTML += " · gates " + esc(String(g.days)) + "d: " + gk.map(k =>
        esc(k.kind) + " " + esc(String(k.fired)) + "×" +
        (k.fired ? " (" + Math.round(100 * k.changed / k.fired) + "% → work)" : "")
      ).join(" · ");
    }
  }
  const last = $("hcLast");
  if (last) {
    const r = d.last;
    last.innerHTML = r
      ? ("last cycle: <b>" + esc(String(r.status)) + "</b> · session " + esc(String(r.session || "?")) +
         " · " + esc(String(((r.base || {}).steps) || 0)) + " steps, " +
         esc(String(((r.base || {}).failures) || 0)) + " failed" +
         (r.decision ? " · " + esc(String(r.decision)) : "") +
         (r.reference && r.reference.digest
           ? " · snapshot " + esc(String(r.reference.digest).slice(0, 12)) : "") +
         (r.proposal && r.proposal.ok
           ? " · pending proposal " + esc(String(r.proposal.id)) : "") +
         (r.reason ? " · " + esc(String(r.reason)) : ""))
      : "no cycle has run yet";
  }
}
async function runHarnessDryRun() {
  const box = $("hcSession");
  const sid = box ? String(box.value || "").trim() : "";
  if (!sid) { const l = $("hcLast"); if (l) l.textContent = "paste a session id first"; return; }
  let r = null;
  try { r = await api("POST", "/api/harness/cycle", { session: sid, dry_run: true }); }
  catch (e) { const l = $("hcLast"); if (l) l.textContent = "error: " + e; return; }
  // A refusal (unknown session, no tool steps, disabled probe) writes NOTHING.
  // Re-rendering the previous report here made a failed attempt look like a
  // fresh success — say what happened and keep the old report labelled as old.
  if (!r || r.status === "refused" || r.status === "failed") {
    const l = $("hcLast");
    if (l) l.textContent = "not recorded · " + ((r && r.status) || "no answer") +
      ((r && r.reason) ? ": " + r.reason : "");
    return;
  }
  loadHarnessCycle();
}
/* H2R: the matched-run evidence a harness proposal was admitted on, as one line.
   Pure, so the card and its test read the same fields the approval gate reads. */
function harnessEvidenceText(x) {
  if (!x) return "";
  const rs = x.runs || [];
  return "harness evidence · " + (x.verified === true ? "verified" : "unverified") +
    " · repeats " + String(x.repeats || 1) +
    (x.snapshot_digest ? " · package " + String(x.snapshot_digest).slice(0, 12) : "") +
    (x.variant_digest ? " · variant " + String(x.variant_digest).slice(0, 12) : "") +
    (x.contrast ? " · " + String(x.contrast) : "") +
    (rs.length
      ? " · " + rs.map(r => String(r.role || "?") + " " + String(r.run_id || "?") +
          (r.cleanup_verified === true ? "" : " (unverified cleanup)")).join(" + ")
      : "");
}
/* dba409538e29: move ONE mined draft. `verify` runs the sandbox check, `promote` asks the
   server to install it — that call is approval-gated, so the answer can be
   "pending": say so instead of pretending the skill exists. Nothing here writes
   the panel's claims by hand: every line is the tool's own answer. */
async function draftAct(path, action, slot) {
  const p = String(path || "");
  if (!p) { if (slot) slot.textContent = "this draft has no folder"; return; }
  if (slot) slot.textContent = action + "…";
  let j = null;
  try {
    j = await api("POST", "/api/tools/call", {tool: "improve", run_id: "ui-draft",
      args: {action: action, scope: "mine", path: p}});
  } catch (e) { if (slot) slot.textContent = "error: " + e; return; }
  const res = (j && j.result) || {};
  const st = String((j && j.status) || "");
  if (action === "verify") {
    const v = res.verify || {};
    const why = String(v.output || res.error || (j && j.reason) || "").trim();
    if (slot) slot.textContent = v.green ? ("✓ green · " + why.slice(0, 70))
      : ("✕ " + (why || "not verified").slice(0, 110));
    return;
  }
  if (action === "abstract") {
    // EV-22: the record is on the server; state the verdict here and let the
    // reload render the goal. `compact:false` means "do not forge this".
    if (slot) slot.textContent = res.ok
      ? (res.compact
        ? ("capability · " + String(res.name || "") + " — " + String(res.goal || "").slice(0, 80))
        : ("not a capability · " + String(res.why || "the model saw no capability").slice(0, 90)))
      : ("abstraction failed · " + String(res.error || (j && j.reason) || st || "").slice(0, 110));
    return;
  }
  if (action === "forge") {
    // `matrix_tool`, not `tool`: the dispatch envelope owns `tool` (the executed
    // tool's canonical name) and overwrites it.
    if (slot) slot.textContent = res.ok
      ? ("matrix tool · " + String(res.matrix_tool || "") + " · tested + verified")
      : (st === "pending"
        ? "approval raised · decide it in Inspector ▸ Approvals"
        : ("refused · " + String(res.error || (j && j.reason) || st || "").slice(0, 110)));
    return;
  }
  if (slot) {
    slot.textContent = res.ok ? ("installed · " + String(res.installed_to || res.rel || res.path || ""))
      : (st === "pending"
        ? "approval raised · decide it in Inspector ▸ Approvals"
        : ("refused · " + String(res.error || (j && j.reason) || st || "").slice(0, 110)));
  }
}
/* 2026-12-10: the repair lane had NO operator action. The register is read-only,
   and only an explicit tool call drafts a repair or records the commit that closed
   one, so the panel showed 41 drafts with 0 ever resolved and no way to move any.
   Both buttons are the agent's own tool calls (one implementation, never a copy). */
async function draftRepairsNow() {
  const msg = $("impRepairMsg");
  if (msg) msg.textContent = "drafting…";
  let j = null;
  try {
    j = await api("POST", "/api/tools/call", {tool: "improve", run_id: "ui-repairs",
      args: {action: "repairs", limit: 8, min_severity: "warning"}});
  } catch (e) { if (msg) msg.textContent = "error: " + e; return; }
  const r = (j && j.result) || {};
  const st = String((j && j.status) || "");
  if (msg) {
    if (!r.ok) {
      msg.textContent = "refused · " + String(r.error || (j && j.reason) || st || "no answer").slice(0, 120);
    } else {
      const w = (r.written || []).length, rf = (r.refreshed || []).length;
      msg.textContent = (w || rf)
        ? ("drafted " + w + " · refreshed " + rf + " · " + (r.severity || "warning") + " floor")
        : ((r.skipped || []).length
          ? ("no new draft — " + r.skipped.length + " issue(s) already have one")
          : ("no issue at or above " + (r.severity || "warning")));
    }
  }
  if (r.ok) setTimeout(loadImprovement, 400);
}
async function repairMarkFixed(issue, slot) {
  const raw = await uiAsk({
    title: "mark " + issue + " fixed",
    hint: "The commit that applied the fix. Add the moment after it when it is not now — "
      + "the draft's class is counted only in sessions written AFTER that moment.\n"
      + "e.g.  abc1234  or  abc1234 2026-12-09 18:00",
    placeholder: "commit sha [ISO date/time]",
  });
  if (!raw) return;
  const m = String(raw).trim().match(/^(\S+)(?:\s+(.+))?$/);
  if (!m) return;
  if (slot) slot.textContent = "recording…";
  let j = null;
  try {
    j = await api("POST", "/api/tools/call", {tool: "improve", run_id: "ui-repair-fixed",
      args: {action: "repair-fixed", issue: issue, commit: m[1], when: m[2] || ""}});
  } catch (e) { if (slot) slot.textContent = "error: " + e; return; }
  const r = (j && j.result) || {};
  if (slot) {
    slot.textContent = r.ok
      ? String(r.stdout || ("recorded at " + String((r.fix || {}).commit || ""))).slice(0, 180)
      : ("refused · " + String(r.error || (j && j.reason) || (j && j.status) || "").slice(0, 120));
  }
  if (r.ok) setTimeout(loadImprovement, 500);
}
async function discardDraft(path, name, slot) {
  if (!await confirmDelete("discard the draft " + (name || "") +
      "? It is moved to proposals/_discarded and kept, never deleted.")) return;
  if (slot) slot.textContent = "discarding…";
  let j = null;
  try {
    j = await api("POST", "/api/tools/call", {tool: "improve", run_id: "ui-discard",
      args: {action: "discard", path: path}});
  } catch (e) { if (slot) slot.textContent = "error: " + e; return; }
  const r = (j && j.result) || {};
  if (slot) {
    slot.textContent = r.ok ? ("discarded · moved out of the store")
      : ("refused · " + String(r.error || (j && j.reason) || (j && j.status) || "").slice(0, 120));
  }
  if (r.ok) setTimeout(loadImprovement, 400);
}
async function loadImprovement() {
  const props = $("impProps"), ledgerBox = $("impLedger"), mem = $("impMemory"), recs = $("impRecords");
  if (!props) return;
  // Perf (2026-12-08): the whole improvement panel lives in the (hidden) Settings window, and its
  // payload is ~391 KB + ~1.6k ledger nodes. Skip the fetch+render while the window is closed;
  // opening Settings ▸ Improvement re-calls loadImprovement() with the window visible (one home).
  const _sw = $("settingsWin");
  if (_sw && _sw.hidden) return;
  let d;
  try { d = await api("GET", "/api/improvement"); }
  catch (e) { if (mem) mem.textContent = "error: " + e; return; }
  _impRoot = d.root || "";   // JAG-534: data-home-relative file links resolve against this
  const pend = (d.proposals || []).filter(p => p.status === "pending" && !p.stale);
  // Round 74: a pending proposal whose delta the registry refuses cannot be
  // approved (the inbox blocks it) — it is history, not pending work. Listed
  // apart, collapsed, with the reason, so "pending" never claims an impossible act.
  const staleProps = (d.proposals || []).filter(p => p.status === "pending" && p.stale);
  const cnt = $("impCount"); if (cnt) cnt.textContent = pend.length ? ("· " + pend.length + " pending") : "";
  const pc = $("impPropCount");
  if (pc) pc.textContent = "(" + pend.length +
    (d.proposals_total > (d.proposals || []).length
      ? " of " + d.proposals_total + " · deduped" : "") + ")";
  const rc = $("impRecCount"); if (rc) rc.textContent = "(" + ((d.records || []).length) + ")";
  const lc = $("impLedCount");
  if (lc) lc.textContent = "(" + (d.ledger_total || (d.ledger || []).length) + ")";
  // ---- methodology + thresholds (so the operator sees HOW it works) ----
  const how = $("impHow");
  if (how) {
    const c = d.config || {};
    const kinds = (c.auto_kinds || []).join(", ") || "—";
    how.innerHTML =
      '<ol style="margin:4px 0 6px 18px;padding:0;font-size:12px;line-height:1.5">' +
      '<li><b>Importance gate</b> (harness-computed, never the model): tools + errors + user corrections + long turns score a turn. Below <b>' +
        esc(String(c.importance_threshold)) + '</b> → only an audit entry, no lesson.</li>' +
      '<li><b>Reflection</b> — a significant turn distills ONE reusable lesson into memory (<code>agent.note</code>, origin=reflect).</li>' +
      '<li><b>Mining</b> — a high-signal turn (error/correction + real tool use) mines repeated tool sequences into a skill PROPOSAL.</li>' +
      '<li><b>Proposals</b> — the agent only PROPOSES rule/skill changes; YOU approve (rules) or they stay pending. Memory is written freely.</li>' +
      '<li><b>Audit ledger</b> — every artifact is appended (bounded to ' + esc(String(c.ledger_max)) + '). Auto kinds: <code>' + esc(kinds) + '</code>.</li>' +
      '</ol>' +
      '<div class="remaining">origins: ' + esc((c.origins || []).join(" · ")) + '</div>' +
      (d.matrix && d.matrix.ok ? (
        '<div class="remaining" style="margin-top:4px"><b>Matrix zone</b>: ' +
        ((d.matrix.tools || []).length) + ' dynamic tool(s) · ' +
        Object.keys(d.matrix.active_hooks || {}).length + '/' + ((d.matrix.subpackages || []).length || 13) + ' subpackage hook(s) · ' +
        ((d.matrix.skills || []).length) + ' skill(s) · ' +
        ((d.matrix.git_commits || []).length) + ' recent commit(s) · ' +
        'WebUI: ' + (d.matrix.webui_shadow_active ? 'shadow (src/Matrix/webui)' : (d.matrix.webui_plugins_active ? 'Nucleous + plugins.js' : 'Nucleous')) +
        '</div>'
      ) : '');
  }
  // ---- JAG-491: the last LLM backlog review (verdict per artifact) ----
  const revBox = $("impReview"), revMsg = $("impReviewMsg"), revCnt = $("impRevCount");
  if (revBox) {
    const rv = d.review || null;
    if (revCnt) revCnt.textContent = rv ? ("· " + ((rv.items || []).length) + " audited") : "";
    if (revMsg && !revMsg.textContent) revMsg.textContent = "";
    if (!rv) revBox.innerHTML = '<div class="remaining">no review yet — run one above</div>';
    else {
      const counts = rv.counts || {};
      const chips = Object.keys(counts).filter(k => counts[k])
        .map(k => "<b>" + esc(k) + "</b> " + counts[k]).join(" · ") || "no verdicts";
      const body = (rv.items || []).map(it => {
        const col = it.verdict === "implemented" ? "var(--ok)"
          : (it.verdict === "update" ? "var(--warn)"
          : ((it.verdict === "obsolete" || it.verdict === "conflict") ? "var(--err)" : "var(--dim)"));
        return '<div class="imp-row" style="margin:5px 0"><details><summary>' +
          '<span style="color:' + col + ';font-weight:600">' + esc(it.verdict || "?") + '</span> ' +
          '<span class="remaining">' + esc(it.kind || "") + " · " + esc(it.scope || "") +
          " · conf " + esc(String(it.confidence || 0)) + '</span> ' +
          esc(String(it.text || "").slice(0, 140)) + "</summary>" +
          (it.why ? '<div class="remaining" style="margin:4px 0 0 8px">why: ' + esc(it.why) + "</div>" : "") +
          (it.rewritten ? '<div class="imp-body" style="margin:4px 0 0 8px">rewrite: ' + esc(it.rewritten) + "</div>" : "") +
          ((it.evidence || []).length ? '<div class="remaining" style="margin:4px 0 0 8px">evidence: ' +
            it.evidence.map(e => esc(String(e.path || "") + ":" + String(e.line || ""))).join(" · ") +
            "</div>" : "") + "</details></div>";
      }).join("");
      revBox.innerHTML = '<div class="remaining">' + esc(String(rv.model || "?")) + " · " +
        new Date((rv.ts || 0) * 1000).toLocaleString() + '</div>' +
        '<div class="remaining" style="margin:4px 0">' + chips +
        (rv.unrated ? " · <b>unrated</b> " + rv.unrated : "") + "</div>" + body;
    }
  }
  // ---- files the loop reads & writes (clickable, on top) ----
  // 11470fa4b9b7: the same file used to arrive in TWO forms — `data/memory/agent_notes.md`
  // from the fixed list and `/home/<user>/.longrun/data/memory/agent_notes.md`
  // from a ledger write — so the panel listed one file twice (operator: "che è sto
  // schifo? file duplicati?"). One object, one row: every path is normalised
  // against the data home BEFORE it becomes a key.
  const _fkey = p => {
    const s = String(p || "").trim();
    const root = String(_impRoot || "").replace(/\/+$/, "");
    return (root && s.startsWith(root + "/")) ? s.slice(root.length + 1) : s.replace(/^\.\//, "");
  };
  const _fmap = new Map();
  const _fadd = (p, kind) => {
    const k = _fkey(p);
    if (!k) return;
    if (!_fmap.has(k) || (!_fmap.get(k) && kind)) _fmap.set(k, kind || "");
  };
  ((d.files || []).length
    ? d.files
    : [{ path: "data/improvement/ledger.jsonl" }, { path: "data/memory/agent_notes.md" },
       { path: "data/memory/user_memories.md" }, { path: "data/proposals" }]
  ).forEach(f => _fadd(f.path || f, f.kind || ""));
  (d.records || []).forEach(r => _fadd(r.path, "memory"));
  (d.proposals || []).forEach(p => _fadd((p.preview || {}).path || p.target_path, "proposal"));
  (d.ledger || []).forEach(e => (e.wrote || []).forEach(w => _fadd(w.path, w.kind || "written")));
  const fbox = $("impFiles");
  if (fbox) {
    const arr = [..._fmap.keys()].sort();
    fbox.innerHTML = arr.map(f =>
      '<a href="#" class="impfile" data-p="' + _attr(_impAbs(f)) + '" title="' +
        _attr((_fmap.get(f) ? _fmap.get(f) + " — " : "") + "open in editor") + '">' + esc(f) + "</a>").join("") +
      '<div class="remaining u-mt6">Click a file to open it in the editor · retention: audit ledger keeps the last <b>' +
      esc(String((d.config || {}).ledger_max || 500)) + '</b> entries · lessons are append-only (never pruned).</div>';
  }
  if (mem) {
    const m = d.memory || {};
    // 6142e7117962: one line. The per-kind ledger repeated what the Memory panel counts.
    mem.innerHTML = "memory · auto <b>" + (m.auto || 0) + "</b> · user <b>" + (m.user || 0) +
      "</b> · total <b>" + (m.total || 0) + "</b>";
  }
  // ---- proposals (collapsible, with diff + file path) ----
  props.innerHTML = pend.length ? "" : ('<div class="remaining">no pending proposals' +
    (staleProps.length ? " — " + staleProps.length + " no longer apply" : "") + "</div>");
  pend.forEach(p => {
    const prev = p.preview || {};
    const det = document.createElement("details"); det.className = "imp-card";
    const sum = '<b>' + esc(p.scope || "") + '</b> <span class="remaining">· ' + esc(p.origin || "agent") + '</span>' +
      (prev.applies ? (' <span class="remaining">· file <code>' + esc(prev.path || p.target_path || "") + '</code></span>') : "");
    det.innerHTML = '<summary class="imp-s">' + sum + '</summary>' +
      '<div class="imp-body">' + esc(p.content || "") + "</div>" +
      (prev.applies
        ? '<pre class="imp-diff">' + esc(prev.diff || "") + "</pre>"
        : '<div class="remaining">' + esc(prev.note || "") + "</div>");
    const row = document.createElement("div"); row.style.cssText = "display:flex;gap:6px;margin-top:6px";
    const go = document.createElement("button"); go.className = "ghost"; go.textContent = "→ decide in Inspector ▸ Approvals";
    go.onclick = (e) => { e.preventDefault(); e.stopPropagation(); showApprovalsInbox(); };
    row.appendChild(go); det.appendChild(row);
    if (p.scope === "skill") {
      // ad35cd6329db: approving a skill now verifies and installs it, so there is no
      // "not implemented" excuse to print (that note made a dead end look normal).
      const note = document.createElement("div"); note.className = "remaining";
      note.textContent = (p.artifacts && p.artifacts.length)
        ? "approve installs the " + p.artifacts.length + " verified SKILL.md the matched run tested (" +
          p.artifacts.map(a => String(a.target || a.name || "")).join(", ") + ")"
        : (p.target_path
          ? "approve verifies the draft in the sandbox and installs it under skills/"
          : "no draft folder to install — deny it in the approval inbox to clear it");
      det.appendChild(note);
    }
    if (p.scope === "matrix") {
      // The bridge: a learned Matrix bundle is applied by core.matrix ONLY on
      // approval, then hot-loaded. Nucleous is a separate, dedicated act.
      const note = document.createElement("div"); note.className = "remaining";
      note.textContent = p.artifacts
        ? "approve writes " + p.artifacts.length + " verified artifact(s) inside Matrix and hot-loads them (nothing enters Nucleous)"
        : "no artifact bundle — deny it in the approval inbox to clear it";
      det.appendChild(note);
    }
    if (p.experiment) {
      // H2R: a harness proposal is approvable only because of these runs, so the
      // card shows the same evidence the approval gate reads (never a summary).
      const note = document.createElement("div"); note.className = "remaining";
      note.textContent = harnessEvidenceText(p.experiment);
      det.appendChild(note);
    }
    props.appendChild(det);
  });
  if (staleProps.length) {
    const sdet = document.createElement("details"); sdet.className = "imp-card";
    sdet.innerHTML = '<summary class="remaining" style="cursor:pointer">' + staleProps.length +
      " pending proposal(s) no longer apply</summary>";
    staleProps.forEach(p => {
      const row = document.createElement("div"); row.className = "imp-row";
      row.innerHTML = "<b>" + esc(p.scope || "") + '</b> <span class="remaining">· ' +
        esc(p.stale || "") + "</span>";
      sdet.appendChild(row);
    });
    props.appendChild(sdet);
  }
  // ---- machine-mined skill drafts (MATERIAL, not proposals) ----
  // 9b81cbe68049: self-evolve mined 20 drafts into `<DATA>/proposals/skills/` while this
  // panel said "0 pending · 0 self-generated": a draft is neither a proposal nor
  // an installed skill, so nothing displayed it. Show the real folders, label
  // them as material, and report the ones that could not be read.
  const draftsBox = $("impDrafts"), draftCnt = $("impDraftCount");
  const drafts = d.drafts || [];
  if (draftCnt) draftCnt.textContent = "(" + (d.drafts_total || drafts.length) + ")";
  // 2026-12-10: the cap is enforced by the backend (improve.mine_once); say it so
  // the operator knows why the store stops growing instead of reading it as a bug.
  const capEl = $("impDraftCap"), capN = Number((d.config || {}).draft_cap || 0);
  if (capEl) {
    capEl.textContent = capN
      ? (" · mining pauses at " + capN + " drafts (" + (d.drafts_total || drafts.length) + " now)")
      : "";
  }
  if (draftsBox) {
    draftsBox.innerHTML = "";
    if (!drafts.length) {
      draftsBox.innerHTML = '<div class="remaining">no mined draft — mining needs a high-signal turn (error or correction + real tool use)</div>';
    } else {
      const det = document.createElement("details"); det.className = "imp-card";
      det.innerHTML = '<summary class="remaining" style="cursor:pointer">show the ' +
        drafts.length + " newest</summary>";
      const box = document.createElement("div"); box.className = "imp-ledger";
      drafts.forEach(x => {
        const row = document.createElement("div"); row.className = "imp-row";
        const proof = x.verified === true ? "verified"
          : (x.verified === false ? "verify failed" : "unverified");
        const ab = x.abstract || {};
        const notCap = ab.compact === false;
        row.innerHTML = '<b>' + esc(x.name || "") + '</b> <span class="remaining">' +
          esc(x.status || "proposed") + " · support ×" + esc(String(x.support || 0)) +
          " · " + esc(String(x.steps || 0)) + " steps · " + esc(proof) +
          (x.green_streak ? " · green ×" + esc(String(x.green_streak)) : "") +
          // EV-22: the abstraction step's record — the goal names what the
          // sequence IS, and a refusal says why it must not become code.
          (ab.goal ? " · <i>" + esc(String(ab.goal)) + "</i>" : "") +
          (notCap ? " · <span class=\"sk-badge\">not a capability</span>" : "") +
          // EV-16: a forged draft IS a live Matrix tool (the server checks the
          // module, not a recorded flag), so the row states it and offers no forge.
          (x.matrix_tool ? " · <span class=\"sk-badge sk-matrix\">matrix tool · " +
            esc(String(x.matrix_tool)) + "</span>" : "") +
          "</span>";
        // dba409538e29: a draft is material until someone MOVES it. Both actions are the
        // real tool calls the agent uses; promote is approval-gated on the server,
        // so this row never claims an install that did not happen.
        const acts = document.createElement("div");
        acts.className = "u-df u-g6 u-aic u-mt6";
        const slot = document.createElement("span"); slot.className = "remaining";
        const mk = (label, action, title) => {
          const b = document.createElement("button");
          b.className = "ghost"; b.textContent = label; b.title = title;
          b.onclick = (e) => { e.preventDefault(); e.stopPropagation();
                               draftAct(x.path, action, slot); };
          return b;
        };
        acts.appendChild(mk("verify", "verify", "run the draft's sandbox check now (real tool call)"));
        acts.appendChild(mk("promote", "promote", "install this verified draft under skills/created — approval-gated"));
        // EV-22: the naming step, as a real tool call — ask the model what
        // capability this sequence is; the verdict is recorded on the draft and
        // is what a forge then uses as the tool's name.
        acts.appendChild(mk("name", "abstract", "ask the model what capability this sequence IS (one call, recorded on the draft)"));
        // 656a8fea878d: the mining lane's executive arm — the same tool call the agent
        // uses, which writes a REAL Matrix tool and keeps it only if its own test
        // and contract gate pass. Approval-gated like promote.
        // EV-16: not offered when the module is already live (the server would
        // refuse it as a clobber) — a dead button is a lie about the state.
        // EV-22: and not offered when the abstraction said it is not a capability.
        if (!x.matrix_tool && !notCap) {
          acts.appendChild(mk("forge", "forge", "turn this sequence into a tested Matrix tool (approval-gated)"));
        }
        // 2026-12-10: the only way OUT. It MOVES the draft (never deletes it), so
        // the store stops counting material nobody asked for.
        const db = document.createElement("button");
        db.className = "ghost"; db.textContent = "discard";
        db.title = "move this draft out of the store (kept under proposals/_discarded — never deleted)";
        db.onclick = (e) => { e.preventDefault(); e.stopPropagation();
                              discardDraft(x.path, x.name, slot); };
        acts.appendChild(db);
        acts.appendChild(slot);
        row.appendChild(acts);
        box.appendChild(row);
      });
      det.appendChild(box); draftsBox.appendChild(det);
    }
    if (d.drafts_unreadable) {
      draftsBox.insertAdjacentHTML("afterbegin",
        '<div class="remaining u-mb6"><b>' + esc(String(d.drafts_unreadable)) +
        "</b> draft folder(s) could not be read and are not counted above.</div>");
    }
  }
  // ---- the failure register's repairs, with the outcome of each fix (round 36) --
  // Rounds 34–35 gave a repair draft a lifecycle: the commit that answered it and
  // the sessions written AFTER it decide `resolved` / still open / `unobserved`.
  // None of it reached this panel, so an applied fix looked exactly like an open
  // draft. The state is an ICON with its name in the title; the words beside it
  // are the evidence (the window's count and denominator), never a verdict.
  const repBox = $("impRepairs"), repCnt = $("impRepairCount");
  const repD = d.repairs || {}, repairs = repD.states || [];
  // Round 42: the register ITSELF — the list the agent reads as `self.failures`,
  // ranked by severity then by what did NOT recover, with the agents behind it.
  const regBox = $("impRegister"), regCnt = $("impRegisterCount");
  const regD = d.failures || {}, reg = regD.issues || [];
  if (regCnt) {
    // Round 44: how much of the register is provable — a fix without a check is a
    // claim, and the count says how many of these issues can be proven at all.
    const chk = regD.checks || {};
    regCnt.textContent = reg.length
      ? "(" + reg.length + " issue(s) · " + (regD.sessions || 0) + " session(s) scanned" +
        (chk.total ? " · " + (chk.with_check || 0) + "/" + chk.total + " checked" : "") + ")"
      : "";
  }
  if (regBox) {
    regBox.innerHTML = "";
    if (!reg.length) {
      regBox.innerHTML = '<div class="remaining">no failure class in the store yet — nothing measured</div>';
    } else {
      const box = document.createElement("div"); box.className = "imp-ledger";
      reg.forEach(i => {
        const who = (i.agents || []).slice(0, 2)
          .map(a => esc(String(a.id)) + " " + Number(a.count || 0)).join(", ");
        const c = Number(i.count || 0), un = Number(i.unresolved || 0);
        const sev = String(i.severity || "");
        const row = document.createElement("div"); row.className = "imp-row";
        row.innerHTML = '<span title="' + esc(sev + " — " + un + " of " + c + " unresolved") +
          '" aria-label="' + esc(sev) + '">' + esc(sev.slice(0, 1).toUpperCase()) +
          "</span> <b>" + esc(String(i.tool || "?")) + " · " + esc(String(i.family || "?")) +
          '</b> <span class="remaining">' + c + " failure(s) · " + un + " unresolved" +
          (i.owner ? " · owner " + esc(String(i.owner)) : "") +
          (who ? " · who: " + who : "") + (i.check ? " · check " + esc(String(i.check)) : "") +
          " — " + esc(String(i.action || "")) + "</span>";
        box.appendChild(row);
      });
      regBox.appendChild(box);
    }
  }
  if (repCnt) {
    const done = repairs.filter(x => x.status === "resolved").length;
    const staleN = repairs.filter(x => x.status === "stale").length;
    repCnt.textContent = repairs.length
      ? "(" + (repD.open || 0) + " open"
        // 2026-12-10: a policy refusal is not open work — counted apart.
        + (repD.policy ? " · " + repD.policy + " policy" : "")
        + " · " + done + " resolved · " +
        (staleN ? staleN + " stale · " : "") + repairs.length + ")"
      : "";
  }
  if (repBox) {
    repBox.innerHTML = "";
    if (!repairs.length) {
      repBox.innerHTML = '<div class="remaining">no repair draft — the register drafts one when a failure issue is at or above warning</div>';
    } else {
      const det = document.createElement("details"); det.className = "imp-card";
      det.innerHTML = '<summary class="remaining" style="cursor:pointer">show all ' +
        repairs.length + "</summary>";
      const box = document.createElement("div"); box.className = "imp-ledger";
      const word = { resolved: "resolved", "fixed-open": "still open",
                     unobserved: "unobserved", proposed: "not fixed yet",
                     stale: "stale" };
      const glyph = { resolved: "✓", "fixed-open": "✗", unobserved: "◌",
                      proposed: "·", stale: "∅" };
      repairs.forEach(s => {
        const st = s.status || "proposed";
        const n = (s.sessions_since === null || s.sessions_since === undefined)
          ? null : Number(s.sessions_since);
        // Round 39: the window names BOTH corpora — a class that lives in harness
        // run records is judged there too, so "0 in 3 sessions" alone can be false.
        const nr = Number(s.runs_since || 0);
        const win = nr ? (n + " session(s) + " + nr + " run record(s)") : (n + " session(s)");
        // 2026-12-10: a policy refusal has no repair to close, so "no commit
        // recorded" would read as missing work. Say what it is.
        const pol = String(s.owner || "") === "policy";
        const ev = (pol && st === "proposed")
          ? "policy answer — not a fault; no repair to close"
          : st === "stale" ? "no class at this id any more — kept as a record"
          : st === "proposed" ? "no commit recorded"
          : st === "unobserved" ? "no session or run after the fix — nothing claimed"
          : st === "resolved" ? "0 in " + win + " after the fix"
          : (Number(s.count_since_sessions || 0) + " card(s) + " +
             Number(s.count_since_runs || 0) + " run step(s) in " + win + " after the fix");
        const fix = (s.fix && s.fix.commit)
          ? " · " + esc(String(s.fix.commit).slice(0, 12)) : "";
        const row = document.createElement("div"); row.className = "imp-row";
        row.innerHTML = '<span title="' + esc((word[st] || st) + " — " + ev) +
          '" aria-label="' + esc(word[st] || st) + '">' + (glyph[st] || "·") +
          "</span> <b>" + esc(s.issue || "") + '</b> <span class="remaining">' +
          esc(String(s.tool || "?")) + " · " + esc(String(s.family || "?")) +
          (s.owner ? " · " + esc(String(s.owner)) : "") + " · " +
          esc(ev) + fix + "</span>";
        // 2026-12-10: closing the loop used to have no operator door. Only an
        // UNFIXED draft can be closed; a fixed one already carries its commit,
        // and a policy refusal has nothing to close.
        if (st === "proposed" && s.issue && !pol) {
          const acts = document.createElement("div");
          acts.className = "u-df u-g6 u-aic u-mt6";
          const slot = document.createElement("span"); slot.className = "remaining";
          const b = document.createElement("button");
          b.className = "ghost"; b.textContent = "mark fixed";
          b.title = "record the commit that applied this repair (real improve.repair-fixed call)";
          b.onclick = (e) => { e.preventDefault(); e.stopPropagation();
                               repairMarkFixed(s.issue, slot); };
          acts.appendChild(b); acts.appendChild(slot);
          row.appendChild(acts);
        }
        box.appendChild(row);
      });
      det.appendChild(box); repBox.appendChild(det);
    }
  }
  // ---- forged Matrix tools: did the change help AFTER it landed? (EV-20) ----
  // arXiv 2610.34938: what harness self-evolution lacks is a way to tell whether a
  // change helped on LATER tasks. This renders the recorded fact, and the remove
  // button is the existing operator door (/api/matrix/remove, kind=tool).
  const forgedBox = $("impForged"), forgedCnt = $("impForgedCount"), forgedCard = $("impForgedBox");
  const forged = d.forged || [];
  if (forgedCnt) forgedCnt.textContent = forged.length
    ? "(" + forged.length + (d.forged_unused ? " · " + d.forged_unused + " never used" : "") + ")"
    : "";
  if (forgedCard) forgedCard.hidden = !forged.length;
  if (forgedBox) {
    forgedBox.innerHTML = "";
    forged.forEach(f => {
      const row = document.createElement("div"); row.className = "imp-row";
      const st = f.verdict === "used" ? ("used ×" + esc(String(f.uses || 0)))
        : (f.verdict === "unused"
          ? ("never used · " + esc(String(f.runs_after || 0)) + " run(s) since it landed")
          : "new · no run recorded yet");
      row.innerHTML = '<b>' + esc(f.tool || f.namespace || "") +
        '</b> <span class="remaining">' + st + "</span>";
      const acts = document.createElement("div");
      acts.className = "u-df u-g6 u-aic u-mt6";
      const slot = document.createElement("span"); slot.className = "remaining";
      const b = document.createElement("button");
      b.className = "ghost"; b.textContent = "remove";
      b.title = "uninstall this Matrix tool (real call: matrix.remove)";
      b.onclick = async (e) => {
        e.preventDefault(); e.stopPropagation();
        b.disabled = true;
        try {
          const r = await api("POST", "/api/matrix/remove", { kind: "tool", name: f.namespace });
          if (r && r.ok) {
            slot.textContent = "removed";
            row.style.opacity = ".55";
            setTimeout(loadImprovement, 400);
          } else {
            slot.textContent = "refused · " + String((r && r.error) || "unknown").slice(0, 90);
          }
        } catch (err) {
          slot.textContent = "error: " + String(err.message || err).slice(0, 80);
        } finally { b.disabled = false; }
      };
      acts.appendChild(b); acts.appendChild(slot);
      row.appendChild(acts);
      forgedBox.appendChild(row);
    });
  }
  // ---- decided history (so an all-decided panel is not empty) ----
  const decided = (d.proposals || []).filter(p => p.status !== "pending");
  const decBox = $("impDecided");
  if (decBox) decBox.innerHTML = "";
  if (decided.length && decBox) {
    // 11470fa4b9b7: a decided proposal used to stay in this list forever with no way to
    // remove it ("non si annulla mai, rimarrà per sempre così?"). Deleting the
    // files is real: the audit ledger already holds every proposal and decision.
    // The card is TOP-LEVEL (not nested in the pending card) and its exit sits in
    // the header row, not inside the collapsed body: an exit the operator has to
    // expand to find is the same dead end.
    const hd = document.createElement("div");
    hd.className = "hdrow";
    hd.innerHTML = '<span class="imp-s">decided (' + decided.length + ') — proposal history</span>';
    const clr = document.createElement("button");
    clr.className = "ghost"; clr.textContent = "clear decided";
    clr.title = "delete the decided proposals (pending ones are kept; the ledger keeps the audit trail)";
    clr.onclick = () => clearDecidedProposals();
    hd.appendChild(clr); decBox.appendChild(hd);
    const det = document.createElement("details"); det.className = "imp-card";
    det.innerHTML = '<summary class="remaining" style="cursor:pointer">show the ' +
      decided.length + ' decided</summary>';
    const box = document.createElement("div"); box.className = "imp-ledger";
    decided.forEach(p => {
      const row = document.createElement("div"); row.className = "imp-row";
      const col = p.status === "approved" ? "var(--ok)" : "var(--err)";
      row.innerHTML = '<b>' + esc(p.scope || "") + '</b> <span style="color:' + col + '">' +
        esc(p.status || "") + '</span> <span class="remaining">' + esc(p.origin || "") + '</span> ' +
        esc(String(p.content || "").slice(0, 160));
      box.appendChild(row);
    });
    det.appendChild(box); decBox.appendChild(det);
  }
  // ---- distilled lessons (auto-written memory) — grouped by DAY, files clickable ----
  if (recs) {
    recs.innerHTML = "";
    const records = d.records || [];
    if (!records.length) { recs.innerHTML = '<div class="remaining">no auto-written memory yet</div>'; }
    _impByDay(records).forEach(({ day, items }) => {
      const det = _impSection("📅 " + day, items.length, day === _impDay(Date.now() / 1000));
      const box = document.createElement("div"); box.className = "imp-ledger";
      items.forEach(r => {
        const item = document.createElement("details"); item.className = "imp-row";
        const when = r.ts ? new Date(r.ts * 1000).toLocaleTimeString() : "";
        item.innerHTML = '<summary class="imp-s"><span class="remaining">' + esc(when) + "</span> <b>" +
          esc(r.origin || "auto") + '</b> · <code>' + esc(r.kind || "") + "</code></summary>" +
          '<div class="imp-body">' + esc(r.content || "") + "</div>" +
          '<div class="remaining">file ' + _impFileLink(r.path) + "</div>";
        box.appendChild(item);
      });
      det.appendChild(box); recs.appendChild(det);
    });
    if (records.length) recs.insertAdjacentHTML("afterbegin",
      '<div class="remaining u-mb6">Retention: the newest ' + records.length +
      ' auto-written lessons (grouped by day); lessons are append-only — never pruned.</div>');
  }
  // ---- changelog (grouped by DAY, files clickable) ----
  const lg = d.ledger || [];
  ledgerBox.innerHTML = "";
  if (!lg.length) { ledgerBox.innerHTML = '<div class="remaining">ledger empty</div>'; }
  else {
    _impByDay(lg).forEach(({ day, items }) => {
      const det = _impSection("📅 " + day, items.length, false);
      const box = document.createElement("div"); box.className = "imp-ledger";
      items.forEach(e => {
        const row = document.createElement("div"); row.className = "imp-row";
        const when = e.ts ? new Date(e.ts * 1000).toLocaleTimeString() : "";
        const wrote = (e.wrote || []).map(w =>
          (w.kind || "") + " " + _impFileLink(w.path)).join(", ");
        row.innerHTML = '<span class="remaining">' + esc(when) + "</span> <b>" + esc(e.kind || "") +
          '</b> <span class="remaining">(' + esc(e.origin || "") + ")</span> " +
          (wrote ? esc(e.summary || "") + ' <span class="remaining">→ ' + wrote + "</span>" : esc(e.summary || ""));
        box.appendChild(row);
      });
      det.appendChild(box); ledgerBox.appendChild(det);
    });
    ledgerBox.insertAdjacentHTML("afterbegin", '<div class="remaining u-mb6">Retention: last ' +
      esc(String((d.config || {}).ledger_max || 500)) + ' entries · showing ' + lg.length +
      ' meaningful / ' + (d.ledger_total || lg.length) + ' total.</div>');
  }
  _impBindLinks(document.querySelector('#swMain .sw-cat[data-cat="improvement"]') || document);
}

/* ---- agent loop (tool-enabled, SSE) ---- */

// M3: module exports
export { _modelsCache, _modelItems, _modelHi, _sessModel, _sessTitle, _sessPath, _sessList, currentModel, _modelShort, _modelKnown, _modelVision, _visionModelHint, _defaultModelRef, _fallbackModel, _modelFallbackTried, _ensureAvailableModel, modelLabel, loadModels, _mmMode, _compactRef, loadCompactionRef, chooseCompactionModel, useDefaultModel, renderModelMenu, paintModelHi, modelKey, chooseModel, openModelMenu, closeModelMenuHost, loadStatus, loadApprPill, loadRemainsPill, toggleRemainsLoop, openIssueTemplate, _homePoll, loadHome, applyHomeProgress, homeMove, homeRestart, _placeBrandMenu, toggleBrandMenu, closeBrandMenu, _infoModal, _kvRows, _liveTurnsCount, restartLongrun, reloadInterface, copyDiagnostics, openAbout, openChangelog, openSessionStatus, openContextDetails, restartService, loadApprovals, decide, showApprovalsInbox, approvalsClear, approvalCard, planIncomplete, planContinuing, STOP_LABEL, stopLabel, taskTree, decideImproveProposal, _impCache, _impStatus, _settleProposalCards, improveCard, _impRoot, _impAbs, _impFileLink, _impBindLinks, _impDay, _impByDay, _impSection, runImprovementReview, applyImprovementReview, clearDecidedProposals, loadHarnessCycle, runHarnessDryRun, harnessEvidenceText, draftAct, loadImprovement, _setCompactRef, _setSessList};

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setCompactRef(v) { _compactRef = v; return v; }
function _setSessList(v) { _sessList = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { approvalsClear, applyImprovementReview, copyDiagnostics, draftRepairsNow, homeBackup, homeMove, homeRestart, loadHarnessCycle, loadImprovement, openAbout, openChangelog, openIssueTemplate, reloadInterface, restartLongrun, runHarnessDryRun, runImprovementReview, toggleRemainsLoop });
