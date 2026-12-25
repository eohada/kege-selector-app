# Trainer OS Frontend Modules

Extracted verbatim from `templates/sandbox/trainer.html` (zero-regression Stage 1 split).
All files are plain static assets (zero Jinja tags) served via `?v={{ asset_ver(...) }}` with gzip + `immutable` caching.

## Strict load order

1. `01-modals-and-vfs.js` — Custom OS modals, virtual filesystem (VFS), explorer, editor shortcuts, syntax highlighting.
2. `02-modes-and-window-manager.js` — Hub/Arena switcher, `OSWindowManager` (drag/resize/z-index, `ROOM_SCOPED_WINDOWS`, `PAGE_SCOPED_WINDOWS`), open/close/minimize actions.
3. `03-runner-theory-notes.js` — Python runner (Skulpt + KEGE fallback), theory pane, editor preferences, notes persistence.
4. `04-board-and-init.js` — Canvas board bridge, source control, page switch (`onLessonPageSwitch`), socket setup, startup bootstrap. Reads `window.trainerOsConfig.socket_io_url`.
5. `05-room-live-sync.js` — Loaded only when `room_mode=true`: live room sync handlers.
6. `06-room-collaboration.js` — Loaded only when `room_mode=true`: collaborative room presence/controls.
7. `07-bootstrap.js` — Final page bootstrap hook.

## Related files

- CSS: `static/css/trainer-os/{base,windows,sandbox-overrides}.css`
- HTML partials: `templates/sandbox/partials/trainer_os/*.html`
- Canvas engine (Stage 2, untouched here): `static/canvas-overlay/canvas-overlay.js`
- Video call controller (untouched): `static/js/lesson-livekit-os.js`
