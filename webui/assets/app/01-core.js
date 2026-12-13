// M3: LEAF module — no imports, so this body evaluates FIRST in the graph and its
// let/const exports can never be in a TDZ for cyclic importers. The four names it
// needs from downstream modules arrive through the registry R (populated by their
// home modules) via the delegations below; call sites are unchanged.
const R = {};
function _attr(...a) { return R._attr(...a); }
function esc(...a) { return R.esc(...a); }
function _showJobDetail(...a) { return R._showJobDetail(...a); }
function _showJobThread(...a) { return R._showJobThread(...a); }
function _openAgentRef(...a) { return R._openAgentRef(...a); }
function _refMenu(...a) { return R._refMenu(...a); }

// M3: function declaration (not const) — hoisted across the module graph, so cyclic importers never hit a TDZ on $.
function $(id) { return document.getElementById(id); }
/* 2026-12-13 (operator: *"still problems … slow"*): is the RIGHT inspector on screen?
   It is a fixed aside whose SECTION classes (`insp-open`) and section bodies persist
   while the whole panel is shut, so `body.hidden` alone is NOT visibility — on the
   phone's sessions view `_gitOpen()` read true with the inspector off-screen and a
   session switch fetched /api/git/* for a surface nobody could see. One predicate,
   shared by the switch's panel fill and `_gitOpen` (leaf module: no import cycle). */
function _inspVisible() {
  const el = document.getElementById("inspector");
  if (!el || el.hidden) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}
/* 2026-12-02: ONE drawn-icon vocabulary — the fix 4872b8b231d7 named ("an icon is not an
   emoji", craft-floor). Every icon inherits currentColor and matches the tabbar's
   24x24 / 1.8-stroke set, so the palette, the composer menus, the doc cards and the
   chips stop painting colour emoji that ignore the theme. The `/` catalogue icons
   arrive from the SERVER (src/longrun/core/slash.py) as legacy emoji, so `iconHTML()`
   normalises BOTH a name and a known emoji to the SAME svg — one control point, no
   second truth. Any other value is escaped as text, so a text glyph still works. */
const UI_ICON = {
  map: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.1 5.55a2 2 0 0 0 1.8 0l3.6-1.83A1 1 0 0 1 21 4.62v12.76a1 1 0 0 1-.55.9l-4.55 2.27a2 2 0 0 1-1.8 0l-4.2-2.1a2 2 0 0 0-1.8 0l-3.66 1.83A1 1 0 0 1 3 19.38V6.62a1 1 0 0 1 .55-.9l4.56-2.27a2 2 0 0 1 1.79 0z"/><path d="M15 5.76v15"/><path d="M9 3.24v15"/></svg>',
  ruler: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.41 2.41 0 0 1 0-3.4l2.6-2.6a2.41 2.41 0 0 1 3.4 0Z"/><path d="m14.5 12.5 2-2"/><path d="m11.5 9.5 2-2"/><path d="m8.5 6.5 2-2"/><path d="m17.5 15.5 2-2"/></svg>',
  box: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/></svg>',
  puzzle: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19.44 7.85c-.05.32.06.65.29.88l1.57 1.57c.47.47.7 1.08.7 1.7s-.23 1.23-.7 1.7l-1.61 1.61a.98.98 0 0 1-.84.28c-.47-.07-.8-.48-.97-.93a2.5 2.5 0 1 0-3.21 3.21c.45.17.86.5.93.97a.98.98 0 0 1-.28.84l-1.61 1.61a2.4 2.4 0 0 1-1.7.71 2.4 2.4 0 0 1-1.7-.71l-1.57-1.57a1.03 1.03 0 0 0-.88-.29c-.49.07-.84.5-1.02.97a2.5 2.5 0 1 1-3.24-3.24c.46-.18.9-.53.97-1.02a1.03 1.03 0 0 0-.29-.88l-1.57-1.57A2.4 2.4 0 0 1 2 12c0-.62.24-1.23.71-1.7L4.23 8.77c.24-.24.58-.35.92-.3.51.08.88.53 1.07 1.01a2.5 2.5 0 1 0 3.26-3.26c-.48-.2-.93-.56-1.01-1.07-.05-.34.06-.68.3-.92l1.53-1.53A2.4 2.4 0 0 1 12 2c.62 0 1.23.24 1.7.71l1.57 1.57c.23.23.56.34.88.29.49-.07.84-.5 1.02-.97a2.5 2.5 0 1 1 3.24 3.24c-.46.18-.9.53-.97 1.02Z"/></svg>',
  plug: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/></svg>',
  folder: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h3.1l2 2h7.9A2.5 2.5 0 0 1 21 9.5v7A2.5 2.5 0 0 1 18.5 19h-13A2.5 2.5 0 0 1 3 16.5Z"/></svg>',
  file: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z"/><path d="M14 3v5h5"/></svg>',
  up: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg>',
  plus: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14"/><path d="M5 12h14"/></svg>',
  /* chip-skill-ui: the five families a skill name can name (search / branch / check /
     mic / brain / paint) had NO drawn glyph, so the per-skill mapping below could only
     have painted a colour emoji — which ignores the theme and is what 4872b8b231d7
     ratchets. They join the same vocabulary instead: same 24x24 grid, same 1.8 stroke,
     currentColor, so `skillGlyph()` never has to leave the drawn set. */
  stone: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m14 12-8.5 8.5a2.12 2.12 0 1 1-3-3L11 9"/><path d="M15 13 9 7l4-4 6 6Z"/></svg>',
  search: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>',
  branch: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 3v12"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/></svg>',
  check: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>',
  mic: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></svg>',
  brain: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 3a3 3 0 0 0-3 3 3 3 0 0 0-1 5.83V15a3 3 0 0 0 3 3 3 3 0 0 0 3 3V3Z"/><path d="M15 3a3 3 0 0 1 3 3 3 3 0 0 1 1 5.83V15a3 3 0 0 1-3 3 3 3 0 0 1-3 3V3Z"/></svg>',
  /* 2026-12-13: three families the shell painted as colour emoji had no drawn
     glyph (a delete control, a reveal control, a pinned marker). They join the
     SAME vocabulary — same grid, stroke and currentColor — so no call site has
     to leave it for an emoji. */
  trash: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/></svg>',
  eye: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>',
  pin: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 17v5"/><path d="M9 3h6l-1 7 3 3v2H7v-2l3-3-1-7Z"/></svg>',
  paint: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="13.5" cy="6.5" r="1.5"/><circle cx="17.5" cy="10.5" r="1.5"/><circle cx="8.5" cy="7.5" r="1.5"/><circle cx="6.5" cy="12.5" r="1.5"/><path d="M12 2a10 10 0 0 0 0 20c.83 0 1.5-.67 1.5-1.5 0-.39-.15-.74-.39-1.01-.23-.26-.38-.61-.38-.99 0-.83.67-1.5 1.5-1.5H16a6 6 0 0 0 6-6c0-4.42-4.48-8-10-8Z"/></svg>',
};
/* the legacy chrome emoji -> name (written as \u escapes so the file itself stays
   free of astral characters — the 4872b8b231d7 ratchet counts them in this file). */
const _ICON_EMOJI = {
  "\uD83D\uDDFA": "map", "\uD83D\uDCD0": "ruler",
  "\uD83E\uDDF1": "box", "\uD83E\uDDE9": "puzzle", "\uD83D\uDD0C": "plug",
  "\uD83D\uDCC1": "folder", "\uD83D\uDCC4": "file",
};
function uiIcon(name) { return UI_ICON[name] || ""; }
/* 2decf525fbe8: the static markup cannot call uiIcon at parse time, so the two trigger
   buttons that used to paint a colour emoji are redrawn with the same folder
   glyph the browsers' rows use. */
if ($("nsBrowse")) $("nsBrowse").innerHTML = uiIcon("folder");
/* 2026-12-02 (operator: "why slash commands in the chat cause this horrible noise …
   it's skill loading all the text noise or what else?"): a caller may hand over the
   DRAWN icon itself (`uiIcon("map")`) instead of its name — the `/` table does. The
   old `esc()` painted the whole `<svg …>` source into the menu, so typing `/` filled
   the popover with markup. Only OUR OWN literals pass through: an unknown `<svg …>`
   (a plugin manifest) is still escaped as text. */
const _ICON_SVG = Object.keys(UI_ICON).map(k => UI_ICON[k]);
function iconHTML(v) {
  v = (v == null ? "" : String(v));
  if (_ICON_SVG.indexOf(v) >= 0) return v;
  const name = UI_ICON[v] ? v : _ICON_EMOJI[v];
  return name ? UI_ICON[name] : esc(v);
}
/* chip-skill-ui: ONE glyph per skill NAME, derived here beside the vocabulary so the
   composer chip and the `/` menu cannot disagree (`/caveman` and `/plan` used to paint
   the SAME puzzle). First keyword that is a SUBSTRING of the lowercased name wins;
   with no match a tiny hash of the name picks from EXISTING keys, so a name keeps its
   glyph across renders and reloads and there is no Math.random in a render path.
   Returns what `iconHTML()` already accepts: the `uiIcon()` svg, never a copy of it. */
const _SKILL_GLYPHS = [
  ["caveman", "stone"], ["plan", "map"], ["spec", "ruler"],
  ["review", "search"], ["audit", "search"], ["lint", "search"],
  ["git", "branch"], ["evolve", "branch"],
  ["test", "check"], ["battery", "check"],
  ["doc", "file"], ["readme", "file"],
  ["voice", "mic"], ["stt", "mic"], ["tts", "mic"], ["mic", "mic"],
  ["memory", "brain"], ["knowledge", "brain"], ["kb", "brain"],
  ["web", "paint"], ["ui", "paint"], ["css", "paint"],
  ["model", "puzzle"], ["provider", "puzzle"], ["llm", "puzzle"],
  ["skill", "puzzle"], ["skillpack", "puzzle"],
];
const _SKILL_FALLBACK = ["puzzle", "box", "file", "folder", "map", "ruler"];
function skillGlyph(name) {
  const n = String(name == null ? "" : name).toLowerCase();
  for (let i = 0; i < _SKILL_GLYPHS.length; i++) {
    if (n.indexOf(_SKILL_GLYPHS[i][0]) >= 0) return uiIcon(_SKILL_GLYPHS[i][1]);
  }
  let h = 0;
  for (let i = 0; i < n.length; i++) h = (h * 31 + n.charCodeAt(i)) >>> 0;
  return uiIcon(_SKILL_FALLBACK[h % _SKILL_FALLBACK.length]);
}
/* JAG-229: numeric settings inputs must never silently become 0/NaN when the
   user clears a field or types junk. `+""` is 0 and `+"abc"` is NaN, which the
   backend stores verbatim (NaN -> JSON null). Always coerce with a fallback. */
function numField(id, fallback) {
  const el = $(id);
  if (!el) return fallback;
  const v = parseFloat(el.value);
  return Number.isFinite(v) ? v : fallback;
}
let sessionId = localStorage.getItem("sf_session") || null;
let TOKEN = localStorage.getItem("sf_token");
let curThink = null, curAns = null, feedSince = 0;
/* JAG-287: human ids. AX = the AGENT — every session is a full-harness agent —
   and AX.nY is its todo Y (Y = the numeric part of the node id). The letter J is
   reserved for JOBS and T for TEAMS; todos use `n` so neither collides. */
let curJob = null;
function _todoid(node) {
  const y = String((node && node.id) || "").replace(/\D+/g, "");
  // bb3c440cabf6/EV-30: the label owner resolves against the roster (single source of
  // truth). Every session IS an agent, so the prefix is always its A<n> id; the
  // old plain-session fallback (J180.n87) is gone with the session sequence.
  const own = (R._agents && sessionId && R._agents[sessionId] && R._agents[sessionId].id) || null;
  return (own || (curJob ? "A" + curJob : "A?")) + (y ? ".n" + y : "");
}
/* JAG-299: the JOB (JN) a step was created for, when a job scoped it. Lets the
   coordinator's list tell J2's steps apart from J3's instead of one blend. */
function _nodeJob(n) { return (n && n.jid) ? ("J" + String(n.jid).replace(/^J/i, "")) : ""; }
function _nodeSub(n) { return (n && n.subjob) ? String(n.subjob) : ""; }
/* 670b74bf0bd6: full store id for a job or subjob chip (J17 / J17.4) — the registry is
   keyed with the J, so a stripped id looks up nothing. */
function _fullJ(id) {
  const s = String(id == null ? "" : id).trim();
  if (/^\d+(\.\d+)*$/.test(s)) return "J" + s;
  const m = s.match(/^[jJ](\d+(\.\d+)*)$/);
  return m ? "J" + m[1] : s;
}
/* v906 (operator: "in chat session anche no vedo collegamenti e indicazioni di
   jobs/subjobs, li vedo invece nel RH panel"): the ids a step belongs to are the
   SAME object in every list that shows it — the Sessions rail and the chat card.
   ONE builder, so `A88.n2 · J30 · J30.3` can never appear in one and be missing
   in the other. Job and subjob are different entities: the job chip opens the
   job, the subjob chip opens the parent focused on that subjob's row. */
function _nodeIds(n) {
  const chip = (id, colour, what) =>
    `<span class="jt jt-job" data-job="${_attr(_fullJ(id))}" style="color:${colour};font-size:10px;cursor:pointer;text-decoration:underline dotted" title="${_attr(what)}">${esc(id)}</span>`;
  return `<span class="tcid" title="node id ${_attr(n.id)}">${esc(_todoid(n))}</span>`
    + (n.jid ? chip(_nodeJob(n), "var(--acc2)",
                    "job " + _nodeJob(n) + " — click for job text + open in Control Jobs") : "")
    + (n.subjob ? chip(_nodeSub(n), "var(--info)",
                       "subjob " + _nodeSub(n) + " (embodies this todo) — click for its row + open in Control Jobs") : "");
}
/* ONE click wiring for the chips, whatever list they were rendered into: the row
   click still shows the todo, the chip click shows the job (stopPropagation so the
   two never fight — inside a <summary> the chip click must not toggle the group).
   2026-12-13 (operator: *"no interactive hyperlink on jobs and AGENTS … the menu,
   left double click shall open the session"*): an AGENT chip opens its chat on a
   LEFT DOUBLE-CLICK (a single click only selects — the deck's own agent gesture),
   while a JOB chip keeps the single-click thread. The right-click MENU is served by
   the ONE document net below, so a chip painted anywhere (including inside a
   `<pre>` output, where the SPA's object dispatcher deliberately bails) still gets
   it — no second wiring path. */
function _wireJobChips(box, n) {
  if (!box) return;
  box.querySelectorAll(".jt-job").forEach(j => {
    j.dataset.jwired = "1";
    j.onclick = (e) => { e.stopPropagation(); if (j.dataset.job) _showJobThread(j.dataset.job, n); };
  });
  box.querySelectorAll(".jt-agent").forEach(a => {
    a.dataset.awired = "1";
    a.ondblclick = (e) => { e.preventDefault(); e.stopPropagation(); if (a.dataset.agent) _openAgentRef(a.dataset.agent); };
  });
}
/* 2026-12-10 (operator: "clicking the hyperlinked job id anywhere shall open the
   job panel"): the per-box wiring above covers every call site that remembers to
   wire — this document-level net covers the ones that forget. A chip that was
   Wired carries data-jwired and keeps its own handler; ONLY an unwired chip
   reaches the net, so a click can never open the thread twice.
   2026-12-13: the net also serves the AGENT double-click and the ONE right-click
   MENU for both kinds (capture phase, so it wins over the SPA object dispatcher
   and also reaches a chip inside a `<pre>`/`<code>` — a command's J/A id is exactly
   where the operator wants the relations). */
if (typeof window !== "undefined" && !window.__jobClickNet) {
  window.__jobClickNet = true;
  document.addEventListener("click", (e) => {
    const t = e.target && e.target.closest ? e.target.closest(".jt-job") : null;
    if (!t || !t.dataset || !t.dataset.job || t.dataset.jwired) return;
    e.stopPropagation();
    _showJobThread(t.dataset.job);
  }, true);
  document.addEventListener("dblclick", (e) => {
    const t = e.target && e.target.closest ? e.target.closest(".jt-agent") : null;
    if (!t || !t.dataset || !t.dataset.agent || t.dataset.awired) return;
    e.preventDefault(); e.stopPropagation();
    _openAgentRef(t.dataset.agent);
  }, true);
  document.addEventListener("contextmenu", (e) => {
    const t = e.target && e.target.closest ? e.target.closest(".jt-job, .jt-agent") : null;
    if (!t || !t.dataset) return;
    const isAgent = t.classList.contains("jt-agent");
    const id = isAgent ? t.dataset.agent : t.dataset.job;
    if (!id) return;
    e.preventDefault(); e.stopPropagation();
    _refMenu(e, isAgent ? "agent" : "job", id);
  }, true);
}
/* JAG-668 (operator: *"whenever a job number appears in the text, make it a clickable
   link in any part of the code … clicking it must open that job — not the old
   single-shot view but the thread"*): ONE linkifier for job numbers that appear as
   PLAIN TEXT — chat messages, tool cards, job/reply banners. It rewrites `J17` and
   `J17.4` into the SAME `.jt` chip `_nodeIds` already emits, so one click handler
   (`_wireJobChips`) serves every surface and there is no second truth.

   IDEMPOTENT and SAFE on already-escaped HTML: it skips anything inside a TAG
   (attributes such as href, data- and class, and existing .jt-job spans) plus
   <code>/<pre> blocks, because a job number inside a command or a diff is DATA the
   operator may want to copy, not a link. Running it twice cannot double-wrap: the
   skip test rejects text that is already inside a `.jt-job` chip.

   It takes and returns HTML that has ALREADY been escaped by `esc()`, and only ever
   emits `_attr`/`esc`-guarded output, so it adds no injection surface. */
function _linkJobs(html, agents) {
  const src = String(html == null ? "" : html);
  const wantA = !!agents;
  if (!src || !(/J\d/.test(src) || (wantA && /A\d/.test(src)))) return src;
  let out = "", i = 0, inCode = 0;
  // Walk TAG by TAG: text between tags is the only region we may rewrite, and a
  // <code>/<pre> region is suppressed even between tags.
  const tagRe = /<\/?([a-zA-Z][\w-]*)[^>]*>/g;
  let m;
  const _emitText = (txt) => {
    if (inCode > 0) { out += txt; return; }
    // 2026-12-13 (operator: *"no interactive hyperlink on jobs and AGENTS"*): the
    // SAME walk links AGENT ids (`A121`) too — opt-in (`agents`) so the classic
    // job-only call sites keep their exact output. A `J…` token becomes the same
    // `.jt-job` chip as before; an `A…` token becomes a `.jt-agent` chip whose
    // DOUBLE-CLICK opens that agent's chat (the deck's own agent gesture) and whose
    // RIGHT-CLICK opens the ONE relations menu (`_refMenu`).
    out += txt.replace(/\bJ\d+(?:\.\d+)?\b|\bA\d{2,5}\b/g, (tok) => {
      if (/^J/i.test(tok)) {
        return `<span class="jt jt-job" data-job="${_attr(_fullJ(tok))}" ` +
          `style="color:var(--acc2);cursor:pointer;text-decoration:underline dotted" ` +
          `title="${_attr("job " + _fullJ(tok) + " — click to open the job thread · right-click for actions")}">${esc(tok)}</span>`;
      }
      if (!wantA) return tok;
      const A = tok.toUpperCase();
      return `<span class="jt jt-agent" data-agent="${_attr(A)}" ` +
        `style="color:var(--info);cursor:pointer;text-decoration:underline dotted" ` +
        `title="${_attr("agent " + A + " — double-click to open its chat · right-click for actions")}">${esc(A)}</span>`;
    });
  };
  while ((m = tagRe.exec(src)) !== null) {
    _emitText(src.slice(i, m.index));
    const name = String(m[1] || "").toLowerCase();
    if (name === "code" || name === "pre") {
      if (m[0][1] === "/") inCode = Math.max(0, inCode - 1); else inCode++;
    }
    out += m[0];
    i = m.index + m[0].length;
  }
  _emitText(src.slice(i));
  return out;
}
/* JAG-668b (operator: "il link non funziona non apre nulla"): a chip produced by
   `_linkJobs` is DEAD unless something attaches the click handler. That wiring used
   to live at each call site, so the ONE call site that forgot it (the assistant
   markdown bubble, 21-diff-markdown.js) shipped unclickable chips that only LOOKED
   like links. The rule is ONE place that both links and wires: `_linkJobsIn` writes
   the linked HTML into the element and attaches `_wireJobChips` in the same breath.
   A future call site cannot wire nothing. */
function _linkJobsIn(el, agents) {
  if (!el) return el;
  try { el.innerHTML = _linkJobs(el.innerHTML, agents); } catch (e) {}
  _wireJobChips(el);
  return el;
}

/* 2026-12-13 (operator: an AgentCall completion renders as three one-word
   columns): a LONG job notice (the FINISHED/ENDED banner, ~500 chars + job
   chips) was stuffed into `.hnote` — a one-line flex ROW — so every text run
   and every J-chip became a squeezed flex item. Long notices get a real
   collapsible card instead (one row per worker, the Orbit ledger rhythm);
   one-liners keep the hnote (the caller decides by length, this only builds).
   Pure builder: `document` only at call time, text via textContent (never
   innerHTML), chips come later from the caller's `_linkJobsIn`. */
function _jobNotice(prefix, body) {
  const text = String(body == null ? "" : body);
  const lines = text.split("\n");
  if (text.length < 200 && lines.length < 3) return null;
  const det = document.createElement("details");
  det.className = "hnote-job";
  det.open = true;
  const sum = document.createElement("summary");
  sum.className = "hnote-job-h";
  const hm = text.match(/\bjob\s+(J\d+(?:\.\d+)?)\b.*?\b(FINISHED|ENDED)\b.*?status:\s*(\S+)/i);
  const workers = [];
  let aim = "";
  lines.forEach(ln => {
    const m = ln.match(/^(\S+)\s+\((done|failed)\):\s*(.*)$/);
    if (m) { workers.push({ agent: m[1], state: m[2], digest: m[3] }); return; }
    if (/^Aim:\s*/.test(ln) && !aim) aim = ln.replace(/^Aim:\s*/, "");
  });
  const wtxt = workers.length ? " · " + workers.length + " worker" + (workers.length === 1 ? "" : "s") : "";
  if (hm) sum.textContent = String(prefix || "") + hm[1] + " " + hm[2] + " · " + hm[3] + wtxt;
  else sum.textContent = (String(prefix || "") + lines[0]).slice(0, 120);
  det.appendChild(sum);
  const box = document.createElement("div");
  box.className = "hnote-job-b";
  let rows = 0;
  if (aim) {
    const a = document.createElement("div");
    a.className = "hnote-job-aim";
    a.textContent = "Aim: " + aim;
    box.appendChild(a); rows++;
  }
  workers.forEach(w => {
    const row = document.createElement("div");
    row.className = "hnote-job-w";
    const hd = document.createElement("div");
    hd.className = "hnote-job-wa " + (w.state === "done" ? "ok" : "err");
    hd.textContent = w.agent + " · " + w.state;
    const dg = document.createElement("div");
    dg.className = "hnote-job-wd";
    dg.textContent = w.digest.length > 300 ? w.digest.slice(0, 300) + "…" : w.digest;
    if (w.digest.length > 300) dg.title = w.digest;
    row.appendChild(hd); row.appendChild(dg);
    box.appendChild(row); rows++;
  });
  lines.forEach(ln => {
    if (!/^(Open the job thread:|Error:|Workers that did NOT deliver:|Delivery:)/.test(ln)) return;
    const r = document.createElement("div");
    r.className = "hnote-job-row";
    r.textContent = ln;
    box.appendChild(r); rows++;
  });
  if (!rows) {
    const r = document.createElement("div");
    r.className = "hnote-job-row";
    r.textContent = text;
    box.appendChild(r);
  }
  det.appendChild(box);
  return det;
}

/* Approval-card decomposition (2026-12-08). The card the operator saw printed the
   SAME string three times — `what` (= summary = headline+reason), a `change:` line
   repeating the headline, and a `reason:` line repeating the reason — and cut the
   reason mid-word (`... Thre`). Two rules fix it, both mechanical:
     1. each fact is rendered by EXACTLY ONE line (intent / change / impact / reason);
     2. a reason that only repeats the change is DROPPED, not printed twice.
   The decomposition is a PURE function of the payload, so it lives in this
   import-free leaf module and is unit-testable without a browser (the acceptance
   test imports this file under a DOM stub and asserts the rendered markup). */
function _sameFact(a, b) {
  const norm = s => String(s == null ? "" : s).replace(/\s+/g, " ").trim().toLowerCase();
  const x = norm(a), y = norm(b);
  if (!x || !y) return false;
  if (x === y) return true;
  // The stored `summary` is `headline — reason`, so the reason is CONTAINED in it,
  // not a PREFIX of it — a prefix test alone never matched and the reason printed
  // twice, which is the duplication the operator read. Containment either way, with
  // a floor so a very short reason cannot swallow every line it is compared to.
  const short = x.length <= y.length ? x : y;
  const long = x.length <= y.length ? y : x;
  return short.length >= 24 && long.indexOf(short) !== -1;
}
function approvalChangeText(a) {
  const dl = (a && a.delta) || {};
  if (!dl || !dl.field) return "";
  const bits = [];
  const add = (dl.add || []).length, rem = (dl.remove || []).length;
  if (add) bits.push("add " + add + " rule(s)");
  if (rem) bits.push("remove " + rem + " rule(s)");
  if (dl.value !== undefined && dl.value !== null) bits.push("value " + JSON.stringify(dl.value));
  return dl.target + "." + dl.field + " — " + (bits.join(" · ") || "no change");
}
function approvalCardParts(a) {
  const d = a || {};
  const change = approvalChangeText(d);
  const intent = String(d.summary || "").trim();
  // The reason is shown ONLY when it adds information the intent and the change do
  // not already carry. `summary` is `content[:200]` = headline + reason, so the
  // stored reason is a PREFIX of it on every optimizer proposal — printing it again
  // was the duplication the operator read twice.
  const reason = String(d.reason || "").trim();
  const keepReason = !!reason && !_sameFact(reason, intent) && !_sameFact(reason, change);
  return {
    kind: d.kind === "improvement" ? "improvement" : "tool",
    tool: String(d.tool || ""),
    id: String(d.id || ""),
    intent: intent || "no description recorded",
    change: change,
    impact: String((d.impact || {}).summary || ""),
    reason: keepReason ? reason : "",
    detail: String(d.detail || ""),
  };
}

function approvalCardHTML(a, escFn) {
  const P = approvalCardParts(a);
  const E = typeof escFn === "function" ? escFn : (s => String(s == null ? "" : s));
  const extra = [
    P.reason ? "reason: " + P.reason : "",
    a && a.draft && a.summary ? "draft: " + a.draft : ""
  ].filter(Boolean).join(" · ");
  const detail = String((a && a.detail) || "");
  const more = (detail && detail.length > String((a && a.summary) || "").length)
    ? '<details style="font-size:11px;color:var(--dim);margin-top:4px"><summary style="cursor:pointer">full text</summary>' +
      '<div style="white-space:pre-wrap;word-break:break-all;margin-top:4px">' + E(detail) + "</div></details>"
    : "";
  return `<div style="font-size:11px;color:var(--dim)">${E(P.kind)} · ${E(P.tool)} · ${E(P.id)}</div>
      <div style="margin:4px 0;white-space:pre-wrap;word-break:break-all">${E(P.intent)}</div>` +
    (P.change ? `<div style="margin:4px 0;font-size:11px;color:var(--warn,#b26a00);white-space:pre-wrap;word-break:break-all">${E("change: " + P.change)}</div>` : "") +
    (P.impact ? `<div style="margin:4px 0;font-size:11px;color:var(--warn,#b26a00);white-space:pre-wrap;word-break:break-all">${E(P.impact)}</div>` : "") +
    (extra ? `<div style="font-size:11px;color:var(--dim);white-space:pre-wrap;word-break:break-all">${E(extra)}</div>` : "") +
    more;
}

/* The Cost panel's per-AGENT breakdown (2026-12-10). Operator: *"nella scheda su
   budget vorrei vedere che agente ho chiamato … e CON CHE LLM"*. It lives in this
   import-free leaf module for the same reason the approval card does: the markup
   is a PURE function of the payload, so an acceptance test can render the SHIPPED
   string under a DOM stub instead of grepping the source. `renderCosts` calls it,
   so the tested code IS the shipped code.

   `roles` is `by_role` from `GET /api/costs` (role -> bucket). The names come from
   the LEDGER, never a hardcoded list. The model(s) come from the bucket's `models`
   map (model -> calls) — one model reads as its name, several as "N models" with
   the full list in the tooltip, the same convention the run header already uses. */
function costRoleBlockHTML(roles, escFn, shortFn) {
  const E = typeof escFn === "function" ? escFn : (s => String(s == null ? "" : s));
  const S = typeof shortFn === "function" ? shortFn : (s => String(s == null ? "?" : s));
  const money = (v) => (v == null || v === 0) ? "\u2014"
    : ("$" + (v < 0.01 ? Number(v).toFixed(4) : Number(v).toFixed(2)));
  const rows = Object.entries(roles || {});
  if (rows.length <= 1) return "";   // only the main turn: nothing to compare
  const models = (r) => {
    const mm = Object.entries((r && r.models) || {});
    if (!mm.length) return { txt: "", title: "" };
    if (mm.length === 1) return { txt: S(mm[0][0]), title: String(mm[0][0]) };
    return { txt: mm.length + " models",
             title: mm.map(([m, n]) => m + " \u00d7 " + n).join("\n") };
  };
  return '<div class="costroles"><div class="runhd costrolehd"><span class="rt">by agent</span>' +
    '<span class="rn">' + rows.length + " agent" + (rows.length === 1 ? "" : "s") + "</span></div>" +
    rows.sort((a, b) => (b[1].calls || 0) - (a[1].calls || 0)).map(([name, r]) => {
      const mm = models(r);
      const calls = r.calls || 0;
      return '<div class="runrow costrole"><div class="runhd">' +
        '<span class="rm cr">' + E(name) + "</span>" +
        (mm.txt ? '<span class="rm" title="' + E(mm.title) + '">' + E(mm.txt) + "</span>" : "") +
        '<span class="rn">' + calls + " call" + (calls === 1 ? "" : "s") +
          (r.unknown ? ' <span class="rn">\u00b7 ' + r.unknown + " unpriced</span>" : "") +
          (r.failed ? ' <span class="rn">\u00b7 ' + r.failed + " failed</span>" : "") + "</span>" +
        '<span class="cu">' + money(r.usd) + "</span></div></div>";
    }).join("") +
    "</div>";
}

// M3: module exports
export { R, $, _inspVisible, UI_ICON, _ICON_EMOJI, uiIcon, skillGlyph, _ICON_SVG, iconHTML, numField, sessionId, TOKEN, curThink, curAns, feedSince, curJob, _todoid, _nodeJob, _nodeSub, _fullJ, _nodeIds, _wireJobChips, _linkJobs, _linkJobsIn, _jobNotice, setTOKEN, setCurAns, setCurJob, setCurThink, setFeedSince, setSessionId, approvalChangeText, approvalCardParts, approvalCardHTML, costRoleBlockHTML};

// M3: globals for inline handlers / classic assets
window.$ = $;
window.TOKEN = TOKEN;
window.uiIcon = uiIcon;
window.skillGlyph = skillGlyph;

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function setTOKEN(v) { TOKEN = v; return v; }
function setCurAns(v) { curAns = v; return v; }
function setCurJob(v) { curJob = v; return v; }
function setCurThink(v) { curThink = v; return v; }
function setFeedSince(v) { feedSince = v; return v; }
function setSessionId(v) { sessionId = v; return v; }
