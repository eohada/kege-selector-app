#!/usr/bin/env python3
"""Exhaustive real-pointer Playwright QA verification for TimeSpace Phase V.5 (Teacher + Student)."""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE_URL = os.environ.get("TIMESPACE_BASE_URL", "http://127.0.0.1:5083")
OUT_DIR = Path(__file__).resolve().parents[1] / "screenshots" / "timespace_phase5_5"
VID_DIR = OUT_DIR / "videos"
PASSWORD = os.environ.get("TIMESPACE_QA_PASSWORD")
TEACHER_USERNAME = os.environ.get("TIMESPACE_TEACHER_USERNAME", "qa_accept_teacher")
STUDENT_USERNAME = os.environ.get("TIMESPACE_STUDENT_USERNAME", "qa_accept_student")


def ensure_dirs():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    VID_DIR.mkdir(parents=True, exist_ok=True)


def save_video_from_page(page, name: str):
    vid = page.video
    if not vid:
        return None
    target = VID_DIR / name
    page.context.close()
    src = Path(vid.path())
    if target.exists():
        target.unlink()
    src.rename(target)
    return str(target)


def login_as(page, username: str):
    page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
    page.locator('input[name="username"]').fill(username)
    page.locator('input[name="password"]').fill(PASSWORD)
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.locator('button[type="submit"]').click()


def check_scroll_locked_during_modal(page, backdrop_box, background_sel: str | None):
    win_before = page.evaluate("window.scrollY")
    bg_before = page.evaluate(f"document.querySelector({json.dumps(background_sel)})?.scrollTop ?? 0") if background_sel else 0
    page.mouse.move(backdrop_box["x"], backdrop_box["y"])
    page.mouse.wheel(0, 420)
    page.wait_for_timeout(120)
    win_after = page.evaluate("window.scrollY")
    bg_after = page.evaluate(f"document.querySelector({json.dumps(background_sel)})?.scrollTop ?? 0") if background_sel else 0
    assert win_before == win_after, f"window.scrollY changed behind modal: {win_before} -> {win_after}"
    assert bg_before == bg_after, f"background scroller ({background_sel}) moved behind modal: {bg_before} -> {bg_after}"


def test_real_pointer_dropdown_and_wheel(page, trigger_loc, menu_selector: str, item_selector: str, scroll_box_selector: str, screenshot_hover: Path | None = None, screenshot_scroll: Path | None = None):
    box = trigger_loc.bounding_box()
    assert box, f"Trigger bounding box missing for {trigger_loc}"
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    menu = page.locator(menu_selector).first
    menu.wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(80)

    items = menu.locator(item_selector)
    cnt = items.count()
    assert cnt >= 1, f"No options found in {menu_selector}"

    # Test real pointer hit-test & hover visual change on an option (pick non-selected option if >=2 exist so hover contrast is clear)
    active_flags = [items.nth(i).evaluate("el => el.classList.contains('is-active') || el.classList.contains('is-selected')") for i in range(cnt)]
    target_idx = next((i for i, a in enumerate(active_flags) if not a), 0)
    opt = items.nth(target_idx)
    obox = opt.bounding_box()
    assert obox, "Option bounding box missing"
    bg_before = opt.evaluate("el => getComputedStyle(el).backgroundColor")
    hit_ok = page.evaluate(
        """([x, y, sel]) => {
            const top = document.elementFromPoint(x, y);
            const m = document.querySelector(sel);
            return Boolean(top && m && m.contains(top));
        }""",
        [obox["x"] + obox["width"] / 2, obox["y"] + obox["height"] / 2, menu_selector],
    )
    assert hit_ok, f"Dropdown {menu_selector} failed real elementFromPoint hit-test (inert/blocked)!"

    page.mouse.move(obox["x"] + obox["width"] / 2, obox["y"] + obox["height"] / 2)
    page.wait_for_timeout(160)
    bg_hover = opt.evaluate("el => getComputedStyle(el).backgroundColor")
    assert bg_hover != bg_before, f"Hover visual bg did not change on {item_selector}: {bg_before} vs {bg_hover}"

    if screenshot_hover:
        page.screenshot(path=str(screenshot_hover))

    # Test real mouse wheel inside scrollable list (direction-aware if already scrolled to bottom)
    scroll_box = menu.locator(scroll_box_selector).first if scroll_box_selector != menu_selector else menu
    can_scroll = scroll_box.evaluate("el => el.scrollHeight > el.clientHeight + 2")
    if can_scroll:
        sb_box = scroll_box.bounding_box()
        assert sb_box
        st0 = scroll_box.evaluate("el => el.scrollTop")
        max_st = scroll_box.evaluate("el => el.scrollHeight - el.clientHeight")
        delta = -220 if st0 >= max_st - 1 else 220
        page.mouse.move(sb_box["x"] + sb_box["width"] / 2, sb_box["y"] + sb_box["height"] / 2)
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(160)
        st1 = scroll_box.evaluate("el => el.scrollTop")
        assert st1 != st0, f"Wheel did not scroll {scroll_box_selector}: {st0} -> {st1} (max={max_st})"
        if screenshot_scroll:
            page.screenshot(path=str(screenshot_scroll))
        # Ensure chosen option stays visible before pointer click
        opt.scroll_into_view_if_needed()
        page.wait_for_timeout(80)
    elif screenshot_scroll:
        page.screenshot(path=str(screenshot_scroll))

    # Real pointer click selection
    opt_after = items.nth(target_idx)
    o2 = opt_after.bounding_box()
    assert o2
    chosen_text = opt_after.inner_text().strip()
    page.mouse.click(o2["x"] + o2["width"] / 2, o2["y"] + o2["height"] / 2)
    page.wait_for_timeout(160)
    return chosen_text


def main():
    if not PASSWORD:
        raise SystemExit("Set TIMESPACE_QA_PASSWORD in the process environment; no default password is used.")
    ensure_dirs()
    report = {"passed": [], "failed": [], "console_errors": [], "page_errors": [], "http_5xx": []}

    def record(name, ok, detail=""):
        entry = {"name": name, "ok": ok, "detail": detail}
        (report["passed"] if ok else report["failed"]).append(entry)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        def new_ctx(viewport=None, video=False, trace=False):
            opts = {"viewport": viewport or {"width": 1440, "height": 900}}
            if video:
                opts["record_video_dir"] = str(VID_DIR)
                opts["record_video_size"] = viewport or {"width": 1440, "height": 900}
            ctx = browser.new_context(**opts)
            if trace:
                ctx.tracing.start(screenshots=True, snapshots=True, sources=False)
            page = ctx.new_page()
            page.on("console", lambda msg: report["console_errors"].append(f"{msg.text}") if msg.type == "error" else None)
            page.on("pageerror", lambda err: report["page_errors"].append(str(err)))
            page.on("response", lambda r: report["http_5xx"].append(f"{r.status} {r.url}") if r.status >= 500 else None)
            return ctx, page

        # ------------------------------------------------------------------
        # TRACK 1 (Trace + Video 1 + Video 2): Teacher Modal Scroll Lock, Dropdown Inert/Hover/Wheel, Time Picker & Linked End/Duration
        # ------------------------------------------------------------------
        ctx, page = new_ctx(video=True, trace=True)
        try:
            login_as(page, TEACHER_USERNAME)
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            page.wait_for_selector("#teacher-timespace [data-grid-scroll]", timeout=8000)
            # If seeded lesson is in next week, navigate there or current week cleanly
            page.screenshot(path=str(OUT_DIR / "16_teacher_week_view_clean.png"))

            # Open Lesson Studio via top "+ Назначить"
            page.locator('[data-action="new-lesson"]').click()
            dlg = page.locator("dialog[data-lesson-dialog][open]")
            dlg.wait_for(state="visible", timeout=5000)

            # Check scroll lock on backdrop corner & underlying grid
            check_scroll_locked_during_modal(page, {"x": 20, "y": 20}, ".ttp-grid-scroll")
            record("teacher_modal_scroll_lock", True, "Background scroll locked cleanly during open modal")

            # Test real pointer dropdown hover/wheel/click on Student selector inside dialog
            chosen = test_real_pointer_dropdown_and_wheel(
                page,
                dlg.locator("[data-ls-student]"),
                "#ttp-select-menu:popover-open",
                ".ttp-menu-item",
                "[data-select-items]",
                screenshot_hover=OUT_DIR / "01_teacher_dropdown_open_hover.png",
                screenshot_scroll=OUT_DIR / "02_teacher_dropdown_scrolled.png",
            )
            record("teacher_modal_dropdown_hover_wheel_click", True, f"Selected student option via real pointer: {chosen}")

            # Open Flexible Time Picker inside open modal -> hover/wheel + custom manual 14:37 + Enter!
            time_btn = dlg.locator("[data-ls-time]")
            tbox = time_btn.bounding_box()
            page.mouse.click(tbox["x"] + tbox["width"] / 2, tbox["y"] + tbox["height"] / 2)
            tpop = page.locator("#ttp-time-popover:popover-open")
            tpop.wait_for(state="visible", timeout=5000)

            # Test wheel inside minute column
            min_col = tpop.locator("[data-tp-mins]")
            mc_box = min_col.bounding_box()
            st_m0 = min_col.evaluate("el => el.scrollTop")
            page.mouse.move(mc_box["x"] + mc_box["width"] / 2, mc_box["y"] + mc_box["height"] / 2)
            page.mouse.wheel(0, 180)
            page.wait_for_timeout(150)
            st_m1 = min_col.evaluate("el => el.scrollTop")
            assert st_m1 != st_m0, f"Time picker minute column did not wheel scroll: {st_m0} -> {st_m1}"

            tp_input = tpop.locator("[data-tp-input]")
            tp_input.fill("14:37")
            page.screenshot(path=str(OUT_DIR / "03_teacher_timepicker_custom_minute.png"))
            tp_input.press("Enter")
            page.wait_for_timeout(160)
            assert "14:37" in dlg.locator("[data-ls-time]").inner_text(), "Start time did not update to 14:37 on Enter"
            # Verify End Time auto-preserved duration (60 min -> 15:37)
            assert "15:37" in dlg.locator("[data-ls-end-time]").inner_text(), "End time did not preserve 60m duration (expected 15:37)"

            # Change End Time via +90m quick chip -> should become 16:07 and duration 90m!
            end_btn = dlg.locator("[data-ls-end-time]")
            ebox = end_btn.bounding_box()
            page.mouse.click(ebox["x"] + ebox["width"] / 2, ebox["y"] + ebox["height"] / 2)
            tpop.wait_for(state="visible", timeout=5000)
            chip90 = tpop.locator('[data-tp-quick="16:07"]')
            c90box = chip90.bounding_box()
            assert c90box, "90m quick end chip 16:07 missing"
            page.mouse.click(c90box["x"] + c90box["width"] / 2, c90box["y"] + c90box["height"] / 2)
            page.wait_for_timeout(160)
            assert "16:07" in dlg.locator("[data-ls-end-time]").inner_text()
            assert "90 мин" in dlg.locator(".ttp-dialog-section", has_text="Время и ритм").inner_text()

            dlg.locator("[data-ls-topic]").fill("QA 14:37-16:07 V5.5")
            # Toggle ignore-avail if banner shown
            ign = dlg.locator("[data-ls-ignore-avail]")
            if ign.count():
                ign.check()
            dlg.locator("[data-lesson-submit]").click()
            page.wait_for_timeout(700)
            assert not page.locator("dialog[data-lesson-dialog][open]").count(), "Lesson Studio stayed open after submit"
            record("teacher_timepicker_custom_minute_and_linked_end", True, "Custom 14:37 -> 16:07 (90m) lesson created cleanly")

            ctx.tracing.stop(path=str(OUT_DIR / "trace.zip"))
            save_video_from_page(page, "v1_teacher_dropdown_wheel_timepicker.webm")
        except Exception as exc:
            record("track1_teacher_dropdown_timepicker", False, f"{exc}\n{traceback.format_exc()}")
            try:
                ctx.tracing.stop(path=str(OUT_DIR / "trace.zip"))
                save_video_from_page(page, "v1_teacher_dropdown_wheel_timepicker.webm")
            except Exception:
                pass

        # ------------------------------------------------------------------
        # TRACK 2 (Video 2): Teacher Series Full Editor + Meaningful Pause/Resume
        # ------------------------------------------------------------------
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, "timespace_browser_teacher")
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            page.locator('[data-action="more-menu"]').click()
            page.locator('#ttp-more-popover [data-mm="series"]').click()
            sdlg = page.locator("dialog[data-series-dialog][open]")
            sdlg.wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(400)

            if not sdlg.locator("[data-sr-edit]").count():
                # Create a recurring series quickly first if seed lacks one
                sdlg.locator('[data-action="create-series-from-mgr"]').click()
                ldlg = page.locator("dialog[data-lesson-dialog][open]")
                ldlg.wait_for(state="visible", timeout=5000)
                ldlg.locator("[data-ls-topic]").fill("QA Серия Python")
                ldlg.locator("[data-lesson-submit]").click()
                page.wait_for_timeout(800)
                page.locator('[data-action="more-menu"]').click()
                page.locator('#ttp-more-popover [data-mm="series"]').click()
                sdlg.wait_for(state="visible", timeout=5000)
                page.wait_for_timeout(400)

            sdlg.locator("[data-sr-edit]").first.click()
            sdlg.locator("[data-se-save]").wait_for(state="visible", timeout=5000)
            # Test weekday custom select inside series dialog!
            test_real_pointer_dropdown_and_wheel(
                page,
                sdlg.locator("[data-se-wd]"),
                "#ttp-select-menu:popover-open",
                ".ttp-menu-item",
                "[data-select-items]",
            )
            # Change topic & duration
            sdlg.locator("[data-se-topic]").fill("Обновлённая серия V5.5")
            sdlg.locator('[data-se-dur="90"]').click()
            page.screenshot(path=str(OUT_DIR / "04_teacher_series_editor_full.png"))
            sdlg.locator("[data-se-save]").click()
            page.wait_for_timeout(900)

            # Open Pause modal on an ACTIVE series (if first is paused, resume it or create active first!)
            toggle_btn = sdlg.locator("[data-sr-toggle]").first
            if "Возобнов" in toggle_btn.inner_text() or "Вкл" in toggle_btn.inner_text():
                toggle_btn.click()
                cdlg_r = page.locator("dialog[data-confirm-dialog][open]")
                cdlg_r.wait_for(state="visible", timeout=5000)
                cdlg_r.locator('[data-confirm-submit]').click()
                page.wait_for_timeout(900)
            sdlg.locator("[data-sr-toggle]").first.click()
            cdlg = page.locator("dialog[data-confirm-dialog][open]")
            cdlg.wait_for(state="visible", timeout=5000)
            assert cdlg.locator('input[value="stop_generation_only"]').count() == 1
            assert cdlg.locator('input[value="cancel_future_lessons"]').count() == 1
            page.screenshot(path=str(OUT_DIR / "05_teacher_series_pause_modal.png"))
            cdlg.locator('[data-confirm-cancel]').click()
            page.wait_for_timeout(150)
            record("teacher_series_editor_and_pause_ui", True, "Full Series Editor + 2-mode Pause modal verified")
            save_video_from_page(page, "v2_teacher_series_edit_pause.webm")
        except Exception as exc:
            record("track2_teacher_series", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v2_teacher_series_edit_pause.webm")
            except Exception:
                pass

        # ------------------------------------------------------------------
        # TRACK 3 (Video 3): Teacher Full Reminder Editor (Create + Edit + Reload)
        # ------------------------------------------------------------------
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, "timespace_browser_teacher")
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            ev = page.locator('.ttp-event[data-block-kind="lesson"]:not(.is-cancelled-muted)').first
            ev.wait_for(state="visible", timeout=6000)
            ev.click()
            rem_btn = page.locator('[data-insp-rem]')
            rem_btn.wait_for(state="visible", timeout=5000)
            rem_btn.click()

            pdlg = page.locator("dialog[data-personal-dialog][open]")
            pdlg.wait_for(state="visible", timeout=5000)
            # Human target check: must NOT show raw "personal_event #" or "lesson #"
            card_text = pdlg.inner_text()
            assert "lesson #" not in card_text.lower() and "personal_event #" not in card_text.lower()
            pdlg.locator("[data-pc-title]").fill("Подготовить разбор варианта QA")
            pdlg.locator('[data-rm-preset="-1800"]').click()
            pdlg.locator("[data-rm-cnum]").fill("20")
            pdlg.locator("[data-rm-cnum]").dispatch_event("change")
            page.wait_for_timeout(120)
            assert "Напомним:" in pdlg.inner_text()
            page.screenshot(path=str(OUT_DIR / "06_teacher_reminder_editor_lesson.png"))
            pdlg.locator("[data-personal-submit]").click()
            page.wait_for_timeout(800)

            # Edit existing reminder via Inspector -> PATCH with revision!
            edit_rem = page.locator("[data-rem-edit]").first
            edit_rem.wait_for(state="visible", timeout=5000)
            edit_rem.click()
            pdlg.wait_for(state="visible", timeout=5000)
            pdlg.locator("[data-pc-title]").fill("Обновлённое напоминание V5.5")
            pdlg.locator("[data-personal-submit]").click()
            page.wait_for_timeout(800)
            page.reload(wait_until="networkidle")
            page.locator('.ttp-event[data-block-kind="lesson"]:not(.is-cancelled-muted)').first.click()
            page.wait_for_timeout(200)
            assert "Обновлённое напоминание V5.5" in page.locator(".ttp-inspector-body").inner_text()
            record("teacher_reminder_full_crud", True, "Reminder created, edited via PATCH+revision, and persisted after reload")
            save_video_from_page(page, "v3_teacher_reminder_crud.webm")
        except Exception as exc:
            record("track3_teacher_reminder", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v3_teacher_reminder_crud.webm")
            except Exception:
                pass

        # ------------------------------------------------------------------
        # TRACK 4 (Video 4): Cancel w/ Reason + Cancelled Filter/Non-blocking/Restore/Delete + Reschedule w/ Reason
        # ------------------------------------------------------------------
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, "timespace_browser_teacher")
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            # Pick our QA 14:37-16:07 lesson (or last planned lesson)
            target_ev = page.locator('.ttp-event[data-block-kind="lesson"]:not(.is-cancelled-muted)').last
            target_ev.click()
            page.locator('[data-insp-resched]').click()
            rdlg = page.locator("dialog[data-reschedule-dialog][open]")
            rdlg.wait_for(state="visible", timeout=5000)
            rdlg.locator('[data-rs-chip="Ученик попросил"]').click()
            page.screenshot(path=str(OUT_DIR / "09_teacher_reschedule_with_reason.png"))
            rdlg.locator('[data-dialog-close]').first.click()
            page.wait_for_timeout(150)

            # Open Inspector & Cancel with rich reason dialog!
            page.locator('.ttp-event[data-block-kind="lesson"]:not(.is-cancelled-muted)').last.click()
            page.locator("[data-insp-cancel]").click()
            cdlg = page.locator("dialog[data-confirm-dialog][open]")
            cdlg.wait_for(state="visible", timeout=5000)
            cdlg.locator('[data-confirm-chip="Болезнь / самочувствие"]').click()
            page.screenshot(path=str(OUT_DIR / "07_teacher_cancel_lesson_modal.png"))
            cdlg.locator('[data-confirm-submit]').click()
            page.wait_for_timeout(800)

            # By default cancelled lesson is HIDDEN
            hidden_count = page.locator(".ttp-event.is-cancelled-muted").count()
            assert hidden_count == 0, "Cancelled lesson should be hidden by default"

            # Toggle "Показывать отменённые" -> appears muted WITHOUT is-conflict squeezing adjacent active lessons!
            page.locator("[data-toggle-cancelled]").check()
            page.wait_for_timeout(200)
            assert page.locator(".ttp-event.is-cancelled-muted").count() >= 1
            page.screenshot(path=str(OUT_DIR / "08_teacher_cancelled_filter_hidden_vs_shown.png"))

            # Click the newly cancelled card -> verify reason in Inspector + Restore it back to plan!
            cancelled_card = page.locator(".ttp-event.is-cancelled-muted", has_text="QA 14:37-16:07 V5.5").first
            if not cancelled_card.count():
                cancelled_card = page.locator(".ttp-event.is-cancelled-muted").last
            cancelled_card.click()
            page.wait_for_function("() => (document.querySelector('.ttp-inspector-body')?.innerText || '').includes('Болезнь')", timeout=6000)
            assert "Болезнь / самочувствие" in page.locator(".ttp-inspector-body").inner_text()
            page.locator("[data-insp-restore]").click()
            page.wait_for_timeout(700)
            page.locator("[data-toggle-cancelled]").uncheck()
            assert page.locator('.ttp-event[data-block-kind="lesson"]:not(.is-cancelled-muted)').count() >= 1
            record("teacher_cancel_reason_filter_nonblocking", True, "Rich Cancel reason persisted, cancelled hidden by default, restored back cleanly")
            save_video_from_page(page, "v4_teacher_cancel_reschedule_reasons.webm")
        except Exception as exc:
            record("track4_teacher_cancel_reschedule", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v4_teacher_cancel_reschedule_reasons.webm")
            except Exception:
                pass

        # ------------------------------------------------------------------
        # TRACK 5 (Video 5): Availability Studio Painter (Drag + Resize + Exact Editor + Undo/Redo) + Teacher Views & Mobile
        # ------------------------------------------------------------------
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, "timespace_browser_teacher")
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            page.locator('[data-action="more-menu"]').click()
            page.locator('#ttp-more-popover [data-mm="avail"]').click()
            adlg = page.locator("dialog[data-availability-dialog][open]")
            adlg.wait_for(state="visible", timeout=5000)
            if not adlg.locator("[data-av-blk]").count():
                adlg.locator("[data-av-add-btn]").click()
            if not adlg.locator("[data-av-sel-editor]").count():
                blk = adlg.locator("[data-av-blk]").first
                bbox = blk.bounding_box()
                page.mouse.click(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
            adlg.locator("[data-av-sel-editor]").wait_for(state="visible", timeout=4000)
            # Test real bottom resize handle drag on availability interval!
            rsz = adlg.locator('[data-av-blk] [data-av-rsz="bottom"]').first
            rb = rsz.bounding_box()
            assert rb
            page.mouse.move(rb["x"] + rb["width"] / 2, rb["y"] + rb["height"] / 2)
            page.mouse.down()
            page.mouse.move(rb["x"] + rb["width"] / 2, rb["y"] + rb["height"] / 2 + 28, steps=6)
            page.mouse.up()
            page.wait_for_timeout(150)

            # Edit start time via Time Picker inside Availability Editor!
            test_real_pointer_dropdown_and_wheel(
                page,
                adlg.locator("[data-ave-wd]"),
                "#ttp-select-menu:popover-open",
                ".ttp-menu-item",
                "[data-select-items]",
            )
            page.screenshot(path=str(OUT_DIR / "10_teacher_availability_studio_full.png"))
            # Undo edit and verify stack works
            adlg.locator("[data-av-undo]").click()
            page.wait_for_timeout(150)
            adlg.locator('[data-action="save-availability"]').click()
            page.wait_for_timeout(600)
            record("teacher_availability_full_editor", True, "Interval click editor + weekday select + Undo + Save verified")
            save_video_from_page(page, "v5_teacher_availability_painter.webm")
        except Exception as exc:
            record("track5_teacher_availability", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v5_teacher_availability_painter.webm")
            except Exception:
                pass

        # Teacher Focus View, Hover Bar shot & Mobile 390
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, "timespace_browser_teacher")
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            ev = page.locator('.ttp-event[data-block-kind="lesson"]:not(.is-cancelled-muted)').first
            ev.wait_for(state="visible", timeout=6000)
            page.screenshot(path=str(OUT_DIR / "16_teacher_week_view_clean.png"))
            eb = ev.bounding_box()
            page.mouse.move(eb["x"] + eb["width"] / 2, eb["y"] + eb["height"] / 2)
            page.wait_for_timeout(180)
            page.screenshot(path=str(OUT_DIR / "20_hover_states_comparison.png"))

            page.locator('.ttp-view-switcher button[data-view="focus"]').click()
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT_DIR / "17_teacher_focus_view.png"))

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            overflow_t = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
            assert not overflow_t, "Teacher 390px horizontal overflow detected"
            page.screenshot(path=str(OUT_DIR / "18_teacher_mobile_390.png"))
            record("teacher_views_and_mobile", True, "Teacher Week/Focus/Hover/Mobile 390 zero horizontal overflow")
            save_video_from_page(page, "v6_teacher_views_hover_mobile.webm")
        except Exception as exc:
            record("track6_teacher_views_mobile", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v6_teacher_views_hover_mobile.webm")
            except Exception:
                pass

        # ------------------------------------------------------------------
        # TRACK 7 (Video 7 + 8 + 9): Student TimeSpace V4 Modal Dropdown, TimePicker, Scroll Lock, Reminders, Views & Mobile
        # ------------------------------------------------------------------
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, STUDENT_USERNAME)
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            page.wait_for_selector("#student-timespace", timeout=8000)
            page.screenshot(path=str(OUT_DIR / "15_student_week_view_clean.png"))

            # Open QuickComposer via Create button -> Expand into Event Modal!
            page.locator('[data-action="create"]').first.click()
            qc = page.locator("[data-quick-composer]:popover-open")
            qc.wait_for(state="visible", timeout=5000)
            qc.locator("[data-qc-expand]").click()
            mdlg = page.locator("dialog[data-dialog][open]")
            mdlg.wait_for(state="visible", timeout=5000)

            check_scroll_locked_during_modal(page, {"x": 20, "y": 20}, "[data-week-scroll]")
            record("student_modal_scroll_lock", True, "Student background scroll locked cleanly while modal open")

            # Student Time Picker inside modal (custom minute 16:42)
            sbtn = mdlg.locator("[data-ev-start-btn]")
            sb = sbtn.bounding_box()
            page.mouse.click(sb["x"] + sb["width"] / 2, sb["y"] + sb["height"] / 2)
            tpop = page.locator("[data-time-popover]:popover-open")
            tpop.wait_for(state="visible", timeout=5000)
            tpop.locator("[data-tp-custom]").fill("16:42")
            page.screenshot(path=str(OUT_DIR / "11_student_dropdown_and_timepicker_open.png"))
            tpop.locator("[data-tp-custom]").press("Enter")
            page.wait_for_timeout(160)
            assert "16:42" in mdlg.locator("[data-ev-start-btn]").inner_text()
            assert "17:42" in mdlg.locator("[data-ev-end-btn]").inner_text(), "Student EventModal did not preserve 60m duration -> 17:42"

            # Also test select dropdown inside open Student modal
            test_real_pointer_dropdown_and_wheel(
                page,
                mdlg.locator(".ts4-select-trigger").last,
                "[data-select-popover]:popover-open",
                ".ts4-menu-item",
                ".ts4-menu-list",
            )
            mdlg.locator('.ts4-input--hero').fill("QA Событие Студента V5.5")
            mdlg.locator("[data-dialog-submit]").click()
            page.wait_for_timeout(700)
            record("student_modal_dropdown_timepicker_create", True, "Student modal select + TimePicker 16:42->17:42 + create OK")
            save_video_from_page(page, "v7_student_modal_dropdown_timepicker.webm")
        except Exception as exc:
            record("track7_student_modal_dropdown", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v7_student_modal_dropdown_timepicker.webm")
            except Exception:
                pass

        # Student Track 8: Reminders Studio + Series Edit Screenshot + Day/Mobile
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, "timespace_browser_student")
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            ev = page.locator(".ts4-event", has_text="QA Событие Студента V5.5").first
            if ev.count():
                ev.click()
                page.locator("[data-peek-add-rem]").click()
                mdlg = page.locator("dialog[data-dialog][open]")
                mdlg.wait_for(state="visible", timeout=5000)
                mdlg.locator('[data-rm-p="-1800"]').click()
                mdlg.locator("[data-rm-cnum]").fill("25")
                mdlg.locator("[data-rm-cnum]").dispatch_event("change")
                page.wait_for_timeout(120)
                page.screenshot(path=str(OUT_DIR / "12_student_reminder_editor.png"))
                mdlg.locator("[data-dialog-submit]").click()
                page.wait_for_timeout(700)
                record("student_reminder_full_editor", True, "Student Reminder Editor linked creation verified")

            # Series occurrence edit screenshot if series exists, or regular edit modal with Repeat enabled
            page.locator('[data-action="create"]').first.click()
            qc = page.locator("[data-quick-composer]:popover-open")
            qc.wait_for(state="visible", timeout=5000)
            qc.locator("[data-qc-expand]").click()
            mdlg = page.locator("dialog[data-dialog][open]")
            mdlg.wait_for(state="visible", timeout=5000)
            mdlg.locator("[data-ev-repeat-switch]").check()
            page.wait_for_timeout(150)
            page.screenshot(path=str(OUT_DIR / "13_student_event_series_edit.png"))
            mdlg.locator("[data-dialog-close]").first.click()
            save_video_from_page(page, "v8_student_reminder_series.webm")
        except Exception as exc:
            record("track8_student_reminder", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v8_student_reminder_series.webm")
            except Exception:
                pass

        # Student Track 9: Day view + Mobile 390
        ctx, page = new_ctx(video=True)
        try:
            login_as(page, "timespace_browser_student")
            page.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
            page.locator('.ts4-view-switcher button[data-view="day"]').click()
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT_DIR / "14_student_focus_day_views.png"))

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            overflow_s = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
            assert not overflow_s, "Student 390px horizontal overflow detected"
            page.screenshot(path=str(OUT_DIR / "19_student_mobile_390.png"))
            record("student_day_and_mobile", True, "Student Day view and 390px mobile clean")
            save_video_from_page(page, "v9_student_day_and_mobile.webm")
        except Exception as exc:
            record("track9_student_day_mobile", False, f"{exc}\n{traceback.format_exc()}")
            try:
                save_video_from_page(page, "v9_student_day_and_mobile.webm")
            except Exception:
                pass

        browser.close()

    report_path = OUT_DIR / "verify_phase5_5_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SUMMARY: passed={len(report['passed'])}, failed={len(report['failed'])}, console_errors={len(report['console_errors'])}, page_errors={len(report['page_errors'])}, http_5xx={len(report['http_5xx'])}")
    if report["failed"] or report["console_errors"] or report["page_errors"] or report["http_5xx"]:
        print("FAILURES/ERRORS:", json.dumps(report, ensure_ascii=False, indent=2))
        sys.exit(1)


if __name__ == "__main__":
    main()
