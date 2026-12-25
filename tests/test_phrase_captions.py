"""Phrase timing, outlined Khmer, blur layering, and letterboxed video geometry."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import numpy as np
from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QImage
from PyQt6.QtMultimedia import QVideoFrame

from modules.caption_layout import caption_anchor, write_phrase_ass
from modules.subtitle_generator import SubtitleGenerator, SubtitleLine
from modules.video_masks import VideoMask
from modules.video_processor import VideoProcessor, _run
import test_page_scrolling as scrolling


class CaptionLayoutTests(unittest.TestCase):
    def test_subtitle_cover_is_selected_instead_of_corner_logo(self):
        masks = [VideoMask(.85, .8, .1, .1), VideoMask(.1, .72, .8, .14)]
        anchor = caption_anchor(masks)
        self.assertAlmostEqual(anchor.x, .5)
        self.assertAlmostEqual(anchor.y, .79)
        self.assertEqual(caption_anchor(masks[:1]), caption_anchor())

    def test_cover_follows_fit_padding_and_center_crop(self):
        masks = [VideoMask(.1, .7, .8, .1)]
        fit = caption_anchor(masks, (640, 360), (360, 640), "fit")
        self.assertAlmostEqual(fit.y, (218.75 + .75 * 202.5) / 640)
        cropped = caption_anchor(masks, (640, 360), (360, 640), "fill")
        self.assertAlmostEqual(cropped.y, .75)

    def test_ass_keeps_phrase_times_and_ends_previous_phrase_at_next_start(self):
        with tempfile.TemporaryDirectory() as root:
            lines = [SubtitleLine(1, .25, 2, "one", "សួស្តី"),
                     SubtitleLine(2, 1.25, 2.25, "two", "សុខសប្បាយទេ")]
            path = write_phrase_ass(lines, Path(root) / "caption.ass", (640, 360), caption_anchor())
            text = Path(path).read_text(encoding="utf-8-sig")
            self.assertIn("0:00:00.25,0:00:01.25", text)
            self.assertIn("0:00:01.25,0:00:02.25", text)
            self.assertIn("សួស្តី", text)
            self.assertEqual(lines[0].end, 2)


class CaptionPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scrolling.PageScrollingTests.setUpClass()

    def setUp(self):
        self.fixture = scrolling.PageScrollingTests()
        self.fixture.setUp()
        self.page = self.fixture.page

    def tearDown(self):
        self.fixture.tearDown()

    def test_enabled_by_default_and_source_video_can_show_translated_phrases(self):
        page = self.page
        self.assertTrue(page.chk_burn_subtitles.isChecked())
        page.video_path = str(Path("source.mp4").resolve())
        page.subtitle_lines = [SubtitleLine(1, .2, 1, "hello", "សួស្តី")]
        page._refresh_subtitle_table()
        page.player = Mock()
        page.player.source.return_value = QUrl.fromLocalFile(page.video_path)
        page.player.position.return_value = 500
        page._load_player(page.video_path)
        page._update_subtitle_overlay(500)
        self.assertEqual(page.subtitle_overlay.text(), "សួស្តី")
        page._burned_caption_paths.add(page.video_path)
        page._load_player(page.video_path)
        self.assertEqual(page.subtitle_overlay.text(), "")

    def test_overlay_stays_over_blur_inside_portrait_picture_after_resize(self):
        page = self.page
        page._video_masks = [VideoMask(.1, .72, .8, .14)]
        page.chk_video_masks.setChecked(True)
        page.subtitle_lines = [SubtitleLine(1, 0, 1, "hello", "សួស្តី")]
        page._refresh_subtitle_table()
        page._show_dubbed_subtitles = True
        image = QImage(180, 320, QImage.Format.Format_RGB32)
        image.fill(0xff204090)
        page.video_widget._receive_frame(QVideoFrame(image))
        page._update_subtitle_overlay(500)
        rendered = page.subtitle_overlay.grab().toImage()
        whites = sum(1 for y in range(rendered.height()) for x in range(rendered.width())
                     if min(rendered.pixelColor(x, y).red(), rendered.pixelColor(x, y).green(),
                            rendered.pixelColor(x, y).blue()) > 220)
        self.assertGreater(whites, 0, "The black outline must not cover the white Khmer fill")
        for width in (1100, 1700):
            self.fixture.window.resize(width, 800)
            self.fixture.app.processEvents()
            frame = page.video_widget.content_rect().translated(
                page.video_widget.x(), page.video_widget.y()
            )
            box = page.subtitle_overlay.geometry()
            self.assertGreaterEqual(box.left(), frame.left() - 1)
            self.assertLessEqual(box.right(), frame.right() + 1)
            self.assertAlmostEqual(box.center().y(), frame.top() + frame.height() * .79, delta=2)
        page._update_subtitle_overlay(1000)
        self.assertFalse(page.subtitle_overlay.isVisible())

    def test_three_word_chunks_language_switch_and_animation_styles(self):
        from modules.caption_layout import (
            CAPTION_LANGUAGES, CAPTION_STYLES, split_caption_chunks,
        )
        # English splits strictly 3 words per pop chunk.
        en_chunks = split_caption_chunks("One two three four five six seven", 0.0, 3.5)
        self.assertEqual([c.text for c in en_chunks], ["One two three", "four five six", "seven"])
        # Long unspaced Khmer splits without leaving a trailing dangling coeng (\u17d2).
        km_chunks = split_caption_chunks("សត្វនាគហោះដែលធ្លាប់កាចសាហាវ ស្រាប់តែការពារក្មេងប្រុសនោះ។", 0.0, 4.0)
        self.assertGreaterEqual(len(km_chunks), 2)
        for chunk in km_chunks:
            self.assertFalse(chunk.text.endswith("\u17d2"))

        page = self.page
        self.assertEqual(page.caption_language_combo.count(), len(CAPTION_LANGUAGES))
        self.assertEqual(page.caption_style_combo.count(), len(CAPTION_STYLES))
        page.subtitle_lines = [SubtitleLine(1, 0.0, 2.0, "One two three four five six", "សួស្តី បងប្អូន ទាំងអស់")]
        page._refresh_subtitle_table()
        page._show_dubbed_subtitles = True

        # Switch to English subtitle mode with already-English source_text
        page.caption_language_combo.setCurrentIndex(page.caption_language_combo.findData("en"))
        page._update_subtitle_overlay(100)
        self.assertEqual(page.subtitle_overlay.text(), "One two three")
        page._update_subtitle_overlay(1500)
        self.assertEqual(page.subtitle_overlay.text(), "four five six")

        # Chinese source_text triggers automatic English translation and updates overlay + SRT export
        from unittest.mock import patch
        from modules.translator import needs_english_translation
        self.assertTrue(needs_english_translation("一個搶炸的念頭順監自生"))
        self.assertTrue(needs_english_translation("សួស្តី"))
        self.assertFalse(needs_english_translation("A thought popped up"))
        page.subtitle_lines = [SubtitleLine(1, 0.0, 2.0, "一個搶炸的念頭順監自生", "គំនិតចង់ប្លន់ក៏ផុសឡើង")]
        page._refresh_subtitle_table()
        with patch.object(page, "_run_task") as mock_task:
            ready = page._ensure_english_subtitles()
            self.assertFalse(ready)
            mock_task.assert_called_once()
            on_done = mock_task.call_args.kwargs["on_done"]
            on_done(["A thought of robbing appeared"])
        self.assertEqual(page.subtitle_lines[0].english_text, "A thought of robbing appeared")
        page._update_subtitle_overlay(100)
        self.assertEqual(page.subtitle_overlay.text(), "A thought of")
        page._update_subtitle_overlay(1500)
        self.assertEqual(page.subtitle_overlay.text(), "robbing appeared")
        with tempfile.TemporaryDirectory() as root:
            srt_en = Path(root) / "en.srt"
            SubtitleGenerator().export_srt(page.subtitle_lines, str(srt_en), use_khmer=False, use_english=True)
            self.assertIn("A thought of robbing appeared", srt_en.read_text(encoding="utf-8"))

        # Switch back to Khmer subtitle mode
        page.subtitle_lines = [SubtitleLine(1, 0.0, 2.0, "One two three four five six", "សួស្តី បងប្អូន ទាំងអស់")]
        page._refresh_subtitle_table()
        page.caption_language_combo.setCurrentIndex(page.caption_language_combo.findData("km"))
        page._update_subtitle_overlay(100)
        self.assertEqual(page.subtitle_overlay.text(), "សួស្តី បងប្អូន ទាំងអស់")

        # Toggle Burn Subtitles OFF disables both dropdowns cleanly
        page.chk_burn_subtitles.setChecked(False)
        self.assertFalse(page.caption_options_widget.isEnabled())
        page.chk_burn_subtitles.setChecked(True)
        self.assertTrue(page.caption_options_widget.isEnabled())

        # Every animation style emits valid ASS with rounded dark pill box layer.
        with tempfile.TemporaryDirectory() as root:
            lines = [SubtitleLine(1, 0.0, 2.0, "One two three four", "សួស្តី អ្នក ទាំងអស់ គ្នា")]
            for style_id, _ in CAPTION_STYLES:
                ass_path = write_phrase_ass(
                    lines, Path(root) / f"{style_id}.ass", (640, 360), caption_anchor(),
                    style=style_id, use_khmer=False,
                )
                import re
                content = Path(ass_path).read_text(encoding="utf-8-sig")
                self.assertIn("KhmerBox", content)
                self.assertIn("\\p1", content)
                plain = re.sub(r"\{[^}]*\}", "", content)
                self.assertIn("One two three", plain)

    def test_custom_dragged_caption_position_persists_and_resets(self):
        page = self.page
        stage = page.subtitle_overlay.parentWidget()
        page.subtitle_lines = [SubtitleLine(1, 0.0, 2.0, "hello", "សួស្តី")]
        page._refresh_subtitle_table()
        page._show_dubbed_subtitles = True
        image = QImage(640, 360, QImage.Format.Format_RGB32)
        image.fill(0xff204090)
        page.video_widget._receive_frame(QVideoFrame(image))
        page._update_subtitle_overlay(500)
        self.assertEqual(page.caption_position_label.text(), "Auto (drag)")
        self.assertNotIn("caption_position", page._caption_kwargs())

        # Drag into the bottom black letterbox bar (0.35, 0.90) on the 9:16 canvas.
        page.subtitle_overlay.positionDragged.emit(0.35, 0.90)
        page.subtitle_overlay.positionCommitted.emit(0.35, 0.90)
        self.assertEqual(page.caption_position_label.text(), "X 35%, Y 90%")
        self.assertEqual(page._caption_kwargs()["caption_position"], (0.35, 0.90))
        canvas = page.video_widget.geometry()
        pill_center_y = page.subtitle_overlay.geometry().top() + page.subtitle_overlay._pill_rect.center().y()
        self.assertAlmostEqual(pill_center_y, canvas.top() + canvas.height() * 0.90, delta=6)

        # Reset returns to Auto.
        page.btn_reset_caption_pos.click()
        self.assertEqual(page.caption_position_label.text(), "Auto (drag)")
        self.assertIsNone(stage.caption_custom_pos)
        self.assertNotIn("caption_position", page._caption_kwargs())

    def test_project_caption_position_fixes_9x16_preview_to_16x9_export(self):
        from modules.caption_layout import project_caption_position
        # Same aspect (9:16 preview -> 9:16 export): exact pixel preserved (including black bars).
        same = project_caption_position((0.518, 0.85), (1280, 720), (1080, 1920), "fit", ref_ratio=9 / 16)
        self.assertAlmostEqual(same[0], 0.518, delta=0.001)
        self.assertAlmostEqual(same[1], 0.85, delta=0.001)
        # Dragged to bottom edge of 16:9 video inside 9:16 preview (y=0.642) -> Original 16:9 export (y~0.949).
        remapped = project_caption_position((0.518, 0.642), (1280, 720), (1280, 720), "fit", ref_ratio=9 / 16)
        self.assertAlmostEqual(remapped[0], 0.518, delta=0.005)
        self.assertAlmostEqual(remapped[1], 0.949, delta=0.01)


class BurnedPhraseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.processor = VideoProcessor()
        self.source = str(self.root / "source.mp4")
        self.audio = str(self.root / "voice.wav")
        _run([self.processor.ffmpeg, "-y", "-f", "lavfi", "-i", "color=blue:s=640x360:r=20",
              "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", self.source])
        _run([self.processor.ffmpeg, "-y", "-f", "lavfi", "-i",
              "sine=frequency=440:sample_rate=48000", "-t", "2", self.audio])
        self.srt = str(self.root / "khmer.srt")
        SubtitleGenerator().export_srt([SubtitleLine(1, .3, 1.2, "hello", "សួស្តី អ្នកទាំងអស់គ្នា")], self.srt)

    def tearDown(self):
        self.temp.cleanup()

    def pixels(self, path, position, size):
        frame = _run([self.processor.ffmpeg, "-v", "error", "-ss", str(position), "-i", path,
                      "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
        return np.frombuffer(frame.stdout, np.uint8).reshape(size[1], size[0], 3)

    def test_phrase_is_sharp_over_blur_and_disappears_outside_its_speech_window(self):
        output = str(self.root / "captioned.mp4")
        self.processor.merge_audio_into_video(
            self.source, self.audio, output, srt_path=self.srt, burn_subtitles=True,
            video_masks=[VideoMask(.1, .72, .8, .14, "blur", 40)], normalize_audio=False,
        )
        for position, expected in ((.1, False), (.5, True), (1.4, False)):
            pixels = self.pixels(output, position, (640, 360))
            white = np.all(pixels > 220, axis=2)
            self.assertEqual(bool(white.any()), expected)
            if expected:
                ys, _ = np.where(white)
                self.assertAlmostEqual(float(ys.mean()), 360 * .79, delta=16)
                self.assertTrue(np.any(np.all(pixels < 35, axis=2)))  # outline
        self.assertEqual(list(self.root.glob("video_export_*")), [])

    def test_burned_subtitle_follows_blur_after_portrait_fit(self):
        output = str(self.root / "portrait.mp4")
        self.processor.merge_audio_into_video(
            self.source, self.audio, output, srt_path=self.srt, burn_subtitles=True,
            video_masks=[VideoMask(.1, .72, .8, .14)], video_size=(360, 640),
            normalize_audio=False,
        )
        pixels = self.pixels(output, .5, (360, 640))
        ys, _ = np.where(np.all(pixels > 220, axis=2))
        self.assertGreater(len(ys), 0)
        expected = caption_anchor([VideoMask(.1, .72, .8, .14)], (640, 360), (360, 640))
        self.assertAlmostEqual(float(ys.mean()), expected.y * 640, delta=16)

    def test_original_video_without_generated_voice_burns_only_when_enabled(self):
        for burn in (False, True):
            output = str(self.root / f"original_burn_{burn}.mp4")
            self.processor.export_timeline_video(self.source, output, srt_path=self.srt, burn_subtitles=burn)
            pixels = self.pixels(output, .5, (640, 360))
            self.assertEqual(bool(np.all(pixels > 220, axis=2).any()), burn)

    def test_burned_subtitle_honors_custom_dragged_position_in_letterbox_bar(self):
        output = str(self.root / "custom_pos.mp4")
        self.processor.merge_audio_into_video(
            self.source, self.audio, output, srt_path=self.srt, burn_subtitles=True,
            video_size=(360, 640), normalize_audio=False,
            caption_position=(0.50, 0.14),
        )
        pixels = self.pixels(output, .5, (360, 640))
        ys, xs = np.where(np.all(pixels > 220, axis=2))
        self.assertGreater(len(ys), 0)
        self.assertAlmostEqual(float(ys.mean()), 640 * 0.14, delta=16)
        self.assertAlmostEqual(float(xs.mean()), 360 * 0.50, delta=24)

    def test_burned_subtitle_projects_9x16_preview_drag_to_16x9_export(self):
        output = str(self.root / "projected_pos.mp4")
        self.processor.merge_audio_into_video(
            self.source, self.audio, output, srt_path=self.srt, burn_subtitles=True,
            normalize_audio=False, caption_style="karaoke_gold",
            caption_position=(0.50, 0.642), caption_ref_ratio=9 / 16,
        )
        pixels = self.pixels(output, .5, (640, 360))
        # karaoke_gold renders the active word in gold (#ffd84d) and inactive words in white.
        bright = (pixels[:, :, 0] > 200) & (pixels[:, :, 1] > 180)
        ys, _ = np.where(bright)
        self.assertGreater(len(ys), 0)
        # Should sit near the bottom edge (~0.949 * 360 = 342px), NOT middle (~0.642 * 360 = 231px).
        self.assertAlmostEqual(float(ys.mean()), 360 * 0.949, delta=18)


if __name__ == "__main__":
    unittest.main()
