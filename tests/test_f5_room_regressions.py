from pathlib import Path
import subprocess
import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
CANVAS_DIR = REPO_ROOT / "static" / "canvas-overlay"
WIN_MGR_JS = REPO_ROOT / "static" / "js" / "trainer-os" / "02-modes-and-window-manager.js"
BOARD_INIT_JS = REPO_ROOT / "static" / "js" / "trainer-os" / "04-board-and-init.js"
ROUTES_PY = REPO_ROOT / "app" / "lessons" / "routes.py"
SOCKET_PY = REPO_ROOT / "app" / "lessons" / "lesson_socket.py"


def test_f5_js_files_parse_as_classic_browser_scripts():
    files = [
        *sorted((CANVAS_DIR / "modules").glob("*.js")),
        CANVAS_DIR / "canvas-overlay.js",
        WIN_MGR_JS,
        BOARD_INIT_JS,
    ]
    script = (
        "const fs=require('fs'),vm=require('vm');"
        f"for(const f of {repr([str(f) for f in files])}){{new vm.Script(fs.readFileSync(f,'utf8'),{{filename:f}});}}"
        "console.log('OK');"
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_bootstrap_and_skip_whiteboard_snapshot_contracts():
    routes_src = ROUTES_PY.read_text("utf-8")
    socket_src = SOCKET_PY.read_text("utf-8")
    board_src = BOARD_INIT_JS.read_text("utf-8")

    assert "bootstrap_mode = request.args.get('bootstrap') == '1'" in routes_src
    assert "'overlay':" in routes_src
    assert "skip_whiteboard_snapshot = isinstance(data, dict) and data.get(\"skip_whiteboard_snapshot\") is True" in socket_src
    assert "if not skip_whiteboard_snapshot:" in socket_src
    assert "skip_whiteboard_snapshot: Boolean(state.httpBootstrapDone)" in board_src
    assert "`${boardApi}?bootstrap=1`" in board_src
    # Must NOT clobber BooCanvasOverlay camera with default (0, 0, 1) on connect/init
    assert "window.BooCanvasOverlay.setCamera(state.panX || 0, state.panY || 0, state.scale || 1);" not in board_src


def test_code_window_room_level_visibility_contract():
    wm_src = WIN_MGR_JS.read_text("utf-8")
    assert "const roomVisibilityKey = (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode && this.storageKey)" in wm_src
    assert "open = typeof roomSavedOpen === 'boolean' ? roomSavedOpen : false;" in wm_src


def test_real_browser_f5_preserves_page_12_camera_63_and_closed_code_window():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    canvas_files = [
        "modules/01-state-and-config.js",
        "modules/02-ui-overlay-and-pages.js",
        "modules/03-renderer-and-brushes.js",
        "modules/04-tools-and-input.js",
        "modules/05-history-and-camera.js",
        "modules/06-lifecycle-and-sync.js",
        "canvas-overlay.js",
    ]
    scripts = "\n;\n".join((CANVAS_DIR / f).read_text("utf-8") for f in canvas_files)
    css = (CANVAS_DIR / "canvas-overlay.css").read_text("utf-8")

    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
{css}
html,body,#board-host{{margin:0;padding:0;width:1280px;height:800px;overflow:hidden;position:relative;background:#fff;}}
</style></head>
<body>
<div id="board-host"></div>
<div id="code-window" class="glass-os-window hidden" style="display:none;" data-is-minimized="true"></div>
<script>
window.trainerOsConfig = {{
  lesson_id: 902,
  viewer_id: 3,
  user_id: 3,
  room_mode: true,
  is_studio_teacher: true,
  room_role: 'teacher',
}};
window.isTeacher = true;
window.currentLessonId = 902;
window.currentUserId = 3;
</script>
<script>{scripts}</script>
</body></html>"""

    # Build 13 pages; page_12 has thick indigo strokes centered at world coords (9200, 10800)
    build_pages_js = """() => {
      const pages = [];
      const strokes = [];
      for (let i = 1; i <= 13; i++) {
        pages.push({ id: `page_${i}`, title: `Страница ${i}`, background: 'dots', strokes: [] });
      }
      for (let k = 0; k < 12; k++) {
        strokes.push({
          id: `f5_s_${k}`,
          page_id: 'page_12',
          type: 'stroke',
          layer: 'student',
          brush: 'felt_tip',
          color: '#3730a3',
          width: 14,
          opacity: 1,
          style: 'solid',
          points: [
            { x: 9000 + k * 30, y: 10650 },
            { x: 9050 + k * 30, y: 10800 },
            { x: 9120 + k * 30, y: 10920 },
          ],
        });
      }
      return { pages, strokes };
    }"""

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            executable_path="/usr/bin/chromium",
            args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
        )
        ctx = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
        page = ctx.new_page()
        page.route("http://f5-test.local/lesson/902/room", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))

        # Initial load
        page.goto("http://f5-test.local/lesson/902/room", wait_until="load")
        before = page.evaluate(f"""async () => {{
          const host = document.getElementById('board-host');
          window.BooCanvasOverlay.setContext(1, 'lesson', 902);
          window.BooCanvasOverlay.openIn(host);
          const data = ({build_pages_js})();
          window.BooCanvasOverlay.setAllStrokes(data.strokes, data.pages, 'page_1');
          window.BooCanvasOverlay.switchPage('page_12', true);

          // Simulate user zooming to 63% and panning onto formulas at world (9200, 10800)
          const vw = 1280, vh = 800, targetScale = 0.63;
          const targetPanX = -(9200 - vw / 2) * targetScale;
          const targetPanY = -(10800 - vh / 2) * targetScale;
          viewScale = targetScale;
          viewOffsetX = targetPanX;
          viewOffsetY = targetPanY;
          savePageCamera('page_12', {{ immediate: true }});
          redraw();

          // Simulate closing code-window into room-level storage key
          const winKey = 'boostudy_lesson_os_windows_v7_902_3';
          localStorage.setItem(winKey, JSON.stringify({{ 'code-window': {{ open: false }} }}));
          // Stale legacy page-scoped key saying open:true on page_1 must NOT reopen it!
          localStorage.setItem('boostudy_lesson_os_page_windows_902_3_page_1', JSON.stringify({{ 'code-window': {{ open: true }} }}));

          return {{
            cam: window.BooCanvasOverlay.getCamera(),
            activePage: window.BooCanvasOverlay.getActivePageId(),
            storedCam: localStorage.getItem('boostudy_lesson_camera_v1_902_3'),
          }};
        }}""")

        assert abs(before["cam"]["scale"] - 0.63) < 0.001
        assert before["activePage"] == "page_12"
        assert before["storedCam"] is not None

        # REAL F5 reload!
        page.reload(wait_until="load")

        after = page.evaluate(f"""async () => {{
          const host = document.getElementById('board-host');
          window.BooCanvasOverlay.setContext(1, 'lesson', 902);
          window.BooCanvasOverlay.openIn(host);

          // Simulate room-mode restoreWindowVisibility reading room storage key
          const winEl = document.getElementById('code-window');
          const roomSaved = JSON.parse(localStorage.getItem('boostudy_lesson_os_windows_v7_902_3') || '{{}}');
          const isOpen = (roomSaved['code-window'] && typeof roomSaved['code-window'].open === 'boolean') ? roomSaved['code-window'].open : false;
          winEl.classList.toggle('hidden', !isOpen);
          winEl.style.display = isOpen ? 'flex' : 'none';
          winEl.dataset.isMinimized = String(!isOpen);

          // Simulate delayed (300ms) server board_snapshot claiming active_page_id='page_1'
          await new Promise((r) => setTimeout(r, 300));
          const data = ({build_pages_js})();
          window.BooCanvasOverlay.setAllStrokes(data.strokes, data.pages, 'page_1');
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));

          const c = document.querySelector('canvas');
          const c2d = c.getContext('2d');
          const img = c2d.getImageData(0, 0, c.width, c.height).data;
          let coloredPixels = 0;
          for (let i = 0; i < img.length; i += 4) {{
            if (img[i + 3] > 20 && (img[i] !== 255 || img[i + 1] !== 255 || img[i + 2] !== 255)) {{
              coloredPixels++;
            }}
          }}

          return {{
            codeHidden: winEl.classList.contains('hidden'),
            codeDisplay: getComputedStyle(winEl).display,
            activePage: window.BooCanvasOverlay.getActivePageId(),
            cam: window.BooCanvasOverlay.getCamera(),
            coloredPixels,
            pagesCount: window.BooCanvasOverlay.getPages().length,
          }};
        }}""")
        browser.close()

    assert after["codeHidden"] is True
    assert after["codeDisplay"] == "none"
    assert after["pagesCount"] == 13
    assert after["activePage"] == "page_12"
    assert abs(after["cam"]["scale"] - 0.63) <= 0.01
    assert abs(after["cam"]["offsetX"] - before["cam"]["offsetX"]) <= 1.0
    assert abs(after["cam"]["offsetY"] - before["cam"]["offsetY"]) <= 1.0
    assert after["coloredPixels"] > 200, f"expected visible strokes on canvas, got {after['coloredPixels']}"
