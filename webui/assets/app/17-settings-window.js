/* JAG-150: movable settings window (non-blocking). */

// M3: cross-module imports
import { $, TOKEN, sessionId } from './01-core.js';
import { firstRunSetup, who } from './03-pwa.js';
import { toast } from './06-composer.js';
import { voiceHelp } from './07-voice.js';
import { _applyUserCommands, api, send } from './08-slash-send.js';
import { loadSessions } from './09-sessions.js';
import { loadRulesPanel } from './11-context-costs.js';
import { _lastCfgSaveAt, gateEnroll, loadConfigFiles, loadSettingsForms } from './12-settings.js';
import { _compactRef, _modelsCache, currentModel, loadHarnessCycle, loadImprovement, _setCompactRef} from './14-models-approvals.js';
import { confirmDelete, initLlmTestBtns, json_pre, loadBestofn, loadBudget, loadDifficulty, loadGoalVerify, loadHooksLive, loadKeys, loadMcpClients, loadProviders, loadReasoning, loadRules, loadRuntime, loadSelfevolve, loadSkills, loadTurnVerify, loadVerifier, renderMcpCatalog, renderPermissions, renderSelf, renderTools, uiConfirm } from './16-tools-panels.js';
import { emCosts, emRefresh, esc, kbLoadNotebooks, kbLoadSessions, kbLoadSources, kbResearchMode, kbStatus, loadRerankModel, researchModelLs } from './19-knowledge-docs.js';
import { _attr } from './20-git.js';
import { loadMemories } from './22-terminal-memory.js';
import { _dpGeoSave, _dpZoom, _growField, _zoom, showMarket } from './23-layout-boot.js';

/* JAG-505: keep the operator's Settings order; Hooks is a dedicated panel directly
   before Harness, and the Knowledge panel remains near the end. */
const SETTINGS_CATS = [
  // 6142e7117962: Diagnostics sits FIRST (operator: "diagnostics mettilo on top") — it is
  // the panel that tells you whether anything below can work at all.
  // 2026-12-13 (operator): Data & Backup right behind it — the data insurance
  // is the second thing to check, ahead of models and tools.
  ["diagnostics", "Diagnostics"], ["data", "Data & Backup"], ["appearance", "Appearance"], ["keys", "Keys"], ["models", "Models"],
  ["subagents", "Subagents"], ["orchestrate", "Swarm & blackboard"], ["tools", "Tools & approvals"],
  ["permissions", "Permissions"], ["sandbox", "Sandbox"],
  ["mcp", "MCP"],
  ["connectors", "Connectors"], ["channels", "Channels"], ["commands", "Commands"],
  ["skills", "Skills"], ["rules", "Rules"], ["knowledge", "Knowledge"],
  ["compaction", "Compaction"],
  ["improvement", "Improvements"],
  ["hooks", "Hooks"],
  // 2026-11-06: an inlet is the other half of Hooks — an outside EVENT vs a
  // deterministic command. Next to it so the two are never confused.
  ["webhooks", "Webhooks"],
  ["harness", "Harness"], ["config", "Config files"],
  ["market", "Marketplace"],
  ["info", "\u24D8 Info"],
];
/* JAG-352: theme + text-weight. Persisted per device; theme is applied pre-paint
   by the inline boot script above, these helpers just re-render and save. */
const THEMES = [
  { id: "indigo", name: "Graphite", desc: "Neutral graphite + copper — the house style",
    sw: "linear-gradient(120deg,#0b0d11,#171b23 58%,#cf8a4a)", t: "#e7e9ee", a: "#cf8a4a" },
  { id: "dark", name: "Dark", desc: "Neutral graphite, low glare",
    sw: "linear-gradient(120deg,#0c0d10,#181b21 58%,#b8c4d6)", t: "#e9eaee", a: "#b8c4d6" },
  { id: "midnight", name: "Midnight", desc: "Deep blue-black — night eye-saver",
    sw: "linear-gradient(120deg,#081019,#111e2d 58%,#7fa6cc)", t: "#dbe3ec", a: "#7fa6cc" },
  { id: "forest", name: "Forest", desc: "Deep muted green — calm focus",
    sw: "linear-gradient(120deg,#141d18,#0d1310 58%,#7fb694)", t: "#dde8e0", a: "#7fb694" },
  { id: "sand", name: "Sand", desc: "Deep warm dune sand — soft daylight focus",
    sw: "linear-gradient(120deg,#d8c8a6,#c9b68f 58%,#7a4e22)", t: "#2f2b23", a: "#7a4e22" },
  { id: "sepia", name: "Sepia", desc: "Dark warm amber — night reading",
    sw: "linear-gradient(120deg,#2a2218,#16120c 58%,#c89a63)", t: "#e9dcc6", a: "#c89a63" },
  { id: "celestial", name: "Celestial", desc: "Deep pastel sky blue — calm daylight",
    sw: "linear-gradient(120deg,#cfdcee,#bccfe6 58%,#2c587f)", t: "#1f2c3d", a: "#2c587f" },
  { id: "sakura", name: "Sakura", desc: "Deep pastel cherry blossom — warm daylight",
    sw: "linear-gradient(120deg,#eccfd8,#dfbcca 58%,#87425f)", t: "#38272c", a: "#87425f" },
  { id: "haze", name: "Haze", desc: "Muted lavender-grey — night eye-saver",
    sw: "linear-gradient(120deg,#262d38,#1a1f27 58%,#a9b6cd)", t: "#d6dee8", a: "#a9b6cd" },
  { id: "kinpaku", name: "Kinpaku", desc: "Impeccable paper, gold line, patina signals",
    sw: "linear-gradient(120deg,#f7f3ea,#efe9db 58%,#8a6d2b)", t: "#2b2620", a: "#8a6d2b" },
  { id: "instrument", name: "Instrument", desc: "Dark device surface — gold signals",
    sw: "linear-gradient(120deg,#28282e,#1b1b1e 58%,#d4af5a)", t: "#ece9e2", a: "#d4af5a" },
  { id: "verdigris", name: "Verdigris", desc: "Deep patina green — night calm",
    sw: "linear-gradient(120deg,#1b2823,#0f1714 58%,#7fb8a8)", t: "#d9e8e1", a: "#7fb8a8" },
];
function renderThemeGrid() {
  const g = $("themeGrid"); if (!g) return;
  const cur = document.documentElement.dataset.theme || "indigo";
  g.innerHTML = THEMES.map(t =>
    '<button type="button" class="themecard' + (t.id === cur ? " active" : "") +
    '" onclick="applyTheme(\'' + t.id + '\')" aria-pressed="' + (t.id === cur) + '">' +
    // JAG-364: a theme is not only its background — the swatch previews the TEXT
    // colour (Aa) and the accent too, so you can see what the reading will look like.
    '<span class="sw" style="background:' + t.sw + '"><b class="tv" style="color:' + t.t +
    '">Aa</b><i class="ta" style="background:' + t.a + '"></i></span>' +
    '<span class="nm">' + t.name + '</span><span class="ds">' + t.desc + '</span></button>').join("");
}
function applyTheme(id) {
  document.documentElement.dataset.theme = id;
  localStorage.setItem("sf_theme", id);
  try { const f = document.getElementById("controlFrame"); if (f && f.contentDocument) f.contentDocument.documentElement.dataset.theme = id; } catch (_) {}
  renderThemeGrid();
}
function applyBold(on) {
  document.documentElement.classList.toggle("bold-text", !!on);
  localStorage.setItem("sf_bold", on ? "1" : "0");
  const c = $("boldText"); if (c) c.checked = !!on;
}
let _diagLoadSeq = 0, _diagRefreshTimer = null;
// How many times a still-computing diagnostics report is auto-retried. Capped so
// a server that never finishes cannot become a permanent poll loop.
let _diagComputingTries = 0;
function scheduleDiagnosticsRefresh() {
  clearTimeout(_diagRefreshTimer);
  _diagRefreshTimer = setTimeout(loadDiagnostics, 180);
}
/* 2027-01-01 (operator, mobile top bar): the diagnostics badge is an ICON — a warning
   triangle with the COUNT as its only text, coloured red (error) / yellow (warning).
   One builder, so the badge can never drift from the count it prints. */
function _diagBadgeIcon(n) {
  const num = Number(n) || 0;
  return '<svg class="dbg-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor"'
    + ' stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<path d="M10.3 3.9 1.9 18.4a2 2 0 0 0 1.7 3h16.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/>'
    + '<path d="M12 9.2v4.4"/><path d="M12 17.1h.01"/></svg>'
    + '<span class="dbg-n">' + (num > 99 ? "99+" : String(num)) + "</span>";
}
/* 2027-01-01: how long an issue has been standing, in the shortest honest form.
   Used by the diagnostics card's `Since:` line — "2d 4h" reads at a glance where
   "178320 s" does not. */
function _ageLabel(secs) {
  const s = Math.max(0, Number(secs) || 0);
  if (s < 60) return Math.round(s) + "s";
  if (s < 3600) return Math.floor(s / 60) + "m";
  if (s < 86400) return Math.floor(s / 3600) + "h " + Math.floor((s % 3600) / 60) + "m";
  return Math.floor(s / 86400) + "d " + Math.floor((s % 86400) / 3600) + "h";
}
function renderDiagnostics(report) {
  // A FIRST-ever report is still being computed (`diagnostics.collect_bounded`
  // returns `computing: true`): that is transient, never a fault. Show it
  // neutrally instead of letting the strict validator in `loadDiagnostics`
  // relabel a correct answer as "Diagnostics report is invalid".
  if (report && report.computing === true) {
    const cbadge = $("settingsDiagBadge");
    if (cbadge) { cbadge.hidden = true; cbadge.textContent = ""; }
    const csum = $("diagSummary"), cbox = $("diagIssues");
    if (!csum || !cbox) return;
    csum.textContent = "computing…";
    cbox.replaceChildren();
    const note = document.createElement("div");
    note.className = "card remaining";
    note.textContent = "Diagnostics is still computing — the first report lands "
      + "within seconds and this panel refreshes automatically.";
    cbox.appendChild(note);
    return;
  }
  const issues = Array.isArray(report && report.issues)
    ? report.issues.filter(issue => issue && typeof issue === "object") : [];
  const counts = (report && report.summary) || {};
  const errors = Number(counts.errors) || 0;
  const warnings = Number(counts.warnings) || 0;
  const info = Number(counts.info) || 0;
  const countLabel = (count, word) => count + " " + word + (count === 1 ? "" : "s");
  // 2027-01-01 (mandate D, operator live): the badge read "2 issues" while the
  // panel below listed ONE. The count came from `summary.actionable`, a SUM of
  // severity counters that can drift from the list the panel renders. ONE truth:
  // the badge counts the ENTRIES of the same payload's `issues` list, so the badge
  // and the panel can never disagree again.
  const issueCount = issues.length;
  const badge = $("settingsDiagBadge");
  if (badge) {
    badge.hidden = issueCount <= 0;
    // 2027-01-01 (operator: *"Issue occupa troppo spazio nella top bar. Va fatto a icona
    // e ristretto spazio tra icone per farlo entrare in mobile senza scroll. Sara il
    // numero delle issue che appare e il colore giallo rosso del numero"*): the pill
    // carried the WORD ("1 issue" ~40px of a 390px bar); now it is an ICON with the
    // COUNT inside it, and the NUMBER's colour (yellow = warning, red = error) carries
    // the severity. The tooltip still spells out the count and names the issue, so
    // nothing the pill said is lost — it is no longer printed as a word.
    badge.innerHTML = _diagBadgeIcon(issueCount);
    badge.className = "ghost diag-badge" + (errors ? " error" : " warning");
    badge.setAttribute("aria-label", countLabel(issueCount, "issue")
      + (errors ? " (error)" : ""));
    // 2027-01-01 (operator: the badge was a mute count): the tooltip must NAME the
    // first issue, say SINCE WHEN it has been standing and WHO is acting on it —
    // the self-heal's own verdict rides on the issue (`remediation`).
    const _first = issues[0];
    let _why = "";
    if (_first) {
      _why = " — " + (_first.title || _first.code || "issue");
      if (_first.since) _why += ", since " + new Date(_first.since).toLocaleString();
      const _r = _first.remediation;
      if (_r && typeof _r === "object") {
        _why += " [" + (_r.auto ? "self-heal" : "needs you")
          + (Number(_r.attempts) ? ", " + _r.attempts + " attempt(s)" : "")
          + (_r.auto_reason ? ": " + _r.auto_reason : "") + "]";
      }
    }
    badge.title = countLabel(errors, "error") + " · " + countLabel(warnings, "warning")
      + _why + " — open Settings diagnostics";
  }
  const summary = $("diagSummary"), box = $("diagIssues");
  if (!summary || !box) return;
  summary.textContent = countLabel(errors, "error") + " · "
    + countLabel(warnings, "warning") + " · " + info + " info";
  box.replaceChildren();
  if (!issues.length) {
    const empty = document.createElement("div");
    if (report && report.ok === false) {
      empty.className = "card remaining";
      empty.textContent = "Diagnostics could not complete. Check the Longrun connection and retry.";
    } else {
      // JAG-505: "0 errors · 0 warnings" alone reads as if nothing ran. State the
      // verdict explicitly, in green, so a healthy run is unmistakable.
      const checks = Number(counts.checked || counts.checks || 0);
      summary.innerHTML = '<span class="diag-ok">✓ All checks passed</span> — '
        + (checks ? (checks + " checked · ") : "")
        + countLabel(errors, "error") + " · " + countLabel(warnings, "warning");
      empty.className = "card diag-ok";
      empty.innerHTML = '<b>Healthy.</b> Every local settings check passed. '
        + "Provider credentials and remote model IDs are only tested on a real model request.";
    }
    box.appendChild(empty);
    return;
  }
  const labels = { keys: "Open Keys", models: "Open Models",
    config: "Open Config files", rules: "Open Rules" };
  // 2026-12-10 (operator: separate bugs from warnings): the backend already returns
  // errors first, but the panel must not depend on that — sort here (stable) and
  // print one subhead per non-empty severity so errors and warnings never mix.
  const rank = { error: 0, warning: 1, info: 2 };
  const ordered = issues.map((issue, i) => [issue, i]).sort((a, b) =>
    (rank[a[0].severity] ?? 1) - (rank[b[0].severity] ?? 1) || a[1] - b[1]
  ).map(([issue]) => issue);
  let lastGroup = "";
  ordered.forEach(issue => {
    const severity = ["error", "warning", "info"].includes(issue.severity)
      ? issue.severity : "warning";
    if (severity !== lastGroup) {
      lastGroup = severity;
      const sub = document.createElement("div");
      sub.className = "remaining u-mt8 diag-group";
      sub.textContent = severity === "error" ? "Errors — fix first"
        : severity === "warning" ? "Warnings" : "Info";
      box.appendChild(sub);
    }
    const card = document.createElement("article");
    card.className = "card diag-issue " + severity;
    const head = document.createElement("div");
    head.className = "diag-issue-head";
    const title = document.createElement("div");
    title.className = "diag-issue-title";
    title.textContent = issue.title || "Settings issue";
    const level = document.createElement("span");
    level.className = "diag-severity";
    level.textContent = severity;
    head.append(title, level);
    const message = document.createElement("div");
    message.className = "remaining u-mt6";
    message.textContent = issue.message || "Review this setting.";
    const source = document.createElement("div");
    source.className = "remaining u-mt4";
    source.textContent = issue.source || "Settings";
    card.append(head, message, source);
    // JAG-2.5: ISOLATION — name the exact file + control so two invalid values can
    // never read as one repeated message, and let the button open the OWNING panel.
    if (issue.file || issue.field) {
      const where = document.createElement("div");
      where.className = "remaining u-mt4";
      // 2026-12-10: a service-freshness file is REPO-relative (src/…, webui/…),
      // not a config file — prefixing "config/" printed "File: config/tools.py".
      const _svc = String(issue.source || "").startsWith("service:");
      where.textContent = (issue.file ? "File: " + (_svc ? "" : "config/") + issue.file : "")
        + (issue.field ? (issue.file ? " · " : "") + "Field: " + issue.field : "");
      card.appendChild(where);
    }
    if (issue.model) {
      const model = document.createElement("div");
      model.className = "remaining u-mt4";
      model.textContent = "Model: " + issue.model;
      card.appendChild(model);
    }
    if (issue.occurred_at) {
      const time = document.createElement("div");
      time.className = "remaining u-mt4";
      time.textContent = "Observed: " + new Date(issue.occurred_at * 1000).toLocaleString();
      card.appendChild(time);
    }
    // 2027-01-01 (operator: a mute "1 issue" badge): every card must answer WHEN
    // this has been standing and WHO is acting on it. `since`/`age_secs` and
    // `remediation` come from the backend and are optional — an absent one prints
    // nothing rather than an invented value.
    const _since = issue.since
      || (issue.occurred_at ? new Date(issue.occurred_at * 1000).toISOString().slice(0, 19) : "");
    if (_since) {
      const sin = document.createElement("div");
      sin.className = "remaining u-mt4";
      const _age = Number(issue.age_secs);
      sin.textContent = "Since: " + new Date(_since).toLocaleString()
        + (Number.isFinite(_age) ? " (" + _ageLabel(_age) + ")" : "");
      card.appendChild(sin);
    }
    const _rem = issue.remediation;
    if (_rem && typeof _rem === "object") {
      const r = document.createElement("div");
      r.className = "remaining u-mt4";
      r.textContent = "Handling: " + (_rem.auto ? "self-heal" : "needs you")
        + (Number(_rem.attempts) ? " · " + _rem.attempts + "/"
           + (Number(_rem.max_attempts) || "?") + " attempt(s)" : "")
        + (_rem.auto_reason ? " — " + _rem.auto_reason : "")
        + (_rem.next_at && _rem.next_at * 1000 > Date.now()
           ? " · next at " + new Date(_rem.next_at * 1000).toLocaleTimeString() : "");
      card.appendChild(r);
    }
    const panelCat = issue.panel && SETTINGS_CATS.some(([k]) => k === issue.panel)
      ? issue.panel : null;
    if (panelCat && panelCat !== "diagnostics") {
      const action = document.createElement("button");
      action.className = "ghost u-mt8";
      action.textContent = "Open " + panelLabel(panelCat);
      action.addEventListener("click", () => openSettings(panelCat));
      card.appendChild(action);
    } else if (panelCat === "diagnostics") {
      // 2026-12-10 (operator: "open diagnostic do nothing"): this card lives ON the
      // Diagnostics panel, so "Open Diagnostics" re-opened the same panel — a dead
      // button. The fix for a stale build is a restart, so offer THAT instead.
      const action = document.createElement("button");
      action.className = "ghost u-mt8";
      action.textContent = "Copy restart command";
      action.title = "copy `systemctl --user restart longrun`, then reload the page";
      action.addEventListener("click", () => {
        const cmd = "systemctl --user restart longrun";
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(cmd).then(
            () => toast("restart command copied — run it, then reload the page"),
            () => toast(cmd));
        } else { toast(cmd); }
      });
      card.appendChild(action);
    } else if (labels[issue.action]) {
      const action = document.createElement("button");
      action.className = "ghost u-mt8";
      action.textContent = labels[issue.action];
      action.addEventListener("click", () => openSettings(issue.action));
      card.appendChild(action);
    }
    box.appendChild(card);
  });
}
async function loadDiagnostics() {
  const seq = ++_diagLoadSeq;
  const params = new URLSearchParams();
  if (sessionId) params.set("session", sessionId);
  const selected = currentModel();
  if (selected) params.set("model", selected);
  const query = params.toString();
  try {
    const report = await api("GET", "/api/diagnostics" + (query ? "?" + query : ""));
    if (seq !== _diagLoadSeq) return;
    if (report && report.error) {
      const unauthorized = /401|unauthorized/i.test(String(report.error));
      renderDiagnostics({
        ok: false, summary: { errors: 1, warnings: 0, info: 0, actionable: 1 },
        issues: [{
          code: unauthorized ? "auth.browser_unauthorized" : "diagnostics.unavailable",
          severity: "error",
          title: unauthorized ? "Browser is not authenticated" : "Diagnostics unavailable",
          message: unauthorized
            ? "Longrun rejected this browser token. Set the active server token in Settings → Keys."
            : "Longrun could not load diagnostics. Check the server connection and retry.",
          source: "Longrun", action: unauthorized ? "keys" : null,
        }],
      });
      return;
    }
    if (report && report.computing === true) {
      // The first-ever report is still being computed. This is a real, transient
      // server state (`diagnostics.collect_bounded`), NOT an invalid report:
      // render it neutrally and retry a few times so the panel heals itself
      // without the operator pressing "run checks". Capped: a server that never
      // finishes must not become a permanent poll loop.
      renderDiagnostics(report);
      if (_diagComputingTries < 6) {
        _diagComputingTries += 1;
        clearTimeout(_diagRefreshTimer);
        _diagRefreshTimer = setTimeout(loadDiagnostics, 1500);
      }
      return;
    }
    _diagComputingTries = 0;
    if (!report || report.ok !== true || !Array.isArray(report.issues)
        || !report.summary || typeof report.summary !== "object") {
      renderDiagnostics({
        ok: false, summary: { errors: 0, warnings: 1, info: 0, actionable: 1 },
        issues: [{
          code: "diagnostics.invalid_response",
          severity: "warning",
          title: "Diagnostics report is invalid",
          message: "Longrun returned an incomplete report. Check the server and retry.",
          source: "Longrun", action: "config",
        }],
      });
      return;
    }
    renderDiagnostics(report);
  } catch (e) {
    if (seq !== _diagLoadSeq) return;
    renderDiagnostics({
      ok: false, summary: { errors: 0, warnings: 1, info: 0, actionable: 1 },
      issues: [{
        code: "diagnostics.unavailable",
        severity: "warning",
        title: "Diagnostics unavailable",
        message: "Longrun could not load diagnostics. Check the server connection and retry.",
        source: "Longrun", action: "config",
      }],
    });
  }
}
/* 2026-11-06 — HEALTH: one live report (`GET /api/health`) above the settings checks.
   Every row is a REAL component with its own counter; nothing here is a mirror. */
const HEALTH_TONE = { ok: "var(--ok)", warn: "var(--warn)", error: "var(--err)", unknown: "var(--dim)" };
function _healthDot(status) {
  return '<span class="dot" style="display:inline-block;width:8px;height:8px;border-radius:50%;'
    + 'vertical-align:middle;margin-right:5px;background:' + (HEALTH_TONE[status] || "var(--dim)") + '"></span>';
}
async function runHealthChecks() {
  await Promise.all([loadHealth(), loadDiagnostics()]);
}
async function loadHealth() {
  const box = $("healthCard");
  if (!box) return;
  box.innerHTML = '<div class="remaining">checking components…</div>';
  try {
    renderHealth(box, await api("GET", "/api/health"));
  } catch (e) {
    // A raw `AbortError: signal is aborted without reason` is a JavaScript token,
    // not an explanation. The page abandons every request after 20 s; say that in
    // plain words so a busy server reads as "retry", not as a broken harness.
    const timedOut = /abort/i.test(String((e && e.name) || "") + " " + String(e));
    box.innerHTML = '<div class="remaining">' + (timedOut
      ? "health check timed out — the server was still busy; retry in a moment"
      : "health unavailable: " + esc(String(e))) + "</div>";
  }
}
function renderHealth(box, h) {
  if (!h || typeof h !== "object") {
    box.innerHTML = '<div class="remaining">health returned no report</div>';
    return;
  }
  const status = String(h.status || "unknown");
  const sum = h.summary || {};
  const parts = Array.isArray(h.parts) ? h.parts : [];
  const probes = Array.isArray(h.probes) ? h.probes : [];
  const partRows = parts.length ? parts.map(p => {
    const fails = Number(p.failures) || 0;
    return '<div class="remaining">' + _healthDot(p.status) + esc(String(p.part || "")) +
      " · " + esc(String(p.status || "unknown")) +
      (fails ? " · " + fails + " failure(s) in a row" : "") +
      (p.last_error ? " · " + esc(String(p.last_error).slice(0, 140)) : "") + "</div>";
  }).join("") : '<div class="remaining">no component has reported yet</div>';
  const probeRows = probes.map(p =>
    '<div class="remaining">' + _healthDot(p.ok ? "ok" : (p.severity === "error" ? "error" : "warn")) +
    esc(String(p.name || "")) + " · " + esc(String(p.detail || "")) +
    " · " + (Number(p.ms) || 0) + " ms</div>").join("");
  const llm = (h.llm && typeof h.llm === "object") ? h.llm : null;
  // The pill is the OVERALL status (components + live probes + settings checks), so
  // the counters beside it must count the same three sources — they used to show
  // "0 error" next to a red ERROR because only the in-memory parts were counted.
  const probeErr = probes.filter(p => !p.ok && p.severity === "error").length;
  const probeWarn = probes.filter(p => !p.ok && p.severity !== "error").length;
  const setSum = (h.settings && h.settings.summary) || {};
  const errCount = (Number(sum.error) || 0) + probeErr + (Number(setSum.errors) || 0);
  const warnCount = (Number(sum.warn) || 0) + probeWarn + (Number(setSum.warnings) || 0);
  // 2026-12-14: the counters fold in the settings checks (see the comment above), but
  // the card only listed components and probes — so "1 warn" sat next to an all-green
  // card and the operator could not see WHICH source warned. List those findings here.
  const setIssues = Array.isArray(h.settings && h.settings.issues) ? h.settings.issues : [];
  const setRows = setIssues.map(it => {
    const sev = String((it && it.severity) || "warning");
    const dot = sev === "error" ? "error" : sev === "warning" ? "warn" : "unknown";
    return '<div class="remaining">' + _healthDot(dot) +
      esc(String((it && it.title) || (it && it.message) || "Settings issue")) +
      (it && it.source ? " · " + esc(String(it.source)) : "") + "</div>";
  }).join("");
  box.innerHTML =
    '<div class="u-df u-aic u-g8 u-fww"><b>' + _healthDot(status) + esc(status.toUpperCase()) + "</b>" +
    '<span class="remaining u-f1" title="components + live probes + settings checks">' + errCount + " error · " +
    warnCount + " warn · " + (Number(sum.unknown) || 0) + " unknown · " +
    (Number(h.uptime_secs) || 0) + " s uptime</span>" +
    '<button class="ghost" data-call="runHealthChecks" title="rerun the live report">↻</button></div>' +
    '<div class="u-mt8" style="font-size:11px">' + partRows + "</div>" +
    (probeRows ? '<div class="u-mt8" style="font-size:11px">' + probeRows + "</div>" : "") +
    (setRows ? '<div class="u-mt8" style="font-size:11px">' +
      '<div class="remaining">settings checks</div>' + setRows + "</div>" : "") +
    (llm ? '<div class="remaining u-mt6">model path: ' + esc(String(llm.status || "unknown")) +
      (llm.llm_latency_ms ? " · " + llm.llm_latency_ms + " ms" : "") + "</div>" : "") +
    '<div class="remaining u-mt6" title="GET /api/health?probe=0 for a cheap read; ?llm=0 to skip the completion">' +
    "host + settings detail: GET /api/health · " + (Number(h.check_seconds) || 0) + " s</div>";
}

/* 2026-11-06 — WEBHOOK inlets. An external event becomes ONE job for ONE agent.
   The secret is shown once (create/rotate); afterwards only its last 4 chars. */
let _whCache = {};
function _whArgs(id) { return "[" + JSON.stringify(String(id || "")) + "]"; }
async function loadWebhooks() {
  const box = $("whLive");
  if (!box) return;
  box.innerHTML = '<div class="remaining">loading…</div>';
  try {
    const d = await api("GET", "/api/webhooks");
    const hooks = (d && d.hooks) || [];
    _whCache = {};
    hooks.forEach(h => { _whCache[h.id] = h; });
    const lim = (d && d.limits) || {};
    const rows = hooks.map(h =>
      '<div class="u-df u-aic u-g8 u-fww u-mt6" style="font-size:12px">' +
      _healthDot(h.enabled ? "ok" : "unknown") + "<b>" + esc(h.id) + "</b>" +
      '<span class="remaining">' + esc(h.agent || "—") + " · " + esc(h.mode) + " · " +
      (h.enabled ? "enabled" : "paused") + " · received " + (Number(h.received) || 0) +
      (h.mode === "triage" ? " · triaged " + (Number(h.triaged) || 0)
                           : " · jobs " + (Number(h.accepted) || 0)) +
      (h.last_status ? " · last " + esc(h.last_status) : "") + "</span>" +
      '<span class="u-f1"></span>' +
      '<button class="ghost" data-call="webhookEdit" data-args=\'' + _whArgs(h.id) + '\' title="load this inlet into the form">edit</button>' +
      '<button class="ghost" data-call="webhookToggle" data-args=\'' + _whArgs(h.id) + '\' title="pause or enable this inlet">' + (h.enabled ? "pause" : "enable") + "</button>" +
      '<button class="ghost" data-call="webhookRotate" data-args=\'' + _whArgs(h.id) + '\' title="generate a new secret; the old one stops working">rotate</button>' +
      '<button class="ghost" data-call="webhookDeliveries" data-args=\'' + _whArgs(h.id) + '\' title="last deliveries">log</button>' +
      '<button class="ghost" data-call="webhookDelete" data-args=\'' + _whArgs(h.id) + '\' title="delete this inlet">✕</button>' +
      "</div>").join("");
    box.innerHTML =
      '<div class="u-df u-aic u-g8 u-fww"><b>' + hooks.length + " inlet(s)</b>" +
      '<span class="remaining u-f1">' + (Number(lim.max_body_kb) || "?") + " KB body · " +
      (Number(lim.max_per_minute) || "?") + "/min · dedupe " +
      (Number(lim.dedupe_window_secs) || "?") + " s</span>" +
      '<button class="ghost" data-call="loadWebhooks" title="re-read the inlets">↻</button></div>' +
      (rows || '<div class="remaining u-mt6">no inlet yet — an external event cannot start work until one exists</div>');
  } catch (e) {
    box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>";
  }
}
function webhookEdit(id) {
  const h = _whCache[id];
  if (!h) return;
  if ($("whId")) $("whId").value = h.id || "";
  if ($("whAgent")) $("whAgent").value = h.agent || "";
  if ($("whGoal")) $("whGoal").value = h.aim || h.goal || "";
  if ($("whMode")) $("whMode").value = h.mode || "run";
  if ($("whField")) $("whField").value = h.event_field || "event";
  if ($("whMatch")) $("whMatch").value = (h.match_any || []).join(", ");
  if ($("whSecret")) $("whSecret").innerHTML = h.secret_set
    ? '<div class="remaining">secret ends with …' + esc(h.secret_tail || "") +
      " — rotate to see a new one</div>" : "";
  who("ai", "✓ inlet " + id + " loaded into the form");
}
async function saveWebhook() {
  const body = {
    id: (($("whId") || {}).value || "").trim().toLowerCase(),
    agent: (($("whAgent") || {}).value || "").trim(),
    aim: (($("whGoal") || {}).value || "").trim(),
    mode: (($("whMode") || {}).value || "run"),
    event_field: (($("whField") || {}).value || "event").trim(),
    match_any: (($("whMatch") || {}).value || "").split(",").map(s => s.trim()).filter(Boolean),
  };
  const needAim = body.mode !== "triage";
  if (!body.id || !body.agent || (needAim && !body.aim)) {
    // 2026-01-01: UI feedback, not an operator prompt — its success twin below uses
    // `who("ai", …)`, so the refusal must not pose as a user turn (nor as unattributed).
    who("ai", "⚠ id and agent are required" + (needAim ? ", and aim" : ""));
    return;
  }
  const res = await api("POST", "/api/webhooks", body);
  if (!res || res.ok !== true) {
    who("ai", "⚠ save refused: " + String((res && res.error) || "unknown error"));
    return;
  }
  if (res.secret) {
    _showWebhookSecret(res);
  } else {
    who("ai", "✓ inlet saved");
  }
  loadWebhooks();
}
function _showWebhookSecret(res) {
  const box = $("whSecret");
  if (!box) return;
  const url = location.origin + (res.url || ("/api/webhook/" + (res.hook || {}).id));
  box.innerHTML =
    '<div class="remaining">Copy these NOW — the secret is not shown again.</div>' +
    '<div class="u-mt4" style="font-family:ui-monospace,monospace;font-size:11px;word-break:break-all">' +
    esc(url) + "</div>" +
    '<div class="u-mt4" style="font-family:ui-monospace,monospace;font-size:11px;word-break:break-all">' +
    esc(res.secret) + "</div>" +
    '<button class="ghost u-mt6" data-call="copyWebhookSecret" data-args=\'' + _whArgs(res.secret) +
    '\' title="copy the secret">copy secret</button>';
}
function copyWebhookSecret(secret) {
  try {
    navigator.clipboard.writeText(String(secret || ""));
    who("ai", "✓ secret copied");
  } catch (e) {
    who("ai", "⚠ copy failed — select the text and copy it");
  }
}
async function webhookToggle(id) {
  const h = _whCache[id];
  if (!h) return;
  const res = await api("POST", "/api/webhooks", {
    id: h.id, agent: h.agent, aim: (h.aim || h.goal), mode: h.mode,
    event_field: h.event_field, match_any: h.match_any, enabled: !h.enabled,
  });
  if (!res || res.ok !== true) who("ai", "⚠ refused: " + String((res && res.error) || "?"));
  loadWebhooks();
}
async function webhookRotate(id) {
  if (!(await uiConfirm("Rotate the secret of " + id + "?", "The old secret stops working.",
                        { okLabel: "rotate" }))) return;
  const res = await api("POST", "/api/webhooks/" + encodeURIComponent(id) + "/rotate");
  if (res && res.ok === true) _showWebhookSecret(res);
  else who("ai", "⚠ rotate refused: " + String((res && res.error) || "?"));
  loadWebhooks();
}
async function webhookDelete(id) {
  if (!(await uiConfirm("Delete inlet " + id + "?", "Its deliveries go with it.",
                        { okLabel: "delete", danger: true }))) return;
  const res = await api("DELETE", "/api/webhooks/" + encodeURIComponent(id));
  if (res && res.ok === true) who("ai", "✓ inlet deleted");
  else who("ai", "⚠ delete refused: " + String((res && res.error) || "?"));
  loadWebhooks();
}
async function webhookDeliveries(id) {
  const box = $("whDeliveries");
  if (!box) return;
  box.innerHTML = '<div class="remaining">loading deliveries…</div>';
  const d = await api("GET", "/api/webhooks/" + encodeURIComponent(id) + "/deliveries?limit=20");
  if (!d || d.ok !== true) {
    box.innerHTML = '<div class="remaining">error: ' + esc(String((d && d.error) || "unavailable")) + "</div>";
    return;
  }
  const rows = (d.deliveries || []).map(r =>
    '<div class="remaining">' + new Date((r.ts || 0) * 1000).toLocaleString() + " · " +
    esc(r.status || "") + " · " + esc(r.event || "") +
    (r.job ? " · " + esc(r.job) : "") + (r.reason ? " · " + esc(r.reason) : "") + "</div>").join("");
  box.innerHTML = '<div class="card"><b>Deliveries · ' + esc(id) + "</b>" +
    (rows || '<div class="remaining u-mt6">none yet</div>') + "</div>";
}
function settingsWin() { return $("settingsWin"); }
/* 2026-11-15 (operator): this rail door opens Settings ▸ Knowledge; while that panel
   is on screen it keeps the accent like every other rail door. */
function _paintKbSessionBtn() {
  const b = $("kbSessionBtn"); if (!b) return;
  const w = settingsWin();
  const cat = document.querySelector('#swMain .sw-cat[data-cat="knowledge"]');
  const on = !!(w && !w.hidden && cat && !cat.hidden);
  b.classList.toggle("is-current", on);
  if (on) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
}
/* JAG-2.5: the label of a Settings category, from the ONE list that declares them. */
function panelLabel(cat) {
  const hit = SETTINGS_CATS.find(([k]) => k === cat);
  return hit ? hit[1] : String(cat || "");
}
/* Cross-links between the two tabs that are easy to confuse: Subagents CONFIGURES
   the engine, Swarm & blackboard RUNS it. Each panel links to the other so the
   reader never has to guess where a control lives. */
function gotoSubagents() { settingsCategory("subagents"); }
function gotoOrchestrate() { settingsCategory("orchestrate"); }
function settingsCategory(name) {
  // 5b08529d917d: Marketplace is a PAGE, not a panel — the Settings row is a second door
  // to it (Settings is where an operator looks for "where do I get more things").
  if (name === "market") { closeSettings(); showMarket(); return; }
  document.querySelectorAll("#swNav button").forEach(b => b.classList.toggle("active", b.dataset.cat === name));
  const _navSel = $("swNavSel");
  if (_navSel && _navSel.value !== name) _navSel.value = name;
  document.querySelectorAll("#swMain .sw-cat").forEach(c => { c.hidden = c.dataset.cat !== name; });
  localStorage.setItem("sf_settings_cat", name);
  // K-5: no category-level mount — each section's ✨ is mounted by the renderer that
  // owns its field (one control per field, never a second identical button).
  if (name === "mcp") { loadMcpClients(); if (typeof renderMcpCatalog === "function") renderMcpCatalog(); }
  else if (name === "connectors") { loadConnectorsPanel(); }
  else if (name === "channels") { loadChannelsPanel(); }
  else if (name === "commands") { loadCommandsPanel(); }
  else if (name === "skills") { loadSkills(); }
  else if (name === "rules") { loadRules(); }
  else if (name === "harness") {
    loadRuntime(); loadVerifier(); loadBudget(); loadBestofn(); loadGoalVerify(); loadDifficulty(); loadSelfevolve(); loadReasoning();
  }
  else if (name === "hooks") { loadHooksLive(); }
  else if (name === "config") {
    if (typeof loadSettingsForms === "function") loadSettingsForms();
    if (typeof loadConfigFiles === "function") loadConfigFiles();
  }
  // 2026-12-30 (operator: *"the compaction settings are not synced in real-time with
  // the WebUI"*): the Compaction panel had NO branch here, so the one reloader
  // (`settingsSyncFromBackend` → `settingsCategory(cur)`) that follows a BACKEND
  // write of a config file did nothing for it: an agent, the CLI or a hand edit
  // changed the policy and the visible form kept the numbers it was built with
  // until the window was closed and reopened. Same door the Config panel uses.
  else if (name === "compaction") {
    if (typeof loadSettingsForms === "function") loadSettingsForms();
  }
  else if (name === "tools" || name === "sandbox") {
    api("GET", "/api/tools").then(d => renderTools($("configPanel"), d)).catch(e => {
      json_pre($("configPanel"), { error: String(e) });
      json_pre($("sandboxPanel"), { error: String(e) });
    });
  }
  else if (name === "permissions") {
    api("GET", "/api/tools").then(d => renderPermissions($("permsPanel"), d))
      .catch(e => json_pre($("permsPanel"), { error: String(e) }));
  }
  else if (name === "improvement") {
    // 6142e7117962: the memory manager moved into this panel (it is what the loop writes).
    if (typeof loadImprovement === "function") loadImprovement();
    if (typeof loadMemories === "function") loadMemories();
    // H2-7: the cycle section shows real backend state when the panel opens, not
    // only after the first ↻ / dry run (it used to read "—" on every visit).
    if (typeof loadHarnessCycle === "function") loadHarnessCycle();
  }
  else if (name === "subagents") {
    if (typeof loadSubagents === "function") loadSubagents();
  }
  else if (name === "orchestrate") { loadBlackboard(); }
  else if (name === "models") {
    // JAG-422: Thinking effort lives in the Models category — load its saved
    // state HERE (it was only loaded by the "harness" branch, so the checkbox /
    // effort select showed stale defaults and looked like "the change did not save").
    if (typeof loadReasoning === "function") loadReasoning();
    if (typeof loadRouting === "function") loadRouting();
    if (typeof loadProviders === "function") loadProviders();
    if (typeof emRefresh === "function") { emRefresh(); emCosts(); }
    if (typeof researchModelLs === "function") researchModelLs();   // b45a709c376e: Models card
    if (typeof loadRerankModel === "function") loadRerankModel();   // 2026-11-05: re-ranker picker
    if (typeof loadTurnVerify === "function") loadTurnVerify();      // 2026-11-20: turn verifier
 
    gateEnroll($("provCard"));   // JAG-496: an untouched provider form cannot be saved
  }
  else if (name === "diagnostics") { runHealthChecks(); }
  else if (name === "webhooks") { loadWebhooks(); }
  else if (name === "knowledge") { kbStatus(); kbLoadNotebooks(); kbLoadSessions(); kbLoadSources(); researchModelLs(); kbResearchMode(); }
  else if (name === "appearance") {
    renderThemeGrid();
    const bc = $("boldText");
    if (bc) bc.checked = (localStorage.getItem("sf_bold") || "0") === "1";
  }
  else if (name === "keys") { $("token-input").value = TOKEN || ""; gateEnroll($("tokenCard")); loadKeys(); }
  else if (name === "info") {
    api("GET", "/api/self").then(d => {
      if (d.error) {
        $("selfPanel").innerHTML = '<div class="remaining">Longrun rejected this browser token. Replace it in Settings → Keys, click save, then reopen Info.</div>';
        return;
      }
      renderSelf($("selfPanel"), d);
    }).catch(() => {
      $("selfPanel").innerHTML = '<div class="remaining">Longrun is unavailable. Check the server connection and try again.</div>';
    });
  }
  initLlmTestBtns();
  _paintKbSessionBtn();   // 2026-11-15: the notebook rail door follows this category
}
function buildSettingsWin() {
  if (document.querySelector("#swNav button")) return;
  // 2026-11-05: TWO presentations of ONE list — buttons on a desktop, a select on a
  // phone (19 items do not fit, and a sideways-scrolling strip hides half of them).
  $("swNav").innerHTML =
    '<select class="inp sw-nav-sel" id="swNavSel" aria-label="settings section">' +
      SETTINGS_CATS.map(([k, label]) => `<option value="${k}">${label}</option>`).join("") +
    "</select>" +
    SETTINGS_CATS.map(([k, label]) =>
      `<button data-cat="${k}" onclick="settingsCategory('${k}')">${label}</button>`).join("");
  const _sel = $("swNavSel");
  if (_sel) _sel.onchange = () => settingsCategory(_sel.value);
  const w = settingsWin();
  _applySettingsGeom(w);
  dragify(w.querySelector(".sw-head"), w, "sf_settings_pos");
  resizify(w.querySelector(".sw-resize"), w, "sf_settings_pos");
}
/* 2026-11-01: the window never had a DEFAULT position. `buildSettingsWin()` returns
   early as soon as the nav exists, so its positioning block only ever ran on the very
   first build — and the panel opened flush in the top-left corner (measured: inline
   left/top 0px, offsetParent BODY, saved spot absent). One function owns the geometry:
   the operator's spot when they dragged it, the centre otherwise, plus the viewport
   clamp on every open. caa99cefec52: a size saved by a roomier layout is restored up to the
   design width (760) and no further, so a field never becomes a 600px bar; the same
   saved size is re-clamped to the CURRENT viewport on every open, so a window sized on
   a wide desktop shrinks instead of overflowing a smaller one. */
function _applySettingsGeom(w) {
  if (!w) return;
  let pos = null;
  try { pos = JSON.parse(localStorage.getItem("sf_settings_pos") || "null"); } catch (e) { pos = null; }
  if (innerWidth <= 640) return;                       // full screen (CSS media query)
  if (pos && (Number(pos.x) || Number(pos.y))) {
    w.style.left = Math.max(0, Number(pos.x) || 0) + "px";
    w.style.top = Math.max(0, Number(pos.y) || 0) + "px";
    if (pos.w) w.style.width = Math.min(pos.w, innerWidth, 760) + "px";
    if (pos.h) w.style.height = Math.min(pos.h, innerHeight) + "px";
  } else {
    const r = w.getBoundingClientRect();
    w.style.left = Math.max(16, Math.round((innerWidth - r.width) / 2)) + "px";
    w.style.top = Math.max(56, Math.round((innerHeight - r.height) / 2) - 24) + "px";
  }
  _clampBox(w);
}
/* ── Settings ▸ Commands (data/commands.yaml) ────────────────────────────────
   ONE store owns the commands: this panel writes it, and the composer's `/` menu
   reads it back through _applyUserCommands, so the two can never disagree. */
async function loadCommandsPanel() {
  const box = $("cmdList"); if (!box) return;
  let r = {};
  try { r = await api("GET", "/api/commands"); } catch (_) { r = {}; }
  const rows = (r && r.commands) || [];
  _applyUserCommands(rows);   // the composer menu follows the same file
  box.innerHTML = "";
  if (!rows.length) {
    box.innerHTML = `<div class="remaining">No commands yet — create one above.</div>`;
  }
  rows.forEach(c => {
    const row = document.createElement("div");
    row.className = "card";
    row.style.cssText = "padding:6px 8px;margin-bottom:6px;display:flex;gap:8px;align-items:center";
    const info = document.createElement("div");
    info.style.cssText = "flex:1;min-width:0";
    const t = document.createElement("div"); t.style.fontWeight = "600";
    t.textContent = "/" + c.name + ((c.aliases || []).length
      ? "  (" + c.aliases.map(a => "/" + a).join(", ") + ")" : "");
    const s = document.createElement("div"); s.className = "remaining";
    s.style.wordBreak = "break-word";
    s.textContent = (c.description || "(no description)") + " · "
      + String(c.prompt || "").length + " chars";
    info.append(t, s);
    const ed = document.createElement("button"); ed.className = "ghost"; ed.textContent = "edit";
    ed.onclick = () => {
      $("cmdName").value = c.name; $("cmdDesc").value = c.description || "";
      $("cmdAliases").value = (c.aliases || []).join(", "); $("cmdPrompt").value = c.prompt || "";
    };
    const del = document.createElement("button"); del.className = "ghost"; del.textContent = "✕";
    del.title = "delete this command"; del.setAttribute("aria-label", "delete /" + c.name);
    del.onclick = () => deleteCommand(c.name);
    row.append(info, ed, del);
    box.appendChild(row);
  });
  const out = $("cmdResult");
  if (out) out.textContent = r.path ? (rows.length + " command(s) · " + r.path) : "";
}
async function saveCommand() {
  const name = ($("cmdName").value || "").trim();
  const body = {
    name: name,
    description: ($("cmdDesc").value || "").trim(),
    prompt: $("cmdPrompt").value || "",
    aliases: ($("cmdAliases").value || "").split(",").map(x => x.trim()).filter(Boolean),
    mode: "send",
  };
  let r = {};
  try { r = await api("POST", "/api/commands", body); }
  catch (e) { r = { ok: false, error: String(e) }; }
  const out = $("cmdResult");
  if (r && r.ok) { if (out) out.textContent = "saved /" + name; await loadCommandsPanel(); }
  else if (out) out.textContent = (r && r.error) || "save failed";
}
async function deleteCommand(name) {
  let r = {};
  try { r = await api("DELETE", "/api/commands/" + encodeURIComponent(name)); }
  catch (e) { r = { ok: false, error: String(e) }; }
  const out = $("cmdResult");
  if (out) out.textContent = (r && r.ok) ? ("deleted /" + name) : ((r && r.error) || "delete failed");
  await loadCommandsPanel();
}
/* ── Settings ▸ Connectors — an MCP preset plus the key NAMES it needs ──────
   The panel never receives a key VALUE: /api/connectors reports NAME + set only.
   Install adds the client DISABLED, exactly like a pasted server. */
/* ---- Channels (2026-11-28): one inbox talking to one Longrun session ---------
   Today the Telegram channel. The panel reads the REAL backend state
   (`/api/telegram/status`) and every button calls the same `/api/telegram/*` the
   CLI does, so the panel is never a stub. */
async function loadChannelsPanel() {
  const box = $("tgPanel"); if (!box) return;
  let r = {};
  try { r = await api("GET", "/api/telegram/status"); } catch (_) { r = {}; }
  box.innerHTML = "";
  const bot = r.bot || {};
  const state = r.running ? "running" : (r.enabled ? "stopped" : "off");
  const line = document.createElement("div");
  line.className = "remaining"; line.style.wordBreak = "break-word";
  line.innerHTML = "status: <b>" + esc(state) + "</b>"
    + " · token: " + (r.token_set ? "set ✓" : "missing ✗")
    + " · bot: " + esc(bot.username ? ("@" + bot.username + (bot.first_name ? " (" + bot.first_name + ")" : "")) : "—")
    + " · paired: " + (r.paired | 0) + " · pending codes: " + (r.pending | 0)
    + (r.last_error ? (" · last error: " + esc(String(r.last_error).slice(0, 140))) : "");
  box.appendChild(line);

  const row = document.createElement("div");
  row.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;align-items:center";
  const inp = document.createElement("input");
  inp.className = "inp"; inp.type = "password"; inp.placeholder = "bot token (from @BotFather)";
  inp.setAttribute("aria-label", "Telegram bot token");
  inp.style.cssText = "flex:1;min-width:220px";
  const connect = document.createElement("button"); connect.className = "ghost"; connect.textContent = "＋ connect";
  connect.title = "validate the token (getMe), save it to .env, create the telegram session and start the channel";
  connect.onclick = () => tgSetup(inp.value);
  const pin = document.createElement("input");
  pin.className = "inp"; pin.placeholder = "pairing code";
  pin.setAttribute("aria-label", "Pairing code");
  pin.style.cssText = "width:150px";
  const pairB = document.createElement("button"); pairB.className = "ghost"; pairB.textContent = "✔ approve";
  pairB.title = "approve a chat that DM'd the bot (pairing gate)";
  pairB.onclick = () => tgPair(pin.value);
  const recon = document.createElement("button"); recon.className = "ghost"; recon.textContent = "↻ reconnect";
  recon.title = "re-read the token and restart the poller";
  recon.onclick = () => tgPost("reconnect", {});
  const unpairB = document.createElement("button"); unpairB.className = "ghost"; unpairB.textContent = "✕ unpair all";
  unpairB.title = "revoke every paired chat";
  unpairB.onclick = () => tgPost("unpair", {});
  const logoutB = document.createElement("button"); logoutB.className = "ghost"; logoutB.textContent = "⎋ logout";
  logoutB.title = "forget the bot identity and pairing — the channel needs re-onboarding";
  logoutB.onclick = () => tgPost("logout", {});
  row.append(inp, connect, pin, pairB, recon, unpairB, logoutB);
  box.appendChild(row);
}
async function tgSetup(token) {
  const out = $("tgResult");
  if (!token || !token.trim()) { if (out) out.textContent = "paste the bot token first"; return; }
  let r = {}; try { r = await api("POST", "/api/telegram/setup", { token: token.trim() }); }
  catch (e) { r = { ok: false, error: String(e) }; }
  if (out) out.textContent = r.ok
    ? ("connected @" + ((r.bot || {}).username || "") + " — running=" + !!r.running)
    : ("error: " + (r.error || "setup failed"));
  await loadChannelsPanel();
}
async function tgPair(code) {
  const out = $("tgResult");
  if (!code || !code.trim()) { if (out) out.textContent = "paste the pairing code first"; return; }
  let r = {}; try { r = await api("POST", "/api/telegram/pair", { code: code.trim() }); }
  catch (e) { r = { ok: false, error: String(e) }; }
  if (out) out.textContent = r.ok ? ("paired chat " + r.chat_id) : ("error: " + (r.error || "pair failed"));
  await loadChannelsPanel();
}
async function tgPost(op, body) {
  const out = $("tgResult");
  let r = {}; try { r = await api("POST", "/api/telegram/" + op, body || {}); }
  catch (e) { r = { ok: false, error: String(e) }; }
  if (out) out.textContent = r.ok ? (op + " ok") : ("error: " + (r.error || (op + " failed")));
  await loadChannelsPanel();
}
async function loadConnectorsPanel() {
  const box = $("connList"); if (!box) return;
  let r = {};
  try { r = await api("GET", "/api/connectors"); } catch (_) { r = {}; }
  const rows = (r && r.connectors) || [];
  box.innerHTML = "";
  if (!rows.length) {
    box.innerHTML = `<div class="remaining">No connector in the catalogue. A connector is an
      entry of kind <code>connector</code> in <code>data/market/catalog.json</code>,
      with a <code>server</code> block and the key NAMES it needs.</div>`;
  }
  rows.forEach(c => {
    const row = document.createElement("div");
    row.className = "card";
    row.style.cssText = "padding:6px 8px;margin-bottom:6px";
    const hd = document.createElement("div");
    hd.style.cssText = "display:flex;gap:8px;align-items:center";
    const t = document.createElement("div");
    t.style.cssText = "font-weight:600;flex:1;min-width:0"; t.textContent = c.title;
    const btns = document.createElement("div");
    if (!c.installed) {
      const b = document.createElement("button"); b.className = "ghost"; b.textContent = "＋ install";
      b.disabled = !c.installable;
      b.title = c.installable ? "install the server (disabled)" : "this entry is not installable";
      b.onclick = () => installConnector(c.id);
      btns.appendChild(b);
    } else {
      const b = document.createElement("button"); b.className = "ghost"; b.textContent = "test";
      b.title = "connect once and list its tools — nothing is persisted or enabled";
      b.onclick = () => testConnector(c.id);
      btns.appendChild(b);
    }
    hd.append(t, btns);
    const s = document.createElement("div");
    s.className = "remaining"; s.style.wordBreak = "break-word";
    const keys = (c.keys || []).map(k => k.name + (k.set ? " ✓" : " ✗")).join(" · ");
    // Which catalogue this connector comes from (a connector is not a 5th object:
    // it is an MCP entry that names the key it needs).
    const _where = c.origin_label
      ? '<span class="sk-badge sk-market" title="' + esc("catalogue: " + (c.origin || "")) +
        '">' + esc(c.origin_label) + "</span>"
      : "";
    s.innerHTML = _where + esc((c.description || "")
      + (keys ? " · keys: " + keys : " · no key required")
      + (c.installed ? (" · " + (c.enabled ? "enabled" : "disabled")) : ""));
    row.append(hd, s);
    box.appendChild(row);
  });
  const out = $("connResult");
  if (out) out.textContent = (r && r.note) || "";
}
async function installConnector(id) {
  let r = {};
  try { r = await api("POST", "/api/connectors/install", { id: id }); }
  catch (e) { r = { ok: false, error: String(e) }; }
  const out = $("connResult");
  if (out) out.textContent = (r && r.ok) ? (r.note || "installed (disabled)") : ((r && r.error) || "install failed");
  await loadConnectorsPanel();
}
async function testConnector(id) {
  let r = {};
  try { r = await api("POST", "/api/connectors/test", { id: id }); }
  catch (e) { r = { ok: false, error: String(e) }; }
  const out = $("connResult");
  if (out) out.textContent = JSON.stringify(r).slice(0, 400);
}
function openSettings(cat) {
  buildSettingsWin();
  // 2026-12-30 (review ai:3:0): remember whether the window was CLOSED — a second
  // openSettings() while it is already up (a deep link, the ☰ menu) must not wipe
  // the operator's unsaved edits with a fresh fetch.
  const wasClosed = settingsWin().hidden;
  settingsWin().hidden = false;
  // JAG-499b: every structured config form lives in its OWN Settings panel, so
  // load them as soon as the window opens (not only when the Config tab is viewed).
  // 2026-12-30: RE-READ on every open. The `_loaded` guard made the forms read
  // `/api/settings` exactly once per page life, so a policy changed while the
  // window was closed (CLI, another agent, a hand edit, a battery run) was only
  // seen after a full reload — the operator's *"not synced in real-time"* report.
  if (wasClosed && typeof loadSettingsForms === "function") loadSettingsForms();
  _applySettingsGeom(settingsWin());   // JAG-3xx: re-place on every open (the viewport may have changed)
  const saved = cat || localStorage.getItem("sf_settings_cat") || "models";
  const known = SETTINGS_CATS.some(([k]) => k === saved);
  settingsCategory(known ? saved : "models");
}
function closeSettings() {
  settingsWin().hidden = true;
  // Perf: reclaim the lazily-built panels (~3k Skill rows + ~1.6k improvement nodes) when the
  // window closes; each rebuilds on open (Settings ▸ Skills / Improvement). Keeps idle DOM lean.
  const _sl = $("skillsList"); if (_sl) _sl.innerHTML = "";
  ["impProps", "impRecords", "impLedger", "impHow", "impReview"].forEach(id => {
    const el = $(id); if (el) el.innerHTML = "";
  });
  _paintKbSessionBtn();
}
/* JAG-422: the ⚙ button toggles — a second click (or a click while it is open)
   closes the settings window instead of re-opening/re-focusing it. */
function toggleSettings() {
  const w = settingsWin();
  if (w && !w.hidden) { closeSettings(); return; }
  openSettings();
}
/* JAG-3xx: pointer events (not mouse) so the settings window can be dragged and
   resized on a phone/tablet; and every move is clamped INSIDE the viewport so a
   position saved on a wide desktop can never leave the window off-screen. */
function _clampBox(box) {
  if (innerWidth <= 640) return;   // on a phone the media query forces full-screen — nothing to clamp
  const vw = innerWidth, vh = innerHeight;
  const w = Math.min(box.offsetWidth, vw), h = Math.min(box.offsetHeight, vh);
  box.style.left = Math.min(Math.max(0, box.offsetLeft), Math.max(0, vw - w)) + "px";
  box.style.top = Math.min(Math.max(0, box.offsetTop), Math.max(0, vh - h)) + "px";
}
/* 2026-11-22 (operator): *"all the spawning panels in the webui shall be movable"*.
   ONE drag behaviour for every window-like surface (settings, agents/jobs/org deck,
   runs panel, file preview, diff view, the pickers). It is the ONLY mover: the deck's
   `_dpDrag` and the settings head both delegate here, so there is no second algorithm
   to drift.
   - `opts.smallOff` keeps a phone's full-screen panels full-screen.
   - `opts.save === false` skips localStorage (the deck keeps `_dpGeoSave`).
   - `opts.onEnd(box)` lets the caller persist its OWN geometry shape.
   The pointer delta and the rect are divided by the page zoom on EVERY window: the
   app zooms the root element (`documentElement.style.zoom`), so a rect is in VISUAL px
   while `left`/`top` are laid out inside the zoomed tree — the trap that shipped a
   mis-placed popup in `645eef0`.
   A centred box (`transform: translate(-50%,-50%)`) becomes a PLACED one on the first
   press, so the same maths holds for modals and for the fixed deck. */
function dragify(handle, box, key, opts) {
  if (!handle || !box || box.dataset.dragBound) return;
  box.dataset.dragBound = "1";
  opts = opts || {};
  // 2027-01-01 (operator: the runs panel "cannot be moved on mobile"): the
  // mover OWNS the touch contract. A drag handle without `touch-action: none`
  // loses the gesture to the browser's scroll/pan after a few px
  // (pointercancel), so the window barely moves under a finger — per-head CSS
  // kept missing it (.rp-head, .pick-hd, the dialog heads), so it is set
  // HERE, once, for every window this function binds.
  handle.style.touchAction = "none";
  handle.style.userSelect = "none";
  handle.addEventListener("pointerdown", e => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    if (e.target.closest && e.target.closest("button, a, input, select, textarea")) return;
    if (opts.smallOff && window.matchMedia && window.matchMedia("(max-width: 900px)").matches) return;
    const z = _dpZoom();
    const r = box.getBoundingClientRect();
    box.style.transform = "none";
    box.style.margin = "0";
    box.style.left = (r.left / z) + "px";
    box.style.top = (r.top / z) + "px";
    const x0 = e.clientX, y0 = e.clientY;
    const l0 = r.left / z, t0 = r.top / z, w = r.width / z, h = r.height / z;
    handle.classList.add("dragging");
    try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    const move = ev => {
      const vw = window.innerWidth / z, vh = window.innerHeight / z;
      // 2026-12-10 (operator: the floating Jobs window shall be FULLY free):
      // `free:true` keeps only a grab strip in view instead of the whole box,
      // so the window can be pushed anywhere — top edge, corners, mostly off
      // screen — and still always be grabbed back. Default windows keep the
      // old full-containment clamp.
      // 2026-12-12: ONLY on a roomy viewport. A phone has no spare screen to
      // park a window off: there the box stays fully inside (the stylesheet's
      // <=900 full-width rule is the same intent), or it becomes unreachable.
      const freeMode = !!opts.free && !(window.matchMedia && window.matchMedia("(max-width: 900px)").matches);
      const GRAB = 48;
      const left = freeMode
        ? Math.max(GRAB - w, Math.min(l0 + (ev.clientX - x0) / z, vw - GRAB))
        : Math.max(0, Math.min(l0 + (ev.clientX - x0) / z, Math.max(0, vw - w)));
      const top = freeMode
        ? Math.max(GRAB - h, Math.min(t0 + (ev.clientY - y0) / z, vh - GRAB))
        : Math.max(0, Math.min(t0 + (ev.clientY - y0) / z, Math.max(0, vh - h)));
      box.style.left = left + "px";
      box.style.top = top + "px";
    };
    const up = () => {
      handle.classList.remove("dragging");
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      try { handle.releasePointerCapture(e.pointerId); } catch (_) {}
      if (opts.save !== false) {
        try {
          localStorage.setItem(key, JSON.stringify({
            x: Math.round(parseFloat(box.style.left) || 0),
            y: Math.round(parseFloat(box.style.top) || 0),
            w: box.offsetWidth, h: box.offsetHeight }));
        } catch (_) {}
      }
      if (opts.onEnd) { try { opts.onEnd(box); } catch (_) {} }
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
    e.preventDefault();
  });
}
/* The saved place of a window, applied when it is first shown (one key per window).
   Clamped into the viewport: a window saved on a bigger screen must never open off
   the edge. */
function _winRestore(box, key) {
  try {
    const g = JSON.parse(localStorage.getItem(key) || "null");
    if (!g || !isFinite(g.x) || !isFinite(g.y)) return;
    // Same unit as `dragify`: layout px, so the clamp divides the viewport by the
    // page zoom. `_zoom` is still in its temporal dead zone while this runs at boot
    // (the binding table above), hence the guarded call instead of `_dpZoom()`.
    let z = 1; try { z = _dpZoom(); } catch (_) { z = 1; }
    const w = Math.max(120, box.offsetWidth || 0), h = Math.max(80, box.offsetHeight || 0);
    box.style.transform = "none";
    box.style.margin = "0";
    box.style.left = Math.max(0, Math.min(Number(g.x) || 0, Math.max(0, innerWidth / z - w))) + "px";
    box.style.top = Math.max(0, Math.min(Number(g.y) || 0, Math.max(0, innerHeight / z - h))) + "px";
  } catch (_) {}
}
/* Bind every spawning window ONCE, at boot (the settings head keeps its own call in
   `buildSettingsWin`, which runs once). A window missing from the DOM is skipped.
   The preview is the one exception on a phone: its media query makes it the screen
   (`top/left` are CSS), so `smallOff` keeps it full-screen there. */
[["#runsPanel", ".rp-head", "sf_win_runs"],
 ["#pvWin", ".pv-head", "sf_win_preview", { smallOff: true }],
 ["#diffView", ":scope > div:first-child", "sf_win_diff"],
 ["#gitView", ":scope > div:first-child", "sf_win_git"],
 ["#pickModal", ".pick-hd", "sf_win_pick"],
 ["#textModal", ".pick-hd", "sf_win_text"],
 ["#voiceHelp", ".pick-hd", "sf_win_voice"],
 ["#firstRunSetup", ".pick-hd", "sf_win_firstrun"],
 ["#newSessDlg", ":scope > h2", "sf_win_newsess"],
 ["#dirPicker", "#dirPath", "sf_win_dirpicker"],
 ["#rwDlg", ":scope > h2", "sf_win_rewind"]].forEach(([sel, hsel, key, opts]) => {
  const box = document.querySelector(sel);
  const handle = box && box.querySelector(hsel);
  if (!box || !handle) return;
  dragify(handle, box, key, opts);
  _winRestore(box, key);
});
function resizify(handle, box, key) {
  handle.addEventListener("pointerdown", e => {
    const sx = e.clientX, sy = e.clientY, ow = box.offsetWidth, oh = box.offsetHeight;
    // A phone is narrower than the old 420px desktop minimum — never refuse to shrink.
    const minW = Math.min(300, innerWidth - 8), minH = Math.min(260, innerHeight - 8);
    const mv = ev => {
      box.style.width = Math.max(minW, Math.min(innerWidth, ow + ev.clientX - sx)) + "px";
      box.style.height = Math.max(minH, Math.min(innerHeight, oh + ev.clientY - sy)) + "px";
    };
    const up = () => {
      handle.removeEventListener("pointermove", mv); handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      try { handle.releasePointerCapture(e.pointerId); } catch (_) {}
      localStorage.setItem(key, JSON.stringify({ x: box.offsetLeft, y: box.offsetTop, w: box.offsetWidth, h: box.offsetHeight }));
    };
    try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    handle.addEventListener("pointermove", mv); handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up); e.preventDefault();
  });
}
/* D4: the Model-per-stage grid is GENERATED from the effective roles of
   GET /api/routing — the browser keeps NO role list of its own, so a role the
   backend adds appears here on its own. Every picker offers the SAME roster
   as the chat model selector (JAG-160: every provider + model, from
   _modelsCache / GET /api/models) and writes through the ONE writer,
   saveRoleModel -> POST /api/routing (the one live file,
   config/routing.local.yaml). The two legacy
   ids survive as the generated selects of their roles — summarizer keeps
   id "compactionModel" (+ result "compactionResult", and _setCompactRef),
   architect keeps "architectModel" — so existing probes/tests that address
   them keep working; there is no second, hardcoded picker for either role. */
const ROLE_PICKER_IDS = { summarizer: ["compactionModel", "compactionResult"],
                          architect: ["architectModel", "architectResult"] };
const ROLE_PICKER_ALIAS = { summarizer: "summarizer · compaction",
                            architect: "architect · automation",
                            decision: "decision · Jev-like shadows" };
function _roleModelSel(role) {
  const ids = ROLE_PICKER_IDS[role];
  return $(ids ? ids[0] : ("roleModel-" + role));
}
function _roleModelOut(role) {
  const ids = ROLE_PICKER_IDS[role];
  return $(ids ? ids[1] : ("roleModelResult-" + role));
}
async function saveRoleModel(role) {
  const sel = _roleModelSel(role);
  const m = sel ? sel.value : "";
  const el = _roleModelOut(role);
  if (!m) { if (el) el.textContent = "no model selected"; return; }
  const r = await api("POST", "/api/routing", { roles: { [role]: { model: m } } });
  if (role === "summarizer") _setCompactRef(m);
  if (el) el.textContent = r.error ? ("error: " + r.error)
    : (m === "@chat" ? ("saved: " + role + " follows the chat model")
                     : ("saved: " + role + " = " + m));
}
async function saveCompactionModel() { return saveRoleModel("summarizer"); }
async function saveRoleFallbacks(role, input, out) {
  const list = String(input.value || "").split(",").map(x => x.trim()).filter(Boolean);
  const r = await api("POST", "/api/routing", { roles: { [role]: { fallbacks: list } } });
  if (out) out.textContent = r.error ? ("error: " + r.error)
    : ("saved: " + role + " fallbacks = " + (list.join(" › ") || "none"));
}
async function saveArchitectModel() { return saveRoleModel("architect"); }
/* D4: the Providers card collapses as a whole. Default OPEN — nothing is
   hidden from an operator who never asked — and the choice is remembered in
   localStorage under the same key the generic settings renderer uses for a
   providers.yaml section (12-settings.js), so both surfaces agree. */
const PROVIDERS_COLLAPSED_KEY = "sf_set_collapsed_providers";
function _providersCollapsed() {
  try { return localStorage.getItem(PROVIDERS_COLLAPSED_KEY) === "1"; } catch (e) { return false; }
}
function _applyProvidersCollapsed() {
  const body = $("provCardBody"), btn = $("provCollapseBtn");
  const collapsed = _providersCollapsed();
  if (body) body.hidden = collapsed;
  if (btn) {
    btn.textContent = collapsed ? "▸" : "▾";
    btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  }
}
function toggleProvidersCard() {
  try { localStorage.setItem(PROVIDERS_COLLAPSED_KEY, _providersCollapsed() ? "0" : "1"); } catch (e) {}
  _applyProvidersCollapsed();
}
async function loadRouting() {
  _applyProvidersCollapsed();
  try {
    const d = await api("GET", "/api/routing");
    const grid = $("roleModelGrid"); if (!grid) return;
    // JAG-160: every picker offers the SAME roster as the chat model
    // selector (every provider + model), not just the local llama.cpp aliases.
    let models = _modelsCache;
    if (!models || !models.length) {
      const md = await api("GET", "/api/models");
      models = [];
      (md.providers || []).forEach(p => (p.models || []).forEach(m => models.push({
        ref: m.ref || (p.id + ":" + m.id), id: m.id, provider: p.id,
        pname: p.name || p.id, local: !!p.local, available: p.available !== false,
      })));
    }
    const roles = (d.config || {}).roles || {};
    const rosterFor = curRef => {
      // A configured ref missing from the roster stays selectable (the
      // architect picker's old "Configured" group, generalised to all roles).
      const list = (curRef && curRef !== "@chat" && !models.some(m => m.ref === curRef))
        ? [{ ref: curRef, id: curRef, provider: "configured", pname: "Configured", local: false, available: true }].concat(models)
        : models;
      const groups = {};
      list.forEach(m => { (groups[m.provider] = groups[m.provider] || { name: m.pname, items: [] }).items.push(m); });
      return Object.keys(groups).map(pid => {
        const g = groups[pid];
        return '<optgroup label="' + _attr(g.name) + '">' + g.items.map(m =>
          '<option value="' + _attr(m.ref) + '"' + (m.ref === curRef ? " selected" : "") + '>' +
          esc(m.ref) + (m.available ? "" : " · no key") + '</option>').join("") + '</optgroup>';
      }).join("");
    };
    if (roles.summarizer) _setCompactRef(roles.summarizer.model || "");
    grid.innerHTML = "";
    Object.keys(roles).forEach(role => {
      const cur = roles[role] || {};
      const curRef = cur.model || "";
      const ids = ROLE_PICKER_IDS[role] || [("roleModel-" + role), ("roleModelResult-" + role)];
      const row = document.createElement("div");
      row.className = "mx-row";
      const k = document.createElement("div");
      k.className = "mx-k";
      k.title = "model for the " + role + " role — applies the moment you pick a model; " +
        "there is no save button; the value is written via POST /api/routing to the one " +
        "live file, config/routing.local.yaml";
      k.textContent = ROLE_PICKER_ALIAS[role] || role;
      const v = document.createElement("div");
      v.className = "mx-v";
      const sel = document.createElement("select");
      sel.id = ids[0];
      sel.className = "inp u-w100 u-p610 u-fs12";
      sel.setAttribute("aria-label", role + " model");
      // JAG-509: summarizer/architect keep their dynamic first voice — the
      // role then runs on whatever model the chat turn is using right now.
      sel.innerHTML = (ROLE_PICKER_IDS[role] || curRef === "@chat"
        ? '<option value="@chat">same as chat model (dynamic)</option>' : "") + rosterFor(curRef);
      if (curRef && [...sel.options].some(o => o.value === curRef)) sel.value = curRef;
      if (!curRef && cur.pattern) {
        // legacy config: preselect the first ref whose alias matches the pattern
        const pat = String(cur.pattern).toLowerCase();
        const match = models.find(m => m.ref.toLowerCase().includes(pat) || m.id.toLowerCase().includes(pat));
        if (match) sel.value = match.ref;
      }
      sel.addEventListener("change", () => saveRoleModel(role));
      const out = document.createElement("div");
      out.className = "remaining u-mt6";
      out.id = ids[1];
      v.appendChild(sel); v.appendChild(out);
      const fbIn = document.createElement("input");
      fbIn.className = "inp u-w100 u-p610 u-fs12 u-mt6";
      fbIn.setAttribute("aria-label", role + " fallbacks");
      fbIn.placeholder = "fallbacks, comma-separated — tried in order when the model fails";
      fbIn.value = (cur.fallbacks || []).join(", ");
      fbIn.title = "fallback chain for " + role + ": literal provider:model refs, tried in " +
        "order when the model above fails; written to config/routing.local.yaml";
      fbIn.addEventListener("change", () => saveRoleFallbacks(role, fbIn, out));
      v.appendChild(fbIn);
      row.appendChild(k); row.appendChild(v);
      grid.appendChild(row);
    });
    // 2026-11-20: the turn-verifier picker offers the SAME full roster (every
    // provider + model). `loadTurnVerify` then selects the configured ref.
    const tvSel = $("tvModel");
    if (tvSel) tvSel.innerHTML = rosterFor("");
    const fb = ((d.config || {}).default_fallbacks || []);
    // 2026-11-05: this element used to be its own "Available models" section whose
    // only content was this sentence. The model COUNT it repeated already lives in
    // the provider summary right above it, so what is left here is the fallback
    // chain alone — the one fact the summary cannot carry.
    const box = $("modelsList");
    if (box) box.innerHTML = fb.length
      ? ('<div class="remaining">fallback chain: <b>' + fb.slice(0, 6).join(" › ") + '</b></div>')
      : '<div class="remaining">no fallback chain — the selected model is used as-is</div>';
    // 2026-12-16 (operator): ONE list. The stages that are not routing roles
    // (turn verifier, deep-search, embedding, re-ranker) move INTO this grid
    // as ordinary rows — the separate "Other model stages" group is gone.
    const og = $("otherModelStages");
    if (og) {
      [...og.querySelectorAll(":scope > .mx-row")].forEach(r => grid.appendChild(r));
      og.remove();
    }
    const oh = $("otherStagesSec"); if (oh) oh.remove();
    // Global routing rows — same list, same writer (POST /api/routing),
    // plain names: what each one does is on its row.
    const cfg = d.config || {};
    const grow = (label, title) => {
      const row = document.createElement("div"); row.className = "mx-row";
      const k = document.createElement("div"); k.className = "mx-k";
      k.textContent = label; k.title = title;
      const v = document.createElement("div"); v.className = "mx-v";
      row.appendChild(k); row.appendChild(v); grid.appendChild(row);
      return v;
    };
    const gfb = grow("global fallbacks",
      "Refs tried, in order, for ANY role whose own fallbacks run out. Empty = no global chain.");
    const gfbIn = document.createElement("input");
    gfbIn.className = "inp u-w100 u-p610 u-fs12";
    gfbIn.setAttribute("aria-label", "global fallbacks");
    gfbIn.placeholder = "comma-separated provider:model refs — empty = none";
    gfbIn.value = (cfg.default_fallbacks || []).join(", ");
    gfbIn.addEventListener("change", async () => {
      const list = gfbIn.value.split(",").map(x => x.trim()).filter(Boolean);
      await api("POST", "/api/routing", { default_fallbacks: list });
    });
    gfb.appendChild(gfbIn);
    const qc = grow("quota cooldown",
      "When a provider answers 429 (quota), remember it and put that model LAST in the chain until its retry window expires. Off = every turn retries the exhausted model first.");
    const qcIn = document.createElement("input");
    qcIn.type = "checkbox"; qcIn.checked = cfg.quota_cooldown !== false;
    qcIn.setAttribute("aria-label", "quota cooldown");
    qcIn.addEventListener("change", async () => {
      await api("POST", "/api/routing", { quota_cooldown: qcIn.checked });
    });
    const qcLab = document.createElement("span");
    qcLab.className = "remaining"; qcLab.textContent = " a 429'd model goes last in the chain until its window expires";
    qc.appendChild(qcIn); qc.appendChild(qcLab);
    const cl = grow("cost lock · allowed models",
      "Only these provider:model refs may spend money; anything else paid is refused and the turn runs on the default instead. Empty = no restriction. Local models never count.");
    const clIn = document.createElement("input");
    clIn.className = "inp u-w100 u-p610 u-fs12";
    clIn.setAttribute("aria-label", "cost lock allowed models");
    clIn.placeholder = "comma-separated provider:model refs — empty = no restriction";
    clIn.value = (cfg.allowed_models || []).join(", ");
    clIn.addEventListener("change", async () => {
      const list = clIn.value.split(",").map(x => x.trim()).filter(Boolean);
      await api("POST", "/api/routing", { allowed_models: list });
    });
    cl.appendChild(clIn);
    // 2026-12-21: the DECISION role row above selects the decision-model
    // source (jevlike:<checkpoint>, a local/provider model as judge, an
    // embedding ref; empty = no decision model, shadows absent). These
    // two rows are its parameters — same list, same writer
    // (POST /api/routing -> the one live file), so the page and the file
    // can never hold different values.
    const dsec = cfg.decision || {};
    const dc = grow("decision model · enabled",
      "Master switch for BOTH shadow scorers (difficulty-tier choice at run start, claim-support after the final answer). Shadows only ever LOG — they never influence a call, a model choice or a delivered answer.");
    const dcIn = document.createElement("input");
    dcIn.type = "checkbox"; dcIn.checked = dsec.enabled !== false;
    dcIn.setAttribute("aria-label", "decision model enabled");
    dcIn.addEventListener("change", async () => {
      await api("POST", "/api/routing", { decision: { enabled: dcIn.checked, jevlike_path: dsec.jevlike_path || "" } });
    });
    const dcLab = document.createElement("span"); dcLab.className = "remaining";
    dcLab.textContent = " both shadow scorers on/off (the decision role above picks the source)";
    dc.appendChild(dcIn); dc.appendChild(dcLab);
    const dj = grow("decision model · jevlike path",
      "Local jevlike code clone that a jevlike:<checkpoint> decision source loads from. Only used by jevlike sources.");
    const djIn = document.createElement("input");
    djIn.className = "inp u-w100 u-p610 u-fs12";
    djIn.setAttribute("aria-label", "decision model jevlike path");
    djIn.placeholder = "~/Repositories/third-parties/jevlike";
    djIn.value = dsec.jevlike_path || "";
    djIn.addEventListener("change", async () => {
      await api("POST", "/api/routing", { decision: { enabled: dsec.enabled !== false, jevlike_path: djIn.value.trim() } });
    });
    dj.appendChild(djIn);
  } catch (e) { const g = $("roleModelGrid"); if (g) g.textContent = "error: " + e; }
}
/* K-4/K-5 (2026-11-02): ONE ✨ control for every editable text surface, driven by the
   BACKEND registry (`GET /api/generate/surfaces`). The browser keeps NO list of its
   own — before this it held a second, narrower copy of the section allowlist and the
   two could drift — and the server owns BOTH the per-surface system prompt and the
   model (a session-scoped surface runs on that session's own model, with the chat's
   real context; a chat prompt is drafted by the chat's own LLM).

   Two kinds, ONE affordance:
     generate — one completion returns the TEXT of the field; the operator reviews it
                and saves (nothing is written for them);
     automate — the VEO turn that CHANGES the substrate (Rules, Agents & Teams); it
                needs an instruction, so the ✨ reveals a one-line hint field.
   2026-10-23: automation stays restricted to surfaces the operator already edits by
   hand and that cannot change runtime safety config; the server refuses the rest. */
let _genSurfaces = null;
/* RH-20: an EMPTY catalog is a FAILURE, never a fact. `api()` does not throw — a 401
   or a 404 comes back as `{error: …}` (see api()), so the old code cached an empty
   map for the whole life of the tab and every ✨ silently disappeared with it.
   Live 2026-11-03: the phone showed the Subagents panel with no draft control while
   the server served the markup, because the catalog had been fetched once while the
   token was not yet usable. Now a failed/empty answer is NOT cached: the next mount
   retries, and the panel heals itself without a reload. */
async function loadGenSurfaces(force) {
  if (_genSurfaces && !force) return _genSurfaces;
  let d = null;
  try { d = await api("GET", "/api/generate/surfaces"); } catch (e) { d = null; }
  const rows = ((d && d.surfaces) || []).filter(s => s && s.id);
  if (!rows.length) return _genSurfaces || {};
  _genSurfaces = {};
  rows.forEach(s => { _genSurfaces[s.id] = s; });
  return _genSurfaces;
}
/* The registry entry for a surface, or null when the server does not own that id.
   `null` is what keeps a control from being mounted for an unknown surface. */
function genSurface(id) { return (_genSurfaces || {})[String(id == null ? "" : id)] || null; }
function _automateAllowed(section) {
  const s = genSurface(section);
  return !!s && s.kind === "automate";
}
function _generateAllowed(section) {
  const s = genSurface(section);
  return !!s && s.kind === "generate";
}
/* RH-5: the ✨ state slot renders ONE icon and NEVER a sentence (see the `.gen-bar`
   rule). `kind` is "undo" (↶, click = put the previous text back), "warn" (⚠, the
   tooltip is the reason and a click shows it in full) or null/"" (clears the slot).
   The slot collapses by itself through `.gen-status:empty`. */
function _genState(st, kind, opts) {
  if (!st) return;
  st.textContent = "";
  if (!kind) return;
  opts = opts || {};
  const b = document.createElement("button");
  b.type = "button";
  b.className = "gen-act" + (kind === "warn" ? " warn" : "");
  b.textContent = (kind === "undo") ? "↶" : (kind === "warn" ? "⚠" : "✓");
  const why = opts.title || "";
  if (why) { b.title = why; b.setAttribute("aria-label", why); }
  b.onclick = opts.onclick || null;
  st.append(b);
}
/* Put a drafted text into the field and make it undoable in ONE click — the operator
   keeps the last word, so an unwanted draft costs nothing. */
function _genApply(field, text, apply, st) {
  if (!field) return;
  const prev = field.value;
  field.value = (apply === "append" && String(prev || "").trim())
    ? (String(prev).replace(/\s+$/, "") + "\n" + text) : text;
  field.dispatchEvent(new Event("input", { bubbles: true }));
  _genState(st, "undo", {
    title: "AI draft applied — click to put back what was there before",
    onclick: () => {
      field.value = prev;
      field.dispatchEvent(new Event("input", { bubbles: true }));
      _genState(st, null);
    },
  });
}
async function runGenerate(surfaceId, field, btn, st, extra, opts) {
  const s = genSurface(surfaceId);
  const _fail = (why) => {
    _genState(st, "warn", { title: why, onclick: () => toast(why, "err") });
  };
  if (!s) { _fail("unknown generate surface: " + surfaceId); return null; }
  // The button never changes its TEXT: the pulse is the state, so the toolbar cannot
  // reflow while a draft is in flight.
  if (btn) { btn.disabled = true; btn.classList.add("busy"); btn.setAttribute("aria-busy", "true"); }
  _genState(st, null);
  let r = {};
  try {
    r = await api("POST", "/api/generate", {
      surface: surfaceId, session: sessionId || "",
      current: field ? field.value : "",
      context: (typeof extra === "function" ? extra() : (extra || {})),
    });
  } catch (e) { r = { error: String(e) }; }
  if (btn) { btn.disabled = false; btn.classList.remove("busy"); btn.removeAttribute("aria-busy"); }
  if (!r || !r.ok) { _fail("AI draft failed — " + ((r && r.error) || "unknown error")); return null; }
  // RH-18: a `json` surface fills SEVERAL fields, so the caller owns the reply and no
  // single field is overwritten. Every other surface keeps the unchanged path.
  if (opts && typeof opts.onText === "function") { opts.onText(r.text, st); return r.text; }
  _genApply(field, r.text, s.apply, st);
  return r.text;
}
/* The ✨ for a GENERATE surface: a field to fill plus an optional context getter. */
/* ROUND 172: ONE sparkle for every autogenerate control (the composer ✨, the panel
   ✨s, the text buttons that say "Automate"). An SVG, not the U+2728 glyph: the emoji
   is painted by the OS in gold and no theme can recolour it. `currentColor` keeps it
   the neutral icon colour next to its neighbours, in every theme. */
const SPARK_SVG = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor"'
  + ' stroke-width="1.6" stroke-linejoin="round" aria-hidden="true" focusable="false">'
  + '<path d="M11.4 3.6 13 8.2l4.6 1.6-4.6 1.6-1.6 4.6-1.6-4.6L5.2 9.8l4.6-1.6z"/>'
  + '<path d="m18.2 15.4.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z"/></svg>';
function genBar(surfaceId, opts) {
  opts = opts || {};
  const bar = document.createElement("span");
  bar.className = "gen-bar";
  bar.dataset.genSurface = surfaceId;
  const btn = document.createElement("button");
  btn.type = "button"; btn.className = "ghost gen-spark";
  // 2026-11-22 ROUND 172 (operator): *"e no gialla … falla dello stesso colore dominante
  // di ciò che sta accanto"*. The control used the U+2728 glyph, which the OS paints as a
  // COLOUR EMOJI — a gold sparkle no theme could recolour. One inline SVG inherits
  // `currentColor`, so the ✨ is the neutral icon colour everywhere (dim → txt on hover,
  // accent only while busy), in every theme.
  btn.innerHTML = SPARK_SVG;
  const st = document.createElement("span");
  st.className = "gen-status"; st.setAttribute("role", "status"); st.setAttribute("aria-live", "polite");
  bar.append(btn, st);
  const field = () => (typeof opts.field === "function" ? opts.field() : opts.field) || null;
  // RH-29 (operator, 2026-11-03): when the field ALREADY holds text the ✨ must not
  // discard it — the same control OPTIMIZES the draft. The glyph stays ✨ (one icon
  // vocabulary); only the NAME follows the field's state, and the name is the tooltip.
  const _idleName = opts.title || "write this field with AI — the harness knows this section's context";
  // ONE rule for every ✨: an EMPTY field is written from the surface's context, a
  // FILLED one is optimized in place (server: `_FILLED_REPLACE` / `_FILLED_APPEND`).
  // A surface may name its own filled job; the rest fall back to this one.
  const _filledName = opts.filledTitle || "improve and complete what I typed — same intent, more detail";
  const _name = () => {
    const f = field();
    return (f && String(f.value || "").trim()) ? _filledName : _idleName;
  };
  const _syncName = () => { const t = _name(); btn.title = t; btn.setAttribute("aria-label", t); };
  _syncName();
  {
    const _f = field();
    if (_f) _f.addEventListener("input", _syncName);
  }
  btn.onclick = () => {
    // 2026-12-08 (operator): the COMPOSER generate is TWO STEPS — first click opens a
    // small editor (the what-to-write box + a FORMAT selector: detailed / formal /
    // concise / humouristic); the editor's OWN ✨ runs the SAME surface and writes the
    // result into the composer. One generation route, one surface id; no second truth.
    if (!opts.twoStep) { runGenerate(surfaceId, field(), btn, st, opts.context, opts); return; }
    let host = document.getElementById("cmpTwoStep");
    if (host) { host.remove(); return; }   // second click while open closes it
    host = document.createElement("div");
    host.id = "cmpTwoStep";
    host.style.cssText = "margin:6px 0;padding:8px;border:1px solid var(--line);border-radius:10px;background:var(--bg2)";
    const ta = document.createElement("textarea");
    ta.style.cssText = "width:100%;min-height:64px;font-size:12px;padding:6px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--txt)";
    ta.placeholder = "what do you want the message to say? (paste your notes; the ✨ writes the prompt)";
    ta.value = (field() && field().value) || "";
    const sel = document.createElement("select");
    sel.setAttribute("aria-label", "prompt format");
    sel.style.cssText = "margin:6px 0;padding:4px 6px;font-size:12px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--txt)";
    [["detailed", "detailed"], ["formal", "formal"], ["concise", "concise"],
     ["humouristic", "humouristic"]].forEach(([v, n]) => {
      const o = document.createElement("option"); o.value = v; o.textContent = n; sel.appendChild(o);
    });
    const _spark = document.createElement("button");
    _spark.type = "button"; _spark.className = "ghost gen-spark";
    _spark.innerHTML = SPARK_SVG;
    _spark.title = "generate the message into the composer (this chat only)";
    const _stat = document.createElement("span");
    _stat.className = "gen-status"; _stat.setAttribute("role", "status");
    const row = document.createElement("div");
    row.style.cssText = "display:flex;align-items:center;gap:6px";
    row.append(sel, _spark, _stat);
    host.append(ta, row);
    const _inp = field();
    // The editor's ✨: the SAME surface id, the context = what the operator wrote +
    // the chosen format, and the result lands in THE COMPOSER field.
    _spark.onclick = () => runGenerate(surfaceId, _inp, _spark, _stat,
      () => Object.assign({}, (typeof opts.context === "function" ? opts.context() : opts.context) || {},
        { instruction: ta.value, format: sel.value }),
      Object.assign({}, opts, { twoStep: false }));
    if (_inp && _inp.parentNode) _inp.parentNode.insertBefore(host, _inp);
    else if (_inp) document.body.appendChild(host);
    ta.focus();
  };
  return bar;
}
/* One entry point for every surface: the registry decides WHICH control it gets. */
async function mountSparkle(host, surfaceId, opts) {
  await loadGenSurfaces();
  const s = genSurface(surfaceId);
  if (!s) return null;
  const target = typeof host === "string" ? document.querySelector(host) : host;
  if (!target) return null;
  if (target.querySelector('[data-gen-surface="' + surfaceId + '"]')) return null;
  const el = (s.kind === "automate")
    ? makeAutomateWidget(surfaceId, (opts || {}).context)
    : genBar(surfaceId, opts || {});
  if (el) el.dataset.genSurface = surfaceId;
  const before = (opts && opts.before)
    ? (typeof opts.before === "string" ? target.querySelector(opts.before) : opts.before)
    : null;
  if (before) target.insertBefore(el, before); else target.appendChild(el);
  return el;
}
function makeAutomateWidget(section, getContext) {
  const bar = document.createElement("div");
  if (!_automateAllowed(section)) {
    bar.hidden = true;   // code stays, control is neither active nor visible
    return bar;
  }
  bar.className = "lra-auto-bar";
  bar.dataset.automateSection = section;
  bar.style.cssText = "display:flex;align-items:center;gap:6px;margin-top:8px;flex-wrap:wrap";
  bar.innerHTML =
    '<button type="button" class="ghost lra-auto-toggle" title="Automate this section with Architect (stateless system automation)">' + SPARK_SVG + ' Automate</button>' +
    '<input type="text" class="inp lra-auto-inp" placeholder="Ask Architect to configure this section…" hidden style="flex:1;min-width:200px;padding:5px 8px;font-size:12px">' +
    '<button type="button" class="ghost lra-auto-run" hidden>Run</button>' +
    '<span class="remaining lra-auto-status" role="status" aria-live="polite"></span>';
  const toggleBtn = bar.querySelector(".lra-auto-toggle");
  const inp = bar.querySelector(".lra-auto-inp");
  const runBtn = bar.querySelector(".lra-auto-run");
  const st = bar.querySelector(".lra-auto-status");
  toggleBtn.onclick = () => {
    const show = inp.hidden;
    inp.hidden = !show;
    runBtn.hidden = !show;
    if (show) inp.focus();
  };
  const trigger = async () => {
    const instruction = (inp.value || "").trim();
    if (!instruction) { st.textContent = "enter an instruction"; return; }
    runBtn.disabled = true;
    st.textContent = "Architect is working…";
    try {
      const ctx = typeof getContext === "function" ? (getContext() || {}) : (getContext || {});
      const r = await api("POST", "/api/architect/automate", {
        section, instruction, context: ctx, session: sessionId || ""
      });
      if (r && r.ok) {
        // Same report shape as the Orbit deck: the summary text plus HOW MANY writes
        // the run left, so a stateless automation is never reported as a bare "done".
        const nw = (r.writes || []).length;
        st.textContent = "✓ " + (r.result || "done").slice(0, 200) + (nw ? " · " + nw + " write(s)" : "");
        inp.value = "";
        // Mirror of the `architect.done` handler: the widget refreshes its
        // OWN panel even when the SSE feed is down. `loadRules()` was missing, so
        // an AI rewrite of the rules left the editor showing the old text.
        loadSettingsForms();
        loadRulesPanel();
        loadRules();
        loadSessions();
      } else {
        st.textContent = "✗ " + ((r && r.error) || "automation failed");
      }
    } catch (e) {
      st.textContent = "✗ " + String(e);
    } finally {
      runBtn.disabled = false;
    }
  };
  runBtn.onclick = trigger;
  inp.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); trigger(); } });
  return bar;
}
/* K-5: Settings section id → the generate surface owned by its text field. Only the
   sections whose editable text IS a prompt appear here; the rest of a section's fields
   are config values an agent must not invent. The Rules panel mounts its own ONE
   (`rules.global`, its only editable field — project rules are files). */
const SETTINGS_GEN = { compaction: "compaction.instruction" };
/* K-5: the ✨ of the controls that live in the STATIC markup — each bound to its OWN
   field, each mounted once, and only if the backend registry has that surface. The
   dynamic fields (rules cards, session ROLE.md, subagent briefs) mount themselves
   where they are rendered. */
async function mountStaticSparkles() {
  await loadGenSurfaces();
  const pairs = [
    // [surface, the field to fill, the row to host the ✨, insert before which child,
    //  the name when the field ALREADY holds text (RH-29: optimize the draft),
    //  the name when the field is EMPTY (K-5: say whose text the ✨ writes)]
    // RH-27 (operator, 2026-11-03): the chat ✨ moved OUT of the composer row — it ate
    // the horizontal space the message box needed.
    // 64dc10710223 (operator: "you can also place somewhere else in the sidebar the tree dot and
    // the automate icon … choose by reasoning"): the ✨ acts on the DRAFT, so it belongs
    // in the chat group; the ⋯ stays the rail's last control (it holds reset/new, which
    // must stay out of the way of a click).
    // 2026-11-11 (operator): the empty-state name said "write this field with AI", so a
    // draft that came back as the AGENT's question looked like a prompt for the agent.
    // The composer's ✨ writes the OPERATOR's next message — the name says so.
    // 2026-11-22 ROUND 171 (operator): *"l'autogenerate … dentro la msg box piccolo in alto a
    // dx … rimuovilo dalla sidebar"*. The control is the SAME registry entry; only its host
    // moved (#cmpSpark, inside the message box). The sidebar no longer mounts it.
    ["chat.prompt", "#inp", "#cmpSpark", null,
     "optimize what I typed — same intent, clearer and more complete",
     "draft MY next message to the agent — it answers the agent's open question, it never writes the agent's words",
     /* 2026-12-08 (operator): the composer generate is TWO STEPS — the first click
        opens a small editor (textarea + format selector); the second, the editor's own
        ✨, generates and writes the result into the composer. THIS chat prompt only. */,
     true],
    ["goal.objective", "#goalEditBox", "#goalEditPanel .gb-editor-ft", ".gb-editor-hint",
     "reorganize this objective — same intent, one checkable outcome",
     "suggest a new goal objective from THIS chat — the outcome to produce next, never a done report"],
    ["plan.input", "#planInp", "#planActs", null,
     "reorganize this step — same intent, one concrete checkable action"],
    ["memory.content", "#memContent", null, null, ""],
    ["kb.notebook", "#kbNewName", null, null, ""],
  ];
  for (const [sid, fsel, hsel, bsel, filledTitle, emptyTitle, twoStep] of pairs) {
    const f = document.querySelector(fsel);
    if (!f) continue;
    const host = hsel ? document.querySelector(hsel) : f.parentElement;
    if (!host) continue;
    mountSparkle(host, sid, { field: f, before: bsel || null, filledTitle: filledTitle || "",
                              title: emptyTitle || "", twoStep: !!twoStep });
  }
}
/* JAG-536 W4: Settings > Orchestration — the blackboard and the swarm runner.
   Nothing here is cached: entries and stats come straight from `/api/blackboard`,
   and the swarm report from the `POST /api/swarm/run` response. */
async function loadBlackboard() {
  const box = $("bbList"), st = $("bbStat");
  if (!box) return;
  _growField($("bbContent"), 120);
  let d = {};
  try { d = await api("GET", "/api/blackboard?limit=30"); } catch (e) { d = {}; }
  if (d && d.error) { box.innerHTML = '<div class="remaining">✕ ' + esc(String(d.error)) + "</div>"; return; }
  const es = d.entries || [], stt = d.stats || {};
  if (st) {
    const topics = Object.keys(stt.topics || {});
    st.textContent = (stt.total_entries != null ? stt.total_entries : es.length) + " entries"
      + (topics.length ? " · " + topics.join(", ") : "");
  }
  box.textContent = "";
  if (!es.length) {
    const e = document.createElement("div");
    e.className = "remaining"; e.textContent = "the blackboard is empty";
    box.append(e);
    return;
  }
  es.forEach(e => {
    const row = document.createElement("div");
    row.className = "card u-mt6"; row.style.fontSize = "11px";
    const head = document.createElement("div");
    head.className = "remaining u-df u-g6 u-aic";
    const meta = document.createElement("span");
    meta.className = "u-f1";
    meta.textContent = "#" + (e.version != null ? e.version : "?") + " · " + (e.topic || "?")
      + " · " + (e.author || "?")
      + " · " + new Date((e.ts || 0) * 1000).toLocaleTimeString()
      + ((e.tags || []).length ? " · " + e.tags.join(", ") : "");
    // the operator: "i cant delete things 1 2 etcetera" — every row gets its door.
    const del = document.createElement("button");
    del.className = "lnk";
    del.textContent = "delete";
    del.dataset.call = "bbDeleteEntry";
    del.dataset.args = JSON.stringify([e.id, e.version]);
    head.append(meta, del);
    const body = document.createElement("div");
    body.style.cssText = "white-space:pre-wrap;word-break:break-word;margin-top:4px";
    body.textContent = String(e.content || "").slice(0, 800);
    row.append(head, body);
    box.append(row);
  });
}
async function bbPost() {
  const msg = $("bbMsg"), inp = $("bbContent");
  const content = ((inp || {}).value || "").trim();
  if (!content) { if (msg) msg.textContent = "nothing to post"; return; }
  const tags = ((($("bbTags") || {}).value || "").split(",").map(s => s.trim()).filter(Boolean));
  if (msg) msg.textContent = "";
  let r = {};
  try {
    r = await api("POST", "/api/blackboard", { topic: (($("bbTopic") || {}).value || "general").trim(),
      content: content, tags: tags, author: "human" });
  } catch (e) { r = { error: String(e) }; }
  if (r && r.error) { if (msg) msg.textContent = "✕ " + r.error; return; }
  if (inp) inp.value = "";
  if (inp) _growField(inp, 120);
  // 92f9d2fcb3fc: a toast, not a line that stays on the panel forever.
  if (typeof toast === "function") toast("posted #" + (r.version != null ? r.version : "?") + " to " + (r.topic || "general"), "ok");
  loadBlackboard();
}
async function bbDeleteEntry(id, version) {
  const msg = $("bbMsg");
  if (!id) return;
  if (!await confirmDelete("delete blackboard entry #" + (version != null ? version : "?")
      + "? this cannot be undone")) return;
  let r = {};
  try { r = await api("DELETE", "/api/blackboard?id=" + encodeURIComponent(id)); }
  catch (e) { r = { error: String(e) }; }
  if (r && r.error) { if (msg) msg.textContent = "✕ " + r.error; return; }
  if (typeof toast === "function") toast("entry deleted", "ok");
  loadBlackboard();
}
/* 92f9d2fcb3fc: the blackboard is durable by design and had NO door to be emptied — every
   swarm run stayed forever. DELETE /api/blackboard clears it (versions restart). */
async function bbClearAll() {
  const msg = $("bbMsg");
  if (!await confirmDelete("delete every blackboard entry? versions restart at #1")) return;
  let r = {};
  try { r = await api("DELETE", "/api/blackboard"); } catch (e) { r = { error: String(e) }; }
  if (r && r.error) { if (msg) msg.textContent = "✕ " + r.error; return; }
  if (typeof toast === "function") toast("blackboard cleared (" + ((r && r.removed) || 0) + ")", "ok");
  loadBlackboard();
}
async function runSwarm() {
  const msg = $("swMsg"), out = $("swReport"), btn = $("swRun");
  const goal = ((($("swGoal") || {}).value) || "").trim();
  if (!goal) { if (msg) msg.textContent = "an aim is required"; return; }
  if (msg) msg.textContent = "decomposing the aim, spawning the workers and collecting their results — real model calls…";
  if (out) out.textContent = "";
  if (btn) btn.disabled = true;
  let r = {};
  try {
    const body = {
      aim: goal,
      n_workers: parseInt(($("swWorkers") || {}).value, 10) || 3 };
    // Blank = the configured child budget (config/subagents.yaml max_steps);
    // the panel must not ship a second default of its own.
    const steps = parseInt(($("swSteps") || {}).value, 10);
    if (steps > 0) body.max_steps = steps;
    r = await api("POST", "/api/swarm/run", body);
  } catch (e) { r = { error: String(e) }; }
  finally { if (btn) btn.disabled = false; }
  if (r && r.error) { if (msg) msg.textContent = "✕ " + r.error; return; }
  if (msg) msg.textContent = "done — " + (r.worker_count || 0)
    + " workers; the aim, the partial results and the synthesis are on the blackboard.";
  if (out) {
    const c = document.createElement("div");
    c.className = "card u-mt6"; c.style.fontSize = "11px";
    const h = document.createElement("div");
    h.className = "remaining";
    h.textContent = "goal " + (r.goal_id || "?") + " · " + ((r.subgoal_ids || []).length)
      + " sub-goals · synthesis " + (r.synthesis_id || "?");
    c.append(h);
    (r.summaries || []).forEach((s, i) => {
      const d = document.createElement("div");
      d.style.cssText = "white-space:pre-wrap;word-break:break-word;margin-top:6px";
      d.textContent = "worker " + (i + 1) + ": " + String(s == null ? "" : s).slice(0, 500);
      c.append(d);
    });
    out.append(c);
  }
  loadBlackboard();
}
/* JAG-451: Settings > Subagents — model + failover (routing.yaml), depth
   (tools.yaml), parallel cap + role briefs (config/subagents.yaml). */
async function loadSubagents() {
  const sel = $("subModel"), box = $("subRolesBox");
  if (!sel) return;
  let d;
  try { d = await api("GET", "/api/subagents"); }
  catch (e) { if ($("subResult")) $("subResult").textContent = "error: " + e; return; }
  // model picker = the SAME roster as everywhere else
  let models = _modelsCache;
  if (!models || !models.length) {
    try {
      const md = await api("GET", "/api/models");
      models = []; (md.providers || []).forEach(p => (p.models || []).forEach(m =>
        models.push({ ref: m.ref || (p.id + ":" + m.id), id: m.id, provider: p.id, pname: p.name || p.id })));
    } catch (e) { models = []; }
  }
  const groups = {};
  models.forEach(m => { (groups[m.provider] = groups[m.provider] || { name: m.pname, items: [] }).items.push(m); });
  const cur = d.model || "";
  const _opts = (selCur) => Object.keys(groups).map(pid => {
    const g = groups[pid];
    return '<optgroup label="' + _attr(g.name) + '">' + g.items.map(m =>
      '<option value="' + _attr(m.ref) + '"' + (m.ref === selCur ? " selected" : "") + '>' +
      esc(m.ref) + '</option>').join("") + '</optgroup>';
  }).join("");
  sel.innerHTML = '<option value="">auto (router default)</option>' + _opts(cur);
  const fallbackPick = $("subFallbackPick");
  const fallbackNote = $("subFallbackNote");
  _subFallbacks = (d.fallbacks || []).map(f => String(f || "").trim())
    .filter(f => f && f !== cur);
  const currentFallback = _subFallbacks[0] || "";
  if (fallbackPick) {
    let fallbackOptions = _opts(currentFallback);
    if (currentFallback && !models.some(m => m.ref === currentFallback)) {
      fallbackOptions += '<option value="' + _attr(currentFallback) + '" selected>' +
        esc(currentFallback) + " · not in model roster</option>";
    }
    fallbackPick.innerHTML = '<option value="">none</option>' + fallbackOptions;
    fallbackPick.value = currentFallback;
    const extraCount = Math.max(0, _subFallbacks.length - (currentFallback ? 1 : 0));
    // 8d4da57cf3d5: the field says what is configured, not what a menu means.
    if (fallbackNote) fallbackNote.textContent = extraCount
      ? ("+" + extraCount + " more fallback(s) kept in order")
      : "";
    fallbackPick.onchange = () => {
      let ref = String(fallbackPick.value || "").trim();
      const invalid = !!ref && ref === sel.value;
      if (invalid) {
        ref = "";
        fallbackPick.value = "";
      }
      _subFallbacks = ref ? [ref] : [];
      if (fallbackNote) fallbackNote.textContent = invalid
        ? "primary and fallback must differ"
        : (ref ? "saved ✓ (auto)" : "");
      subSaveSoon();
    };
  }
  sel.onchange = () => {
    if (fallbackPick && fallbackPick.value && fallbackPick.value === sel.value) {
      _subFallbacks = _subFallbacks.filter(ref => ref !== sel.value);
      fallbackPick.value = _subFallbacks[0] || "";
      if (fallbackNote) fallbackNote.textContent = fallbackPick.value
        ? "The primary cannot also be a fallback. The next configured fallback stays selected."
        : "Primary and fallback must be different. No fallback selected.";
    }
    subSaveSoon();
  };
  if ($("subDepth")) { $("subDepth").value = d.max_depth ?? 2; $("subDepth").oninput = subSaveSoon; }
  if ($("subParallel")) { $("subParallel").value = d.max_parallel ?? 0; $("subParallel").oninput = subSaveSoon; }
  // 2026-12-14: the per-run spawn budget and the child STEP cap are now editable
  // here (GET echoed them but no input bound them). Both persist through the same
  // overlay writer the panel already uses for the parallel cap.
  if ($("subPerRun")) { $("subPerRun").value = d.max_per_run ?? 0; $("subPerRun").oninput = subSaveSoon; }
  if ($("subMaxSteps")) { $("subMaxSteps").value = d.max_steps ?? 0; $("subMaxSteps").oninput = subSaveSoon; }
  if ($("subRunning")) $("subRunning").value = d.running ?? 0;
  // 8d4da57cf3d5: the context explanation lives in the panel's title tooltip; the
  // config path is the one fact the tooltip does not carry.
  const hd = document.querySelector('.sw-cat[data-cat="subagents"] h2');
  if (hd && d.config_path) hd.title = hd.title.replace(/\s*config:.*$/, "") +
    " config: " + d.config_path;
  _subRoles = d.roles || {};
  // I-1: the canonical read-only surface the panel offers as a role preset (the SAME
  // set a plan-locked session may call) — the ONE source for "a search agent that
  // cannot write". Absent on an older backend: the preset is then simply unavailable.
  _subReadOnly = Array.isArray(d.read_only_tools) ? d.read_only_tools : [];
  subRenderRoles();
  // RH-18: the panel's own ✨ — one draft designs name + brief from the existing roles.
  if ($("subDraftHost")) {
    mountSparkle($("subDraftHost"), "subagent.new", {
      onText: subDraftAgent,
      title: "design a NEW subagent role with AI — it reads every existing role and its prompt, then fills the name and the brief",
    });
  }
}
let _subRoles = {};
let _subReadOnly = [];
let _subFallbacks = [];
/* RH-18: ONE ✨ designs a whole subagent role — name AND brief — from the roles that
   already exist. The reply is one JSON object (`apply: "json"`), so this handler owns
   it: it never overwrites an existing role, it puts the name in the field above and it
   saves through the same auto-save path the rest of the panel uses. */
function subDraftAgent(text, st) {
  let o = null;
  try { o = JSON.parse(String(text || "").trim()); } catch (e) { o = null; }
  if (!o || typeof o !== "object") {
    // A model that wrapped the JSON in prose or a fence: recover the two fields.
    const t = String(text || "");
    const nm = t.match(/"name"\s*:\s*"([^"]+)"/) || t.match(/name\s*:\s*([a-z0-9][a-z0-9-]{1,23})/i);
    const br = t.match(/"brief"\s*:\s*"([\s\S]*?)"\s*[,}]/) || t.match(/brief\s*:\s*([\s\S]+)/i);
    o = { name: nm && nm[1], brief: br && br[1] };
  }
  const name = String((o && o.name) || "").trim().toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 24);
  const brief = String((o && o.brief) || "").replace(/\\n/g, "\n").trim();
  if (name.length < 2 || !brief) {
    const why = "the AI draft carried no usable name/brief";
    if (st) _genState(st, "warn", { title: why, onclick: () => toast(why, "err") });
    return;
  }
  if (_subRoles[name]) {
    // Never overwrite someone else's role: a duplicate name is a silent data loss.
    const why = 'role "' + name + '" already exists — draft again for a different one';
    if (st) _genState(st, "warn", { title: why, onclick: () => toast(why, "err") });
    return;
  }
  // 2026-12-06: the draft also carries the WHEN-TO-CALL trigger and a suggested
  // tools scope (the Smart-Generate hard scope for subagents).
  const trig = String((o && o.trigger) || "").replace(/\\n/g, "\n").trim();
  const tools = Array.isArray(o && o.tools)
    ? o.tools.map(x => String(x || "").trim()).filter(Boolean).slice(0, 24) : [];
  _subRoles[name] = (trig || tools.length)
    ? Object.assign({ brief: brief },
        trig ? { trigger: trig } : {}, tools.length ? { tools: tools } : {})
    : brief;
  if ($("subNewRole")) $("subNewRole").value = name;
  subRenderRoles();
  subSaveSoon();
  if ($("subResult")) $("subResult").textContent = "✓ drafted role: " + name;
  toast("✓ drafted subagent: " + name);
}
function subRoleBrief(v) { return typeof v === "string" ? v : ((v && (v.brief || v.text)) || ""); }
function subRoleTrigger(v) { return (v && typeof v === "object") ? String(v.trigger || "") : ""; }
function subRenderRoles() {
  const box = $("subRolesBox"); if (!box) return;
  const names = Object.keys(_subRoles);
  box.innerHTML = names.length ? "" : '<div class="remaining">no roles yet — add one below</div>';
  names.forEach(name => {
    const row = document.createElement("div"); row.className = "u-mt6";
    // 2026-12-08 (operator, screenshot: "invisible buttons into the subagents settings
    // panel"): the bare ✕ collapsed to nothing. `#settingsWin button.ghost` forces
    // `height:28px; padding:0 10px`, and inside a flex row with no `flex:none` the
    // glyph button was shrunk to a sliver — a control nobody can hit. Give it its own
    // fixed square hit area and keep it out of the flex shrink.
    const del = document.createElement("button"); del.className = "ghost sub-role-del";
    del.style.color = "var(--err)"; del.textContent = "✕";
    del.title = "remove role"; del.onclick = () => { delete _subRoles[name]; subRenderRoles(); subSaveSoon(); };
    const hd = document.createElement("div"); hd.className = "u-df u-g6 u-aic";
    const nm = document.createElement("b"); nm.textContent = name; nm.style.flex = "1";
    hd.appendChild(nm); hd.appendChild(del);
    const ta = document.createElement("textarea");
    ta.style.cssText = "width:100%;min-height:56px;font-size:12px;margin-top:4px;padding:6px;border-radius:8px;border:1px solid var(--line);background:var(--bg2);color:var(--txt)";
    ta.value = subRoleBrief(_subRoles[name]);
    ta.oninput = () => {
      // I-1: a role may be {brief, tools} — editing the brief must not delete
      // the scope this panel does not edit.
      const cur = _subRoles[name];
      _subRoles[name] = (cur && typeof cur === "object")
        ? Object.assign({}, cur, { brief: ta.value }) : ta.value;
      subSaveSoon();
    };
    row.appendChild(hd); row.appendChild(ta);
    // K-5: the ✨ of THIS role's brief — the context names the role and the other
    // roles, so a draft never overlaps a sibling's job. 2026-12-08: moved BELOW the
    // trigger box (ONE sparkle per card now drafts BOTH textboxes — see there).
    // 2026-12-06: the WHEN-TO-CALL line (the delegation router the caller reads),
    // with its own ✨. Editing it must not drop the brief or the tools scope.
    const tg = document.createElement("textarea");
    tg.style.cssText = "width:100%;min-height:30px;font-size:11px;font-style:italic;margin-top:4px;padding:6px;border-radius:8px;border:1px solid var(--line);background:var(--bg2);color:var(--txt2,var(--txt))";
    tg.placeholder = "when to call this role — one sentence (e.g. 'Use proactively for …')";
    tg.setAttribute("aria-label", "when to call role " + name);
    tg.value = subRoleTrigger(_subRoles[name]);
    tg.oninput = () => {
      const cur = _subRoles[name];
      const base = (cur && typeof cur === "object") ? Object.assign({}, cur)
        : { brief: String(cur || "") };
      const v = tg.value.trim();
      if (v) base.trigger = tg.value; else delete base.trigger;
      _subRoles[name] = base;
      subSaveSoon();
    };
    row.appendChild(tg);
    // 2026-12-08 (operator: "why two buttons automate in the subagents panel? one shall
    // make both the edits textboxes"): the role card mounted TWO sparkles (brief AND
    // trigger), each with its own generation surface, so one click filled one box and
    // the operator never knew which of the two to press. ONE button now drafts BOTH
    // boxes: the `subagent.brief` surface carries the role's context either way, and
    // the reply's `trigger` field (already part of the subagent draft contract,
    // see subDraftAgent) fills the trigger line too.
    mountSparkle(row, "subagent.brief", {
      // 2026-12-14: `field` is an ELEMENT everywhere else (`field: _ta` in the
      // Settings sections, `field: f` in the chat pairs) — the mount reads `f.value`
      // to name the ✨ and the fill reads `field().value`. This caller passed the
      // VALUE (`() => ta.value`), so `_f.addEventListener` threw an uncaught
      // TypeError on every Subagents open (4× per render) and the ✨ could never see
      // the box as filled. Bind the element.
      field: ta,
      context: () => ({ role: name }),
      onText: (text, st) => {
        let o = null;
        try { o = JSON.parse(String(text || "").trim()); } catch (e) { o = null; }
        const _brief = o && String(o.brief || "").trim();
        const _trig = o && String(o.trigger || "").trim();
        if (_brief) ta.value = _brief;
        if (_trig) tg.value = _trig;
        // keep the SAME persistence the two inline editors use
        if (_brief || _trig) { ta.oninput(); tg.oninput(); }
        if (!_brief && !_trig && st) _genState(st, "warn", { title: "the draft carried no brief/trigger" });
      },
    });
    // I-1: the role's `tools` list is the ONE switch that makes a role a read-only
    // "search agent" (its callable tools are enforced by `registry.in_scope` on every
    // delegation path) or a full "coding agent" (empty = any enabled tool). It is a
    // plain config param: the field edits it, the preset fills the canonical read-only
    // surface, and the note below states the effective scope. The brief above is left
    // untouched by every edit here (same merge the textareas use).
    const scope = (_subRoles[name] && typeof _subRoles[name] === "object")
      ? (_subRoles[name].tools || []) : [];
    const sc = document.createElement("div"); sc.className = "remaining";
    const ti = document.createElement("input");
    ti.type = "text";
    ti.style.cssText = "width:100%;font-size:11px;margin-top:4px;padding:6px;border-radius:8px;border:1px solid var(--line);background:var(--bg2);color:var(--txt)";
    ti.placeholder = "tool scope — exact names or namespaces, e.g. fs.read, glob, web (empty = any tool)";
    ti.setAttribute("aria-label", "tool scope for role " + name);
    ti.value = scope.join(", ");
    const _writeScope = (clean, syncInput) => {
      const cur = _subRoles[name];
      const base = (cur && typeof cur === "object") ? Object.assign({}, cur)
        : { brief: String(cur || "") };
      if (clean.length) base.tools = clean; else delete base.tools;
      _subRoles[name] = base;
      if (syncInput) ti.value = clean.join(", ");
      sc.textContent = clean.length
        ? "tools restricted to: " + clean.join(", ")
        : "no tool restriction (role may call any enabled tool)";
      subSaveSoon();
    };
    const _parseTools = (s) => {
      const out = [];
      String(s || "").split(/[\s,]+/).forEach(x => { x = x.trim(); if (x && !out.includes(x)) out.push(x); });
      return out;
    };
    ti.oninput = () => _writeScope(_parseTools(ti.value), false);
    const btns = document.createElement("div"); btns.className = "u-df u-g6 u-mt6";
    const ro = document.createElement("button"); ro.className = "ghost"; ro.textContent = "read-only";
    ro.title = "preset the canonical read-only surface — a search agent that cannot write";
    ro.onclick = () => {
      if (!_subReadOnly.length) { toast("read-only preset unavailable"); return; }
      _writeScope(_subReadOnly.slice(), true);
    };
    const full = document.createElement("button"); full.className = "ghost"; full.textContent = "full";
    full.title = "clear the scope — the role may call any enabled tool";
    full.onclick = () => _writeScope([], true);
    btns.appendChild(ro); btns.appendChild(full);
    sc.textContent = scope.length
      ? "tools restricted to: " + scope.join(", ")
      : "no tool restriction (role may call any enabled tool)";
    row.appendChild(ti); row.appendChild(btns); row.appendChild(sc); box.appendChild(row);
  });
}
function subAddRole() {
  const i = $("subNewRole"); if (!i) return;
  const name = (i.value || "").trim();
  if (!name) { toast("role name required"); return; }
  if (_subRoles[name] === undefined) _subRoles[name] = "";
  i.value = ""; subRenderRoles(); subSaveSoon();
}
let _subSaveTimer = null;
function subSaveSoon() {
  clearTimeout(_subSaveTimer);
  // RH-22: clear the id when it FIRES, so "a save is pending" is a real question for
  // the backend-sync guard below (a fired timer keeps its id otherwise).
  _subSaveTimer = setTimeout(() => { _subSaveTimer = 0; saveSubagents(false); }, 700);
}
/* 2026-12-05 (operator): "the config files and the webui shall be real time synced".
   The general counterpart of `subagentsSyncFromBackend`: ONE reloader for the whole
   Settings window. When a writer that is NOT this panel changes a config file — the
   API, the CLI, another agent, or a hand edit the server's config-watch announces —
   the VISIBLE panel re-reads it. It never steals an edit in progress: it waits while
   a field inside the window has focus or one of our own changes is still pending, and
   it leaves the Subagents panel to RH-22 below. */
let _setSyncTimer = 0;
function settingsSyncFromBackend(ev) {
  const w = (typeof settingsWin === "function") ? settingsWin() : null;
  if (!w || w.hidden) return;                               // not looking at Settings
  if (Date.now() - _lastCfgSaveAt < 1500) return;           // our OWN save just landed
  const ae = document.activeElement;
  if (ae && w.contains(ae)) return;                         // the operator is typing in it
  if (document.querySelector(".config-save.dirty")) return; // one of ours is pending
  const cur = localStorage.getItem("sf_settings_cat") || "models";
  if (cur === "subagents") return;                          // RH-22 reloads that one
  clearTimeout(_setSyncTimer);
  _setSyncTimer = setTimeout(() => {
    if (typeof settingsCategory !== "function") return;
    const w2 = (typeof settingsWin === "function") ? settingsWin() : null;
    const ae2 = document.activeElement;
    if (!w2 || w2.hidden) return;
    if (ae2 && w2.contains(ae2)) return;
    if (document.querySelector(".config-save.dirty")) return;
    settingsCategory(cur);
  }, 400);
}
/* RH-22: follow a BACKEND write of the subagent policy. `config/subagents.yaml` has
   writers that never touch this panel (A1's `webui.configure target='subagents'`, the
   CLI, the Orbit deck); when one of them publishes `settings.changed` / `config.saved`
   the panel must re-read it. It refreshes only when it is the VISIBLE panel and nobody
   is in it, so a debounced auto-save and a half-typed brief are never stolen. */
function subagentsSyncFromBackend(ev) {
  const f = String((ev && (ev.file || ev.name)) || "");
  // 2026-12-14: a save from this panel lands in `subagents.overlay.yaml` (the
  // overlay writer) while a hand/CLI edit lands in `subagents.yaml`; the config
  // watch publishes the BASENAME of whichever changed. Accept BOTH — filtering out
  // the overlay name meant a save in one window never refreshed another.
  if (f && f !== "subagents.yaml" && f !== "subagents.overlay.yaml") return;
  const panel = document.querySelector('.sw-cat[data-cat="subagents"]');
  if (!panel || panel.hidden) return;
  if (_subSaveTimer) return;                        // a save of ours is in flight
  const ae = document.activeElement;
  if (ae && panel.contains(ae)) return;             // the operator is editing it
  loadSubagents();
}
async function saveSubagents(reload = true) {
  const primary = $("subModel") ? $("subModel").value : "";
  const body = {
    model: primary,
    fallbacks: (_subFallbacks || []).filter(f => f && f !== primary),
    max_parallel: $("subParallel") ? Number($("subParallel").value || 0) : 0,
    roles: _subRoles || {},
  };
  // 2026-12-14: only send these two when their inputs exist — a missing field must
  // never persist a 0 (which the backend would floor to an unintended value).
  if ($("subPerRun")) body.max_per_run = Number($("subPerRun").value || 0);
  if ($("subMaxSteps")) body.max_steps = Number($("subMaxSteps").value || 0);
  const r = await api("POST", "/api/subagents", body);
  if ($("subResult")) $("subResult").textContent = r.error ? ("error: " + r.error) : "saved ✓ (auto)";
  // depth lives in tools.yaml runtime; save it through the tools endpoint too
  if ($("subDepth")) {
    try { await api("POST", "/api/tools", { runtime: { subagent_max_depth: Number($("subDepth").value || 0) } }); } catch (e) {}
  }
  if (reload) loadSubagents();   // an explicit save re-syncs; the auto-save must NOT (would steal focus)
}
function moveSettingsCats() {
  const main = $("swMain"); if (!main) return;
  document.querySelectorAll("#inspector .sw-cat").forEach(el => main.appendChild(el));
}
moveSettingsCats();

// M3: module exports
export { SETTINGS_CATS, THEMES, renderThemeGrid, applyTheme, applyBold, _diagLoadSeq, _diagRefreshTimer, scheduleDiagnosticsRefresh, renderDiagnostics, loadDiagnostics, HEALTH_TONE, _healthDot, runHealthChecks, loadHealth, renderHealth, _whCache, _whArgs, loadWebhooks, webhookEdit, saveWebhook, _showWebhookSecret, copyWebhookSecret, webhookToggle, webhookRotate, webhookDelete, webhookDeliveries, settingsWin, _paintKbSessionBtn, panelLabel, gotoSubagents, gotoOrchestrate, settingsCategory, buildSettingsWin, _applySettingsGeom, loadCommandsPanel, saveCommand, deleteCommand, loadChannelsPanel, tgSetup, tgPair, tgPost, loadConnectorsPanel, installConnector, testConnector, openSettings, closeSettings, toggleSettings, _clampBox, dragify, _winRestore, resizify, loadRouting, saveCompactionModel, saveArchitectModel, saveRoleModel, toggleProvidersCard, _applyProvidersCollapsed, _genSurfaces, loadGenSurfaces, genSurface, _automateAllowed, _generateAllowed, _genState, _genApply, runGenerate, SPARK_SVG, genBar, mountSparkle, makeAutomateWidget, SETTINGS_GEN, mountStaticSparkles, loadBlackboard, bbPost, bbDeleteEntry, bbClearAll, runSwarm, loadSubagents, _subRoles, _subReadOnly, _subFallbacks, subDraftAgent, subRoleBrief, subRoleTrigger, subRenderRoles, subAddRole, _subSaveTimer, subSaveSoon, _setSyncTimer, settingsSyncFromBackend, subagentsSyncFromBackend, saveSubagents, moveSettingsCats };

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { applyBold, applyTheme, bbClearAll, bbDeleteEntry, bbPost, closeSettings, copyWebhookSecret, gotoOrchestrate, gotoSubagents, loadBlackboard, loadWebhooks, openSettings, runHealthChecks, runSwarm, saveArchitectModel, saveCommand, saveCompactionModel, saveRoleModel, saveWebhook, settingsCategory, subAddRole, toggleProvidersCard, toggleSettings, webhookDelete, webhookDeliveries, webhookEdit, webhookRotate, webhookToggle });
