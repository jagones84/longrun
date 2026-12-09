/* JAG-281: persistent shells plus read-only log tabs for detached background
   processes. Shell tabs keep state; bgjob tabs tail their own process log. */

// M3: cross-module imports
import { $, TOKEN, sessionId, _linkJobs, _wireJobChips } from './01-core.js';
import { _q } from './05-transcript.js';
import { toast } from './06-composer.js';
import { api } from './08-slash-send.js';
import { newSession } from './10-session-actions.js';
import { _base, _isum } from './11-context-costs.js';
import { compactNow } from './12-settings.js';
import { clearSession } from './13-plan-goal.js';
import { confirmDelete } from './16-tools-panels.js';
import { SETTINGS_CATS, openSettings } from './17-settings-window.js';
import { focusInsp } from './18-inspector.js';
import { esc } from './19-knowledge-docs.js';
import { _attr } from './20-git.js';

let _termCursor = 0, _termTimer = null, _termHist = [], _termHistIdx = 0;
// "" = this session's shell; otherwise the key of an agent RUN's own terminal.
// The `shell` tool keys its terminal on the run id, so a subagent's commands are
// in a DIFFERENT shell than the session's — the tabs are how the operator sees them.
let _termKey = "", _termTickN = 0;
let _termBgExitShown = {};
function _termSel() { return _termKey || sessionId; }
function _termReadOnly() { return String(_termSel() || "").indexOf("bgjob:") === 0; }
function _termInputMode() {
  const readonly = _termReadOnly();
  const inp = $("termInp");
  if (inp) {
    inp.disabled = readonly;
    inp.placeholder = readonly ? "background process log · read only"
      : "command…  (↑↓ history · ⏎ run)";
  }
  const run = document.querySelector('#inspector [data-call="termSend"]');
  const reset = document.querySelector('#inspector [data-call="termReset"]');
  if (run) run.disabled = readonly;
  if (reset) reset.disabled = readonly;
}
async function termTabs() {
  const box = $("termTabs"); if (!box || !sessionId) return;
  try {
    const r = await api("GET", "/api/term/list?session=" + encodeURIComponent(sessionId));
    const rows = (r && r.terminals) || [];
    _termRows = rows;   // JAG-1602: termNew() picks a free key from these
    // A run terminal that died (reaped) must not leave the panel pointing at nothing.
    if (_termKey && !rows.some(t => t.key === _termKey)) {
      _termKey = ""; _termCursor = 0; termClear();
    }
    const cur = _termSel();
    // JAG-1603: only an OPERATOR tab is closable. The session shell is the panel's
    // permanent one (`reset` already gives a fresh shell), and a `run_` tab dies with
    // its run — an × there would let the operator kill a live agent's shell mid-command
    // with no way back. A tab button inside a button is invalid HTML, hence the wrap.
    const closable = t => t.kind !== "background"
      && String(t.key).indexOf("t_" + sessionId + "_") === 0;
    box.innerHTML = rows.map(t => {
      const label = t.kind === "background"
        ? "job " + String(t.label || t.command || t.job || "").trim().slice(0, 22)
        : (t.key === sessionId ? "session"
          : String(t.key).replace(/^run_/, "run ")
              .replace(new RegExp("^t_" + sessionId + "_"), "shell "));
      const cls = "term-tab" + (t.key === cur ? " on" : "") + (t.busy ? " busy" : "");
      const tab = '<button class="' + cls + '" role="tab" aria-selected="' + (t.key === cur) +
        '" data-term="' + _attr(t.key) + '" title="' + _attr((t.cwd || "") +
          (t.kind === "background" ? " · " + (t.command || "background log · read only") : "") +
          (t.busy ? " · running" : "")) +
        '">● ' + esc(label) + "</button>";
      if (!closable(t)) return tab;
      return '<span class="term-tabwrap">' + tab +
        '<button class="term-tabx" data-termx="' + _attr(t.key) +
        '" title="close this shell and kill its process" aria-label="close shell">\u00d7</button></span>';
    }).join("");
    box.querySelectorAll("[data-term]").forEach(el =>
      el.onclick = () => termSelect(el.getAttribute("data-term")));
    box.querySelectorAll("[data-termx]").forEach(el =>
      el.onclick = (ev) => { ev.stopPropagation(); termClose(el.getAttribute("data-termx")); });
    _termInputMode();
  } catch (e) { /* transient */ }
}
function termSelect(key) {
  _termKey = key === sessionId ? "" : String(key || "");
  _termCursor = 0; termClear();
  if (_termKey.indexOf("bgjob:") === 0) {
    delete _termBgExitShown[_termKey];
    _termLine("· background process log (read-only)", "remaining");
  } else {
    _termLine("· " + (_termKey ? _termKey : "session shell"), "remaining");
  }
  _termInputMode();
  termTabs(); _termTick();
}
function _termLine(text, cls) {
  const log = $("termLog"); if (!log) return null;
  const d = document.createElement("div");
  if (cls) d.className = cls;
  const clean = String(text == null ? "" : text).replace(/\n$/, "");
  // 2026-12-10 (operator: a job id in the terminal log must open the job like
  // everywhere else): linkify J-ids instead of dead text. esc() first, exactly
  // the input _linkJobs assumes; lines without a J-id keep the textContent write.
  if (/J\d/.test(clean)) { d.innerHTML = _linkJobs(esc(clean)); _wireJobChips(d); }
  else d.textContent = clean;
  log.appendChild(d); log.scrollTop = log.scrollHeight;
  return d;
}
function termClear() { const l = $("termLog"); if (l) l.innerHTML = ""; }
async function termReset() {
  if (_termReadOnly()) return;
  await api("POST", "/api/term/reset", { session: _termSel() });
  _termCursor = 0; termClear();
  _termLine("· fresh shell", "remaining");
}
/* JAG-1603: close ONE extra tab — the door the "+" was missing.

   `/api/term/reset` IS the kill route (it pops the key from the pool and kills the
   process), so a close is a reset ADDRESSED to that key. Closing the tab you are
   looking at falls back to the session shell, instead of leaving the panel pointing
   at a key that no longer exists (which termTabs() would silently reset anyway). */
async function termClose(key) {
  if (!key || key === sessionId) return;
  try {
    await api("POST", "/api/term/reset", { session: key });
  } catch (e) { _termLine("✕ " + String(e)); return; }
  if (_termKey === key) { _termKey = ""; _termCursor = 0; termClear(); }
  await termTabs(); _termTick();
}
/* JAG-1602: the "+" door — the operator opens EXTRA shells as tabs.

   The panel used to show only the session's own shell plus whatever agent run
   happened to be alive. The backend already keys a shell by an arbitrary string
   (`/api/term/exec` calls `term.get(sid, ws)`, which CREATES on demand), so a tab
   is just a new key: nothing to add server-side.

   The key is `t_<sessionId>_<n>`. The prefix is load-bearing, not cosmetic: the
   agent can reach these tabs with `shell{terminal:'<key>'}`, and `_shell` accepts
   a terminal name ONLY when it starts with `t_<its own run id>_` — so a tab can
   never be used to climb into ANOTHER session's shell. Keep the two in sync.
   `max_shells` (config/tools.yaml -> shell:) still caps the pool and reaps idle
   shells, so an old tab may disappear on its own. */
let _termRows = [];
function _termTabKey(n) { return "t_" + sessionId + "_" + n; }
async function termNew() {
  if (!sessionId) return;
  const taken = new Set(_termRows.map(t => t.key));
  let n = 1;
  while (taken.has(_termTabKey(n))) n++;
  const key = _termTabKey(n);
  // Materialise the shell before selecting it, so the tab exists on the next
  // `termTabs()` poll and the operator sees its cwd immediately.
  try {
    const r = await api("POST", "/api/term/exec", { session: key, cmd: "pwd" });
    if (!r || r.error) { _termLine("✕ " + ((r && r.error) || "could not open a shell")); return; }
  } catch (e) { _termLine("✕ " + String(e)); return; }
  await termTabs();
  termSelect(key);
}
async function termSend() {
  if (_termReadOnly()) {
    toast("background process tabs are read-only logs", "warn");
    return;
  }
  const inp = $("termInp"); if (!inp) return;
  const cmd = inp.value.replace(/\r$/, "");
  if (!cmd.trim()) return;
  inp.value = "";
  _termHist.push(cmd); _termHistIdx = _termHist.length;
  _termLine("$ " + cmd, "tcmd");
  const r = await api("POST", "/api/term/exec", { session: _termSel(), cmd: cmd });
  if (!r || r.error || r.ok === false) { _termLine("✕ " + ((r && r.error) || "error")); return; }
  if (r.cwd) { const c = $("termCwd"); if (c) c.textContent = r.cwd; _isum("sTerm", _base(r.cwd), ""); }
  _termTick();
}
function termKey(e) {
  const inp = $("termInp"); if (!inp) return;
  if (e.key === "Enter") { e.preventDefault(); termSend(); }
  else if (e.key === "ArrowUp") {
    e.preventDefault();
    if (!_termHist.length) return;
    _termHistIdx = Math.max(0, _termHistIdx - 1);
    inp.value = _termHist[_termHistIdx] || "";
  } else if (e.key === "ArrowDown") {
    e.preventDefault();
    _termHistIdx = Math.min(_termHist.length, _termHistIdx + 1);
    inp.value = _termHist[_termHistIdx] || "";
  }
}
async function _termTick() {
  if (!sessionId) return;
  const sec = document.querySelector('#inspector section[data-insp="terminal"]');
  if (sec && !sec.classList.contains("insp-open")) return;   // panel collapsed: skip
  try {
    const qs = new URLSearchParams();
    // The tab (or the session) decides WHICH shell we poll; both are `session` keys.
    qs.set("session", _termSel()); qs.set("cursor", String(_termCursor));
    if (_termReadOnly()) qs.set("owner", sessionId);
    if (TOKEN) qs.set("token", TOKEN);
    const d = await api("GET", "/api/term/poll?" + qs.toString());
    if (!d) return;
    if (d.error) { _termLine("✕ " + d.error, "remaining"); return; }
    if (_termTickN++ % 6 === 0) termTabs();   // ~4 s: new run terminals appear
    if (d.reset) termClear();
    (d.events || []).forEach(ev => {
      if (ev.kind === "out") _termLine(ev.text, "tout");
      else if (ev.kind === "cmd" && ev.origin === "agent") _termLine("🤖 $ " + ev.text, "tcmd");
      else if (ev.kind === "done") _termLine("· exit " + ev.code, "remaining");
      else if (ev.kind === "exit") _termLine("[shell exited]", "remaining");
    });
    if (d.kind === "background" && !d.running && !_termBgExitShown[d.job]) {
      _termBgExitShown[d.job] = true;
      _termLine("· exit " + d.exit_code, "remaining");
    }
    if (typeof d.cursor === "number") _termCursor = d.cursor;
    if (d.cwd) { const c = $("termCwd"); if (c) c.textContent = d.cwd; _isum("sTerm", _base(d.cwd), ""); }
  } catch (e) { /* transient */ }
}
function _termStart() { if (!_termTimer) _termTimer = setInterval(_termTick, 700); }
if ($("termInp")) { $("termInp").onkeydown = termKey; _termStart(); }
/* JAG-156: Memories — the harness' persistent memory (/api/memory).
   JAG-511: a query used to run KEYWORD ONLY (substring / AND-of-words), while the
   panel advertised "semantic index active" right next to it — so a search for a
   word that was not literally in the text returned "0 match" and looked broken.
   Now: keyword first, and when that finds nothing the SAME query is retried
   against the vector index; the status line always says which mode answered. */
async function loadMemories() {
  const box = $("memList"), st = $("memStats"); if (!box) return;
  const q = ($("memQuery").value || "").trim();
  try {
    if (q) st.textContent = "searching…";
    const d = await api("GET", "/api/memory" + (q ? ("?query=" + encodeURIComponent(q) + "&limit=20") : ""));
    // 6142e7117962: the idle state used to print the whole kind ledger
    // (`TOOL.RESULT: 0 · PLAN.UPDATE: 0 · …`) on the panel title. The mode is a
    // tooltip on the search field; the counts live in the summary card above.
    const _q = $("memQuery");
    if (_q) _q.title = d.vector_index ? "semantic index active — keyword first, vector fallback"
      : "keyword only (semantic index inactive)";
    if (q) {
      let rs = d.results || [];
      let mode = "keyword";
      let note = "";
      if (!rs.length) {
        st.textContent = "· 0 keyword · trying semantic…";
        try {
          const s = await api("GET", "/api/memory?query=" + encodeURIComponent(q) +
            "&limit=20&semantic=1");
          rs = s.results || [];
          mode = "semantic";
        } catch (e) { note = " · semantic unavailable (" + String(e) + ")"; }
      }
      st.textContent = "· " + rs.length + " match · " + mode + note;
      box.innerHTML = rs.length ? "" :
        '<div class="remaining">no match in either mode — keyword is a literal substring/AND-of-words, ' +
        "semantic falls back to the local vector index when that is active</div>";
      rs.forEach(r => {
        const row = document.createElement("div"); row.style.marginBottom = "6px";
        row.innerHTML = '<span class="remaining">' + (r.score != null ? Number(r.score).toFixed(2) + " · " : "") + "</span>" + esc(r.content || "") +
          ' <button class="ghost" data-mid="' + esc(r.mid || "") + '" title="forget (permanent delete)">✕</button>';
        const b = row.querySelector("button[data-mid]");
        if (b) b.onclick = () => memoryForget(b.dataset.mid);
        box.appendChild(row);
      });
    } else {
      st.textContent = "";
      box.innerHTML = "";
      memKindsInit(Object.keys(d.kinds || {}));
    }
  } catch (e) { box.textContent = "error: " + e; }
}
function memKindsInit(kinds) {
  const sel = $("memKind"); if (!sel || sel.options.length) return;
  const list = (kinds && kinds.length) ? kinds : ["memory.store"];
  sel.innerHTML = list.map(k => '<option value="' + esc(k) + '">' + esc(k) + "</option>").join("");
  if (list.indexOf("memory.store") >= 0) sel.value = "memory.store";
}
async function memoryAdd() {
  const content = ($("memContent").value || "").trim();
  const msg = $("memResult");
  if (!content) { msg.textContent = "content required"; return; }
  try {
    const r = await api("POST", "/api/memory", { kind: $("memKind").value, content: content });
    if (r && r.error) { msg.textContent = "error: " + r.error; return; }
    $("memContent").value = ""; msg.textContent = "";
    // 6142e7117962: a status line that stayed forever ("purged 1") read as state, not as
    // the answer to one click — these are toasts now.
    if (typeof toast === "function") toast("memory saved", "ok");
    $("memQuery").value = ""; loadMemories();
  } catch (e) { msg.textContent = "error: " + e; }
}

/* JAG-317: a REAL delete (physical) vs. the soft invalidate tombstone. */
async function memoryForget(mid) {
  const msg = $("memResult");
  if (!mid) return;
  if (!await confirmDelete("permanently delete this memory?")) return;
  try {
    const r = await api("DELETE", "/api/memory?target=" + encodeURIComponent(mid));
    if (r && r.ok) {
      if (typeof toast === "function") toast("memory deleted (" + (r.removed || 0) + ")", "ok");
    } else if (msg) msg.textContent = "error: " + (r && r.error);
    loadMemories();
  } catch (e) { if (msg) msg.textContent = "error: " + e; }
}
async function memoryPurge() {
  const msg = $("memResult");
  if (!await confirmDelete("purge all invalidated/expired memories?")) return;
  try {
    const r = await api("POST", "/api/memory", { action: "purge" });
    if (typeof toast === "function") toast("purged " + ((r && r.removed) || 0), "ok");
    if (msg) msg.textContent = "";
    loadMemories();
  } catch (e) { if (msg) msg.textContent = "error: " + e; }
}

/* ---- v0.8 command palette (Cmd/Ctrl+K) ---- */
let _palDyn = [];   // JAG-157: sessions/skills/mcp, refreshed on open (best effort)
let _palList = [];
let _palHi = 0;

function paletteItems() {
  const items = [
    { label: "\uFF0B New session", run: () => newSession() },
    { label: 'Clear session', run: () => clearSession() },
    { label: "\u21BB Compact context", run: () => compactNow() },
    // 2026-11-01: no ⚙ on the palette rows — U+2699 renders as a colour emoji on
    // Android, the same defect the topbar button was rebuilt to remove.
    { label: "Open settings", run: () => openSettings() },
  ];
  SETTINGS_CATS.forEach(([k, label]) => items.push({ label: "Settings \u25B8 " + label, run: () => openSettings(k) }));
  [["approvals", "Approvals"], ["context", "Context"], ["plan", "Plan"], ["rules", "Role"], ["files", "Workspace"], ["git", "Source Control"], ["codebase", "Codebase"], ["terminal", "Terminal"], ["feed", "Feed"]]
    .forEach(([k, label]) => items.push({ label: "\u25B8 Inspector \u00A7 " + label, run: () => focusInsp(k) }));
  return items;
}

// M3: module exports
export { _termCursor, _termTimer, _termHist, _termHistIdx, _termKey, _termTickN, _termSel, termTabs, termSelect, _termLine, termClear, termReset, termClose, _termRows, _termTabKey, termNew, termSend, termKey, _termTick, _termStart, loadMemories, memKindsInit, memoryAdd, memoryForget, memoryPurge, _palDyn, _palList, _palHi, paletteItems, _setPalDyn, _setPalHi, _setPalList};

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setPalDyn(v) { _palDyn = v; return v; }
function _setPalHi(v) { _palHi = v; return v; }
function _setPalList(v) { _palList = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { loadMemories, memoryAdd, memoryPurge, termClear, termNew, termReset, termSend });
