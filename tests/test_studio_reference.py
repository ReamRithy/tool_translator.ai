"""Interactions introduced by the reference desktop editor."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from PyQt6.QtCore import Qt, QPointF
from PyQt6.QtWidgets import QToolButton, QSlider, QWidget
from modules.subtitle_generator import SubtitleLine
import test_page_scrolling as scrolling


class ReferenceStudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scrolling.PageScrollingTests.setUpClass()

    def setUp(self):
        self.fixture = scrolling.PageScrollingTests()
        self.fixture.setUp()
        self.page = self.fixture.page
        self.page.subtitle_lines = [
            SubtitleLine(1, 0, 2, "Hello", "សួស្តី", status="Generated"),
            SubtitleLine(2, 2, 4, "Goodbye", "លាហើយ"),
        ]
        self.page._refresh_subtitle_table()

    def tearDown(self):
        self.fixture.tearDown()

    def test_searches_both_languages_and_combines_with_status(self):
        table = self.page.subtitle_table
        self.page.search_box.setText("សួស្តី")
        self.assertFalse(table.isRowHidden(0))
        self.assertTrue(table.isRowHidden(1))
        self.page.status_filter.setCurrentText("Pending")
        self.assertTrue(table.isRowHidden(0))
        self.page.search_box.clear()
        self.assertFalse(table.isRowHidden(1))
        self.assertEqual(self.page.subtitle_summary.text(), "2 subtitles  |  1 Ready  ·  1 Pending")

    def test_selection_duplicate_delete_and_undo_keep_audio_rows_aligned(self):
        self.page.subtitle_table.selectRow(0)
        tools = {button.toolTip(): button for button in self.page.findChildren(QToolButton)}
        tools["Duplicate selected subtitles"].click()
        self.assertEqual(len(self.page.subtitle_lines), 3)
        self.assertEqual(len(self.page._line_audio_paths), 3)
        self.assertEqual(self.page.subtitle_lines[2].index, 3)
        self.page.subtitle_table.selectRow(2)
        tools["Delete selected subtitles"].click()
        self.assertEqual(len(self.page.subtitle_lines), 2)
        self.page.timeline.undo()
        self.assertEqual(len(self.page.subtitle_lines), 3)
        self.assertEqual(len(self.page._line_audio_paths), 3)

    def test_inspector_navigation_and_busy_actions(self):
        self.fixture.window.audio_nav.click()
        self.assertEqual(self.fixture.window.stack.currentIndex(), 3)
        self.assertEqual(self.page.inspector_tabs.currentIndex(), 1)
        sliders = self.page.voice_settings_panel.findChildren(QSlider)
        sliders[0].setValue(120)
        self.assertEqual(self.page.speed_spin.value(), 1.2)
        self.page._set_toolbar_enabled(False)
        self.assertFalse(self.page.btn_generate_all.isEnabled())
        self.assertFalse(sliders[0].isEnabled())
        self.assertFalse(self.page.editor_menu.isEnabled())
        self.page._set_toolbar_enabled(True)
        self.assertTrue(self.page.btn_generate_all.isEnabled())

    def test_reference_size_keeps_all_tracks_and_inspector_tabs_visible(self):
        window = self.fixture.window
        window.resize(1280, 720)
        self.fixture.app.processEvents()
        self.assertFalse(window.sidebar.isVisible())
        self.assertFalse(window.statusBar().isVisible())
        self.assertEqual(self.fixture.scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.fixture.scroll.verticalScrollBar().maximum(), 0)
        tabs = self.page.inspector_tabs
        for index in range(6):
            self.assertTrue(tabs.rect().contains(tabs.tabRect(index)))
            tabs.setCurrentIndex(index)
            self.assertEqual(self.page.inspector_stack.currentIndex(), index)
        timeline = self.page.timeline
        self.assertEqual(timeline.track_scroll.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(timeline.canvas.PROMO_TOP + 22, timeline.track_scroll.viewport().height())
        editor = self.page.findChild(QWidget, "studioEditorPanel")
        console = self.page.findChild(QWidget, "studioLogPanel")
        rail = self.page.findChild(QWidget, "studioSettingsRail")
        preview = self.page.findChild(QWidget, "studioVideoPanel")
        self.assertFalse(console.isVisible())
        self.assertEqual(editor.x(), timeline.x())
        self.assertLess(preview.x(), editor.x())
        self.assertLess(editor.x(), rail.x())
        self.assertEqual(rail.geometry().bottom(), timeline.geometry().bottom())

    def test_motion_and_promo_controls_update_preview_export_and_track_hit_regions(self):
        self.page.motion_speed_slider.setValue(180)
        self.page.motion_dir_buttons["up"].click()
        self.page.motion_text_edit.setText("សូមស្វាគមន៍")
        self.page.btn_preview_motion.click()
        config = self.page.current_text_motion()
        self.assertEqual((config.direction, config.speed, config.enabled), ("up", 180, True))
        self.assertEqual(self.page.motion_speed_badge.text(), "180 px/s")
        self.assertEqual(self.page._overlay_kwargs()["text_motion"]["direction"], "up")
        self.assertTrue(self.page.preview_stage.motion_overlay._force_preview)
        overlay = self.page.preview_stage.motion_overlay
        opaque_image = overlay._image.copy()
        self.page.motion_opacity_slider.setValue(40)
        self.assertEqual(self.page.motion_opacity_badge.text(), "40%")
        self.assertEqual(self.page._overlay_kwargs()["text_motion"]["opacity_pct"], 40)
        self.assertEqual(overlay._config.opacity_pct, 40)
        self.assertNotEqual(overlay._image, opaque_image)
        self.page.promo_size_slider.setValue(24)
        self.page.promo_opacity_slider.setValue(75)
        self.page.promo_position_combo.setCurrentText("Bottom left")
        self.page.update_promo_window(2, 8)
        self.page.btn_preview_promo.click()
        promo = self.page.current_product_promo()
        self.assertEqual((promo.width_pct, promo.opacity_pct, promo.start, promo.end), (24, 75, 2, 8))
        self.assertEqual(self.page._overlay_kwargs()["product_promo"]["position"], "Bottom left")
        canvas = self.page.timeline.canvas
        self.assertEqual(canvas.hit(QPointF(canvas.motion_rect(config).center()))[:2], ("motion", 0))
        self.assertEqual(canvas.hit(QPointF(canvas.promo_rect(promo).center()))[:2], ("promo", 0))

    def test_toolbar_progress_gauge_updates_from_zero_to_hundred(self):
        self.fixture.window.resize(1280, 720)
        self.fixture.app.processEvents()

        toolbar = self.page.findChild(QWidget, "studioToolbar")
        wrap = self.page.findChild(QWidget, "toolbarProgressWrap")
        self.assertIsNotNone(toolbar)
        self.assertIsNotNone(wrap)
        self.assertTrue(wrap.isVisible())
        self.assertGreaterEqual(wrap.geometry().top(), toolbar.geometry().bottom())
        self.assertEqual(self.page.task_progress_bar.minimum(), 0)
        self.assertEqual(self.page.task_progress_bar.maximum(), 100)
        self.assertEqual(self.page.task_progress_bar.value(), 0)
        self.assertEqual(self.page.task_progress_label.text(), "0%")

        # Simulate active task progress messages (fractions, %, timestamps, and ignored retries)
        self.page._task_duration_hint = 100.0
        self.page._set_task_progress(5, "Generating Khmer AI voices...", state="active")
        self.page._on_worker_progress("Generating Khmer speech 1/1 (km-KH-PisethNeural)…")
        self.assertEqual(self.page.task_progress_bar.value(), 15)
        self.page._on_worker_progress("Line 10: temporary no_audio error; retrying (2/3)")
        self.assertEqual(self.page.task_progress_bar.value(), 15)
        self.page._on_worker_progress("Voice progress: 25/50 lines processed")
        self.assertEqual(self.page.task_progress_bar.value(), 48)
        self.assertEqual(self.page.task_progress_label.text(), "48%")
        self.page._on_worker_progress("[10.0 - 80.0s] speech text")
        self.assertEqual(self.page.task_progress_bar.value(), 79)
        self.page._on_worker_progress("Rendering motion banner: 92%")
        self.assertEqual(self.page.task_progress_bar.value(), 92)
        # Monotonic during same task
        self.page._on_worker_progress("Rendering motion banner: 40%")
        self.assertEqual(self.page.task_progress_bar.value(), 92)

        completed = []
        self.page._task_finished(lambda res: completed.append(res), "ok")
        self.assertEqual(completed, ["ok"])
        self.assertEqual(self.page.task_progress_bar.value(), 100)
        self.assertEqual(self.page.task_progress_label.text(), "100%")
        self.assertEqual(self.page.task_progress_bar.property("progressState"), "done")

        from unittest.mock import patch
        with patch("ui.subtitle_page.QMessageBox") as mock_msg:
            self.page._set_task_progress(35, "Exporting...", state="active")
            self.page._task_failed("boom")
            mock_msg.return_value.exec.assert_called_once()
        self.assertEqual(self.page.task_progress_bar.value(), 35)
        self.assertEqual(self.page.task_progress_bar.property("progressState"), "error")

    def test_voice_tab_only_console_log_tracks_errors_and_filters(self):
        self.fixture.window.resize(1280, 720)
        self.fixture.window.show()
        self.fixture.app.processEvents()

        # Visible ONLY on the Voice tab (index 0)
        self.page.inspector_tabs.setCurrentIndex(0)
        self.fixture.app.processEvents()
        self.assertTrue(self.page.voice_console_box.isVisible())
        for idx in range(1, self.page.inspector_tabs.count()):
            self.page.inspector_tabs.setCurrentIndex(idx)
            self.fixture.app.processEvents()
            self.assertFalse(self.page.voice_console_box.isVisible())
        self.page.inspector_tabs.setCurrentIndex(0)
        self.fixture.app.processEvents()

        # Tracks info, retry warnings, and errors with badge count + Errors-only filter
        self.page._clear_voice_log()
        self.assertEqual(self.page.voice_log_error_badge.text(), "0 errors")
        self.page.log("Generating Khmer AI voices...")
        self.page.log("Line 4: Speech retry (2/3)")
        self.page.log("Voice failed on line 7: connection timeout")
        self.assertEqual(self.page.voice_log_error_badge.text(), "1 error")
        self.assertEqual(self.page.voice_log_error_badge.property("logState"), "error")
        plain = self.page.voice_log_console.toPlainText()
        self.assertIn("Generating Khmer AI voices", plain)
        self.assertIn("Speech retry", plain)
        self.assertIn("Voice failed on line 7", plain)

        self.page.btn_voice_log_errors.setChecked(True)
        filtered = self.page.voice_log_console.toPlainText()
        self.assertNotIn("Generating Khmer AI voices", filtered)
        self.assertIn("Speech retry", filtered)
        self.assertIn("Voice failed on line 7", filtered)

        self.page._clear_voice_log()
        self.assertEqual(self.page.voice_log_error_badge.text(), "0 errors")
        self.assertEqual(self.page.voice_log_console.toPlainText(), "")
