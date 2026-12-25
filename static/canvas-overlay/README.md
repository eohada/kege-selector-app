# BooStudy Whiteboard OS (`canvas-overlay`)

Stage 2 modularization of the interactive whiteboard engine. All files are plain, CSP-safe classic JS (zero Jinja, zero `eval`) served via `?v={{ asset_ver(...) }}` with gzip + `immutable` caching.

## Strict load order

Include `templates/sandbox/partials/canvas_overlay_scripts.html` in any template using `window.BooCanvasOverlay` (set `canvas_overlay_defer=true` if deferred loading is needed):

1. `modules/01-state-and-config.js` — Constants, brush/laser/color presets, mutable state, `pageCameraById`, `savePageCamera` / `restorePageCamera`, local storage & context helpers.
2. `modules/02-ui-overlay-and-pages.js` — Overlay DOM, toolbar, laser UI, context bar, page tabs, `switchPage` / `addNewPage` / `deletePage`, background selector, minimap, `fitContentToScreen`, catalog/eraser/more menus.
3. `modules/03-renderer-and-brushes.js` — `redraw()`, spatial culling, all brush renderers (fountain pen, ballpoint, pencil, watercolor, felt-tip, neon, airbrush), shapes, DOM widgets, math/physics tools.
4. `modules/04-tools-and-input.js` — Hit testing, selection box, pointer/stylus/touch handlers (`onPointerDown` / `onPointerMove` / `onPointerUp` / `onPointerCancel`), resize, rotate, flip, sticky notes, image insert, PDF, text editor.
5. `modules/05-history-and-camera.js` — `undo` / `redo`, `zoomBy` / `zoomAtPoint` / `resetZoom`, `onWheel`, `resizeCanvas`, coordinate transforms, hotkeys.
6. `modules/06-lifecycle-and-sync.js` — `_booCanvasOpen` / `_booCanvasClose`, `openIn`, HTTP save/load (`sandbox_mode` + preview capture), `setRealtimeSync`, Socket.IO remote stroke/page sync.
7. `canvas-overlay.js` — Thin facade exporting `window.BooCanvasOverlay` (100% backward-compatible API).

## Quick cheat sheet: where to edit

- **New tool / brush preset / default color:** `01-state-and-config.js` + `03-renderer-and-brushes.js` + `04-tools-and-input.js`.
- **New toolbar button / popover / menu item:** `02-ui-overlay-and-pages.js`.
- **Per-page camera / zoom / page tabs:** `01-state-and-config.js` (`savePageCamera`/`restorePageCamera`), `02-ui-overlay-and-pages.js` (`switchPage`), `05-history-and-camera.js` (`resetZoom`/`zoomAtPoint`).
- **Saving / loading / Socket.IO sync:** `06-lifecycle-and-sync.js`.
- **Public API method:** `canvas-overlay.js`.
