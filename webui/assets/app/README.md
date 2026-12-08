# `webui/assets/app/` — the SPA module map

One concern per file, loaded **in numeric order** by the `<script type="module" src>`
tags at the bottom of `webui/index.html` (the order is the boot order, not a preference).
Every module is native ESM: it `import`s named bindings from other modules and re-`export`s
what it owns, so a symbol lives in exactly ONE module and is consumed by name elsewhere.

## Rules this directory follows

1. **`01-core.js` is the LEAF.** It imports nothing, so it evaluates first and its
   `let`/`const` exports are never in a temporal dead zone (TDZ) for a cyclic importer.
   Everything else may import it.
2. **A read accessor plus a setter for anything mutable.** The leaf owns the state
   (`sessionId`, `TOKEN`, `curAns`, …) and exports `setSessionId`, `setTOKEN`; importers
   never assign the binding directly (ESM imports are read-only).
3. **The graph is intentionally dense.** Modules import each other for named helpers; a
   cycle is tolerated because `01-core.js` breaks it. Do NOT add a numbered file without
   checking that it imports nothing that imports it back BEFORE `01`.
4. **No cross-file DOM ownership.** A module owns the elements it creates; a shared
   element read by several modules is exposed through `01-core.js` (`$`, ids) instead of
   each module grabbing it in a different way.
5. **Heavy, non-first-paint work is deferred, not eagerly run.** Boot loaders that fetch
   many endpoints are scheduled through `requestIdleCallback`; lists that are hidden
   (Settings skills, side panels) build on open and are reclaimed on close.

## Load order → responsibility

| # | file | owns |
|---|------|------|
| 01 | `01-core.js` | leaf: `$`, `R`, icons, the mutable session/turn state + its setters |
| 02 | `02-chat-todos.js` | the in-chat task tree (scope/node state, thread titles, free groups) |
| 03 | `03-pwa.js` | the token (probe/store/strip), shell recovery, bottom-pin state, copy helpers |
| 04 | `04-toolcards.js` | tool labels/icons, the turn card, sub-steps, sources, per-session scroll/draft maps |
| 05 | `05-transcript.js` | the transcript tree: node paint, sections, think/answer streams, the send queue, attachments |
| 06 | `06-composer.js` | the composer: copy/toast, file picker, slash menus, the text modal |
| 07 | `07-voice.js` | voice input (Web Speech + server STT), TTS, live speech gating |
| 08 | `08-slash-send.js` | sending a turn, attachments in the chat, the turn's own SSE (`/api/chat`) read loop |
| 09 | `09-sessions.js` | session switch (workspace/editor/todo/model follow), the side-panel loader |
| 10 | `10-session-actions.js` | create/rename/delete a session (folder picker) |
| 11 | `11-context-costs.js` | context/cost readouts, the live cost poll (coalesced) |
| 12 | `12-settings.js` | settings read/write, compaction policy, settings sync |
| 13 | `13-plan-goal.js` | the per-session plan/goal graph |
| 14 | `14-models-approvals.js` | model selector, approvals rules, brand menu |
| 15 | `15-feed.js` | the turn feed: the feed/attach EventSources, `runningSessions`, run cards |
| 16 | `16-tools-panels.js` | the right-hand tool panels + the skills list (built on open) |
| 17 | `17-settings-window.js` | the movable, non-blocking Settings window |
| 18 | `18-inspector.js` | the Inspector panel (user-ordered list) |
| 19 | `19-knowledge-docs.js` | knowledge/docs + workspace index refresh |
| 20 | `20-git.js` | git panel, diff/blame, context-menu actions (largest module) |
| 21 | `21-diff-markdown.js` | the diff modal + markdown/sanitize rendering |
| 22 | `22-terminal-memory.js` | persistent shells + read-only log tabs |
| 23 | `23-layout-boot.js` | layout boot: splitters, scroll/geometry, the `/` menu, slash chips, and the `_boot` fan-out run at the end |

## Neighbours

- `webui/assets/app.css` — the one stylesheet (all panels + layout tokens).
- `webui/assets/vendor/` — `marked` + `DOMPurify` are loaded `defer` in `<head>`;
  CodeMirror (`codemirror.js`, `langs.js`) is only needed by the editor, not by the chat.
- `webui/assets/{editor,console,filtersort,market,dragsort,filetypes,fsfind}.js` — the
  editor/console sub-apps, loaded on demand by the panel that opens them.

## Adding a module

Name it `NN-<concern>.js` with the next free number, add the `<script>` tag in the same
position, import only what you need, and add a row above. A new acceptance test that pins
the behaviour is minted with `python3 scripts/new_test.py "<what it locks>"`.
