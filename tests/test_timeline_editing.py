"""Exercise clip editing through the actual Qt mouse/keyboard event paths."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt, QPoint, QPointF, QRect, QElapsedTimer, QEvent, QUrl, QTimer, QMimeData
from PyQt6.QtGui import QMouseEvent, QFontDatabase, QDragEnterEvent, QDropEvent, QPixmap, QColor
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDoubleSpinBox, QSpinBox, QDialogButtonBox

from modules.timeline_audio import SoundClip
from modules.subtitle_generator import SubtitleLine
from modules.video_processor import VideoProcessor, _run
import test_page_scrolling as scrolling


class TimelineEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scrolling.PageScrollingTests.setUpClass()
        if not QFontDatabase.families():
            for filename in ("segoeui.ttf", "ARIALN.TTF", "leelawui.ttf", "KhmerUI.ttf", "seguiemj.ttf"):
                QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + filename)
        cls.processor = VideoProcessor()
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.video = str(cls.root / "video.mp4")
        cls.sound = str(cls.root / "effect.wav")
        _run([cls.processor.ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=navy:s=160x90:r=10",
              "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.video])
        _run([cls.processor.ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=800:sample_rate=48000",
              "-t", "2", "-c:a", "pcm_s16le", cls.sound])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.fixture = scrolling.PageScrollingTests()
        self.fixture.setUp()
        self.fixture.window.resize(1376, 742)
        self.page = self.fixture.page
        self.page.video_proc = self.processor
        self.page.audio_output.setMuted(True)
        self.page.video_path = self.video
        self.page._load_player(self.video)
        self.wait(lambda: self.page.player.duration() > 0)
        self.page.player.pause()
        self.page.player.setPosition(0)
        self.timeline = self.page.timeline
        self.canvas = self.timeline.canvas
        self.timeline.snapping.setChecked(False)
        self.fixture.app.processEvents()

    def tearDown(self):
        if self.page._worker is not None and self.page._worker.isRunning():
            self.page._worker.wait(10000)
            self.fixture.app.processEvents()
        self.timeline.audio_preview.stop()
        self.timeline.stop_background_work()
        self.timeline._stop_jobs()
        self.page.player.stop()
        self.page.player.setSource(QUrl())
        self.page._cleanup_preview_files()
        self.fixture.tearDown()

    def wait(self, predicate):
        timer = QElapsedTimer()
        timer.start()
        while not predicate() and timer.elapsed() < 7000:
            QTest.qWait(20)
        self.assertTrue(predicate(), self.page.player.errorString())

    def add(self, **changes):
        return self.timeline.add_clip(SoundClip(self.sound, 2, start=.5, source_out=1.5, **changes))

    def drag(self, start, destination):
        QTest.mousePress(self.canvas, Qt.MouseButton.LeftButton, pos=start)
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(destination),
                            QPointF(self.canvas.mapToGlobal(destination)), Qt.MouseButton.NoButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.canvas, event)
        QTest.mouseRelease(self.canvas, Qt.MouseButton.LeftButton, pos=destination)
        self.fixture.app.processEvents()

    def test_reference_size_fits_and_controls_are_readable(self):
        self.fixture.window.resize(1672, 941)
        self.fixture.app.processEvents()
        self.assertEqual(self.fixture.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.fixture.scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.page.btn_import.font().pixelSize(), 13)
        self.assertEqual(self.page.search_box.mapTo(self.page, QPoint()).y(),
                         self.page.btn_add_subtitle.mapTo(self.page, QPoint()).y())

    def test_scrolled_media_and_selected_clips_cannot_paint_over_track_labels(self):
        self.page.subtitle_lines = [SubtitleLine(1, 0, 2, "caption")]
        self.page._line_audio_paths = [self.sound]
        self.page._refresh_subtitle_table()
        clip = self.timeline.add_clip(SoundClip(self.sound, 2, start=0))
        self.timeline.stop_background_work()
        self.timeline._stop_jobs()
        filmstrip = QPixmap(1600, 40)
        filmstrip.fill(QColor("#ff087f"))
        waveform = QPixmap(1600, 48)
        waveform.fill(QColor("#d65aff"))
        self.timeline.filmstrip = filmstrip
        self.timeline.waveform = waveform
        self.timeline.sound_waves[self.sound] = waveform
        self.timeline.selection = ("sound", clip.id)
        self.timeline.zoom.setValue(160)
        headers = QRect(0, 0, self.canvas.TRACK_LEFT, self.canvas.height())
        content = QRect(self.canvas.TRACK_LEFT, 0,
                        self.canvas.width() - self.canvas.TRACK_LEFT, self.canvas.height())
        for theme in ("dark", "light"):
            with self.subTest(theme=theme):
                self.fixture.window.apply_theme(theme)
                self.timeline.scroll.setValue(0)
                before = self.canvas.grab().toImage()
                self.timeline.scroll.setValue(150)
                after = self.canvas.grab().toImage()
                self.assertEqual(before.copy(headers), after.copy(headers),
                                 "Scrolling media must leave the fixed track labels and Cover tile unchanged")
                self.assertNotEqual(before.copy(content), after.copy(content))

    def test_scrolled_clips_cannot_be_selected_or_opened_through_track_labels(self):
        self.page.subtitle_lines = [SubtitleLine(1, 0, 2, "caption")]
        self.page._refresh_subtitle_table()
        self.timeline.zoom.setValue(160)
        self.timeline.scroll.setValue(150)
        voice_y = self.canvas.VOICE_TOP + 16
        label = QPoint(self.canvas.TRACK_LEFT - 20, voice_y)
        self.assertIsNone(self.canvas.hit(QPointF(label)))
        self.assertEqual(self.canvas.hit(QPointF(self.canvas.TRACK_LEFT + 20, voice_y))[:2], ("voice", 0))
        self.timeline.selection = None
        with patch.object(self.timeline, "edit_properties") as properties:
            QTest.mouseDClick(self.canvas, Qt.MouseButton.LeftButton, pos=label)
        properties.assert_not_called()
        self.assertIsNone(self.timeline.selection)

    def test_drag_move_trim_and_undo_preserve_original_audio_file(self):
        original = Path(self.sound).read_bytes()
        clip = self.add()
        rect = self.canvas.sound_rect(clip)
        start = rect.center().toPoint()
        destination = start + QPoint(round(self.canvas.scale() * .4), 0)
        self.drag(start, destination)
        self.assertAlmostEqual(clip.start, .9, delta=.01)
        rect = self.canvas.sound_rect(clip)
        edge = QPoint(round(rect.right() - 3), round(rect.center().y()))
        self.drag(edge, edge - QPoint(round(self.canvas.scale() * .3), 0))
        self.assertAlmostEqual(clip.source_out, 1.2, delta=.02)
        QTest.keyClick(self.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertAlmostEqual(self.timeline.sound_clips[0].source_out, 1.5)
        QTest.keyClick(self.canvas, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertAlmostEqual(self.timeline.sound_clips[0].source_out, 1.2, delta=.02)
        self.assertEqual(Path(self.sound).read_bytes(), original)

    def test_split_duplicate_delete_and_multi_track_overlap(self):
        clip = self.add(track=1)
        self.page.player.setPosition(1000)
        QTest.keyClick(self.canvas, Qt.Key.Key_S)
        self.assertEqual(len(self.timeline.sound_clips), 2)
        left, right = self.timeline.sound_clips
        self.assertAlmostEqual(left.end, right.start)
        self.assertAlmostEqual(left.source_out, right.source_in)
        QTest.keyClick(self.canvas, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.timeline.sound_clips), 3)
        QTest.keyClick(self.canvas, Qt.Key.Key_Delete)
        self.assertEqual(len(self.timeline.sound_clips), 2)
        self.assertGreater(self.timeline.track_scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(clip.track, 1)

    def test_undo_sound_edit_keeps_subtitles_imported_afterwards(self):
        self.add()
        self.page.subtitle_lines = [SubtitleLine(7, 1, 2, "newly imported", "អត្ថបទថ្មី")]
        self.page._refresh_subtitle_table()
        self.timeline.undo()
        self.assertFalse(self.timeline.sound_clips)
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "អត្ថបទថ្មី")
        self.timeline.redo()
        self.assertEqual(len(self.timeline.sound_clips), 1)
        self.assertEqual(self.page.subtitle_lines[0].index, 7)

    def test_timing_undo_keeps_later_text_changes_and_generated_voice(self):
        self.page.subtitle_lines = [SubtitleLine(1, .5, 1.5, "hello", "សួស្តី")]
        self.page._refresh_subtitle_table()
        line = self.page.subtitle_lines[0]
        start = self.canvas.subtitle_rect(line).center().toPoint()
        self.drag(start, start + QPoint(round(self.canvas.scale() * .5), 0))
        line.khmer_text = "អត្ថបទថ្មី"
        self.page._line_audio_paths = [self.sound]
        self.timeline.undo()
        self.assertAlmostEqual(self.page.subtitle_lines[0].start, .5)
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "អត្ថបទថ្មី")
        self.assertEqual(self.page._line_audio_paths, [self.sound])

    def test_closing_window_cancels_media_processes(self):
        self.add()
        self.timeline.import_files([self.sound], .5, 1)
        jobs = list(self.timeline._jobs) + list(self.timeline._wave_jobs) + list(self.timeline._imports)
        self.assertTrue(jobs)
        self.fixture.window.close()
        from PyQt6.QtCore import QProcess
        self.assertTrue(all(job.process.state() == QProcess.ProcessState.NotRunning for job in jobs))
        self.assertFalse(self.timeline._jobs)
        self.assertFalse(self.timeline._wave_jobs)
        self.assertFalse(self.timeline._imports)

    def test_subtitle_drag_updates_caption_timing_and_invalidates_merged_voice(self):
        self.page.subtitle_lines = [SubtitleLine(1, .5, 1.5, "hello", "សួស្តី")]
        self.page._refresh_subtitle_table()
        self.page._dubbed_audio_path = "previous.wav"
        line = self.page.subtitle_lines[0]
        start = self.canvas.subtitle_rect(line).center().toPoint()
        self.drag(start, start + QPoint(round(self.canvas.scale() * .5), 0))
        self.assertAlmostEqual(line.start, 1, delta=.02)
        self.assertIsNone(self.page._dubbed_audio_path)
        self.assertAlmostEqual(self.page._subtitle_starts[0], 1, delta=.02)

    def test_file_import_probes_audio_and_produces_real_waveform(self):
        self.timeline.import_files([self.sound], start=.7, track=2)
        self.wait(lambda: len(self.timeline.sound_clips) == 1 and self.sound in self.timeline.sound_waves)
        clip = self.timeline.sound_clips[0]
        self.assertAlmostEqual(clip.source_duration, 2)
        self.assertEqual(clip.track, 2)
        self.assertAlmostEqual(clip.start, .7)

    def test_dropping_audio_places_it_at_drop_time(self):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self.sound)])
        point = QPoint(round(self.canvas.x_at(800)), self.canvas.SOUND_TOP + 12)
        enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime,
                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.canvas, enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.canvas, drop)
        self.wait(lambda: len(self.timeline.sound_clips) == 1)
        self.assertAlmostEqual(self.timeline.sound_clips[0].start, .8, delta=.02)

    def test_properties_dialog_applies_volume_fades_speed_trim_and_track(self):
        clip = self.add()
        def edit():
            dialog = QApplication.activeModalWidget()
            for name, value in (("trim_in", .2), ("trim_out", 1.4), ("volume", 35),
                                ("speed", 1.25), ("fade_in", .15), ("fade_out", .1)):
                dialog.findChild(QDoubleSpinBox, "clip_" + name).setValue(value)
            dialog.findChild(QSpinBox, "clip_track").setValue(3)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        QTimer.singleShot(0, edit)
        self.timeline.edit_properties()
        updated = self.timeline.sound_clips[0]
        self.assertEqual(updated.id, clip.id)
        self.assertEqual((updated.source_in, updated.source_out, updated.volume), (.2, 1.4, .35))
        self.assertEqual((updated.speed, updated.fade_in, updated.fade_out, updated.track), (1.25, .15, .1, 2))

    def test_sound_project_can_be_saved_and_opened_through_the_ui(self):
        clip = self.add(track=2)
        project = str(self.root / "timeline.json")
        with patch("ui.studio_timeline.QFileDialog.getSaveFileName", return_value=(project, "")):
            self.timeline.save_sound_project()
        self.timeline.delete_selected()
        self.assertFalse(self.timeline.sound_clips)
        with patch("ui.studio_timeline.QFileDialog.getOpenFileName", return_value=(project, "")):
            self.timeline.open_sound_project()
        self.assertEqual(self.timeline.sound_clips, [clip])

    def test_live_sound_follows_play_pause_seek_and_baked_preview_is_not_doubled(self):
        clip = self.add()
        self.page.player.play()
        preview = self.timeline.audio_preview
        self.wait(lambda: self.page.player.position() > 850 and clip.id in preview.voices)
        sound, output, _ = preview.voices[clip.id]
        self.wait(sound.isPlaying)
        self.assertAlmostEqual(sound.position(), self.page.player.position() - 500, delta=180)
        self.page.player.pause()
        self.wait(lambda: sound.playbackState() != QMediaPlayer.PlaybackState.PlayingState)
        self.page.player.setPosition(3000)
        self.page.player.play()
        QTest.qWait(80)
        self.assertFalse(sound.isPlaying())
        self.page.player.setPosition(1000)
        self.wait(sound.isPlaying)
        preview.mark_baked(self.video)
        self.wait(lambda: not sound.isPlaying())

    def test_effects_only_preview_uses_export_pipeline_and_marks_baked_audio(self):
        self.add()
        self.page.on_preview_dubbed()
        self.wait(lambda: bool(self.page._preview_video_path) and self.page._worker is None)
        path = self.page._preview_video_path
        self.assertTrue(Path(path).is_file())
        self.assertIn(os.path.abspath(path), self.timeline.audio_preview.baked_sources)
        self.assertEqual(Path(self.page.player.source().toLocalFile()), Path(path))

    def test_masked_and_resized_exports_keep_timeline_sound_edits(self):
        from modules.video_masks import VideoMask
        self.add()
        self.page._video_masks = [VideoMask()]
        self.page.chk_video_masks.setChecked(True)
        with patch.object(self.page, "on_export_video") as export:
            self.page.on_export_video_format()
            self.page.on_export_masked_video()
            self.assertEqual(export.call_count, 2)


if __name__ == "__main__":
    unittest.main()
