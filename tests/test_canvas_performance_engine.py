from pathlib import Path
import subprocess
import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
CANVAS_MODULES = REPO_ROOT / "static" / "canvas-overlay" / "modules"
HEADER_HTML = REPO_ROOT / "templates" / "sandbox" / "partials" / "trainer_os" / "header.html"
BOARD_INIT_JS = REPO_ROOT / "static" / "js" / "trainer-os" / "04-board-and-init.js"
LESSON_SOCKET_PY = REPO_ROOT / "app" / "lessons" / "lesson_socket.py"


def _run_node(code: str) -> str:
    proc = subprocess.run(
        ["node", "-e", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc.stdout.strip()


def test_all_canvas_modules_parse_as_classic_browser_scripts():
    files = sorted(CANVAS_MODULES.glob("*.js")) + [
        REPO_ROOT / "static" / "canvas-overlay" / "canvas-overlay.js",
        BOARD_INIT_JS,
    ]
    script = """
    const fs = require('fs');
    const vm = require('vm');
    const files = %s;
    for (const f of files) {
      const src = fs.readFileSync(f, 'utf8');
      new vm.Script(src, { filename: f });
    }
    console.log('OK:' + files.length);
    """ % (repr([str(f) for f in files]),)
    assert _run_node(script) == f"OK:{len(files)}"


def test_bbox_cache_invalidation_and_rotation_expansion():
    renderer_src = (CANVAS_MODULES / "03-renderer-and-brushes.js").read_text("utf-8")
    state_src = (CANVAS_MODULES / "01-state-and-config.js").read_text("utf-8")
    js = r"""
    const assert = require('assert');
    let strokeBboxCache = new WeakMap();
    """ + "\n" + "\n".join(
        line for line in renderer_src.splitlines()
        if False
    )
    # Extract the exact bbox helpers from 03-renderer-and-brushes.js
    start = renderer_src.index("function invalidateStrokeBbox(")
    end = renderer_src.index("function ensureStaticLayerCanvas(")
    helpers = renderer_src[start:end]
    run_js = f"""
    const assert = require('assert');
    let strokeBboxCache = new WeakMap();
    let strokes = [];
    {helpers}
    const s = {{
      id: 'st_1',
      type: 'stroke',
      width: 4,
      rotation: 0,
      points: [{{ x: 100, y: 100 }}, {{ x: 200, y: 120 }}],
    }};
    const b1 = getStrokeWorldBbox(s);
    assert(b1 && b1.minX < 100 && b1.maxX > 200);
    // Same object returns cached reference
    const b2 = getStrokeWorldBbox(s);
    assert.strictEqual(b1, b2);
    // Invalidate forces fresh object
    s.points[0].x = 50;
    invalidateStrokeBbox(s);
    const b3 = getStrokeWorldBbox(s);
    assert.notStrictEqual(b1, b3);
    assert(b3.minX < 50);
    // Rotation expands AABB conservatively
    s.rotation = 45;
    const bRot = getStrokeWorldBbox(s);
    const hUnrot = b3.maxY - b3.minY;
    const hRot = bRot.maxY - bRot.minY;
    assert(hRot > hUnrot, 'rotated bbox height should expand');
    // Space-anchored strokes bypass culling bbox
    assert.strictEqual(getStrokeWorldBbox({{ type: 'stroke', space: {{ left: 0, top: 0, width: 100, height: 100 }}, points: [{{ x: 1, y: 1 }}] }}), null);
    console.log('BBOX_OK');
    """
    assert _run_node(run_js) == "BBOX_OK"
    assert "let strokeBboxCache = new WeakMap();" in state_src


def test_static_layer_exclusion_and_no_double_render_contract():
    renderer_src = (CANVAS_MODULES / "03-renderer-and-brushes.js").read_text("utf-8")
    start = renderer_src.index("function buildStaticBakedExclusionKey(")
    end = renderer_src.index("function stampStrokeIntoStaticLayer(")
    helper = renderer_src[start:end]
    run_js = f"""
    const assert = require('assert');
    let staticLayerBakedIds = new Set(['baked_1', 'baked_2']);
    {helper}
    // Brand-new stroke on pointerdown is NOT baked -> cache stays HOT
    assert.strictEqual(buildStaticBakedExclusionKey(new Set(['brand_new_stroke'])), '');
    // Moving/lerping a baked object excludes it from static layer so it never double-renders
    assert.strictEqual(buildStaticBakedExclusionKey(new Set(['baked_2', 'brand_new_stroke'])), 'baked_2');
    assert.strictEqual(buildStaticBakedExclusionKey(new Set()), '');
    console.log('EXCL_OK');
    """
    assert _run_node(run_js) == "EXCL_OK"
    assert "markStaticLayerDirty()" in (CANVAS_MODULES / "02-ui-overlay-and-pages.js").read_text("utf-8")
    assert "beginStaticLayerCameraGesture(90)" in (CANVAS_MODULES / "05-history-and-camera.js").read_text("utf-8")
    assert "stampStrokeIntoStaticLayer(finished)" in (CANVAS_MODULES / "04-tools-and-input.js").read_text("utf-8")
    assert "disposeStaticLayer()" in (CANVAS_MODULES / "06-lifecycle-and-sync.js").read_text("utf-8")
    # Ensure Image.onload marks static layer dirty
    assert "cached.onload = () => {\n          markStaticLayerDirty();\n          scheduleRedraw();\n        };" in renderer_src


def test_coalesced_events_and_pressure_backward_compatibility():
    input_src = (CANVAS_MODULES / "04-tools-and-input.js").read_text("utf-8")
    renderer_src = (CANVAS_MODULES / "03-renderer-and-brushes.js").read_text("utf-8")
    assert "e.getCoalescedEvents" in input_src
    assert "ev.pointerType === 'pen'" in input_src
    assert "Math.round(Math.min(1, Math.max(0.15, ev.pressure)) * 100) / 100" in input_src
    # Legacy strokes without `p` never trigger variable-width path
    start = renderer_src.index("function strokeHasVariablePressure(")
    end = renderer_src.index("function drawVariableWidthQuadratic(")
    helper = renderer_src[start:end]
    run_js = f"""
    const assert = require('assert');
    {helper}
    assert.strictEqual(strokeHasVariablePressure([{{ x: 0, y: 0 }}, {{ x: 10, y: 10 }}]), false);
    assert.strictEqual(strokeHasVariablePressure([{{ x: 0, y: 0, p: 0.5 }}, {{ x: 10, y: 10, p: 0.5 }}]), false);
    assert.strictEqual(strokeHasVariablePressure([{{ x: 0, y: 0, p: 0.25 }}, {{ x: 10, y: 10, p: 0.85 }}]), true);
    console.log('PRESSURE_OK');
    """
    assert _run_node(run_js) == "PRESSURE_OK"


def test_live_stroke_socket_sanitizer_preserves_optional_pressure():
    src = LESSON_SOCKET_PY.read_text("utf-8")
    assert "def _sanitize_live_point(point):" in src
    assert 'out["p"] = round(p_val, 2)' in src
    # Execute extracted sanitizer logic directly
    import textwrap
    start = src.index("            def _sanitize_live_point(point):")
    end = src.index("            safe_points = []", start)
    block = textwrap.dedent(src[start:end])
    ns = {"math": __import__("math")}
    exec(block, ns)
    fn = ns["_sanitize_live_point"]
    assert fn({"x": 10, "y": 20}) == {"x": 10.0, "y": 20.0}
    assert fn({"x": 10, "y": 20, "p": 0.456}) == {"x": 10.0, "y": 20.0, "p": 0.46}
    assert fn({"x": 10, "y": 20, "p": 1.5}) == {"x": 10.0, "y": 20.0}
    assert fn({"x": 10, "y": 20, "p": True}) == {"x": 10.0, "y": 20.0}
    assert fn({"x": float("nan"), "y": 20}) is None


def test_fps_hud_toggle_is_admin_or_creator_only_and_defaults_off():
    header = HEADER_HTML.read_text("utf-8")
    board_init = BOARD_INIT_JS.read_text("utf-8")
    renderer = (CANVAS_MODULES / "03-renderer-and-brushes.js").read_text("utf-8")
    # Toggle must sit inside the is_admin / is_creator Jinja block
    netsim_pos = header.index('id="control-netsim-section"')
    hud_pos = header.index('id="control-perf-hud-section"')
    endif_pos = header.index("{% endif %}", netsim_pos)
    assert netsim_pos < hud_pos < endif_pos
    assert 'id="control-perf-hud-toggle"' in header
    assert "HUD производительности (FPS)" in header
    assert "checked" not in header[hud_pos:endif_pos]
    assert "trainerOsConfig.is_admin_or_creator" in board_init
    assert "perfHudToggle.checked = false;" in board_init
    assert "window.BooPerfHud" in renderer
    assert "perfHudEnabled = Boolean(enabled) && isAdmin;" in renderer
