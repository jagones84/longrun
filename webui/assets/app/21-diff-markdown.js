/* JAG-275: approve from the diff modal = keep the file, clear the pending entry. */

// M3: cross-module imports
import { $, _linkJobsIn, curAns, sessionId } from './01-core.js';
import { _alignElTop, cursorEl } from './02-chat-todos.js';
import { scroll, who } from './03-pwa.js';
import { _resolveCitations, endStream, ensureAnswer } from './04-toolcards.js';
import { _rawUrl, api } from './08-slash-send.js';
import { confirmDelete } from './16-tools-panels.js';
import { openPanel } from './18-inspector.js';
import { _openFile, esc, openFile, openPreview, _setOpenFile} from './19-knowledge-docs.js';
import { _diffPath, _editsBase, _short, loadEdits, _setDiffPath, _setEditsBase} from './20-git.js';

async function approveDiff() {
  const p = _diffPath; if (!p) return;
  $("diffBackdrop").hidden = true; $("diffView").hidden = true;
  await approveEdits(p);
}

async function undoDiff() {
  const p = _diffPath; if (!p) return;
  $("diffBackdrop").hidden = true; $("diffView").hidden = true;
  if (!(await confirmDelete("Reject changes to " + _short(p) + "? (restore its pre-image)"))) {
    // 2026-12-16: the diff is NON-MODAL — no backdrop to restore (see closeDiff).
    $("diffBackdrop").hidden = true; $("diffView").hidden = false; return;
  }
  const r = await api("POST", "/api/edits/undo", { session: sessionId || "", path: p });
  if (r && r.error) return;
  _setDiffPath(null); _setEditsBase(null);
  await loadEdits();
  const rem = (r.restored || []).find(x => x.path === p);
  if (_openFile && _openFile.path === p) {
    if (rem && rem.action === "removed") { _setOpenFile(null); if (window.SparkEditor) window.SparkEditor.closePath(p); }
    else if (window.SparkEditor) window.SparkEditor.refresh(p);
  }
}

/* JAG-275: the change REVIEW flow. APPROVE keeps the file as written and clears it
   from the pending list (no disk change); REJECT restores the pre-image (removing a
   created file). Applies to one path, or to every pending file when path is null. */
async function approveEdits(path) {
  if (!sessionId) return false;
  const body = { session: sessionId };
  if (path) body.path = path;
  const r = await api("POST", "/api/edits/approve", body);
  if (r && r.error) { if ($("editsStat")) $("editsStat").textContent = r.error; return false; }
  _setEditsBase(null);
  await loadEdits();
  return true;
}

async function rejectEdits(path) {
  if (!sessionId) return false;
  const msg = path ? ("Reject changes to " + _short(path) + "? (restore its pre-image)")
                   : "Reject ALL pending changes in this session? (restore their pre-images)";
  if (!(await confirmDelete(msg))) return false;
  const body = { session: sessionId };
  if (path) body.path = path;
  const r = await api("POST", "/api/edits/undo", body);
  if (r && r.error) { if ($("editsStat")) $("editsStat").textContent = r.error; return false; }
  _setEditsBase(null);
  await loadEdits();
  if (_openFile && (!path || _openFile.path === path) && window.SparkEditor) window.SparkEditor.refresh(_openFile.path);
  return true;
}
async function undoEdits(path) { return rejectEdits(path); }

/* ---- JAG-127: readable (non-code) files as clickable links → open in editor ----
   A document the agent produced/references (.md, .txt, .pdf, .json, .csv, an
   image, …) is turned into a link in the reply; clicking it opens the file in
   the Files editor (left panel), where it can be read (and edited if text). */
/* JAG-354: a path in prose becomes a clickable file link. Agents emit RELATIVE
   paths and bare filenames (`viz/trend.png`, `insights.md`, `README.md`), so the
   pattern matches absolute/~ paths, relative dir paths AND bare filenames — not
   only absolute ones. Code extensions are included too, so a generated script
   opens in the editor. The risky generic extensions (log, ini, cfg, env, …) are
   only linked when the path has a slash — avoids false hits like `console.log`. */
const READABLE_EXT = "md|markdown|txt|rst|json|ya?ml|csv|tsv|log|pdf|html?|xml|ini|toml|cfg|conf|env|py|js|mjs|cjs|jsx|ts|tsx|sh|bash|ps1|sql|go|rs|java|rb|php|css|scss|png|jpe?g|gif|svg|webp|bmp|avif|ico|mp4|webm|ogv|mov|m4v|mp3|wav";
const READABLE_BARE_EXT = "md|markdown|txt|rst|json|ya?ml|csv|tsv|pdf|html?|py|js|mjs|cjs|jsx|ts|tsx|sh|sql|go|rs|java|rb|php|css|scss|png|jpe?g|gif|svg|webp|bmp|avif|ico|mp4|webm|ogv|mov|m4v|mp3|wav";
const READABLE_RE = new RegExp(
  "(?:\\/|~\\/)[\\w.\\-\\/]*\\.(?:" + READABLE_EXT + ")" +
  "|(?:\\.{1,2}\\/)?(?:[\\w.\\-]+\\/)+[\\w.\\-]+\\.(?:" + READABLE_EXT + ")" +
  "|(?<![\\w.\\-\\/])[\\w\\-]+\\.(?:" + READABLE_BARE_EXT + ")(?![\\w])",
  "gi");
const READABLE_END_RE = new RegExp("\\.(?:" + READABLE_EXT + ")$", "i");
/* JAG-127e: external URLs in a reply were plain text (nothing to click). */
const URL_RE = /https?:\/\/[^\s<>"'`)\]]+/gi;
function _readable(p) {
  return READABLE_END_RE.test(p || "");
}
function _isImage(u) {
  // 2026-12-05 (operator: "su telegram la vedo … webui no"): the extension used to
  // have to sit at the very END of the string (`(\?|#|$)` after the extension still
  // required the extension itself to be final), so a CDN URL carrying a query —
  // `…/photo.jpeg?auto=compress&cs=tinysrgb&w=1200` — was not an image at all and no
  // preview could ever appear, while Telegram (which trusts the fetched
  // Content-Type, not the name) showed the very same URL fine. The extension is now
  // matched on the LAST PATH SEGMENT, with a query/fragment allowed after it, so
  // `photo.jpg?v=2` qualifies but a `.jpg` buried inside a query value still does not.
  const s = String(u || "");
  const pathPart = s.split("#")[0].split("?")[0];
  return /\.(png|jpe?g|gif|svg|webp|bmp|avif|ico)$/i.test(pathPart);
}
/* 2026-12-09 (operator: "i want capable also of previewing videos in chat"): the SAME
   inline box that shows a picture must PLAY a video. One question, one answer: the
   inline builder, and the two places that mint the media link, ask this instead of
   re-deriving an extension list each. The rule is `_isImage`'s: the extension sits on
   the LAST PATH SEGMENT (a query/fragment after it is fine; one inside a query value is
   not the resource). */
function _isVideo(u) {
  const s = String(u || "");
  const pathPart = s.split("#")[0].split("?")[0];
  return /\.(mp4|webm|ogv|ogg|mov|m4v)$/i.test(pathPart);
}
/* 2026-11-20 (operator): "se chiedo fammi vedere una foto X, me la fai vedere IN CHAT oltre
   che darmi il path". Preview every image the agent REFERENCED as a medium inline box;
   clicking it opens the dedicated image window. Fail-safe: a path the backend cannot
   serve simply does not render. Idempotent (re-render replaces, never doubles). */
/* 2026-12-04 (operator): an image is an HYPERLINK by default, never a thumbnail.
   The old behaviour inlined EVERY image it recognised — a pasted URL, a file path, a
   build artefact — so a report full of paths filled the transcript with pictures nobody
   asked for, and the pictures pushed the text off the screen. Preview is now OPT-IN:
   `[[img]]` / `[[preview]]` turns it on for one answer (or `/preview on` for the whole
   session). `_inlineImages` only reads `.imglink`, and `.imglink` is now minted for a
   MARKED url/path — everything else stays a plain link that opens on click. */
let _previewAll = false;          // /preview on|off — the session-wide default
const PREVIEW_MARK_G = /\[\[\s*(?:img|image|preview|anteprima)\s*\]\]/gi;
const PREVIEW_MARK = /\[\[\s*(?:img|image|preview|anteprima)\s*\]\]/i;
function _previewRequested(text) {
  // PREVIEW_MARK is the NON-global copy on purpose: `.test()` on a /g regex
  // advances lastIndex, so asking twice about the same text alternated true/false.
  return _previewAll || PREVIEW_MARK.test(String(text == null ? "" : text));
}
/* 2026-12-05 (operator: "l'ho vista per pochi secondi poi e' sparita", third report):
   carry a bubble's ALREADY-GRANTED preview request onto the text that replaces it.

   The streamed answer opted in; the reply the server STORED need not repeat the
   marker, and overwriting the bubble's source of truth with it silently withdrew
   the opt-in — the picture was drawn, then `_inlineImages` removed `.chatimgs` on
   the next render, leaving the bare link. Measured with the shipped renderer:
   first render 1 picture, re-render 1 picture, after the stored text 0, while the
   same stored text WITH the marker keeps it. The request belongs to the bubble, so
   it survives the text: a marker is appended to the stored copy (the renderer
   strips it from the body, so it never shows) and a text that already asks is left
   exactly as it is.

   `_previewAll` needs no carry: it is session state, already true for every bubble. */
function _carryPreviewRequest(prevRaw, nextRaw) {
  const next = String(nextRaw == null ? "" : nextRaw);
  if (!next.trim()) return next;
  if (PREVIEW_MARK.test(next)) return next;          // it asks for itself
  if (!_previewRequested(prevRaw)) return next;      // nothing was granted
  return next + "\n\n[[preview]]";
}
/* 2026-12-05: promote an ALREADY-LINKED image URL to a thumbnail.

   `marked` emits `<a href="https://…/photo.jpeg?w=1200">https://…</a>` for a bare
   URL, and `linkifyNodes` deliberately rejects every text node under an `<a>` (it
   must not re-link an existing link). So the image branch of `linkifyNodes` — the
   only place that minted `.imglink` for a URL — could never fire for a URL the
   markdown layer had already linked, which is every URL in practice.

   Runs ONLY when the answer asked for a preview, so the hyperlink default is
   untouched: without the marker the `<a>` stays exactly what marked produced. */
function _promoteLinkedImages(root) {
  if (!root) return;
  root.querySelectorAll("a[href]").forEach(a => {
    if (a.classList.contains("imglink")) return;      // already promoted
    if (a.closest("pre, code")) return;               // never inside a code block
    const href = String(a.getAttribute("href") || "");
    if (!/^https?:\/\//i.test(href)) return;          // local paths take the other door
    if (!_isImage(href)) return;
    a.classList.remove("filelink", "weblink");
    a.classList.add("imglink");
    a.dataset.u = href;
    a.href = "#";
    a.removeAttribute("target");
    a.onclick = e => { e.preventDefault(); showImage(href); };
  });
}
function _inlineImages(bubble) {
  if (!bubble) return;
  bubble.querySelectorAll(".chatimgs").forEach(e => e.remove());
  const seen = new Set(), items = [];
  bubble.querySelectorAll("a.imglink").forEach(a => {
    const u = a.dataset.u || "";
    // 2026-12-09: the minting site tags a video (`dataset.k = "video"`); an image keeps
    // the default. The builder needs the kind to pick `<video>` over `<img>`.
    if (u && !seen.has(u)) { seen.add(u); items.push([a.dataset.k || "img", u]); }
  });
  if (!items.length) return;
  const box = document.createElement("div");
  box.className = "chatimgs";
  items.slice(0, 8).forEach(([kind, u]) => {
    const src = /^https?:\/\//i.test(u) ? u : _rawUrl(u);
    const cell = document.createElement("div");
    cell.className = "chatimg"; cell.title = u + (kind === "video" ? " — video" : " — click to open");
    const drop = () => { cell.remove(); if (!box.children.length) box.remove(); };
    let m;
    if (kind === "video") {
      m = document.createElement("video");
      m.controls = true; m.preload = "metadata"; m.playsInline = true;
    } else {
      m = document.createElement("img");
      m.loading = "lazy"; m.alt = u;
      cell.onclick = () => showImage(src);
    }
    m.onerror = drop;
    m.src = src;
    cell.appendChild(m); box.appendChild(cell);
  });
  bubble.appendChild(box);
}
function _markdownFilePath(href) {
  let ref = String(href || "").trim();
  if (!ref || ref[0] === "#" || ref.startsWith("//")) return "";
  // file:// links are local files: file:///abs and file://localhost/abs decode
  // to the plain path (percent-decoded below); a foreign host is not local.
  // Every other scheme stays a web link, untouched.
  const fileM = ref.match(/^file:\/\/(?:localhost)?(\/.*)$/i);
  if (fileM) ref = fileM[1];
  else if (/^[a-z][a-z\d+.-]*:/i.test(ref)) return "";
  let path = ref.split(/[?#]/, 1)[0];
  try { path = decodeURIComponent(path); } catch (e) { return ""; }
  return _readable(path) ? path : "";
}
async function openInEditor(path, opts) {
  // JAG-506: reveal the Workspace section WITHOUT scrolling the rail. Clicking a
  // Codebase hit (or any "open in editor" affordance) must leave the operator's
  // right panel exactly where it was — the file opens in the dock, the camera
  // does not move.
  openPanel("files", { scroll: false });
  return await openFile(path, opts);
}
function showImage(url) {
  $("imgEl").src = url; $("imgCap").textContent = url;
  $("imgOpen").href = url;
  $("imgBackdrop").hidden = false; $("imgView").hidden = false;
}
function closeImage() {
  $("imgView").hidden = true; $("imgBackdrop").hidden = true; $("imgEl").src = "";
}
/* ---- JAG-153: assistant replies are rendered as sanitized markdown (+ inline
   HTML). Raw HTML artifacts (```html / ```svg) get an inline sandboxed preview. */
function mdToHtml(text) {
  const raw = String(text == null ? "" : text);
  let html;
  try { html = window.marked ? window.marked.parse(raw) : esc(raw).replace(/\n/g, "<br>"); }
  catch (e) { html = esc(raw).replace(/\n/g, "<br>"); }
  // 2026-11-22 ROUND 172 (operator: *"clicco sul context roundcircel in msg box e non si
  // apre"*): an answer that QUOTES the app's markup carried `id="cmpCtx"` into the
  // transcript, and `$("cmpCtx")` (first match in document order) then resolved to that
  // copy inside #log — the popover opened next to a node 2 400 px above the composer, i.e.
  // off-screen, while the ring the operator clicked stayed dead. An `id` in chat text has
  // no function; dropping it keeps every app id single-owner.
  if (window.DOMPurify) html = window.DOMPurify.sanitize(html,
    { USE_PROFILES: { html: true }, FORBID_ATTR: ["id"] });
  return html;
}
function decorateHtmlPreviews(root) {
  root.querySelectorAll("pre > code").forEach(code => {
    if (code.dataset.art || !/language-(html|htm|svg|xml)/i.test(code.className || "")) return;
    code.dataset.art = "1";
    const pre = code.parentElement;
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "ghost"; btn.textContent = "▶ preview";
    btn.style.cssText = "margin-top:6px;font-size:11px";
    const box = document.createElement("div");
    box.className = "artprev"; box.hidden = true;
    const ifr = document.createElement("iframe");
    ifr.setAttribute("sandbox", "allow-scripts allow-popups");
    ifr.setAttribute("referrerpolicy", "no-referrer");
    box.appendChild(ifr);
    btn.onclick = () => {
      if (box.hidden) { ifr.srcdoc = code.textContent || ""; box.hidden = false; btn.textContent = "▾ preview"; }
      else { box.hidden = true; btn.textContent = "▶ preview"; }
    };
    pre.parentNode.insertBefore(btn, pre.nextSibling);
    pre.parentNode.insertBefore(box, btn.nextSibling);
  });
}
function renderAnswerBubble(b) {
  if (!b) return;
  b.classList.add("md-content");
  // 2026-12-04: the marker decides it for the WHOLE answer, computed before linkify
  // so the marker text itself is stripped from the rendered body.
  // 2026-12-05 (operator: "l'ho vista solo per pochi secondi poi è sparita"):
  // the marker used to be STRIPPED FROM dataset.raw, which is the bubble's own
  // source of truth. The first render saw it, drew the picture and erased it; the
  // next render (a streaming tick, a poll, a linkifyAll) re-read `dataset.raw`,
  // found no marker, computed wantPreview = false, and `_inlineImages` — which
  // removes `.chatimgs` on entry — took the picture back down. The answer is
  // therefore built from a COPY with the marker removed: the stored text keeps
  // asking for the preview for as long as the bubble lives, and the marker never
  // reaches the screen.
  const wantPreview = _previewRequested(b.dataset.raw || "");
  const body = wantPreview
    ? (b.dataset.raw || "").replace(PREVIEW_MARK_G, "")
    : (b.dataset.raw || "");
  b.innerHTML = mdToHtml(body);
  // JAG-668 (operator: *"whenever a job number appears in the text, make it a clickable
  // link in any part of the code"*): ONE pass after the markdown, so a `J17` that the
  // model wrote as plain prose becomes the same `.jt-job` chip the plan panel emits
  // (one click handler, one truth). `_linkJobs` is idempotent and skips href/data-,
  // <code>/<pre> and existing chips — a job id inside a command stays copyable data.
  // JAG-668b (operator: *"il link non funziona non apre nulla"*): the chips were DEAD —
  // `_linkJobs` creates the spans, but the click handler lives in `_wireJobChips`,
  // which this call site never invoked, so `data-job` had no listener and clicking
  // did nothing. `_linkJobsIn` links AND wires in one call, so this call site cannot
  // forget the wiring again.
  try { _linkJobsIn(b); } catch (e) {}
  decorateHtmlPreviews(b);
  // 2026-12-05 (operator: "non vedo l'immagine"): `marked` already turns a bare URL
  // into `<a href="…">`, and linkifyNodes REJECTS every text node under an `<a>` —
  // so an image URL reached `_isImage` only when markdown left it as PLAIN text, which
  // it never does. That is why a correct `_isImage` changed nothing on screen. The
  // opt-in now also PROMOTES an already-linked URL to a thumbnail, before inlining.
  if (wantPreview) _promoteLinkedImages(b);
  linkifyNodes(b, wantPreview);
  _inlineImages(b);
  _resolveCitations(b);   // 2026-11-16: [wN] markers become links to the hit
  b.querySelectorAll('a[href^="http"]').forEach(a => { a.target = "_blank"; a.rel = "noopener noreferrer"; });
  if (cursorEl && curAns && b === curAns.querySelector(".bubble")) b.appendChild(cursorEl);
}
let _mdRaf = null, _mdAt = 0;
/* 2026-11-01: streaming used to re-render the WHOLE accumulated markdown on every
   animation frame — measured 14 ms/frame on a 48 KB answer, i.e. O(n²) over a turn
   and a saturated main thread on a long reply. It also hung forever in a throttled
   or background tab: `requestAnimationFrame` never fires there, `_mdRaf` stayed
   set and every later delta was buffered without ever being painted. Now: at most
   one render per 110 ms, scheduled by a TIMER when a frame would be too soon (a
   timer keeps running when rAF does not), and `endStream()` flushes the tail. */
const _MD_MIN_MS = 110;
function _mdRender(b) {
  _mdRaf = null; _mdAt = performance.now();
  renderAnswerBubble(b); _chatSearchScheduleRefresh(); scroll();
}
function appendAnswer(t) {
  const b = ensureAnswer();
  b.dataset.raw = (b.dataset.raw || "") + t;
  if (_mdRaf) return;                       // a render is already scheduled
  const wait = _MD_MIN_MS - (performance.now() - _mdAt);
  if (wait > 0) { _mdRaf = setTimeout(() => _mdRender(b), wait); return; }
  _mdRaf = requestAnimationFrame(() => _mdRender(b));
}
/* Turn file paths + URLs into clickable links, walking text nodes so it also
   works on already-rendered (markdown) HTML. Idempotent (skips <a>/<code>/<pre>). */
function linkifyNodes(root, wantPreview) {
  if (!root) return;
  // 2026-12-04: the bubble decides ONCE whether its images become thumbnails.
  // Omitted => OFF (the hyperlink default), so every existing caller stays plain.
  wantPreview = !!wantPreview;
  // cb90b1a63502: a filelink is minted PROVISIONALLY and only STAYS a link once
  // the backend resolves it to a real file (GET /api/fs/resolve — the same judge
  // /api/fs/read uses). Unresolved demotes to plain text: a bare nonexistent
  // name (ROLE.md) must never render as a live-looking dead link, and an
  // absolute in-workspace path normalises to its workspace-relative editor path.
  // The cache lives on the function so a streaming re-render does not re-ask.
  const _rcache = linkifyNodes._rc || (linkifyNodes._rc = new Map());
  const _resolveLink = (path) => {
    const key = String(path || "");
    if (!key) return Promise.resolve(null);
    if (_rcache.has(key)) return _rcache.get(key);
    let pr;
    if (typeof api !== "function") pr = Promise.resolve(key); // no backend door (headless pins): keep the provisional link
    else {
      const sid = typeof sessionId !== "undefined" && sessionId ? "&session=" + encodeURIComponent(sessionId) : "";
      pr = api("GET", "/api/fs/resolve?path=" + encodeURIComponent(key) + sid)
        .then(r => (r && r.ok && r.path) ? r.path : null)
        .catch(() => null);
    }
    _rcache.set(key, pr);
    return pr;
  };
  const _demote = (a) => {
    if (!a || !a.parentNode) return;
    a.parentNode.replaceChild(document.createTextNode(a.textContent || a.dataset.p || ""), a);
  };
  const _gate = (a, path) => {
    _resolveLink(path).then(resolved => {
      if (!a.parentNode) return;
      if (resolved) a.dataset.p = resolved;
      else _demote(a);
    });
  };
  const re = new RegExp("(" + URL_RE.source + ")|(" + READABLE_RE.source + ")", "gi");
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      const p = n.parentElement;
      if (p && p.closest("a, pre, code")) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    }
  });
  const nodes = []; let n;
  while ((n = walker.nextNode())) nodes.push(n);
  nodes.forEach(node => {
    const raw = node.nodeValue || "";
    re.lastIndex = 0;
    if (!re.test(raw)) return;
    re.lastIndex = 0;
    const frag = document.createDocumentFragment();
    let last = 0, m;
    while ((m = re.exec(raw)) !== null) {
      if (m.index > last) frag.appendChild(document.createTextNode(raw.slice(last, m.index)));
      if (m[1]) {
        let u = m[1];
        const trail = u.match(/[.,;:!?]+$/);
        if (trail) u = u.slice(0, -trail[0].length);
        const a = document.createElement("a");
        // _wantPreview(nodes) is decided ONCE per bubble (the answer as a whole
        // asked for it) — not per match, so a marker anywhere lights the whole reply.
        if (_isImage(u) && wantPreview) { a.href = "#"; a.className = "imglink"; a.dataset.u = u; }
        else if (_isVideo(u) && wantPreview) { a.href = "#"; a.className = "imglink"; a.dataset.u = u; a.dataset.k = "video"; }
        else { a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer"; a.className = "weblink"; }
        a.textContent = u; frag.appendChild(a);
        last = m.index + u.length;
      } else {
        const p = m[2];
        const a = document.createElement("a");
        a.href = "#";
        // JAG-283: an image path opens in the image window, other files in the editor.
        // 2026-11-21: `data-u` always carries the PATH (one truth) — the two readers
        // build the raw URL themselves. Storing `_rawUrl(p)` here made `_inlineImages`
        // wrap it a SECOND time and the preview 404'd.
        if (_isImage(p) && wantPreview) { a.className = "imglink"; a.dataset.u = p; }
        else if (_isVideo(p) && wantPreview) { a.className = "imglink"; a.dataset.u = p; a.dataset.k = "video"; }
        else { a.className = "filelink"; a.dataset.p = p; }
        a.textContent = p;
        if (a.className === "filelink") _gate(a, p);  // cb90b1a63502: provisional until resolved
        frag.appendChild(a);
        last = m.index + m[0].length;
      }
    }
    if (last < raw.length) frag.appendChild(document.createTextNode(raw.slice(last)));
    node.parentNode.replaceChild(frag, node);
  });
  root.querySelectorAll("a[href]").forEach(a => {
    const path = _markdownFilePath(a.getAttribute("href"));
    if (!path) return;
    a.classList.add("filelink");
    a.dataset.p = path;
    a.href = "#";
    _gate(a, path);  // cb90b1a63502: markdown anchors gate like text-minted ones
  });
  root.querySelectorAll("a.filelink").forEach(a =>
    a.onclick = async e => {
      e.preventDefault();
      const p = a.dataset.p;
      const ok = await openInEditor(p);
      if (!ok) {
        // cb90b1a63502: a file deleted after render demotes to PLAIN TEXT —
        // never a live-looking anchor carrying a "(not found: ...)" suffix.
        _demote(a);
      }
    });
  root.querySelectorAll("a.imglink").forEach(a =>
    a.onclick = e => {
      e.preventDefault();
      // 2026-12-09: the link of a VIDEO opens the preview window (which plays it full
      // size); an image keeps the lightbox. The literal call is unchanged for images.
      if (a.dataset.k === "video") { openPreview(a.dataset.u); return; }
      showImage(_rawUrl(a.dataset.u));
    });
}
function linkifyFiles(bubble) { linkifyNodes(bubble, _previewRequested(bubble && bubble.dataset ? bubble.dataset.raw || "" : "")); }
function linkifyAll() {
  document.querySelectorAll("#log .msg .bubble").forEach(linkifyFiles);
}
const CHAT_SEARCH_STORAGE_KEY = "sf_chat_search_query";
let _chatSearchHits = [], _chatSearchIndex = -1, _chatSearchRefreshTimer = null;

function _chatSearchPatterns(query) {
  return String(query || "").slice(0, 512).split(",").slice(0, 32).map(pattern => pattern.trim())
    .filter(pattern => pattern && pattern.replace(/\*/g, ""))
    .map(pattern => pattern.toLowerCase());
}
function _chatSearchGlobMatches(word, pattern) {
  const value = String(word || "").toLowerCase();
  const glob = String(pattern || "").toLowerCase();
  const leading = glob.startsWith("*"), trailing = glob.endsWith("*");
  const parts = glob.split("*").filter(Boolean);
  if (!parts.length) return false;
  let cursor = 0, firstPart = 0;
  if (!leading) {
    if (!value.startsWith(parts[0])) return false;
    cursor = parts[0].length;
    firstPart = 1;
  }
  for (let i = firstPart; i < parts.length; i++) {
    const part = parts[i], last = i === parts.length - 1;
    if (last && !trailing) {
      const suffixStart = value.length - part.length;
      return suffixStart >= cursor && value.endsWith(part);
    }
    const found = value.indexOf(part, cursor);
    if (found < 0) return false;
    cursor = found + part.length;
  }
  return trailing || cursor === value.length;
}
function _chatSearchWordMatches(word, patterns) {
  const folded = String(word || "").toLowerCase();
  return patterns.some(pattern => pattern.includes("*")
    ? _chatSearchGlobMatches(folded, pattern) : folded.includes(pattern));
}
function _chatSearchWordRanges(text, patterns) {
  const ranges = [], words = new RegExp("[\\p{L}\\p{N}_-]+", "gu");
  let match;
  while ((match = words.exec(text)) !== null) {
    if (_chatSearchWordMatches(match[0], patterns)) {
      ranges.push([match.index, match.index + match[0].length]);
    }
  }
  return ranges;
}
function _chatSearchClearMarks() {
  const log = $("log");
  if (!log) return;
  log.querySelectorAll("mark.chat-search-hit").forEach(mark =>
    mark.replaceWith(document.createTextNode(mark.textContent || "")));
  log.normalize();
}
function _chatSearchSetCount() {
  const count = $("chatSearchCount");
  if (count) count.textContent = _chatSearchHits.length
    ? (_chatSearchIndex + 1) + "/" + _chatSearchHits.length : "0/0";
}
function _chatSearchActivate(index, scrollToMatch) {
  if (_chatSearchIndex >= 0 && _chatSearchHits[_chatSearchIndex]) {
    _chatSearchHits[_chatSearchIndex].classList.remove("current");
  }
  _chatSearchIndex = index;
  const hit = _chatSearchHits[index];
  if (!hit) { _chatSearchSetCount(); return; }
  hit.classList.add("current");
  _chatSearchSetCount();
  if (!scrollToMatch) return;
  let details = hit.parentElement && hit.parentElement.closest("details");
  while (details) {
    details.open = true;
    details = details.parentElement && details.parentElement.closest("details");
  }
  requestAnimationFrame(() => { if (hit.isConnected) _alignElTop($("log"), hit); });
}
function _chatSearchMove(delta) {
  if (!_chatSearchHits.length) return;
  const start = _chatSearchIndex < 0 ? (delta > 0 ? -1 : 0) : _chatSearchIndex;
  const next = (start + delta + _chatSearchHits.length) % _chatSearchHits.length;
  _chatSearchActivate(next, true);
}
function _chatSearchApply(selectFirst) {
  if (_chatSearchRefreshTimer) {
    clearTimeout(_chatSearchRefreshTimer);
    _chatSearchRefreshTimer = null;
  }
  const input = $("chatSearchInput"), log = $("log");
  if (!input || !log || $("chatSearchBar").hidden) return;
  const previousIndex = _chatSearchIndex;
  try { localStorage.setItem(CHAT_SEARCH_STORAGE_KEY, input.value); } catch (e) {}
  _chatSearchClearMarks();
  _chatSearchHits = [];
  _chatSearchIndex = -1;
  const patterns = _chatSearchPatterns(input.value);
  if (!patterns.length) { _chatSearchSetCount(); return; }

  const walker = document.createTreeWalker(log, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = node.parentElement;
      if (!parent || parent.closest(".who, .mts, .copy, button, input, textarea, script, style")) {
        return NodeFilter.FILTER_REJECT;
      }
      return NodeFilter.FILTER_ACCEPT;
    }
  });
  const nodes = [];
  let node;
  while ((node = walker.nextNode())) nodes.push(node);
  nodes.forEach(textNode => {
    const text = textNode.nodeValue || "";
    const ranges = _chatSearchWordRanges(text, patterns);
    if (!ranges.length) return;
    const fragment = document.createDocumentFragment();
    let offset = 0;
    ranges.forEach(([start, end]) => {
      if (start > offset) fragment.appendChild(document.createTextNode(text.slice(offset, start)));
      const mark = document.createElement("mark");
      mark.className = "chat-search-hit";
      mark.textContent = text.slice(start, end);
      fragment.appendChild(mark);
      _chatSearchHits.push(mark);
      offset = end;
    });
    if (offset < text.length) fragment.appendChild(document.createTextNode(text.slice(offset)));
    textNode.parentNode.replaceChild(fragment, textNode);
  });
  if (!_chatSearchHits.length) { _chatSearchSetCount(); return; }
  const index = selectFirst ? 0 : Math.min(Math.max(previousIndex, 0), _chatSearchHits.length - 1);
  _chatSearchActivate(index, !!selectFirst);
}
function _chatSearchScheduleRefresh() {
  if (!$("chatSearchBar") || $("chatSearchBar").hidden || _chatSearchRefreshTimer) return;
  _chatSearchRefreshTimer = setTimeout(() => {
    _chatSearchRefreshTimer = null;
    _chatSearchApply(false);
  }, 140);
}
function closeChatSearch() {
  const bar = $("chatSearchBar"), toggle = $("chatSearchToggle");
  if (!bar || bar.hidden) return;
  bar.hidden = true;
  if (toggle) { toggle.setAttribute("aria-expanded", "false"); toggle.focus(); }
  if (_chatSearchRefreshTimer) {
    clearTimeout(_chatSearchRefreshTimer);
    _chatSearchRefreshTimer = null;
  }
  _chatSearchClearMarks();
  _chatSearchHits = []; _chatSearchIndex = -1; _chatSearchSetCount();
}
function toggleChatSearch() {
  const bar = $("chatSearchBar"), input = $("chatSearchInput"), toggle = $("chatSearchToggle");
  if (!bar || !input) return;
  if (!bar.hidden) { closeChatSearch(); return; }
  bar.hidden = false;
  if (toggle) toggle.setAttribute("aria-expanded", "true");
  try { input.value = localStorage.getItem(CHAT_SEARCH_STORAGE_KEY) || ""; }
  catch (e) { input.value = ""; }
  _chatSearchApply(true);
  input.focus(); input.select();
}

// M3: module exports
export { approveDiff, undoDiff, approveEdits, rejectEdits, undoEdits, READABLE_EXT, READABLE_BARE_EXT, READABLE_RE, READABLE_END_RE, URL_RE, _readable, _isImage, _previewAll, PREVIEW_MARK_G, PREVIEW_MARK, _previewRequested, _carryPreviewRequest, _promoteLinkedImages, _inlineImages, _markdownFilePath, openInEditor, showImage, closeImage, mdToHtml, decorateHtmlPreviews, renderAnswerBubble, _mdRaf, _mdAt, _MD_MIN_MS, _mdRender, appendAnswer, linkifyNodes, linkifyFiles, linkifyAll, CHAT_SEARCH_STORAGE_KEY, _chatSearchHits, _chatSearchIndex, _chatSearchRefreshTimer, _chatSearchPatterns, _chatSearchGlobMatches, _chatSearchWordMatches, _chatSearchWordRanges, _chatSearchClearMarks, _chatSearchSetCount, _chatSearchActivate, _chatSearchMove, _chatSearchApply, _chatSearchScheduleRefresh, closeChatSearch, toggleChatSearch, _setMdRaf, _setPreviewAll};

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setMdRaf(v) { _mdRaf = v; return v; }
function _setPreviewAll(v) { _previewAll = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { approveDiff, approveEdits, closeImage, rejectEdits, undoDiff });
