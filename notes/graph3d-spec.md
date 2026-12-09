# 3D codebase map — panel spec and the ONE adapter

Status: implemented on `evo/graph3d` (2026-12-10). Recon job **J157** was still
running when this landed, so the data contract below is the CURRENT one and the
adapter is the single line to change when J157 reports the real graph endpoint.

## The adapter (the whole integration surface)

`webui/assets/app/24-graph3d.js`:

```js
const G3D_ENDPOINT = "/api/codebase/files";
```

That constant is the ONLY place a URL appears. Two functions read it:

| function | role |
|---|---|
| `graph3dLoadGraph({session})` | THE ADAPTER — fetches `G3D_ENDPOINT + graph3dSessionQS(session)` and returns the raw payload. Uses the SPA's `window.api` when present, else a bearer `fetch`. |
| `graph3dBuildGraph(payload, cap)` | turns the payload into `{nodes, links, groups, rest, workspace, total}`. |

### Current endpoint (verified in the tree)

`GET /api/codebase/files?session=<sid>` → `src/longrun/core/api_v02.py:6847`
(`codebase_files`) → `longrun.memory.codeindex.list_files(ws)` →
`{workspace: <realpath>, files: [{path, lang, chunks}]}`.

`/api/kb/*` does **not** exist in this tree: the knowledge surface is
`/api/knowledge/*` (global notebooks) and the codebase surface is
`/api/codebase/*`. The panel therefore targets the codebase index, which is the
one that actually describes the indexed codebase.

### When J157 lands

1. Change `G3D_ENDPOINT` to the real graph route.
2. If the payload already carries real edges, replace the body of
   `graph3dBuildGraph` with a direct mapping (`{nodes:[{id,label,group,...}],
   links:[{s,t}]}`) — the renderer, the sim, the LOD and the interactions do not
   change, because they only consume that shape.
3. Nothing else in the file names a URL, and no other file names one at all.

## Derived graph shape (current)

`workspace → directory hub → file`, built in O(n):

* `root` — one node, label = the workspace's last path segment;
* `dir:<first-segment>` — one hub per top-level group, edge from root;
* `f:<path>` — one node per indexed file, edge from its hub.

Grouping is the first path segment, falling back to the file's `lang`. That is a
real tree derived from the data — no invented edges.

## Efficiency contract

| mechanism | why |
|---|---|
| the sim **stops itself** when mean speed stays `< 0.02` for 24 frames | a settled graph costs 0 frames of CPU; the loop only restarts on an interaction (`wake`) |
| repulsion has a **cut-off radius** (260 units) | the O(n²) pass skips most pairs |
| **LOD**: labels only when on-screen scale ≥ 0.55, and at most 90 per frame | the label pass is the expensive part of a 2D canvas |
| node set **capped** at 220 on load, `+140` per expand | a 5,000-file index cannot freeze the tab |
| hard ceiling of 900 ticks | a pathological graph always terminates |
| one `project()` reused by draw AND picking | what you click is what you saw; no second projection to drift |

No external 3D library: the projection is one yaw/pitch rotation plus a
perspective divide, and the layout is a velocity-Verlet force sim — both a few
dozen lines, versus ~600 KB of parsed bundle for circles and lines.

## Interactions (WeKnora wiki-graph vocabulary)

| gesture | effect |
|---|---|
| drag | rotate (yaw + pitch) |
| shift+drag | pan |
| wheel | zoom (`dist` 120…2600) |
| click a node | detail sidebar: kind, language, chunks, link count, neighbours (clickable) |
| hover | tooltip via the canvas `title` (label + chunk count) |
| double-click a hub | expand that group by `G3D_EXPAND_STEP` |
| search box | highlights matches, dims the rest; Enter selects the first hit |
| group chips | show/hide a group |
| `fit` | reset the camera |

## Two entry points

1. **In the SPA** — right-click the Codebase inspector section → **3D map**
   (opens the overlay) or **Open the map in a new tab**.
   The menu builder (`_openCtx`) is imported lazily, so the module stays loadable
   on its own; a page without that section simply never binds.
2. **Own tab** — `GET /graph3d` serves `webui/graph3d.html`, which mounts the same
   module full-viewport. Same pattern as `/console` and `/orbit`.

## Files

| file | role |
|---|---|
| `webui/assets/app/24-graph3d.js` | the panel: adapter, graph build, sim, render, interactions, mount |
| `webui/graph3d.html` | the standalone deck page |
| `webui/assets/app.css` | `.g3d-*` layout/colour (appended; no JS edit needed for a theme) |
| `webui/index.html` | loads the module last |
| `src/longrun/core/httpapi.py` | the `/graph3d` route |

## Not verified

* The rendered layout in a real browser — `browser` is text-only, so only the
  module's syntax and its pure functions are proven here.
* 60 fps at a few hundred nodes on the operator's machine: the design targets it
  (cut-off, self-stopping loop, LOD cap) but no live trace was taken.
