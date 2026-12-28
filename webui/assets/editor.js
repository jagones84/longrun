/* Longrun WebUI — Editor dock (JAG-150).
   Right-side resizable dock, one tab per file. CodeMirror 6 for code, plus
   per-type previews (markdown / image / pdf / html). Vendored libs only. */
import {
  EditorState, Compartment, EditorView, keymap, lineNumbers,
  highlightActiveLine, highlightActiveLineGutter, drawSelection, dropCursor,
  rectangularSelection, crosshairCursor, highlightSpecialChars,
  defaultKeymap, history, historyKeymap, indentWithTab,
  syntaxHighlighting, defaultHighlightStyle, bracketMatching, indentOnInput,
  foldGutter, foldKeymap, searchKeymap, highlightSelectionMatches,
  autocompletion, completionKeymap, closeBrackets, closeBracketsKeymap,
  oneDark,
} from "./vendor/codemirror.js";
// decd157f6ffd: the extension → viewer/language table moved to filetypes.js so the
// preview window paints a file exactly like this dock does (one vocabulary).
import { viewerFor, langOf, langExt } from "./filetypes.js";
import { bindSearch } from "./fsfind.js";

const TOKEN = () => localStorage.getItem("sf_token") || "";
/* JAG-299: the file tree is session-scoped (?session=), but read/write/raw were
   NOT — so the editor opened/saved against the DEFAULT workspace instead of the
   session's, and could even be refused a file the tree had just listed. Scope
   every fs call the same way the tree already does. */
const SESSION = () => localStorage.getItem("sf_session") || "";
const sessionQS = () => { const s = SESSION(); return s ? ("&session=" + encodeURIComponent(s)) : ""; };
const LS_W = "sf_ed_w";
// JAG-510: the narrowest a DOCKED editor may ever be. A persisted width below
// this (an old drag, a stale value from a previous build, a NaN) collapsed the
// dock to a ~30px sliver that is `hidden:false` but unreadable — it looked
// exactly like "the editor does not open", and a right-click on it hit nothing.
const MIN_DOCK_W = 260;
const DEFAULT_DOCK_W = 420;
const LS_TREE_W = "sf_ed_tree_w";    // JAG-252: width of the file-tree pane
const LS_TABS = "sf_ed_tabs";        // legacy/global tab set (no session)
const LS_TABS_S = "sf_ed_tabs_";     // JAG-157: per-session tab set
const LS_OPEN = "sf_dock_open";      // JAG-157: "false" = the user closed the dock
const LS_MODE = "sf_ed_mode";        // JAG-453: "dock" (default) | "float" | "full"
const LS_POS = "sf_ed_pos";          // JAG-453: floating window geometry {left,top,w,h}
// 2026-12-07 (operator): *"i want a button to wrap text into the editor wrap on click
// unwrap on reclick"* — the dock scrolls sideways by default (CodeMirror's own default),
// which is unreadable in a 320px dock. The switch lives in localStorage like every other
// dock preference, so it survives a reload and a restart.
const LS_WRAP = "sf_ed_wrap";        // "1" = wrap long lines, anything else = no wrap
function wrapOn() { return localStorage.getItem(LS_WRAP) === "1"; }
// JAG-232/JAG-526: the viewer/language table (and the absence of "svg" from
// IMG_EXT) lives in filetypes.js, shared with the preview window.

const $id = (id) => document.getElementById(id);
function authHeaders() { const t = TOKEN(); return t ? { Authorization: "Bearer " + t } : {}; }
async function jget(url) { const r = await fetch(url, { headers: authHeaders() }); return r.json(); }
async function jpost(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: Object.assign({ "Content-Type": "application/json" }, authHeaders()),
    body: JSON.stringify(body),
  });
  return r.json();
}

function basename(p) { const i = String(p).lastIndexOf("/"); return i >= 0 ? p.slice(i + 1) : String(p); }
function sessId() { return localStorage.getItem("sf_session") || ""; }
function tabsKey() { const s = sessId(); return s ? (LS_TABS_S + s) : LS_TABS; }
function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

class EditorHost {
  constructor(parent) { this.parent = parent; this.view = null; this.lang = new Compartment(); this.ro = new Compartment(); this.wrap = new Compartment(); }
  mount(doc, langName, readOnly, onUpdate) {
    this.destroy();
    const exts = [
      lineNumbers(), highlightActiveLineGutter(), highlightSpecialChars(), history(),
      drawSelection(), dropCursor(), EditorState.allowMultipleSelections.of(true),
      indentOnInput(), syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
      bracketMatching(), closeBrackets(), autocompletion(),
      rectangularSelection(), crosshairCursor(), highlightActiveLine(), highlightSelectionMatches(),
      foldGutter(),
      keymap.of([{ key: "Mod-s", run: () => { save(); return true; } },
        ...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap,
        ...foldKeymap, ...completionKeymap, indentWithTab]),
      oneDark,
      // the wrap compartment is read at MOUNT time and reconfigured in place by
      // setWrap(), so toggling never remounts the view (cursor, undo and folds stay).
      this.wrap.of(wrapOn() ? EditorView.lineWrapping : []),
      this.lang.of(langExt(langName) || []),
      this.ro.of(EditorState.readOnly.of(!!readOnly)),
    ];
    if (onUpdate) exts.push(EditorView.updateListener.of(onUpdate));
    this.view = new EditorView({ parent: this.parent, state: EditorState.create({ doc: doc || "", extensions: exts }) });
  }
  value() { return this.view ? this.view.state.doc.toString() : ""; }
  setValue(v) { if (this.view) this.view.dispatch({ changes: { from: 0, to: this.view.state.doc.length, insert: v || "" } }); }
  setLanguage(n) { if (this.view) this.view.dispatch({ effects: this.lang.reconfigure(langExt(n) || []) }); }
  setReadOnly(ro) { if (this.view) this.view.dispatch({ effects: this.ro.reconfigure(EditorState.readOnly.of(!!ro)) }); }
  setWrap(on) { if (this.view) this.view.dispatch({ effects: this.wrap.reconfigure(on ? EditorView.lineWrapping : []) }); }
  focus() { if (this.view) this.view.focus(); }
  destroy() { if (this.view) { this.view.destroy(); this.view = null; } }
}

const state = { tabs: [], active: -1, host: null, preview: null, tabsEl: null, statusEl: null, toggleBtn: null, resizeEl: null, dock: null, root: "",
  mode: "dock", floatReady: false,   // JAG-453: window mode dock|float|full
  treeSid: null };   // JAG-524: which session's workspace the rendered tree mirrors

const STYLE = `
#editorDock{position:relative;flex:0 0 auto;min-height:0;background:var(--bg-2,#101318);
  border-left:1px solid var(--line,#23272f);display:flex;flex-direction:column;z-index:5;font-size:12px;font-family:var(--sans,Inter,ui-sans-serif,system-ui,sans-serif)}
#editorDock[hidden]{display:none}
#editorDock .ed-resize{position:absolute;left:-3px;top:0;bottom:0;width:6px;cursor:col-resize;z-index:6;touch-action:none}
/* JAG-511: the header used to be ONE wrapping row (title + path + 6 buttons), so on
   a 320px dock it broke into two ~30px lines of chrome above the code. It is now a
   compact three-line block: a 9px eyebrow with the window buttons, then the five tree
   buttons, then the path on its own full-width row (72e626dcba52, operator: path UNDER the
   buttons, mobile included). The title no longer competes with the path for width. */
#editorDock .ed-head{display:flex;flex-direction:column;gap:1px;padding:5px 8px 6px;border-bottom:1px solid var(--line,#23272f)}
#editorDock .ed-hrow{display:flex;align-items:center;gap:4px;min-width:0}
#editorDock .ed-title{font-size:9px;line-height:1.1;letter-spacing:.10em;text-transform:uppercase;color:var(--dim,#9aa1ae);opacity:.9;font-weight:600}
#editorDock .ed-hrow .ed-win{margin-left:auto}
/* 2026-12-07: the wrap toggle is a STATE button — on it carries the accent, so the
   operator sees at a glance whether the long lines are folding or scrolling. */
#editorDock .ed-wrap[aria-pressed="true"]{color:var(--acc,#cf8a4a);border-color:var(--acc,#cf8a4a)}
#editorDock .ed-head .ghost{padding:1px 5px;font-size:11px;line-height:1.35;min-height:0;border-radius:6px;border:0;background:transparent}
/* 2026-12-12 (operator, screenshot): the five tree buttons rendered inside a
   visible rectangular frame — button.ghost carries a 1px border in app.css, the
   same 'remove that frame' fix already applied to the settings gear. Scoped to
   #editorDock so ghost buttons elsewhere keep their border. Hover keeps the
   affordance the border used to give. */
#editorDock .ed-head .ghost:hover{background:rgba(255,255,255,.06)}
/* 2026-12-12 (operator): the path row was a truncated one-liner (nowrap +
   ellipsis) the operator could neither read fully nor copy. It now wraps, and a
   click copies the path (see the .ed-status onclick in buildDock). */
#editorDock .ed-status{flex:1;min-width:0;color:var(--dim,#9aa1ae);font-family:var(--mono,ui-monospace,monospace);font-size:10px;line-height:1.25;white-space:normal;word-break:break-all;cursor:pointer}
/* 72e626dcba52: the path lives on its OWN row UNDER the tree buttons — the operator asked
   for it below the buttons (mobile included); it no longer competes for their width. */
#editorDock .ed-hrow:last-child .ed-status{flex:1 1 auto}
#editorDock .ed-tabs{display:flex;gap:4px;overflow-x:auto;padding:4px 6px;border-bottom:1px solid var(--line,#23272f)}
#editorDock .ed-tab{display:flex;gap:6px;align-items:center;padding:3px 8px;border:1px solid var(--line,#23272f);border-radius:6px;cursor:pointer;white-space:nowrap;font-family:var(--mono,ui-monospace,monospace);font-size:11px}
#editorDock .ed-tab.active{border-color:var(--acc,#cf8a4a);background:color-mix(in srgb,var(--acc,#cf8a4a) 12%,transparent)}
#editorDock .ed-tab .dirty{color:var(--warn,#d9a441)}
#editorDock .ed-tab .x{opacity:.55}
#editorDock .ed-body{flex:1;min-height:0;display:flex;flex-direction:row}
#editorDock .ed-tree{width:210px;flex:0 0 auto;overflow:auto;border-right:1px solid var(--line,#23272f);padding:6px;font-family:var(--mono,ui-monospace,monospace);font-size:var(--ed-tree-fs,10.5px)}
#editorDock .ed-tree[hidden]{display:none}
/* JAG-501: keyboard search inside the tree pane — one shared controller
   (fsfind.js) also used by the workspace / file pickers in index.html. */
#editorDock .ed-search{width:100%;box-sizing:border-box;margin:0 0 6px;padding:3px 6px;
  font-family:var(--mono,ui-monospace,monospace);font-size:11px;background:var(--panel2,#171b23);color:var(--txt,#e7e9ee);
  border:1px solid var(--line-2,#2d323b);border-radius:6px;outline:none}
#editorDock .ed-search:focus{border-color:var(--acc,#cf8a4a)}
#editorDock .ed-hits .ed-trow{padding-left:4px}
#editorDock .ed-hits .ed-trow.hl{background:var(--hl,rgba(207,138,74,.22))}
#editorDock .ed-tree-resize{flex:0 0 5px;width:5px;cursor:col-resize;background:transparent;touch-action:none}
#editorDock .ed-tree-resize:hover,#editorDock .ed-tree-resize.active{background:var(--acc,#cf8a4a)}
#editorDock .ed-tree[hidden]+.ed-tree-resize{display:none}
/* JAG-3xx: on TOUCH a 5px grip is impossible to hit and the 210px default tree eats
   most of the dock, so widen both grips and give the tree less room by default. */
@media (pointer:coarse){
#editorDock .ed-resize{width:14px;left:-7px}
#editorDock .ed-tree-resize{flex:0 0 14px;width:14px}
#editorDock .ed-tree{width:150px}
}
#editorDock .ed-main{flex:1;min-width:0;display:flex;flex-direction:column}
#editorDock .ed-trow{cursor:pointer;padding:2px 4px;border-radius:5px;white-space:nowrap;
  display:flex;align-items:center;gap:5px}
#editorDock .ed-trow:hover{background:var(--hover,rgba(255,255,255,.045))}
#editorDock .ed-trow.active{background:var(--sel,rgba(207,138,74,.16))}
/* 2decf525fbe8: one row anatomy — twisty, drawn icon, name; the name owns the ellipsis. */
#editorDock .ed-tw{flex:0 0 9px;color:var(--dim,#9aa1ae);font-size:9px;text-align:center}
#editorDock .ed-ic{flex:0 0 14px;display:flex;align-items:center;justify-content:center;color:var(--dim,#9aa1ae)}
#editorDock .ed-nm{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* 2decf525fbe8: the ONE create affordance of the tree — a single naming row, no button. */
#editorDock .ed-newname{width:100%;box-sizing:border-box;margin:0 0 6px;padding:3px 6px;
  font-family:var(--mono,ui-monospace,monospace);font-size:11px;background:var(--panel2,#171b23);color:var(--txt,#e7e9ee);
  border:1px solid var(--acc,#cf8a4a);border-radius:6px;outline:none}
#editorDock .ed-newname[hidden]{display:none}
#editorDock .ed-host{flex:1;min-height:0;overflow:auto}
#editorDock .ed-host.hidden{display:none}
/* JAG-512 (operator): *"il Font del editor è troppo piccolo è troppo grande … rispetto
   al font degli altri"* — the code had NO font-size of its own, so it inherited the
   dock chrome's 12px: a monospace glyph is wider than the 13px sans body, so the code
   read BIGGER than the whole UI. State the size here instead of inheriting it, and
   keep the preview's PV_THEME on the SAME number (one vocabulary, two hosts). */
#editorDock .cm-scroller{font-family:var(--mono,ui-monospace,monospace);line-height:1.45;font-size:var(--ed-code-fs,11px)}
#editorDock .cm-gutters{font-size:var(--ed-gutter-fs,10px)}
#editorDock .ed-preview{flex:1;min-height:0;overflow:auto;padding:12px;line-height:1.5}
#editorDock .ed-preview[hidden]{display:none}
/* JAG-499b: closing the last tab keeps the dock OPEN on an empty state (the file
   tree stays reachable) instead of making the whole editor disappear. */
#editorDock .ed-empty{flex:1;min-height:0;display:flex;flex-direction:column;align-items:center;
  justify-content:center;gap:6px;padding:16px;text-align:center;color:var(--dim,#9aa1ae)}
#editorDock .ed-empty[hidden]{display:none}
#editorDock .ed-empty .ed-empty-t{font-weight:600;color:var(--txt,#e7e9ee)}
#editorDock .ed-empty .ed-empty-h{font-size:11px}
#editorDock .ed-preview img{max-width:100%}
#editorDock .ed-preview iframe{width:100%;height:100%;border:0;background:#fff}
#editorDock .ed-preview .md h1,#editorDock .ed-preview .md h2{border-bottom:1px solid var(--line,#23272f);padding-bottom:4px}
#editorDock .ed-preview .md h1{color:var(--txt,#e7e9ee)}#editorDock .ed-preview .md h2{color:var(--txt,#e7e9ee)}
#editorDock .ed-preview .md h3{color:var(--txt,#e7e9ee)}
#editorDock .ed-preview .md code{background:var(--chipbg,rgba(255,255,255,.06));padding:1px 4px;border-radius:4px}
#editorDock .ed-preview .md pre{background:var(--bg-3,#14181f);padding:8px;border-radius:6px;overflow:auto}
#editorDock .ed-preview .md a{color:var(--acc,#cf8a4a)}
/* 2026-12-16 (operator): the footer is gone — the file actions are header icons now.
   The row WRAPS so a narrow dock stacks the icons on a second line instead of
   squeezing or scrolling them; each button is a 22px icon box, the rail's recipe. */
#editorDock .ed-hrow.ed-acts{flex-wrap:wrap;gap:2px}
#editorDock .ed-acts .ghost{width:22px;height:20px;padding:0;display:inline-flex;align-items:center;justify-content:center;border-radius:6px;border:0;background:transparent;color:var(--dim,#9aa1ae);cursor:pointer}
#editorDock .ed-acts .ghost:hover{background:rgba(255,255,255,.06);color:var(--txt,#e7e9ee)}
#editorDock .ed-acts .ghost[disabled]{opacity:.35;cursor:default}
#editorDock .ed-acts .ghost svg{display:block;width:15px;height:15px}
#editorDock .ed-acts .ed-wrap[aria-pressed="true"],#editorDock .ed-acts .ed-toggle[aria-pressed="true"]{color:var(--acc,#cf8a4a)}
/* 2026-12-27 (operator: "in mobile mode the editor overlaps the bottom bar"): under
   a page zoom the vw unit is resolved in the ZOOMED tree, so 92vw painted 667
   visual px on a 500px phone — the dock jutted 167px off the left edge. Divide by the
   page zoom like every other overlay rule here (.ed-float, popovers). NOTE: this STYLE
   block is a JS template literal, so no backticks in its comments. */
#editorDock.ed-overlay{position:fixed;top:52px;right:0;bottom:0;height:auto;width:min(520px,calc(92vw / var(--zoom,1)));z-index:40;box-shadow:-16px 0 40px rgba(0,0,0,.42)}
/* 2026-11-01: layering was inverted — the floating window (z 40) sat ABOVE a full-screen
   drawer (z 15) and above the panel arrows (z 30), so on a phone the drawer covered the
   screen and its own close arrow was dead underneath the dock. A sheet outranks a
   floating window. */
body.show-left #editorDock.ed-overlay,
body.show-right #editorDock.ed-overlay{z-index:12}
/* JAG-453: detachable editor — DOCK (default) ⇄ FLOAT ⇄ FULL. A Windows-style
   title bar: drag it to move (float), re-attach / fullscreen / close on the right
   (close turns red on hover), and a bottom-right grip to resize. */
#editorDock.ed-float{position:fixed;z-index:44;width:min(780px,92vw);height:min(640px,82vh);
  border:1px solid var(--line-2,#2d323b);border-radius:12px;overflow:hidden;
  box-shadow:0 24px 60px rgba(0,0,0,.46)}
#editorDock.ed-full{position:fixed;z-index:44;left:0;top:0;right:0;bottom:0;width:auto;height:auto;
  border:0;border-radius:0;box-shadow:none}
#editorDock.ed-float .ed-resize,#editorDock.ed-full .ed-resize{display:none}
#editorDock.ed-float .ed-head{cursor:move;user-select:none}
#editorDock .ed-win{display:flex;align-items:center;gap:2px;margin-left:6px}
#editorDock .ed-wbtn{background:transparent;border:0;color:var(--dim,#9aa1ae);width:22px;height:18px;border-radius:4px;
  cursor:pointer;font:inherit;font-size:11px;line-height:1;display:inline-flex;align-items:center;justify-content:center;padding:0}
#editorDock .ed-wbtn:hover{background:rgba(255,255,255,.10);color:var(--txt,#e7e9ee)}
#editorDock .ed-wbtn[hidden]{display:none}
#editorDock .ed-wbtn.ed-x:hover{background:var(--err,#dd6f63);color:#fff}
#editorDock .ed-grip{position:absolute;right:0;bottom:0;width:18px;height:18px;z-index:7;display:none;
  cursor:nwse-resize;touch-action:none;
  background:linear-gradient(135deg,transparent 52%,rgba(255,255,255,.30) 52%,rgba(255,255,255,.30) 62%,transparent 62%,
    transparent 74%,rgba(255,255,255,.30) 74%,rgba(255,255,255,.30) 84%,transparent 84%)}
#editorDock.ed-float .ed-grip{display:block}
.ed-tab-note{color:var(--warn,#d9a441)}
#editorDock.ed-drop{outline:2px dashed var(--acc,#cf8a4a);outline-offset:-4px}
#edCtx{position:fixed;z-index:60;background:var(--menubg,#14181f);border:1px solid var(--line-2,#2d323b);
  border-radius:8px;padding:4px;box-shadow:0 18px 48px rgba(0,0,0,.46);font-size:12px;min-width:160px}
#edCtx button{display:block;width:100%;text-align:left;background:transparent;border:0;color:var(--txt,#e7e9ee);
  padding:6px 10px;border-radius:6px;cursor:pointer;font:inherit;font-size:12px}
#edCtx button:hover{background:var(--hover,rgba(255,255,255,.045))}
.ed-tab .tmp{color:var(--acc,#cf8a4a)}
.ed-tab.ext{border-style:dashed}
.ed-tab .ext-i{color:var(--warn,#d9a441);font-size:10px}
.ed-trow.flash{outline:1px solid var(--acc,#cf8a4a);background:var(--sel,rgba(207,138,74,.16))}
`;

function buildDock() {
  if ($id("editorDock")) return;
  const style = document.createElement("style");
  style.textContent = STYLE;
  document.head.appendChild(style);

  const dock = document.createElement("aside");
  dock.id = "editorDock";
  dock.setAttribute("aria-label", "editor");
  dock.hidden = true;
  dock.innerHTML = `
    <div class="ed-resize"></div>
    <div class="ed-grip" title="drag to resize"></div>
    <div class="ed-head">
      <div class="ed-hrow"><span class="ed-title">Editor</span>
        <span class="ed-win">
          <button class="ed-wbtn ed-winfloat" title="detach — open as a floating window">⇱</button>
          <button class="ed-wbtn ed-winmax" title="fullscreen — fill the browser" hidden>⛶</button>
          <button class="ed-wbtn ed-x" title="close (Esc)">✕</button>
        </span></div>
      <div class="ed-hrow">
        <button class="ed-files ghost" title="show/hide the file tree">🗂</button>
        <button class="ed-newdir ghost" title="new folder" aria-label="new folder">＋</button>
        <button class="ed-fold ghost" title="expand every folder" aria-label="expand or collapse all folders">⊞</button>
        <button class="ed-refresh ghost" title="reload the tree">↻</button>
      </div>
      <!-- 2026-12-16 (operator): the file actions were a text-buton footer BELOW the
           code (save · revert · path · download · tree) while the tree controls were
           icons on top — two vocabularies for one surface. They are icons in the
           header now, the same drawn 1.8-stroke recipe as the rail; the row WRAPS, so
           a narrow dock (mobile) gets a second line instead of a squeezed bar. -->
      <div class="ed-hrow ed-acts">
        <button class="ghost ed-save" title="save this file (Ctrl+S)" aria-label="save this file"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 4h11l3 3v13H5Z"/><path d="M8 4v5h7V4"/><path d="M8 20v-6h8v6"/></svg></button>
        <button class="ghost ed-revert" title="revert the unsaved changes" aria-label="revert the unsaved changes"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 9h10a5 5 0 0 1 0 10h-4"/><path d="m8 5-4 4 4 4"/></svg></button>
        <button class="ghost ed-copypath" title="copy the active file path" aria-label="copy the active file path"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/></svg></button>
        <button class="ghost ed-download" title="download the active file" aria-label="download the active file"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v10"/><path d="m8 10 4 4 4-4"/><path d="M5 19h14"/></svg></button>
        <button class="ghost ed-reveal" title="reveal the active file in the tree" aria-label="reveal the active file in the tree"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="6.5"/><circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3"/></svg></button>
        <button class="ed-wrap ghost" aria-pressed="false" aria-label="wrap long lines" title="wrap long lines"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6h16"/><path d="M4 12h12a3 3 0 1 1 0 6h-4"/><path d="m14 15-2.5 3 2.5 3"/><path d="M4 18h3"/></svg></button>
        <button class="ghost ed-toggle" hidden aria-pressed="false" aria-label="render the markdown preview" title="render the markdown preview"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.6 12C4.6 7.6 8.1 5.4 12 5.4s7.4 2.2 9.4 6.6c-2 4.4-5.5 6.6-9.4 6.6S4.6 16.4 2.6 12Z"/><circle cx="12" cy="12" r="2.6"/></svg></button>
      </div>
      <div class="ed-hrow"><span class="ed-status" title="click to copy the path"></span></div>
    </div>
    <div class="ed-body">
      <div class="ed-tree"><input class="ed-newname" placeholder="folder name ⏎ · Esc" autocomplete="off" aria-label="new folder name" hidden><input class="ed-search" placeholder="🔍 jump to a file…" autocomplete="off" aria-label="search files in the workspace"><div class="ed-hits"></div></div>
      <div class="ed-tree-resize" title="drag to resize the file tree"></div>
      <div class="ed-main">
        <div class="ed-tabs"></div>
        <div class="ed-host"></div>
        <div class="ed-preview" hidden></div>
        <div class="ed-empty" hidden>
          <div class="ed-empty-t">no file open</div>
          <div class="ed-empty-h">pick one from the tree</div>
        </div>
      </div>
    </div>
`;
  const anchor = $id("resize-right") || $id("rail");
  if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(dock, anchor);
  else document.body.appendChild(dock);
  state.dock = dock;
  state.tabsEl = dock.querySelector(".ed-tabs");
  state.statusEl = dock.querySelector(".ed-status");
  // 2026-12-12: the path row is click-to-copy — the operator could not select the
  // truncated one-liner. copyPath() confirms through setStatus (path copied ✓ …).
  state.statusEl.onclick = () => { const t = activeTab(); if (t && t.path) copyPath(t.path); };
  state.host = new EditorHost(dock.querySelector(".ed-host"));
  state.preview = dock.querySelector(".ed-preview");
  state.emptyEl = dock.querySelector(".ed-empty");   // JAG-499b
  state.toggleBtn = dock.querySelector(".ed-toggle");
  state.resizeEl = dock.querySelector(".ed-resize");
  state.mode = localStorage.getItem(LS_MODE) || "dock";
  state.floatReady = false;
  dock.classList.toggle("ed-float", state.mode === "float");
  dock.classList.toggle("ed-full", state.mode === "full");
  dock.querySelector(".ed-x").onclick = close;
  // JAG-453: detach ⇄ re-attach, and fullscreen (fills the BROWSER, not the screen).
  dock.querySelector(".ed-winfloat").onclick = () => _setMode(state.mode === "dock" ? "float" : "dock");
  dock.querySelector(".ed-winmax").onclick = () => _setMode(state.mode === "full" ? "float" : "full");
  _syncWinButtons();
  dock.querySelector(".ed-save").onclick = save;
  dock.querySelector(".ed-revert").onclick = revert;
  state.toggleBtn.onclick = toggleRender;
  state.treeEl = dock.querySelector(".ed-tree");
  state.treeEl.hidden = localStorage.getItem("sf_ed_tree") === "0";
  // JAG-501: keyboard search over the whole workspace, straight from the tree
  // pane. Uses the SAME controller as the workspace/file pickers (fsfind.js).
  state.treeHits = dock.querySelector(".ed-hits");
  const searchInput = dock.querySelector(".ed-search");
  state.searchInput = searchInput;
  state.search = bindSearch(searchInput, state.treeHits, {
    kind: "file",
    empty: "no file matches",
    render: (hit, i, active) =>
      treeRowNode(hit.dir ? "folder" : "file", hit.rel || hit.name, hit.path,
                  { cls: active ? "hl" : "" }),
    onResults: () => treeClear(),          // the flat hits replace the tree rows
    onPick: (hit) => {
      searchInput.value = ""; state.search.clear();
      state.treeHits.innerHTML = "";
      loadTree().then(() => { if (hit && hit.path) revealInTree(hit.path); });
      if (hit && !hit.dir) open(hit.path);
    },
    onEmpty: () => { state.treeHits.innerHTML = ""; loadTree(); },
  });
  dock.querySelector(".ed-files").onclick = () => {
    const t = state.treeEl;
    t.hidden = !t.hidden;
    localStorage.setItem("sf_ed_tree", t.hidden ? "0" : "1");
    // JAG-504: the pane now always holds the search input + hit box, so
    // `childElementCount` is never 0 — ask for an actual TREE ROW instead.
    if (!t.hidden && !t.querySelector(".ed-trow")) loadTree();
  };
  dock.querySelector(".ed-refresh").onclick = () => refreshAll();
  // 2026-12-07 (operator): one button — click wraps the long lines, click again unwraps.
  dock.querySelector(".ed-wrap").onclick = () => toggleWrap();
  paintWrap();
  // File actions for the active tab (the context menus already offer these;
  // the header makes them one click without duplicating any function).
  dock.querySelector(".ed-copypath").onclick = () => { const t = activeTab(); if (t && t.path) copyPath(t.path); };
  dock.querySelector(".ed-download").onclick = () => { const t = activeTab(); if (t && t.path) downloadPath(t.path); };
  dock.querySelector(".ed-reveal").onclick = () => { const t = activeTab(); if (t && t.path) revealInTree(t.path); };
  dock.querySelector(".ed-fold").onclick = () => toggleAll();
  // 2decf525fbe8: the tree's ONE create affordance (＋), Enter/Esc in its naming row.
  state.treeNew = dock.querySelector(".ed-newname");
  dock.querySelector(".ed-newdir").onclick = () => treeNewToggle();
  state.treeNew.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); treeNewDir(); }
    else if (e.key === "Escape") { e.stopPropagation(); treeNewToggle(); }
  });

  // JAG-159: drop a file from the OS into the dock -> open it as a temp tab.
  dock.addEventListener("dragover", (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; dock.classList.add("ed-drop"); });
  dock.addEventListener("dragleave", (e) => { if (!dock.contains(e.relatedTarget)) dock.classList.remove("ed-drop"); });
  dock.addEventListener("drop", (e) => { e.preventDefault(); dock.classList.remove("ed-drop"); handleDrop(e.dataTransfer && e.dataTransfer.files); });
  // JAG-159: close the right-click menu on any outside click / Escape.
  document.addEventListener("click", (e) => { if (!$id("edCtx")) return; if (!(e.target.closest && e.target.closest("#edCtx"))) hideTreeMenu(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideTreeMenu(); });

  // JAG-453: the docked width is applied by applyResponsive() (which routes by mode),
  // so it is NOT set here — an inline width would shadow the float/full geometry.
  // JAG-3xx: POINTER events, not mouse — a phone/tablet only fires pointerdown/move/up,
  // so the old mousedown drag made the grip dead on touch (the dock width could not be
  // changed at all on a mobile device).
  let dragging = false, dockX0 = 0, dockW0 = 0, dockCap = 0;
  const _dockMove = (e) => {
    if (!dragging) return;
    // JAG-369: never let the dock grow so wide that it shoves the inspector off-screen.
    // The app owns the panel widths + the chat floor and exports the cap; the drag is
    // bounded by it (and by the viewport) so the inspector stays put. Only the arrows
    // may hide a panel — a resize must not.
    const z = (typeof window._pageScale === "function") ? window._pageScale() : 1;
    // 2026-12-03 (operator): the width follows the DISTANCE TRAVELLED from the press,
    // never the cursor's absolute X — the old `right - clientX` snapped the edge onto
    // the pointer on the very first move, with no drag at all. And a press is inert
    // until the pointer really travels (GRIP_PX), like the main panel borders.
    const dx = _gripDx(dockX0, e.clientX, z);
    if (dx === null) return;
    state.resizeEl.classList.add("active");
    // JAG-510: never persist a width that would collapse the dock to a sliver.
    const w = Math.max(MIN_DOCK_W, Math.min(dockCap, dockW0 - dx));
    dock.style.width = w + "px";
    localStorage.setItem(LS_W, String(Math.round(w)));
  };
  const _dockUp = () => {
    if (!dragging) return;
    dragging = false;
    state.resizeEl.classList.remove("active");
    _notifyLayout();
  };
  state.resizeEl.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    dragging = true;
    dockX0 = e.clientX;
    const z = (typeof window._pageScale === "function") ? window._pageScale() : 1;
    dockW0 = dock.getBoundingClientRect().width / z;
    dockCap = Math.min(_vw() - 120, _dockMaxW());
    try { state.resizeEl.setPointerCapture(e.pointerId); } catch (_) {}
    e.preventDefault();
  });
  state.resizeEl.addEventListener("pointermove", _dockMove);
  state.resizeEl.addEventListener("pointerup", _dockUp);
  state.resizeEl.addEventListener("pointercancel", _dockUp);

  // JAG-252: drag the splitter between the file tree and the editor to give more
  // room to the file being read. Width is remembered per browser.
  const savedTree = parseInt(localStorage.getItem(LS_TREE_W) || "", 10);
  if (savedTree) state.treeEl.style.width = savedTree + "px";
  const treeResize = dock.querySelector(".ed-tree-resize");
  // JAG-3xx: pointer events so the splitter also works by touch — a finger never
  // produces the mousedown/mousemove pair the old code waited for, so on a phone the
  // file-tree pane could not be shrunk at all (it stayed at its 210px default).
  let treeDragging = false, treeX0 = 0, treeW0 = 0;
  const _treeMove = (e) => {
    if (!treeDragging) return;
    // 2026-12-03 (operator): the same INERT-press rule as the dock edge — the tree grows
    // by the distance travelled, not to the cursor's absolute X, and not at all until the
    // pointer really moves (GRIP_PX). The travelled distance is divided by the page zoom:
    // `getBoundingClientRect()` is VISUAL px while `style.width` is laid out inside the
    // zoomed tree, so the old `clientX - left` overshot by the zoom factor on one move.
    const z = (typeof window._pageScale === "function") ? window._pageScale() : 1;
    const dx = _gripDx(treeX0, e.clientX, z);
    if (dx === null) return;
    treeResize.classList.add("active");
    const w = Math.min(_vw() - 160, Math.max(70, treeW0 + dx));
    state.treeEl.style.width = w + "px";
    localStorage.setItem(LS_TREE_W, String(Math.round(w)));
  };
  const _treeUp = () => {
    if (!treeDragging) return;
    treeDragging = false;
    treeResize.classList.remove("active");
  };
  treeResize.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    treeDragging = true;
    treeX0 = e.clientX;
    const z = (typeof window._pageScale === "function") ? window._pageScale() : 1;
    treeW0 = state.treeEl.getBoundingClientRect().width / z;
    try { treeResize.setPointerCapture(e.pointerId); } catch (_) {}
    e.preventDefault();
  });
  treeResize.addEventListener("pointermove", _treeMove);
  treeResize.addEventListener("pointerup", _treeUp);
  treeResize.addEventListener("pointercancel", _treeUp);

  // JAG-453: in FLOAT mode the title bar drags the window and the bottom-right grip
  // resizes it; both persist to LS_POS so the window reopens where it was left.
  const head = dock.querySelector(".ed-head");
  const grip = dock.querySelector(".ed-grip");
  let winDrag = null, winResize = null;
  head.addEventListener("pointerdown", (e) => {
    if (state.mode !== "float") return;
    if (e.target.closest && e.target.closest("button")) return;
    const r = dock.getBoundingClientRect();
    winDrag = { x: e.clientX, y: e.clientY, left: r.left, top: r.top };
    try { head.setPointerCapture(e.pointerId); } catch (_) {}
    e.preventDefault();
  });
  head.addEventListener("pointermove", (e) => {
    if (!winDrag) return;
    const vw = window.innerWidth, vh = window.innerHeight;
    const left = Math.min(Math.max(0, winDrag.left + (e.clientX - winDrag.x)), Math.max(0, vw - dock.offsetWidth));
    const top = Math.min(Math.max(0, winDrag.top + (e.clientY - winDrag.y)), Math.max(0, vh - 32));
    dock.style.left = left + "px"; dock.style.top = top + "px";
  });
  const _winUp = () => { if (winDrag) { winDrag = null; _saveFloatPos(); } };
  head.addEventListener("pointerup", _winUp);
  head.addEventListener("pointercancel", _winUp);
  grip.addEventListener("pointerdown", (e) => {
    if (state.mode !== "float") return;
    winResize = { x: e.clientX, y: e.clientY, w: dock.offsetWidth, h: dock.offsetHeight };
    try { grip.setPointerCapture(e.pointerId); } catch (_) {}
    e.preventDefault(); e.stopPropagation();
  });
  grip.addEventListener("pointermove", (e) => {
    if (!winResize) return;
    dock.style.width = Math.max(320, winResize.w + (e.clientX - winResize.x)) + "px";
    dock.style.height = Math.max(220, winResize.h + (e.clientY - winResize.y)) + "px";
  });
  const _gripUp = () => { if (winResize) { winResize = null; _saveFloatPos(); } };
  grip.addEventListener("pointerup", _gripUp);
  grip.addEventListener("pointercancel", _gripUp);

  window.addEventListener("resize", applyResponsive);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || dock.hidden) return;
    const modal = document.querySelector("#diffView:not([hidden]), #skillView:not([hidden])");
    if (modal) return;
    // JAG-453: Escape in FULL leaves fullscreen (back to float) — it does not close
    // the editor, which would be a surprising way to lose a maximised window.
    if (state.mode === "full") { _setMode("float"); return; }
    close();
  });
}

/* JAG-366: the LAYOUT viewport (clientWidth) — what the CSS media queries use — so
   the dock's overlay decision matches the real layout even when window.innerWidth
   is stale (device emulation / visual viewport / zoom). */
function _vw() { return document.documentElement.clientWidth || window.innerWidth; }
/* JAG-369: the widest the dock may be without shoving the inspector (#rail) off-screen.
   The app owns the panel widths and the chat floor, so it exports window._dockMaxW; fall
   back to a plain viewport bound only if it is missing (should never happen). */
function _dockMaxW() { return (typeof window._dockMaxW === "function") ? window._dockMaxW() : (_vw() - 120); }
/* 2026-12-03 (operator: "this edge, moving it, causes a strange edge move once the mouse
   is held pressed on it — when grabbed it shall stay fixed if the user does not move"):
   the ONE rule every edge grip obeys — a PRESS alone is INERT. Returns the distance
   travelled since the press in LAYOUT px, or null while the pointer has not moved far
   enough to mean a drag (a 1-3px wobble, or the pointermove Chrome fires when capture is
   taken, is still a press). `z` is the page zoom: clientX/Y are VISUAL px while
   style.width is laid out inside the zoomed tree. */
const GRIP_PX = 4;
function _gripDx(x0, x, z) {
  const dx = (x - x0) / (z || 1);
  return Math.abs(dx) < GRIP_PX ? null : dx;
}
/* JAG-3xx: the visible header height — a fixed overlay must start BELOW it.
   2026-12-27 (operator: "in mobile mode the editor overlaps the bottom bar"):
   `getBoundingClientRect()` is VISUAL px while the inline `style.top`/`bottom` are
   laid out INSIDE the zoomed tree, so at a page zoom of 1.45 the dock started ~34px
   below the header and reserved the wrong band above the composer — the editor drifted
   over the bottom chrome. Divide by the page scale here, ONCE, so every caller can
   assign the value to a CSS length unchanged. */
function _scale() {
  return (typeof window._pageScale === "function") ? window._pageScale() : 1;
}
function _headerH() {
  const h = document.querySelector("header");
  const r = h && h.getBoundingClientRect();
  return (r && r.height > 0) ? Math.round(r.height / _scale()) : 44;
}
/* JAG-3xx: how many px the bottom chrome (chat composer + mobile tab bar) occupies, so
   a fixed overlay can stop ABOVE it instead of covering buttons the user needs.
   Same VISUAL→CSS conversion as _headerH() (see the zoom note there). */
function _bottomChromeH() {
  const vh = window.innerHeight || document.documentElement.clientHeight;
  let top = vh;
  for (const sel of ["#composer", "#tabbar"]) {
    const el = document.querySelector(sel);
    if (!el || getComputedStyle(el).display === "none") continue;
    const r = el.getBoundingClientRect();
    if (r.height > 0 && r.top < top) top = r.top;
  }
  const h = Math.round(vh - top);
  return (h > 0 && h < vh) ? Math.round(h / _scale()) : 0;
}
function applyResponsive() {
  if (!state.dock) return;
  const d = state.dock;
  // JAG-453: geometry depends on the window mode. FLOAT/FULL take the dock OUT of the
  // flex row entirely (position:fixed), so the docked overlay/width rules must not run.
  if (state.mode !== "dock") {
    d.classList.remove("ed-overlay");
    if (state.mode === "full") {
      d.style.left = "0"; d.style.top = "0"; d.style.right = "0"; d.style.bottom = "0";
      d.style.width = ""; d.style.height = "";
      return;
    }
    if (!state.floatReady) { _applyFloatGeom(); state.floatReady = true; }
    else if (!d.hidden) _clampFloat();
    return;
  }
  state.floatReady = false;
  const overlay = _vw() < 1024;
  d.classList.toggle("ed-overlay", overlay);
  if (overlay) {
    // JAG-3xx: the fixed overlay ran top:44px -> bottom:0, so on a phone it covered
    // the chat composer (send) AND the whole bottom tab bar — those buttons looked
    // DEAD because the dock received every tap. Keep the dock between the real header
    // and the bottom chrome so both stay visible and tappable.
    // JAG-453: clear any float/full inline geometry so it cannot fight the CSS overlay.
    d.style.left = ""; d.style.right = ""; d.style.height = "";
    d.style.top = _headerH() + "px";
    d.style.bottom = _bottomChromeH() + "px";
    d.style.width = "";
  } else {
    d.style.top = ""; d.style.bottom = ""; d.style.left = ""; d.style.right = ""; d.style.height = "";
    d.style.width = _dockWidth() + "px";
  }
}

/* JAG-510: the width of the DOCKED editor, normalised on READ.
   `parseInt` of a missing/empty value is NaN, and a 0 (or a tiny number) stored
   by an older build made the dock a 30px sliver with `hidden:false`. Anything
   below MIN_DOCK_W is replaced by the default AND written back, so a session can
   only ever be broken once — the next load heals it for good. */
function _dockWidth() {
  const raw = parseInt(localStorage.getItem(LS_W) || "", 10);
  const sane = (Number.isFinite(raw) && raw >= MIN_DOCK_W) ? raw : DEFAULT_DOCK_W;
  if (sane !== raw) {
    try { localStorage.setItem(LS_W, String(sane)); } catch (e) { /* ignore */ }
  }
  return Math.max(MIN_DOCK_W, Math.min(sane, _dockMaxW()));
}

/* JAG-453: switch the editor between DOCK (default, in the app row), FLOAT (a movable,
   resizable window over the app) and FULL (fills the whole BROWSER viewport — not the
   OS screen, so the browser chrome stays). */
function _setMode(m) {
  const d = state.dock; if (!d) return;
  state.mode = m;
  localStorage.setItem(LS_MODE, m);
  d.style.cssText = "";                       // drop any previous mode's geometry
  d.classList.toggle("ed-float", m === "float");
  d.classList.toggle("ed-full", m === "full");
  d.classList.remove("ed-overlay");
  state.floatReady = false;
  _syncWinButtons();
  applyResponsive();
  // 92f9d2fcb3fc: with the Control deck up, a detach/attach changes where this window may
  // live (the app is `inert` there) — let the app re-place it.
  if (typeof window._dockControlSettle === "function") window._dockControlSettle();
  _notifyLayout();
  // the dock/float/full switch changes the editor's box — let CodeMirror re-measure.
  if (state.host && state.host.view) state.host.view.requestMeasure();
}
/* The small Windows-style controls: the left one detaches / re-attaches, the middle
   one toggles fullscreen, the right one closes. */
function _syncWinButtons() {
  const d = state.dock; if (!d) return;
  const fb = d.querySelector(".ed-winfloat"), mb = d.querySelector(".ed-winmax");
  if (fb) {
    fb.textContent = state.mode === "dock" ? "⇱" : "⇲";
    fb.title = state.mode === "dock"
      ? "detach — open the editor as a floating window"
      : "re-attach to the WebUI (docked)";
  }
  if (mb) {
    mb.hidden = state.mode === "dock";
    mb.textContent = state.mode === "full" ? "❐" : "⛶";
    mb.title = state.mode === "full"
      ? "exit fullscreen (back to the floating window)"
      : "fullscreen — fill the browser";
  }
}
/* FLOAT geometry: restore the last saved position/size, else centre it under the header. */
function _applyFloatGeom() {
  const d = state.dock;
  let p = null;
  try { p = JSON.parse(localStorage.getItem(LS_POS) || "null"); } catch (e) { p = null; }
  const vw = window.innerWidth, vh = window.innerHeight;
  const w = Math.max(320, Math.min((p && p.w) || Math.min(780, Math.round(vw * 0.72)), vw - 16));
  const h = Math.max(220, Math.min((p && p.h) || Math.min(640, Math.round(vh * 0.82)), vh - 16));
  const left = (p && typeof p.left === "number") ? p.left : Math.round((vw - w) / 2);
  const top = (p && typeof p.top === "number") ? p.top : Math.round(_headerH() + 14);
  d.style.width = w + "px"; d.style.height = h + "px";
  d.style.left = left + "px"; d.style.top = top + "px";
  d.style.right = "auto"; d.style.bottom = "auto";
  if (!d.hidden) _clampFloat();
}
/* Keep a floating window on-screen (never fully above the top / off to the right).
   JAG-510: the title bar (and its tabs) must stay REACHABLE — clamping `top` to
   `vh - 32` left a tall window with only 32px visible and no way to drag it back. */
function _clampFloat() {
  const d = state.dock; if (!d) return;
  const r = d.getBoundingClientRect();
  // 2026-11-15: the dock can be legitimately not rendered (it is hidden while the
  // Control deck owns the row) — a zero rect would clamp the window to 0,0 and
  // throw away the position the operator left it at, on the next resize.
  if (!r.width && !r.height) return;
  const vw = window.innerWidth, vh = window.innerHeight;
  const left = Math.max(0, Math.min(r.left, Math.max(0, vw - Math.max(80, r.width))));
  const top = Math.max(0, Math.min(r.top, Math.max(0, vh - Math.min(r.height, 120))));
  d.style.left = left + "px"; d.style.top = top + "px";
}
function _saveFloatPos() {
  const d = state.dock;
  if (!d || state.mode !== "float") return;
  const r = d.getBoundingClientRect();
  try {
    localStorage.setItem(LS_POS, JSON.stringify({
      left: Math.round(r.left), top: Math.round(r.top),
      w: Math.round(r.width), h: Math.round(r.height),
    }));
  } catch (e) { /* ignore */ }
}

function activeTab() { return state.tabs[state.active] || null; }
function setStatus(m) { if (state.statusEl) state.statusEl.textContent = m || ""; }
function isCodeMode(t) { return t && (t.viewer === "code" || (t.viewer === "markdown" && t.mode === "code")); }

function syncActive() {
  const t = activeTab();
  if (t && isCodeMode(t) && state.host.view) {
    t.value = state.host.value();
    t.dirty = t.value !== t.saved;
  }
}

/* JAG-524: the tree pane mirrors ONE session's workspace (its rows, its root), so
   it must know WHICH session it is showing — the pane itself carries no session
   identity, and `state.root` only said what the last load returned. `null` means
   "never loaded for any session" (it must not default to "", or the very first
   load of a sessionless page would be considered up to date). */
function _treeStale() { return state.treeSid !== SESSION(); }

/* JAG-524: the ONE place that asks the server for the session's listing. It claims
   the pane before the await (so a concurrent caller sees `_treeStale()` false and
   does not fire a second identical load) and throws away a reply that landed after
   the operator switched session — that reply used to be painted anyway, which put
   the PREVIOUS workspace root on screen (a first load of a page whose session is
   not in localStorage yet showed the parent home dir (`~`)). Returns `null` when
   the reply must not be painted. */
async function _sessionListing() {
  const sid = localStorage.getItem("sf_session") || "";
  state.treeSid = sid;
  try {
    const d = await jget("/api/fs/list?session=" + encodeURIComponent(sid));
    if (sid !== (localStorage.getItem("sf_session") || "")) return null;
    return d;
  } catch (e) { return { error: String(e) }; }
}

async function loadTree() {
  const box = state.treeEl;
  if (!box) return;
  // JAG-501: an active search owns the pane — do not repaint the tree under its
  // hits (a manual ↻ or a late async load used to show both lists at once).
  if (state.searchInput && state.searchInput.value.trim()) return;
  setTreeMsg("loading…");
  const d = await _sessionListing();
  if (!d) return;                      // a switch landed mid-flight: it owns the pane
  if (d.error) { setTreeMsg(d.error); return; }
  state.root = d.root || "";
  treeClear();
  const root = document.createElement("div");
  root.className = "remaining ed-root";
  root.style.marginBottom = "4px";
  root.textContent = (d.root ? basename(d.root) : "workspace") + "/";
  box.appendChild(root);
  renderTree(box, d, 0);
  // JAG-524: `_inWorkspace` reads `state.root`, which has just changed — re-render
  // the tabs or a file of the NEW session keeps the ⚠ "outside the workspace"
  // marker it was given while the OLD root was still in memory.
  renderTabs();
  syncTreeActive();   // JAG-500: a freshly loaded tree must highlight the open file
  if (!d.count) setTreeMsg("empty folder");
}

/* JAG-501: the tree pane also hosts the keyboard search, so a reload must clear
   only the TREE — never the `.ed-search` input nor the `.ed-hits` container the
   controller paints into. A descendant selector used to delete the hit rows too:
   a `loadTree()` still in flight from a previous open wiped the results as soon
   as the operator typed. Clearing DIRECT children keeps both, and removes the
   nested folder containers in one step. */
function treeClear() {
  const box = state.treeEl;
  if (!box) return;
  Array.from(box.children).forEach((c) => {
    if (c.classList.contains("ed-search") || c.classList.contains("ed-hits")
        || c.classList.contains("ed-newname")) return;
    c.remove();
  });
}
function setTreeMsg(text) {
  const box = state.treeEl;
  if (!box) return;
  treeClear();
  const m = document.createElement("div");
  m.className = "remaining";
  m.textContent = text;
  box.appendChild(m);
}

/* 2decf525fbe8: ONE tree row — twisty (folders), drawn icon, name. The icon vocabulary
   is the shell's (`window.uiIcon`: folder/file), so the tree, both pickers and
   the rest of the app draw the same glyphs. Shared by the tree and its search. */
function treeRowNode(kind, label, path, opts) {
  const o = opts || {};
  const row = document.createElement("div");
  row.className = "ed-trow" + (o.cls ? " " + o.cls : "");
  const tw = document.createElement("span");
  tw.className = "ed-tw";
  tw.textContent = o.dir ? "▸" : "";
  const ic = document.createElement("span");
  ic.className = "ed-ic";
  ic.innerHTML = window.uiIcon ? window.uiIcon(kind) : "";
  const nm = document.createElement("span");
  nm.className = "ed-nm";
  nm.textContent = label;
  row.appendChild(tw); row.appendChild(ic); row.appendChild(nm);
  if (o.depth) row.style.paddingLeft = (4 + o.depth * 12) + "px";
  if (path) { row.title = path; row.dataset.path = path; }
  if (o.dir) { row.dataset.dir = "1"; row.dataset.depth = String(o.depth || 0); }
  return row;
}

/* 2decf525fbe8: the tree's ONE create affordance — ＋ reveals a naming row; Enter makes
   the folder in the session workspace, Esc cancels. Then the tree reloads and the
   new row is revealed, so creating and finding it are one action. */
function treeNewToggle() {
  const inp = state.treeNew;
  if (!inp) return;
  // The tree pane may be collapsed: reveal it first, or the naming row would be
  // typed into an invisible pane.
  if (state.treeEl && state.treeEl.hidden) {
    state.treeEl.hidden = false;
    localStorage.setItem("sf_ed_tree", "1");
  }
  inp.hidden = !inp.hidden;
  if (!inp.hidden) { inp.value = ""; inp.focus(); }
}
async function treeNewDir() {
  const inp = state.treeNew;
  if (!inp) return;
  const name = (inp.value || "").trim();
  if (!name) { setStatus("type a folder name"); inp.focus(); return; }
  const parent = String(state.root || "").replace(/\/+$/, "");
  if (!parent) { setStatus("workspace unknown — reload the tree"); return; }
  const d = await jpost("/api/fs/mkdir", { path: parent, name: name, session: SESSION() }).catch(() => null);
  if (!d || d.error) { setStatus("create failed: " + ((d && d.error) || "no reply")); return; }
  inp.hidden = true; inp.value = "";
  // An active search owns the pane (loadTree refuses to repaint under it), so the
  // new row could not be revealed: clear the query first.
  if (state.searchInput && state.searchInput.value.trim()) {
    state.searchInput.value = "";
    if (state.search) state.search.clear();
    if (state.treeHits) state.treeHits.innerHTML = "";
  }
  await loadTree();
  setStatus("created " + d.path);
  revealInTree(d.path);
}

function renderTree(container, d, depth) {
  (d.dirs || []).forEach((dir) => {
    const row = treeRowNode("folder", dir.name, dir.path, { dir: true, depth });
    // JAG-503: folder rows carry their identity too, so `revealInTree` can walk
    // the ancestors of a file opened from a hyperlink and expand them one by one.
    const kids = document.createElement("div");
    kids.hidden = true;
    row.onclick = () => { toggleDir(row, kids, dir, depth); };
    container.appendChild(row);
    container.appendChild(kids);
  });
  (d.files || []).forEach((f) => {
    const row = treeRowNode("file", f.name, f.path, { depth });
    if (f.path === activePath()) row.classList.add("active");   // JAG-500: reflect the open file
    row.onclick = () => open(f.path);
    row.oncontextmenu = (e) => { e.preventDefault(); showTreeMenu(e.clientX, e.clientY, f.path); };
    container.appendChild(row);
  });
}

/* JAG-503: one expander shared by the click handler and the reveal walk. Returns
   a promise that resolves once the children are rendered, so `revealInTree` can
   descend level by level instead of giving up on a collapsed folder. */
async function toggleDir(row, kids, dir, depth) {
  kids.hidden = !kids.hidden;
  const tw = row.querySelector(".ed-tw");
  if (tw) tw.textContent = kids.hidden ? "▸" : "▾";
  if (kids.hidden || kids.dataset.loaded === "1") return;
  kids.dataset.loaded = "1";
  const sid = localStorage.getItem("sf_session") || "";
  try {
    const sub = await jget("/api/fs/list?session=" + encodeURIComponent(sid) + "&path=" + encodeURIComponent(dir.path));
    if (sub.error) kids.innerHTML = '<div class="remaining" style="padding-left:' + (16 + depth * 12) + 'px">' + esc(sub.error) + "</div>";
    else renderTree(kids, sub, depth + 1);
  } catch (e) { kids.dataset.loaded = ""; }
}

/* JAG-505: expand/collapse ALL folders, like the session list and the right-rail
   panels. Expand walks the rendered levels in passes (bounded: a deep repo must
   never freeze the dock); collapse is instant and keeps what was loaded. */
function _dirName(row) {
  const nm = row && row.querySelector ? row.querySelector(".ed-nm") : null;
  return nm ? nm.textContent : "";
}
function collapseAll() {
  if (!state.treeEl) return;
  state.treeEl.querySelectorAll('.ed-trow[data-dir="1"]').forEach((row) => {
    const kids = row.nextElementSibling;
    if (kids && !kids.hidden) {
      kids.hidden = true;
      const tw = row.querySelector(".ed-tw");
      if (tw) tw.textContent = "▸";
    }
  });
  setStatus("folders collapsed");
}
/* 2026-12-13 (operator: "collapse expand editor icon can be just one, click
   and reclick"): ⊞/⊟ were two buttons; ONE toggle does both. 2026-12-27 fix: the old
   rule ("a closed folder anywhere expands everything") could never reach its collapse
   branch on a real workspace — expanding is lazy AND budget-capped, so a multi-thousand
   -folder repo never becomes fully open, `_anyClosedDir()` stayed true, and the button
   only ever expanded ("the icon does not collapse"). The toggle now OWNS its direction:
   the FIRST click reads the tree once (any folder open -> collapse, else expand), every
   later click flips the last action. The glyph names the NEXT click (⊞ expands, ⊟
   collapses), like the wrap button below. */
let _foldOpen = null;
function _anyOpenDir() {
  if (!state.treeEl) return false;
  return Array.from(state.treeEl.querySelectorAll('.ed-trow[data-dir="1"]'))
    .some(row => {
      const kids = row.nextElementSibling;
      return !!(kids && !kids.hidden);
    });
}
function _paintFold(expanded) {
  const btn = state.dock && state.dock.querySelector(".ed-fold");
  if (!btn) return;
  btn.textContent = expanded ? "⊟" : "⊞";
  btn.title = expanded ? "collapse every folder" : "expand every folder";
}
async function toggleAll() {
  if (_foldOpen === null) _foldOpen = _anyOpenDir();   // first click: read the tree once
  if (_foldOpen) {
    collapseAll();
    _foldOpen = false;
    _paintFold(false);
  } else {
    await expandAll();
    _foldOpen = true;
    _paintFold(true);
  }
}

async function expandAll() {
  if (!state.treeEl) return;
  let budget = 400;                     // hard cap: max folders opened by one click
  const seen = new Set();
  for (let pass = 0; pass < 8 && budget > 0; pass++) {
    const pending = [];
    for (const row of state.treeEl.querySelectorAll('.ed-trow[data-dir="1"]')) {
      if (budget <= 0) break;
      if (seen.has(row)) continue;
      seen.add(row);
      const kids = row.nextElementSibling;
      if (!kids || !kids.hidden) continue;
      budget -= 1;
      // One pass loads a whole level at once: 400 serial requests would make
      // the click feel stuck.
      pending.push(toggleDir(row, kids,
                             { name: _dirName(row), path: row.dataset.path },
                             parseInt(row.dataset.depth || "0", 10)));
    }
    if (!pending.length) break;
    await Promise.all(pending);
  }
  setStatus(budget > 0 ? "folders expanded" : "folders expanded (limit reached)");
}

/* JAG-500: the file tree and the editor tabs must highlight the SAME file both
   ways. Clicking a tree row opens the file (open -> renderTabs); clicking a tab
   activates it and calls revealInTree. Every path pushes the highlight down to
   the tree through this single function, keyed on the row's dataset.path. */
function activePath() { const t = activeTab(); return t ? t.path : ""; }
function syncTreeActive() {
  if (!state.treeEl) return;
  const want = activePath();
  state.treeEl.querySelectorAll(".ed-trow[data-path]").forEach((r) => {
    r.classList.toggle("active", !!want && r.dataset.path === want);
  });
}

function _inWorkspace(path) {
  if (!state.root) return true;                       // unknown root -> never flag
  if (String(path).startsWith("untitled://")) return true;
  const root = state.root.replace(/\/+$/, "");
  return path === root || path.startsWith(root + "/");
}
/* JAG-282: an open tab shows its full path on hover and, if it lives OUTSIDE the
   workspace, a dashed border + a ⚠ marker. Right-click = copy path (like the tree). */
function renderTabs() {
  const el = state.tabsEl; if (!el) return;
  el.innerHTML = "";
  state.tabs.forEach((t, i) => {
    const temp = !!t.temp || String(t.path).startsWith("untitled://");
    const ext = !temp && !_inWorkspace(t.path);
    const b = document.createElement("div");
    b.className = "ed-tab" + (i === state.active ? " active" : "") + (ext ? " ext" : "");
    b.title = temp ? (t.path + "\n(temp — not saved on disk)")
                   : (t.path + (ext ? "\n⚠ outside the session workspace" : ""));
    const nm = document.createElement("span"); nm.className = "nm" + (t.temp ? " tmp" : ""); nm.textContent = basename(t.path);
    b.appendChild(nm);
    if (ext) { const w = document.createElement("span"); w.className = "ext-i"; w.textContent = "⚠"; b.appendChild(w); }
    if (t.dirty) { const d = document.createElement("span"); d.className = "dirty"; d.textContent = "●"; b.appendChild(d); }
    const x = document.createElement("span"); x.className = "x"; x.textContent = "✕";
    x.onclick = (e) => { e.stopPropagation(); closeTab(i); };
    b.appendChild(x);
    // JAG-494: clicking a tab activates it AND reveals the file in the tree
    // (the reveal action moved off the context menu onto the click itself).
    b.onclick = () => { activate(i); if (!temp && _inWorkspace(t.path)) revealInTree(t.path); };
    b.oncontextmenu = (e) => { e.preventDefault(); showTabMenu(e.clientX, e.clientY, i); };
    el.appendChild(b);
  });
  syncTreeActive();   // JAG-500: keep the tree highlight in step with the active tab
}

function persistTabs() {
  try {
    // temp tabs (dragged-in files) are never persisted
    const paths = state.tabs.filter((t) => !t.temp).map((t) => t.path);
    localStorage.setItem(tabsKey(), JSON.stringify({ paths, active: state.active }));
  } catch (e) { /* ignore */ }
}

function showCode(show) {
  state.dock.querySelector(".ed-host").classList.toggle("hidden", !show);
  state.preview.hidden = show;
}

/* JAG-499b: with no open file the dock stays up on an empty state — hide the code
   host + preview, disable the file actions and show the "no file open" hint. */
function renderEmpty() {
  if (!state.dock) return;
  if (state.emptyEl) {
    state.emptyEl.hidden = false;
    // Reset any one-off honest note (e.g. a pruned dead tab) to the default hint.
    const _t = state.emptyEl.querySelector(".ed-empty-t");
    const _h = state.emptyEl.querySelector(".ed-empty-h");
    if (_t) _t.textContent = "no file open";
    if (_h) _h.textContent = "pick one from the tree";
  }
  state.dock.querySelector(".ed-host").classList.add("hidden");
  if (state.preview) state.preview.hidden = true;
  state.dock.querySelector(".ed-save").disabled = true;
  state.dock.querySelector(".ed-revert").disabled = true;
  state.toggleBtn.hidden = true;
  setStatus("");
}

function renderActive() {
  const t = activeTab();
  if (!t) { renderEmpty(); return; }
  if (state.emptyEl) state.emptyEl.hidden = true;
  const code = isCodeMode(t);
  showCode(code);
  if (code) {
    state.host.mount(t.value, t.lang, t.readonly, onDocUpdate);
    state.host.setReadOnly(t.readonly);
    state.host.focus();
  } else if (t.viewer === "markdown") {
    const raw = t.value || "";
    const htm = window.marked ? window.marked.parse(raw) : esc(raw);
    const clean = window.DOMPurify ? window.DOMPurify.sanitize(htm) : esc(raw);
    state.preview.innerHTML = '<div class="md">' + clean + "</div>";
    // Copy button on every code block (VS Code preview parity [w1]):
    // existing codebase has copyPath/downloadPath for files, but no code-block
    // copy — this is the missing affordance, not a duplicate.
    state.preview.querySelectorAll("pre > code").forEach(codeEl => {
      if (codeEl.dataset.copied) return;
      codeEl.dataset.copied = "1";
      const btn = document.createElement("button");
      btn.type = "button"; btn.className = "ghost code-copy"; btn.textContent = "copy";
      btn.setAttribute("aria-label", "copy code block");
      btn.title = "copy this code block";
      btn.onclick = () => {
        const txt = codeEl.textContent || "";
        const done = () => { btn.textContent = "copied ✓"; setTimeout(() => { btn.textContent = "copy"; }, 1200); };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(txt).then(done).catch(() => { fallbackCopy(txt); done(); });
        } else { fallbackCopy(txt); done(); }
      };
      const pre = codeEl.parentElement;
      if (pre) pre.appendChild(btn);
    });
  } else if (t.viewer === "html") {
    state.preview.innerHTML = "";
    const ifr = document.createElement("iframe");
    ifr.setAttribute("sandbox", "");
    ifr.srcdoc = t.value || "";
    state.preview.appendChild(ifr);
  } else if (t.viewer === "image" || t.viewer === "pdf") {
    state.preview.innerHTML = "";
    const url = (t.temp && t.objectUrl)
      ? t.objectUrl
      : ("/api/fs/raw?path=" + encodeURIComponent(t.path) + (TOKEN() ? "&token=" + encodeURIComponent(TOKEN()) : "") + sessionQS());
    const node = document.createElement(t.viewer === "pdf" ? "iframe" : "img");
    node.src = url;
    if (t.viewer === "pdf") node.setAttribute("style", "width:100%;height:100%;border:0");
    state.preview.appendChild(node);
  } else if (t.viewer === "sheet") {
    renderSheet(t);
  } else {
    state.preview.innerHTML = '<div class="remaining">binary file — no preview (' + esc(t.size ? t.size + " B" : "") + ")</div>";
  }

  const d = state.dock;
  d.querySelector(".ed-save").disabled = !!t.readonly;
  d.querySelector(".ed-revert").disabled = !!t.readonly;
  state.toggleBtn.hidden = t.viewer !== "markdown";
  // the toggle is an ICON: its state and its name carry the truth, not a textContent
  state.toggleBtn.setAttribute("aria-pressed", t.mode === "render" ? "true" : "false");
  { const on = t.mode === "render";
    state.toggleBtn.title = on ? "show the markdown source" : "render the markdown preview";
    state.toggleBtn.setAttribute("aria-label", state.toggleBtn.title); }
  updateStatus();
}

/* EV-45: a spreadsheet opens as a TABLE. The dock asks /api/fs/sheet for one
   sheet at a time (the server bounds it), renders a read-only grid with a tab
   per sheet, and caches the answer on the TAB so switching sheets — or tabs and
   back — never re-downloads the workbook. Read-only is deliberate: a text panel
   is not a spreadsheet editor, so silence would be worse than a grid. */
function colName(i) {
  let s = "", n = i + 1;
  while (n > 0) { const m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = Math.floor((n - 1) / 26); }
  return s;
}
async function renderSheet(t) {
  if (!state.preview) return;
  if (!t._sheet) {
    state.preview.innerHTML = '<div class="remaining">loading sheet…</div>';
    let d;
    try { d = await jget("/api/fs/sheet?path=" + encodeURIComponent(t.path) + sessionQS()); }
    catch (e) { state.preview.innerHTML = '<div class="remaining">sheet error: ' + esc(String(e)) + "</div>"; return; }
    if (!d || d.error) {
      state.preview.innerHTML = '<div class="remaining">' + esc((d && d.error) || "sheet error") + "</div>";
      return;
    }
    t._sheet = d;
  }
  if (activeTab() !== t) return;   // the operator moved on while we were fetching
  const d = t._sheet, rows = d.rows || [];
  const tabs = (d.sheets || []).map((n) =>
    '<button class="xsheet-tab' + (n === d.sheet ? " on" : "") + '" data-sheet="' + esc(n) + '">' +
    esc(n) + "</button>").join("");
  let html = '<div class="xsheet"><div class="xsheet-tabs">' + tabs + "</div>";
  if (!rows.length) {
    html += '<div class="remaining">empty sheet</div>';
  } else {
    // The table is as WIDE as the widest row, not as wide as row 0: a workbook's
    // first row is often a title/label spanning one cell, and using it as the
    // header width clipped every other column (live: "17 rows · 1 cols" on a
    // 6-column dispatch table).
    let cols = 0;
    rows.forEach((r) => { cols = Math.max(cols, r.length); });
    html += '<div class="xsheet-wrap"><table><thead><tr><th></th>' +
      Array.from({ length: cols }, (_x, i) => "<th>" + colName(i) + "</th>").join("") +
      "</tr></thead><tbody>";
    rows.forEach((r, ri) => {
      const cells = r.concat(Array(Math.max(0, cols - r.length)).fill(""));
      html += "<tr><th>" + (ri + 1) + "</th>" +
        cells.map((c) => "<td>" + esc(String(c)) + "</td>").join("") + "</tr>";
    });
    html += "</tbody></table></div>";
    html += '<div class="remaining">' + (d.truncated ? "first " + d.max_rows + " rows · " : "") +
      rows.length + " rows · " + cols + " cols · " + esc(d.sheet) + "</div>";
  }
  html += "</div>";
  state.preview.innerHTML = html;
  state.preview.querySelectorAll(".xsheet-tab").forEach((b) => {
    b.onclick = async () => {
      const want = b.dataset.sheet;
      if (!want || want === d.sheet) return;
      let nd;
      try {
        nd = await jget("/api/fs/sheet?path=" + encodeURIComponent(t.path) +
                        "&sheet=" + encodeURIComponent(want) + sessionQS());
      } catch (e) { return; }
      if (!nd || nd.error) return;
      t._sheet = nd;
      renderSheet(t);
    };
  });
}

function updateStatus() {
  const t = activeTab();
  if (!t) { setStatus(""); return; }
  const bits = [t.path];
  if (!t.temp && !_inWorkspace(t.path)) bits.push("⚠ outside the workspace");
  if (t.readonly) bits.push("read-only");
  if (t.dirty) bits.push("● modified");
  setStatus(bits.join(" · "));
}

function onDocUpdate(u) {
  if (!u.docChanged) return;
  const t = activeTab();
  if (!t) return;
  t.value = state.host.value();
  const wasDirty = t.dirty;
  t.dirty = t.value !== t.saved;
  if (wasDirty !== t.dirty) renderTabs();
  updateStatus();
}

async function open(path, opts) {
  if (!path) return;
  buildDock();
  const wantMode = opts && opts.mode;   // JAG-395: force a viewer mode (e.g. "code" for ROLE.md)
  const restoring = !!(opts && opts.restore) || !!state._restoringTabs;   // a boot/session restore must never toast per dead tab
  const existing = state.tabs.findIndex((t) => t.path === path);
  if (existing >= 0) {
    if (wantMode) state.tabs[existing].mode = wantMode;
    activate(existing);
    if (existing === state.active) renderActive();   // activate() no-ops on the already-active tab
    show();
    if (!opts || opts.reveal !== false) revealInTree(path, { showPane: false });
    return true;
  }
  let d;
  try { d = await jget("/api/fs/read?path=" + encodeURIComponent(path) + sessionQS()); }
  catch (e) { if (restoring) return { error: String(e) }; show(); setStatus("error: " + e); return false; }
  if (!d || d.error) {
    // A link the operator CLICKED must never die silently: the dock status line
    // is easy to miss, so the reason (and the path that was tried) is a toast.
    const msg = (d && d.error) ? d.error : "read error";
    if (restoring) return { error: msg };   // restoreTabs prunes + reports once, below
    show(); setStatus(msg);
    if (typeof window.toast === "function") window.toast("cannot open " + path + " — " + msg, "err");
    return false;
  }
  const viewer = (d.binary && viewerFor(d.path) === "code") ? "binary" : viewerFor(d.path);
  const tab = {
    path: d.path, viewer,
    lang: langOf(d.path),
    mode: wantMode || "render",
    saved: d.text || "", value: d.text || "",
    dirty: false,
    readonly: !!d.truncated || viewer === "binary",
    size: d.size,
  };
  state.tabs.push(tab);
  state.active = state.tabs.length - 1;
  renderTabs();
  renderActive();
  persistTabs();
  show();
  // JAG-503: a chat hyperlink (or any external open) must LOCATE the file in the
  // tree — expand its folders and select the row. `showPane: false` respects a
  // pane the operator deliberately closed; restoreTabs opts out entirely.
  if (!opts || opts.reveal !== false) revealInTree(d.path, { showPane: false });
  return true;
}

function activate(i) {
  if (i === state.active) return;
  syncActive();
  state.active = i;
  renderTabs();
  renderActive();
  persistTabs();
  show();
}

/* 2026-11-15 (operator: "that window is not in the style of the webui"): the editor
   never draws the browser's own confirm box. The app's themed dialog (`uiConfirm` in
   index.html) is the ONE anatomy; the native box stays only as a fallback for a page
   that loads the editor without the app. */
async function appConfirm(title, hint) {
  if (typeof window.uiConfirm === "function") return !!(await window.uiConfirm(title, hint));
  return window.confirm(title + (hint ? "\n\n" + hint : ""));
}

async function closeTab(i) {
  const t = state.tabs[i];
  if (!t) return;
  if (t.dirty && !(await appConfirm('Close "' + basename(t.path) + '"?',
      "It has unsaved changes that will be discarded."))) return;
  if (i === state.active) syncActive();
  if (t.temp && t.objectUrl) { try { URL.revokeObjectURL(t.objectUrl); } catch (e) { /* ignore */ } }
  state.tabs.splice(i, 1);
  if (state.tabs.length === 0) {
    // JAG-499b: keep the dock OPEN on an empty state instead of collapsing the
    // whole editor — the file tree must stay reachable. (persistTabs() runs inside.)
    showEmpty();
    return;
  }
  // JAG-295-fix: after splicing, tabs after `i` shift down. Closing a tab that
  // sits BEFORE the active one must move the active selection left by one, or the
  // editor jumps to the wrong file.
  if (i < state.active) state.active -= 1;
  else if (i === state.active) state.active = Math.min(i, state.tabs.length - 1);
  renderTabs();
  renderActive();
  persistTabs();
}

/* JAG-494: close every open file in the editor (one confirmation if any is
   dirty). JAG-499b: the dock STAYS OPEN on an empty state — it does not hide. */
async function closeAllTabs() {
  if (!state.tabs.length) return;
  const dirty = state.tabs.filter((t) => t.dirty).length;
  if (dirty && !(await appConfirm("Close all " + state.tabs.length + " tabs?",
      dirty + " have unsaved changes."))) return;
  state.tabs.forEach((t) => { if (t.temp && t.objectUrl) { try { URL.revokeObjectURL(t.objectUrl); } catch (e) { /* ignore */ } } });
  state.tabs = [];
  showEmpty();
}

/* JAG-499b: the "no file open" resting state — clears the active tab + the code
   host, keeps the dock visible (so 🗂 files / the tree stay reachable). */
function showEmpty() {
  state.active = -1;
  persistTabs();
  renderTabs();
  if (state.host) state.host.destroy();
  renderEmpty();
  show();
}

async function save() {
  const t = activeTab(); if (!t) { setStatus("no file open"); return; }
  if (t.readonly) { setStatus("file read-only"); return; }
  syncActive();
  try {
    const r = await jpost("/api/fs/write", { path: t.path, content: t.value, session: SESSION() });
    if (r.error) { setStatus("error: " + r.error); return; }
    t.saved = t.value; t.dirty = false;
    renderTabs(); updateStatus();
    setStatus("saved · " + r.bytes + " bytes");
  } catch (e) { setStatus("error: " + e); }
}

function revert() {
  const t = activeTab(); if (!t) return;
  t.value = t.saved;
  t.dirty = false;
  renderTabs();
  renderActive();
  setStatus("reverted");
}

/* 2026-12-07 (operator): *"i want a button to wrap text into the editor wrap on click
   unwrap on reclick"*. The state is a class-free attribute (aria-pressed) so the CSS and
   the screen reader read the SAME truth, and the change goes through the host's wrap
   compartment instead of re-mounting the document. */
function paintWrap() {
  const b = state.dock && state.dock.querySelector(".ed-wrap");
  if (!b) return;
  const on = wrapOn();
  b.setAttribute("aria-pressed", on ? "true" : "false");
  b.title = on ? "wrapping ON — click to unwrap (long lines scroll sideways)"
               : "wrapping OFF — click to wrap long lines";
}
function toggleWrap() {
  localStorage.setItem(LS_WRAP, wrapOn() ? "0" : "1");
  if (state.host) state.host.setWrap(wrapOn());
  paintWrap();
}

function toggleRender() {
  const t = activeTab(); if (!t || t.viewer !== "markdown") return;
  syncActive();
  t.mode = t.mode === "code" ? "render" : "code";
  renderActive();
}

/* JAG-368: opening/closing the dock changes the row width, so the app must re-fit the
   side panels (and re-glue every grip) — otherwise the row can stay over-constrained
   and a panel border ends up off the screen where it cannot be dragged. */
function _notifyLayout() { try { if (window._settleHandles) window._settleHandles(); } catch (e) {} }
/* 2026-11-15 (operator): the rail's editor icon keeps its accent while the dock it
   opens is on screen — the same mark the Inspector jumps use. */
function _paintDockBtn() {
  const b = document.getElementById("dockBtn");
  if (b) b.classList.toggle("is-current", !!state.dock && !state.dock.hidden);
}
function show() {
  buildDock();
  state.dock.hidden = false;
  localStorage.setItem(LS_OPEN, "true");   // JAG-157: an explicit open sticks
  applyResponsive();
  if (!activeTab()) {
    // JAG-515: with no file open the dock must still earn its width — an empty
    // code area with the tree hidden was a blank column. Unhide the tree, then
    // show the compact one-line hint.
    if (state.treeEl && state.treeEl.hidden) {
      state.treeEl.hidden = false;
      localStorage.setItem("sf_ed_tree", "1");
    }
    renderEmpty();
  }
  if (state.treeEl && !state.treeEl.hidden && (_treeStale() || !state.treeEl.querySelector(".ed-trow"))) loadTree();
  _notifyLayout();
  _paintDockBtn();
}
function close() {
  syncActive();
  if (state.dock) state.dock.hidden = true;
  localStorage.setItem(LS_OPEN, "false");
  _notifyLayout();
  _paintDockBtn();
}
function toggle(e) {
  if (!$id("editorDock")) buildDock();
  // JAG-515: opening the dock is ALWAYS show() — with no tabs it lands on the
  // tree (see show()), instead of a restoreTabs() that could leave it hidden.
  if (state.dock.hidden) show(); else close();
}
/* JAG-157: open the editor by default — unless the user closed it on purpose.
   2026-11-01: and never on a NARROW viewport. Below 1024px the dock is a fixed
   overlay ~92vw wide, so a phone booted with the editor floating over the chat
   ("non vedo mai la chat") and over the side-panel arrows (z 30 < 40), which made a
   drawer impossible to close. There it opens only on request. */
async function ensureOpen() {
  buildDock();
  if (localStorage.getItem(LS_OPEN) === "false") return;
  if (_vw() < 1024) return;
  if (state.dock.hidden) await restoreTabs();
}
/* JAG-157: a session switch changes the workspace AND the tab set — reload both. */
async function onSessionChange() {
  syncActive();
  state.tabs = []; state.active = -1;
  if (state.host) state.host.destroy();
  if (state.preview) state.preview.hidden = true;
  buildDock();
  if (state.tabsEl) renderTabs();
  if (localStorage.getItem(LS_OPEN) === "false") return;
  // 2026-11-01: a narrow viewport keeps the dock as the operator left it — it must not
  // pop as a 92vw overlay on every session switch (see ensureOpen).
  if (_vw() < 1024 && state.dock && state.dock.hidden) return;
  await restoreTabs();
  // JAG-505: restoreTabs' reveal already loads (and expands) the tree; loading it
  // again here would wipe the expansion it just made.
  // JAG-524: a re-`open` of the SAME session is not a workspace change, but a real
  // switch is — and the pane still held the PREVIOUS session's rows, so the old
  // guard (`!querySelector(".ed-trow")`) skipped the one reload that mattered and
  // the operator kept reading the wrong folder. `_treeStale()` is the true test.
  if (state.searchInput && state.searchInput.value.trim()) {
    // JAG-525: the search box is session-scoped too — `findPaths` reads `sf_session`
    // when it fires — but a switch left the PREVIOUS session's hits on screen,
    // because `loadTree()` gives up on the pane while a search owns it (JAG-501).
    // Re-run the query against the new workspace instead of mirroring the old one.
    state.treeHits.innerHTML = "";
    setTreeMsg("searching…");
    state.search.run();
    // The flat hits REPLACE the tree, so the pane is never repainted and the
    // workspace root the tab markers read would stay on the previous session.
    _syncRoot();
  } else if (state.treeEl && (_treeStale() || !state.treeEl.querySelector(".ed-trow"))) {
    await loadTree();
  }
}

/* JAG-525: refresh ONLY the workspace root (and the tab markers that depend on it)
   for the session that is live now, without touching the tree rows an active search
   has replaced. */
async function _syncRoot() {
  const d = await _sessionListing();
  if (!d || d.error) return;
  state.root = d.root || "";
  renderTabs();
}

async function restoreTabs() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(tabsKey()) || "null"); } catch (e) { saved = null; }
  // JAG-515: an empty dock is useful only when its file tree is loaded. Keep the
  // established open-by-default behavior, but never leave the tree blank.
  if (!saved || !Array.isArray(saved.paths) || !saved.paths.length) { show(); return; }
  const dead = [];        // saved paths whose file no longer exists: prune them
  const keptFailed = [];  // failed for another reason: keep for the next boot
  state._restoringTabs = true;   // open() stays silent per dead tab; restoreTabs reports once below
  try {
    for (const p of saved.paths.slice(0, 12)) {
      try {
        const r = await open(p, { reveal: false });   // JAG-503: a restore is not a navigation
        if (r && r.error) {
          if (/not a file/.test(r.error)) dead.push(p); else keptFailed.push(p);
        }
      } catch (e) { keptFailed.push(p); }
    }
  } finally { state._restoringTabs = false; }
  if (typeof saved.active === "number" && saved.active >= 0 && saved.active < state.tabs.length) {
    state.active = saved.active; renderTabs(); renderActive();
  }
  if (dead.length) {
    // Prune dead paths from localStorage so the next boot does not retry
    // (and re-toast) them forever. Non-"not a file" failures stay saved.
    if (keptFailed.length) {
      try {
        const paths = state.tabs.filter((t) => !t.temp).map((t) => t.path).concat(keptFailed);
        localStorage.setItem(tabsKey(), JSON.stringify({ paths, active: state.active }));
      } catch (e) { /* ignore */ }
    } else {
      persistTabs();
    }
  }
  show();
  if (dead.length) {
    // ONE status for the whole restore (show()/renderEmpty already ran and
    // cleared it); the empty state names the missing file honestly.
    setStatus(dead.length === 1 ? "removed missing tab: " + dead[0] : "removed " + dead.length + " missing tabs");
    if (!state.tabs.length && state.emptyEl) {
      const _t = state.emptyEl.querySelector(".ed-empty-t");
      const _h = state.emptyEl.querySelector(".ed-empty-h");
      if (_t) _t.textContent = "file missing — tab removed";
      if (_h) _h.textContent = dead[0] + " no longer exists · pick one from the tree or create it";
    }
  }
  // JAG-505: after a reload the ACTIVE restored file must still be LOCATED in the
  // tree (its folders expanded, its row highlighted). Restoring expands nothing
  // per file (JAG-503), so reveal the visible one exactly once here.
  const _t = activeTab();
  if (_t && !_t.temp) revealInTree(_t.path, { showPane: false });
}

function init() {
  // JAG-157: build the dock and open it (default) on the active session's folder.
  const start = () => { buildDock(); onSessionChange(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
}

async function refresh(path) {
  const i = state.tabs.findIndex((t) => t.path === path);
  if (i < 0) { open(path); return; }
  try {
    const d = await jget("/api/fs/read?path=" + encodeURIComponent(path) + sessionQS());
    if (d && !d.error) {
      state.tabs[i].saved = d.text || "";
      state.tabs[i].value = d.text || "";
      state.tabs[i].dirty = false;
      renderTabs();
      if (state.active === i) renderActive();
    }
  } catch (e) { /* ignore */ }
}
/* JAG-160: the dock's reload button refreshes EVERYTHING — the tree plus the
   content of every open (non-temp) tab, re-read from disk. */
async function refreshAll() {
  syncActive();
  // JAG-295-fix: reloading re-reads every open tab from disk and overwrites the
  // in-memory buffer, silently discarding unsaved edits (closeTab already asks;
  // this path did not).
  const dirty = state.tabs.filter((t) => !t.temp && t.dirty);
  if (dirty.length && !(await appConfirm("Reload and discard unsaved changes?",
      dirty.length + " file(s) have unsaved changes."))) return;
  const paths = state.tabs.filter((t) => !t.temp).map((t) => t.path);
  await loadTree();
  for (const p of paths) { await refresh(p); }
  setStatus(paths.length ? ("reloaded · " + paths.length + " tab") : "tree reloaded");
}
function closePath(path) { const i = state.tabs.findIndex((t) => t.path === path); if (i >= 0) closeTab(i); }
function has(path) { return state.tabs.some((t) => t.path === path); }

/* JAG-159: right-click menu on a file row in the tree. */
function hideTreeMenu() { const m = $id("edCtx"); if (m) m.remove(); }
function showTreeMenu(x, y, path) {
  hideTreeMenu();
  const m = document.createElement("div");
  m.id = "edCtx";
  const mk = (label, fn) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.onclick = () => { hideTreeMenu(); fn(); };
    m.appendChild(b);
  };
  mk("⧉ copy path", () => copyPath(path));
  mk("📄 open in editor", () => open(path));
  mk("⇩ download", () => downloadPath(path));
  document.body.appendChild(m);
  // The app's CSS zoom multiplies every `px` length: a click arrives in VISUAL px
  // (`clientX`) while `left` is laid out in CSS px. `_placeMenu` (webui/index.html)
  // divides by the live zoom and clamps in layout px — the same fix the preview and
  // artifact menus already use, so a right-click no longer opens its menu elsewhere.
  if (window._placeMenu) window._placeMenu(m, x, y, false);
}
/* JAG-282: right-click on an editor TAB — copy its path / name, reveal it in the
   tree, download or close. Mirrors the file-tree menu so the two behave alike. */
function showTabMenu(x, y, i) {
  const t = state.tabs[i]; if (!t) return;
  hideTreeMenu();
  const m = document.createElement("div");
  m.id = "edCtx";
  const mk = (label, fn) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.onclick = () => { hideTreeMenu(); fn(); };
    m.appendChild(b);
  };
  const temp = !!t.temp || String(t.path).startsWith("untitled://");
  if (temp) {
    mk("⧉ copy name", () => copyPath(basename(t.path)));
  } else {
    mk("⧉ copy path", () => copyPath(t.path));
    mk("⧉ copy name", () => copyPath(basename(t.path)));
    // JAG-494: "reveal in file tree" is gone from the menu — it now runs on the
    // tab click itself. Kept only the out-of-workspace warning for clarity.
    if (!_inWorkspace(t.path)) mk("⚠ outside the workspace", () => {});
    mk("⇩ download", () => downloadPath(t.path));
  }
  mk("✕ close tab", () => closeTab(i));
  mk("✕✕ close all", () => closeAllTabs());
  document.body.appendChild(m);
  // visual click px -> CSS px (see showTreeMenu: the page may be CSS-zoomed)
  if (window._placeMenu) window._placeMenu(m, x, y, false);
}
/* Reveal a path in the file tree: show the pane, (re)load it, EXPAND the folders
   that contain the file, then flash + highlight its row.
   JAG-503: the tree is lazy, so a file opened from a chat hyperlink (or a tab)
   used to be invisible — its ancestors were collapsed and the row did not exist
   yet. The reveal now walks the path segment by segment, expanding each folder
   exactly like a click would, and only then selects the row. */
function _treeRow(path) {
  if (!state.treeEl) return null;
  return Array.from(state.treeEl.querySelectorAll(".ed-trow"))
    .find((r) => r.dataset.path === path || r.title === path) || null;
}

async function _expandTo(path) {
  const root = String(state.root || "").replace(/\/+$/, "");
  if (!root || !path || String(path).indexOf(root + "/") !== 0) return;
  const rel = String(path).slice(root.length + 1).split("/").filter(Boolean);
  let prefix = root;
  for (let i = 0; i < rel.length - 1; i++) {
    prefix += "/" + rel[i];
    const row = _treeRow(prefix);
    if (!row || row.dataset.dir !== "1") return;
    const kids = row.nextElementSibling;
    if (!kids) return;
    if (kids.hidden) {
      await toggleDir(row, kids, { name: rel[i], path: prefix },
                      parseInt(row.dataset.depth || "0", 10));
    }
    if (kids.dataset.loaded !== "1") return;   // the folder failed to load
  }
}

async function revealInTree(path, opts) {
  if (!state.treeEl) return;
  if (!(opts && opts.showPane === false)) {
    state.treeEl.hidden = false;
    localStorage.setItem("sf_ed_tree", "1");
  } else if (state.treeEl.hidden) {
    return;                                    // the pane is closed: nothing to reveal
  }
  if (_treeStale() || !state.treeEl.querySelector(".ed-trow")) await loadTree();   // JAG-504/524: rows of THIS session
  let hit = _treeRow(path);
  if (!hit) { await _expandTo(path); hit = _treeRow(path); }
  if (!hit) {
    // last resort: a row whose label ends with the basename (never a folder row)
    const base = basename(path);
    hit = Array.from(state.treeEl.querySelectorAll(".ed-trow"))
      .find((r) => r.dataset.dir !== "1" && _dirName(r).endsWith(base)) || null;
  }
  if (hit) {
    hit.scrollIntoView({ block: "center" });
    hit.classList.add("flash");
    setTimeout(() => hit.classList.remove("flash"), 1400);
    if (hit.dataset.path && hit.dataset.dir !== "1") {
      state.treeEl.querySelectorAll(".ed-trow.active").forEach((r) => r.classList.remove("active"));
      hit.classList.add("active");   // JAG-500: reveal also keeps the row highlighted
    }
  }
}
function fallbackCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); } catch (e) { /* ignore */ }
  ta.remove();
}
function copyPath(path) {
  const done = () => setStatus("path copied ✓ " + path);
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(path).then(done, () => { fallbackCopy(path); done(); });
      return;
    }
  } catch (e) { /* fall through */ }
  fallbackCopy(path); done();
}
function downloadPath(path) {
  const url = "/api/fs/raw?path=" + encodeURIComponent(path) + (TOKEN() ? "&token=" + encodeURIComponent(TOKEN()) : "") + sessionQS();
  window.open(url, "_blank");
}
/* JAG-159: drop from the OS -> temp tab (the browser does not expose the path). */
function handleDrop(files) {
  if (!files || !files.length) return;
  Array.from(files).slice(0, 5).forEach((f) => {
    if ((f.type || "").startsWith("image/")) openTempImage(f.name, URL.createObjectURL(f));
    else f.text().then((t) => openTemp(f.name, t)).catch(() => openTemp(f.name, ""));
  });
}
function openTemp(name, text) {
  buildDock();
  const p = "untitled://" + name;
  const i = state.tabs.findIndex((t) => t.path === p);
  if (i >= 0) { activate(i); show(); return; }
  const tab = { path: p, viewer: viewerFor(name), lang: langOf(name), mode: "render",
                saved: text || "", value: text || "", dirty: false, readonly: true,
                size: (text || "").length, temp: true };
  state.tabs.push(tab); state.active = state.tabs.length - 1;
  renderTabs(); renderActive(); show();
  setStatus("dragged file · temporary (not saved)");
}
function openTempImage(name, url) {
  buildDock();
  const p = "untitled://" + name;
  const i = state.tabs.findIndex((t) => t.path === p);
  if (i >= 0) { activate(i); show(); return; }
  const tab = { path: p, viewer: "image", lang: null, mode: "render", saved: "", value: "",
                dirty: false, readonly: true, objectUrl: url, temp: true };
  state.tabs.push(tab); state.active = state.tabs.length - 1;
  renderTabs(); renderActive(); show();
  setStatus("dragged image · temporary");
}

window.SparkEditor = {
  open: (p, opts) => open(p, opts),  // cb90b1a63502: RETURN the promise — openFile() awaits this boolean; dropping it made every successful open report failure
  save,
  refresh,
  refreshAll,
  reloadTree: () => loadTree(),   // JAG-501: workspace changed -> re-root the tree
  // 2026-11-22 ROUND 179: the rules panels link a FOLDER path; this shows the dock and
  // reveals it in the tree. `ensureOpen` alone respects a remembered CLOSE and never
  // opens on a narrow viewport, so the link did nothing there (A54 B-1) — an explicit
  // click is an explicit open, the same contract as opening a file.
  showDock: () => { buildDock(); show(); },
  // 2026-11-22 ROUND 179: the rules panels link a FOLDER path; this reveals it in the
  // tree (expanding its parents) so a click opens where the files are.
  revealInTree,
  // 2026-11-22 ROUND 174: the `inWorkspace` predicate is no longer exported — the chat
  // tool row stopped asking it (the file NAME always opens this dock, which marks a path
  // outside the workspace with its own ⚠). One consumer of a rule, not two.
  closePath,
  has,
  close,
  toggle,
  isOpen: () => !!$id("editorDock") && !$id("editorDock").hidden,
  restore: restoreTabs,
  ensureOpen,
  onSessionChange,
};

init();

export { open, close, toggle };
