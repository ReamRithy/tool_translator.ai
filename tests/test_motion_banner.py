"""Live banner controls, timeline edits and actual FFmpeg compositing."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from dataclasses import replace
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QPointF, Qt, QUrl, QEvent, QPoint
from PyQt6.QtGui import QImage, QMouseEvent
from PyQt6.QtMultimedia import QVideoFrame
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
from modules.motion_banner import (MotionBannerConfig, TEMPLATES, ANIMATIONS, banner_geometry,
                                   banner_caption_anchor, render_banner_frame)
from modules.caption_layout import CaptionAnchor
from modules.video_processor import VideoProcessor
import test_page_scrolling as scrolling


class MotionBannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scrolling.PageScrollingTests.setUpClass()

    def test_templates_animation_and_roundtrip(self):
        config = MotionBannerConfig(enabled=True, title="សាកល្បង", phone="012 345 678", page="Sample Page")
        self.assertEqual(MotionBannerConfig.from_dict(config.to_dict()), config)
        images = [render_banner_frame(replace(config, template=name), 360, 640, 2) for name in TEMPLATES]
        self.assertEqual(len({image.constBits().asstring(image.sizeInBytes()) for image in images}), 6)
        for animation in ANIMATIONS:
            cfg = replace(config, animation=animation)
            self.assertNotEqual(render_banner_frame(cfg, 360, 640, .05), render_banner_frame(cfg, 360, 640, 2), animation)

    def test_upload_finished_artwork_is_beside_replace_and_can_return_to_templates(self):
        fixture = scrolling.PageScrollingTests(); fixture.setUp()
        try:
            fixture.window.resize(1280, 720); fixture.app.processEvents()
            page = fixture.page; panel = page.banner_panel
            self.assertGreater(panel.upload_banner_button.x(), panel.replace_image_button.x())
            self.assertEqual(panel.upload_banner_button.y(), panel.replace_image_button.y())
            self.assertEqual(fixture.scroll.horizontalScrollBar().maximum(), 0)
            with tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, "ready-banner.png")
                artwork = QImage(400, 80, QImage.Format.Format_RGBA8888)
                artwork.fill(Qt.GlobalColor.red); artwork.setPixelColor(200, 40, Qt.GlobalColor.transparent)
                artwork.save(path)
                with patch("ui.subtitle_page.QFileDialog.getOpenFileName", return_value=(path, "")):
                    panel.upload_banner_button.click()
                cfg = page.current_motion_banner()
                self.assertEqual(cfg.banner_image_path, path)
                self.assertTrue(cfg.enabled)
                self.assertFalse(panel.title.isEnabled())
                self.assertEqual(page._overlay_kwargs()["motion_banner"]["banner_image_path"], path)
                copied = page.duplicate_banner(0)
                self.assertEqual(page.motion_banners()[copied].banner_image_path, path)
                output = render_banner_frame(cfg, 400, 720, 2)
                self.assertEqual(output.pixelColor(20, output.height() // 2).name(), "#ff0000")
                rect = banner_geometry(cfg, 400, 720)
                self.assertAlmostEqual((rect.height() - 2 * round(rect.width() * .035)) / rect.width(), .2, delta=.01)
                self.assertLess(output.pixelColor(output.width() // 2, output.height() // 2).alpha(), 255)
                with patch("ui.subtitle_page.QFileDialog.getOpenFileName", return_value=("", "")):
                    panel.upload_banner_button.click()
                self.assertEqual(page.current_motion_banner().banner_image_path, path)
                with patch("ui.subtitle_page.QFileDialog.getOpenFileName", return_value=("missing.png", "")), patch.object(page, "_warn") as warn:
                    panel.upload_banner_button.click()
                warn.assert_called_once()
                self.assertEqual(page.current_motion_banner().banner_image_path, path)
                panel.templates.button(1).click()
                self.assertEqual(page.current_motion_banner().banner_image_path, "")
                self.assertTrue(panel.title.isEnabled())
                self.assertEqual(page.motion_banners()[copied].banner_image_path, path)
        finally:
            fixture.tearDown()

    def test_alt_drag_copies_banner_and_copies_have_independent_timing(self):
        fixture = scrolling.PageScrollingTests(); fixture.setUp()
        try:
            fixture.window.resize(1280, 720); fixture.app.processEvents()
            page = fixture.page; timeline = page.timeline; canvas = timeline.canvas
            page.banner_panel.enabled.setChecked(True)
            page.update_banner_window(0, 2)
            timeline._view_duration = 15000
            def drag(key, seconds, alt):
                start = canvas.banner_rect(page.motion_banners()[key]).center().toPoint()
                end = start + QPoint(round(seconds * canvas.scale()), 0)
                modifiers = Qt.KeyboardModifier.AltModifier if alt else Qt.KeyboardModifier.NoModifier
                QTest.mousePress(canvas, Qt.MouseButton.LeftButton, modifiers, start)
                move = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(canvas.mapToGlobal(end)),
                                   Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, modifiers)
                QApplication.sendEvent(canvas, move)
                QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, modifiers, end)
                fixture.app.processEvents()
            start = canvas.banner_rect(page.motion_banners()[0]).center().toPoint()
            QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier, start)
            self.assertEqual(len(page.motion_banners()), 1)
            drag(0, 3, True)
            self.assertEqual(len(page.motion_banners()), 2)
            self.assertEqual(page.motion_banners()[0].start, 0)
            self.assertAlmostEqual(page.motion_banners()[1].start, 3, delta=.04)
            drag(1, 4, True)
            self.assertEqual(len(page.motion_banners()), 3)
            self.assertAlmostEqual(page.motion_banners()[2].start, 7, delta=.06)
            timeline.undo(); self.assertEqual(len(page.motion_banners()), 2)
            timeline.redo(); self.assertEqual(len(page.motion_banners()), 3)
            before = timeline.snapshot()
            timeline.drag_edit({"hit": ("banner", 2, "right"), "before": before}, 1, 0, True)
            timeline.commit(before)
            self.assertAlmostEqual(page.motion_banners()[2].end, 10, delta=.06)
            self.assertEqual(page.motion_banners()[0].end, 2)
            timeline.selection = ("banner", 0); timeline.delete_selected()
            self.assertFalse(page.motion_banners()[0].enabled)
            self.assertIn("motion_banner", page._overlay_kwargs())
            page._refresh_overlays(4000)
            self.assertTrue(page.preview_stage.banner_overlays[0].isHidden())
            self.assertFalse(page.preview_stage.banner_overlays[1].isHidden())
            timeline.selection = ("banner", 1); timeline.delete_selected()
            self.assertEqual(len(page.motion_banners()), 2)
            timeline.undo(); self.assertEqual(len(page.motion_banners()), 3)
        finally:
            fixture.tearDown()

    def test_repeat_timing_and_subtitle_clearance(self):
        cfg = MotionBannerConfig(enabled=True, start=2, end=5, repeat_seconds=10)
        self.assertIsNone(cfg.local_time(1))
        self.assertEqual(cfg.local_time(3), 1)
        self.assertIsNone(cfg.local_time(6))
        self.assertEqual(cfg.local_time(13), 1)
        anchor = banner_caption_anchor(CaptionAnchor(), cfg, 360, 640)
        self.assertLess(anchor.y * 640, banner_geometry(cfg, 360, 640).top() - 20)
        self.assertEqual(banner_caption_anchor(CaptionAnchor(), replace(cfg, avoid_subtitles=False), 360, 640), CaptionAnchor())

    def test_preview_drag_moves_into_phone_padding_and_undo_restores_position(self):
        fixture = scrolling.PageScrollingTests(); fixture.setUp()
        try:
            fixture.window.resize(1280, 720); fixture.app.processEvents()
            page = fixture.page
            image = QImage(640, 360, QImage.Format.Format_RGB32); image.fill(Qt.GlobalColor.blue)
            page.video_widget._receive_frame(QVideoFrame(image))
            page.banner_panel.enabled.setChecked(True)
            page._refresh_overlays(2000)
            overlay = page.preview_stage.banner_overlay
            before = overlay.geometry()
            local = overlay.rect().center()
            global_start = overlay.mapToGlobal(local)
            QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=local)
            global_end = global_start + QPoint(0, 180)
            event = QMouseEvent(QEvent.Type.MouseMove, QPointF(overlay.mapFromGlobal(global_end)), QPointF(global_end),
                                Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(overlay, event)
            QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=overlay.mapFromGlobal(global_end))
            config = page.current_motion_banner()
            self.assertEqual(config.position, "Custom (drag)")
            self.assertGreater(overlay.y(), before.y() + 100)
            self.assertGreater(overlay.geometry().center().y(), page.video_widget.content_rect().translated(QPointF(page.video_widget.pos())).bottom())
            self.assertAlmostEqual(page._video_format_kwargs()["video_size"][0] / page._video_format_kwargs()["video_size"][1], 9/16, delta=.01)
            page.timeline.undo()
            self.assertEqual(page.current_motion_banner().position, "Bottom center")
            page.timeline.redo()
            self.assertEqual(page.current_motion_banner().position, "Custom (drag)")
            copied = page.duplicate_banner(0)
            page._begin_banner_drag(copied)
            page._move_banner_preview(copied, 0., 0., 9/16)
            page._finish_banner_drag()
            self.assertEqual(page.motion_banners()[copied].y_ratio, 0.)
            self.assertEqual(page.current_motion_banner().y_ratio, config.y_ratio)
            for width, height in ((360, 640), (720, 1280)):
                rect = banner_geometry(config, width, height)
                self.assertAlmostEqual(rect.y() / (height - rect.height()), config.y_ratio)
        finally:
            fixture.tearDown()

    def test_independent_logo_preview_and_editable_banner_track(self):
        fixture = scrolling.PageScrollingTests(); fixture.setUp()
        try:
            page = fixture.page
            self.assertEqual(page.inspector_tabs.tabText(4), "Logo")
            self.assertEqual(page.inspector_tabs.tabText(5), "Promo")
            panel = page.banner_panel
            panel.title.setText("Coffee")
            panel.templates.button(1).click()
            panel.preview.click()
            fixture.app.processEvents()
            self.assertEqual(page.current_motion_banner().template, "Luxury Gold")
            self.assertEqual(page.current_motion_banner().width_pct, 85)
            self.assertFalse(page.current_product_promo().enabled)
            self.assertIn("motion_banner", page._overlay_kwargs())
            overlay = page.preview_stage.banner_overlay
            QTest.qWait(100)
            first = overlay.image.toImage()
            QTest.qWait(150)
            self.assertNotEqual(first, overlay.image.toImage())
            canvas = page.timeline.canvas
            self.assertEqual(canvas.hit(QPointF(canvas.banner_rect(panel.config()).center()))[:2], ("banner", 0))
            before = page.timeline.snapshot()
            page.timeline.drag_edit({"hit": ("banner", 0, "move"), "before": before}, 3, 0, True)
            page.timeline.commit(before)
            self.assertEqual(panel.config().start, 3)
            page.timeline.undo()
            self.assertEqual(panel.config().start, 0)
            page.timeline.redo()
            self.assertEqual(panel.config().start, 3)
            page.timeline.selection = ("banner", 0)
            page.timeline.delete_selected()
            self.assertFalse(panel.config().enabled)
            page.timeline.undo()
            self.assertTrue(panel.config().enabled)
            page._set_toolbar_enabled(False)
            self.assertFalse(panel.isEnabled())
            page._set_toolbar_enabled(True)
            panel.preview.click()
            self.assertFalse(overlay.timer.isActive())
        finally:
            fixture.tearDown()

    def test_exported_banner_is_not_painted_twice_and_editing_returns_to_source(self):
        fixture = scrolling.PageScrollingTests(); fixture.setUp()
        try:
            page = fixture.page
            page.banner_panel.enabled.setChecked(True)
            baked = os.path.abspath("exports/baked-example.mp4")
            page._baked_banner_paths.add(baked)
            page.video_path = os.path.abspath("videos/source-example.mp4")
            with patch.object(page.player, "source", return_value=QUrl.fromLocalFile(baked)):
                page._refresh_overlays()
                self.assertTrue(page.preview_stage.banner_overlay.suppress_paint)
                self.assertFalse(page.preview_stage.banner_overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
                with patch.object(page, "_load_player") as load:
                    page.banner_panel.title.setText("Updated title")
                    load.assert_called_once_with(page.video_path)
        finally:
            fixture.tearDown()

    def test_add_subtitle_and_banner_only_export_are_available(self):
        fixture = scrolling.PageScrollingTests(); fixture.setUp()
        try:
            page = fixture.page
            page.btn_add_subtitle.click()
            self.assertEqual(len(page.subtitle_lines), 1)
            self.assertEqual(len(page._line_audio_paths), 1)
            page.timeline.undo()
            self.assertEqual(len(page.subtitle_lines), 0)
            page.video_path = "source.mp4"
            page.banner_panel.enabled.setChecked(True)
            with patch("ui.subtitle_page.QFileDialog.getSaveFileName", return_value=("banner.mp4", "")), patch.object(page, "_run_task") as task:
                page.on_export_video()
            self.assertEqual(task.call_count, 1)
            self.assertTrue(task.call_args.args[0].keywords["motion_banner"]["enabled"])
        finally:
            fixture.tearDown()

    def test_real_export_includes_repeated_banner_only_inside_its_windows(self):
        processor = VideoProcessor()
        if not processor.ffmpeg:
            self.skipTest("FFmpeg is unavailable")
        def run(args):
            return subprocess.run([processor.ffmpeg, "-v", "error", "-y", *args], check=True, capture_output=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        with tempfile.TemporaryDirectory() as directory:
            video = os.path.join(directory, "source.mp4")
            audio = os.path.join(directory, "silence.wav")
            output = os.path.join(directory, "banner.mp4")
            run(["-f", "lavfi", "-i", "color=c=black:s=320x568:r=24:d=5.5", "-c:v", "libx264", video])
            run(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "5.5", audio])
            cfg = MotionBannerConfig(enabled=True, start=.5, end=1.5, repeat_seconds=2)
            copies = replace(cfg, repeat_seconds=0, copies=tuple(replace(cfg, start=start, end=start+1, repeat_seconds=0).to_dict() for start in (2.5, 4.5)))
            custom = replace(copies, position="Custom (drag)", x_ratio=0., y_ratio=.1,
                             copies=tuple(dict(data, position="Custom (drag)", x_ratio=0., y_ratio=.1) for data in copies.copies))
            artwork_path = os.path.join(directory, "finished-banner.png")
            artwork = QImage(400, 80, QImage.Format.Format_RGBA8888)
            artwork.fill(Qt.GlobalColor.red); artwork.save(artwork_path)
            uploaded = replace(copies, banner_image_path=artwork_path,
                               copies=tuple(dict(data, banner_image_path=artwork_path) for data in copies.copies))
            for config in (cfg, copies, replace(copies, enabled=False), custom, uploaded):
                processor.merge_audio_into_video(video, audio, output, normalize_audio=False, motion_banner=config.to_dict())
                rect = banner_geometry(config, 320, 568)
                for second, visible in ((.1, False), (1, config.enabled), (2, False), (3, True), (4, False), (5, True)):
                    data = run(["-ss", str(second), "-i", output, "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"])
                    image = QImage.fromData(data)
                    color = image.pixelColor(round(rect.center().x()), round(rect.center().y()))
                    self.assertEqual(color.lightness() > 30, visible, (second, color.name()))
                    if config.banner_image_path and visible:
                        self.assertGreater(color.red(), 200)
                        self.assertLess(color.green(), 30)

    def test_upload_video_banner_auto_keys_blue_background_and_exports_transparent(self):
        from modules.motion_banner import detect_background_color
        processor = VideoProcessor()
        if not processor.ffmpeg:
            self.skipTest("FFmpeg is unavailable")
        def run(args):
            return subprocess.run([processor.ffmpeg, "-v", "error", "-y", *args], check=True, capture_output=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout

        fixture = scrolling.PageScrollingTests(); fixture.setUp()
        try:
            fixture.window.resize(1280, 720); fixture.app.processEvents()
            page = fixture.page; panel = page.banner_panel
            with tempfile.TemporaryDirectory() as directory:
                # Create a blue-screen animated banner video with a bright yellow product box in the center.
                banner_mp4 = os.path.join(directory, "promo_blue.mp4")
                run([
                    "-f", "lavfi", "-i", "color=c=0x0e36d6:s=320x180:r=12:d=2",
                    "-vf", "drawbox=x=110:y=40:w=100:h=100:color=0xffdd00:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", banner_mp4,
                ])
                # Create a solid red main video and silent audio.
                main_mp4 = os.path.join(directory, "main_red.mp4")
                audio_wav = os.path.join(directory, "silence.wav")
                out_mp4 = os.path.join(directory, "exported.mp4")
                run(["-f", "lavfi", "-i", "color=c=0xcc1111:s=320x568:r=12:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", main_mp4])
                run(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "2", audio_wav])

                with patch("ui.subtitle_page.QFileDialog.getOpenFileName", return_value=(banner_mp4, "")):
                    panel.upload_banner_button.click()

                cfg = page.current_motion_banner()
                self.assertEqual(cfg.banner_video_path, banner_mp4)
                self.assertEqual(cfg.banner_image_path, "")
                self.assertTrue(cfg.enabled)
                self.assertTrue(cfg.bg_remove)
                self.assertTrue(panel.bg_section.isVisible())
                self.assertTrue(panel.bg_tuning.isVisible())
                self.assertFalse(panel.title.isEnabled())
                self.assertEqual(MotionBannerConfig.from_dict(cfg.to_dict()), cfg)

                from PyQt6.QtGui import QColor
                # Verify border-inset detection ignores a thin dark bezel.
                framed = QImage(200, 120, QImage.Format.Format_RGBA8888)
                framed.fill(QColor("#0e36d6"))
                for x in range(200):
                    framed.setPixelColor(x, 0, Qt.GlobalColor.black)
                    framed.setPixelColor(x, 119, Qt.GlobalColor.black)
                det_hex, det_uni = detect_background_color(framed)
                self.assertGreater(det_uni, 0.9)
                self.assertIn(det_hex[:3], ("#0d", "#0e", "#0f"))

                # Drag to custom position and export.
                page._move_banner_preview(0, 0.5, 0.4, 320 / 568)
                cfg = page.current_motion_banner()
                self.assertEqual(cfg.position, "Custom (drag)")
                processor.merge_audio_into_video(main_mp4, audio_wav, out_mp4, normalize_audio=False, motion_banner=cfg.to_dict())

                data = run(["-ss", "1.0", "-i", out_mp4, "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"])
                frame = QImage.fromData(data)
                rect = banner_geometry(cfg, 320, 568)
                # Center of banner must keep the bright yellow product box.
                center = frame.pixelColor(round(rect.center().x()), round(rect.center().y()))
                self.assertGreater(center.red(), 190)
                self.assertGreater(center.green(), 170)
                self.assertLess(center.blue(), 80)
                # Inside banner rect near its left edge (where blue screen was) must show the red main video cleanly.
                removed = frame.pixelColor(round(rect.left() + 20), round(rect.center().y()))
                self.assertGreater(removed.red(), 150)
                self.assertLess(removed.blue(), 80)

                # Switching back to a template clears video banner and hides BG controls.
                panel.templates.button(0).click()
                self.assertEqual(page.current_motion_banner().banner_video_path, "")
                self.assertFalse(panel.bg_section.isVisible())
                self.assertTrue(panel.title.isEnabled())
        finally:
            fixture.tearDown()


if __name__ == "__main__":
    unittest.main()
