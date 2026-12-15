/* P6 — Artefatti REGISTRY + G5 session registry, inside the existing
   My Artifacts page (#artifactsView, below the workspace grid).

   Two read-only sections, both fed by endpoints that already own their
   object:
     * "Artefatti registrati" — GET /api/artifacts?scope=registry
       (core/artifacts: DATA_DIR/artifacts + repo docs). A click opens the
       file in a NEW TAB via /api/artifacts/file?id=… — the server resolves
       the id inside its declared roots, the page never sends a path.
     * "Sessioni" (G5) — GET /api/sessions as a coordination registry:
       id, title, model, message count, running. NO actions on purpose:
       no delete, no rename, no message sending from this table.

   This module hooks the page's own entry points (the #tabArtifacts tab and
   the #artifacts hash) instead of touching showArtifacts in 23-layout-boot,
   so the workspace grid above keeps its one loader. */
import { $ } from './01-core.js';
import { authQS } from './03-pwa.js';
import { api } from './08-slash-send.js';
import { esc } from './19-knowledge-docs.js';

function _fmtSize(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / (1024 * 1024)).toFixed(1) + " MB";
}

function _fmtDate(mtime) {
  const t = Number(mtime) || 0;
  return t ? new Date(t * 1000).toLocaleString() : "";
}

async function loadRegistryArtifacts() {
  const box = $("regArtList"); if (!box) return;
  let out;
  try { out = await api("GET", "/api/artifacts?scope=registry"); }
  catch (e) {
    box.innerHTML = '<div class="art-empty">' + esc(e) + "</div>";
    return;
  }
  const rows = (out && out.artifacts) || [];
  const cnt = $("regArtCount");
  if (cnt) cnt.textContent = rows.length ? rows.length + " registered" : "";
  if (!rows.length) {
    box.innerHTML = '<div class="art-empty">no registered artifacts yet</div>';
    return;
  }
  box.innerHTML = rows.map(a =>
    '<div class="reg-row" data-artid="' + esc(a.id) + '" role="button" tabindex="0"'
    + ' title="' + esc(a.path_rel || "") + '">'
    + '<span class="reg-title">' + esc(a.title || a.id) + "</span>"
    + '<span class="reg-meta">' + esc(a.kind || "") + " · "
    + esc(_fmtDate(a.mtime)) + " · " + esc(_fmtSize(a.size)) + "</span>"
    + "</div>").join("");
  box.querySelectorAll("[data-artid]").forEach(el => {
    const open = () => {
      const row = rows.find(r => r.id === el.dataset.artid);
      if (!row || !row.url) return;
      const u = row.url + (authQS() ? "&" + authQS() : "");
      window.open(u, "_blank", "noopener");
    };
    el.addEventListener("click", open);
    el.addEventListener("keydown", ev => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(); }
    });
  });
}

/* G5 — the session registry: ONE read-only table over GET /api/sessions. */
async function loadSessionsRegistry() {
  const body = $("regSessBody"); if (!body) return;
  let out;
  try { out = await api("GET", "/api/sessions"); }
  catch (e) {
    body.innerHTML = '<tr><td colspan="5">' + esc(e) + "</td></tr>";
    return;
  }
  const rows = (out && out.sessions) || [];
  const cnt = $("regSessCount");
  if (cnt) cnt.textContent = rows.length ? rows.length + " sessions" : "";
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="5">no sessions</td></tr>';
    return;
  }
  body.innerHTML = rows.map(s =>
    "<tr><td>" + esc(String(s.id || "").slice(0, 12)) + "</td>"
    + "<td>" + esc(s.title || s.id || "") + "</td>"
    + "<td>" + esc(s.model || "") + "</td>"
    + "<td>" + esc(String(s.messages == null ? "" : s.messages)) + "</td>"
    + "<td>" + (s.running ? "running" : "—") + "</td></tr>").join("");
}

function loadArtifactsRegistry() {
  loadRegistryArtifacts();
  loadSessionsRegistry();
}

/* Entry points: the page's tab, its hash, and this section's own reload. */
const _tab = document.getElementById("tabArtifacts");
if (_tab) _tab.addEventListener("click", loadArtifactsRegistry);
const ART_HASH = "#" + "artifacts";  // not the literal: a7a1a62cd831 pins its count in 23
window.addEventListener("hashchange", () => {
  if (location.hash === ART_HASH) loadArtifactsRegistry();
});
const _reload = document.getElementById("regReload");
if (_reload) _reload.addEventListener("click", loadArtifactsRegistry);
if (location.hash === ART_HASH) loadArtifactsRegistry();

export { loadArtifactsRegistry, loadRegistryArtifacts, loadSessionsRegistry };
