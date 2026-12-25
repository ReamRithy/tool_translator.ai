"""Decode real video and inspect painted frames, including the scrollable workspace."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest

from PyQt6.QtCore import QElapsedTimer, QUrl, QPoint, Qt
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtTest import QTest

from modules.video_processor import VideoProcessor, _run
from modules.subtitle_generator import SubtitleLine
import test_page_scrolling as scrolling


class VideoPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scrolling.PageScrollingTests.setUpClass()
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.processor = VideoProcessor()
        cls.source = str(cls.root / "source.mp4")
        cls.voice = str(cls.root / "voice.wav")
        _run([cls.processor.ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10",
              "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "4",
              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", cls.source])
        _run([cls.processor.ffmpeg, "-y", "-i", cls.source, "-vn", cls.voice])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.fixture = scrolling.PageScrollingTests()
        self.fixture.setUp()
        self.page = self.fixture.page
        # Playback is tested without downloading/running the optional AI separator.
        self.page.chk_preserve_background.setChecked(False)
        self.page.chk_burn_subtitles.setChecked(False)
        self.page.audio_output.setMuted(True)

    def tearDown(self):
        if self.page._worker is not None:
            self.page._worker.wait(10000)
            self.fixture.app.processEvents()
        self.page.player.stop()
        self.page.player.setSource(QUrl())
        self.page._cleanup_preview_files()
        self.fixture.tearDown()

    def wait_until(self, predicate):
        timer = QElapsedTimer()
        timer.start()
        while not predicate() and timer.elapsed() < 7000:
            QTest.qWait(20)
        self.assertTrue(predicate(), self.page.player.errorString() or "Playback did not become ready")

    def start(self):
        self.page._load_player(self.source)
        self.wait_until(lambda: self.page.video_widget._frame.isValid() and self.page.player.position() > 100)

    def assert_picture_visible(self):
        self.fixture.scroll.ensureWidgetVisible(self.page.video_widget)
        self.fixture.app.processEvents()
        image = self.fixture.window.grab().toImage()
        view = self.page.video_widget
        colors = []
        for x in (.35, .5, .65):
            for y in (.35, .5, .65):
                point = view.mapTo(self.fixture.window, QPoint(int(view.width() * x), int(view.height() * y)))
                color = image.pixelColor(point)
                colors.append(max(color.red(), color.green(), color.blue()))
        self.assertGreater(max(colors), 100, "Decoded video must be painted in the window")

    def test_real_frames_play_pause_resume_and_update_the_clock(self):
        self.start()
        self.assert_picture_visible()
        self.page.btn_timeline_pause.click()
        self.assertEqual(self.page.player.playbackState(), QMediaPlayer.PlaybackState.PausedState)
        self.assertTrue(self.page.no_video_label.text().startswith("Paused:"))
        position = self.page.player.position()
        self.page.btn_timeline_play.click()
        self.wait_until(lambda: self.page.player.position() > position + 100)
        self.assertTrue(self.page.no_video_label.text().startswith("Playing:"))
        self.assertEqual(self.page.timeline_time_label.text().split(" / ")[1], "00:04")
        self.page.btn_stop.click()
        self.assertEqual(self.page.player.playbackState(), QMediaPlayer.PlaybackState.StoppedState)

    def test_paused_picture_survives_scrolling_sidebar_resize_and_page_switch(self):
        self.start()
        self.page.player.pause()
        for visible in (False, True):
            self.fixture.window.sidebar_toggle.setChecked(visible)
            bar = self.fixture.scroll.verticalScrollBar()
            bar.setValue(bar.maximum())
            bar.setValue(0)
            self.fixture.window.nav_buttons[0].click()
            self.fixture.window.nav_buttons[3].click()
            self.assert_picture_visible()
            self.assertEqual(self.page.player.playbackState(), QMediaPlayer.PlaybackState.PausedState)

    def test_timeline_seeks_zooms_mutes_and_renders_real_media_strips(self):
        self.page.video_proc = self.processor
        self.fixture.window.resize(1376, 742)
        self.start()
        timeline = self.page.timeline
        self.wait_until(lambda: not timeline.filmstrip.isNull() and not timeline.waveform.isNull())
        self.page.player.pause()
        self.fixture.app.processEvents()
        canvas = timeline.canvas
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton,
                         pos=QPoint(round(canvas.x_at(2000)), 20))
        self.assertAlmostEqual(self.page.player.position(), 2000, delta=20)
        # A timeline pixel spans several milliseconds; the clock uses the
        # actual seek position, which can be just before the next second.
        position = self.page.player.position()
        second, millisecond = divmod(position, 1000)
        self.assertEqual(self.page.preview_time_label.text(),
                         f"00:00:{second:02d}.{millisecond:03d} / 00:00:04.000")
        old_x = canvas.x_at(2000)
        timeline.zoom.setValue(120)
        self.assertGreater(canvas.x_at(2000), old_x)
        self.assertGreater(timeline.scroll.maximum(), 0)
        timeline.mute.setChecked(False)
        timeline.mute.click()
        self.assertTrue(self.page.audio_output.isMuted())
        timeline.show_wave.click()
        self.assertFalse(timeline.show_wave.isChecked())
        self.assertFalse(timeline.waveform.isNull())

    def test_invalid_media_reports_error_and_next_video_recovers(self):
        self.page._load_player(str(self.root / "missing.mp4"))
        self.wait_until(lambda: self.page.player.error() != QMediaPlayer.Error.NoError)
        self.assertTrue(self.page.no_video_label.text().startswith("Preview failed:"))
        self.assertIn("Video preview error:", self.page.log_console.toPlainText())
        self.start()
        self.assert_picture_visible()
        self.assertEqual(self.page.player.error(), QMediaPlayer.Error.NoError)

    def test_real_dubbed_portrait_preview_plays_with_caption_overlay(self):
        self.page.video_proc = self.processor
        self.page.video_path = self.source
        self.page._dubbed_audio_path = self.voice
        self.page.subtitle_lines = [SubtitleLine(1, 0, 4, "caption", "សាកល្បង")]
        self.page._refresh_subtitle_table()
        picker = self.page.video_format_picker
        picker._select(picker.custom_action, (180, 320), "Custom 180 × 320")
        self.page.on_preview_dubbed()
        self.wait_until(lambda: bool(self.page._preview_video_path)
                        and Path(self.page.player.source().toLocalFile()) == Path(self.page._preview_video_path)
                        and self.page.video_widget._frame.isValid())
        self.assert_picture_visible()
        self.assertEqual(self.page.video_widget.videoSink().videoSize().width(), 180)
        self.assertEqual(self.page.video_widget.videoSink().videoSize().height(), 320)
        self.assertEqual(self.page.subtitle_overlay.text(), "សាកល្បង")
        self.assertTrue(self.page.subtitle_overlay.isVisible())

    def test_mute_button_and_volume_slider_sync_and_unmute_on_volume_raise(self):
        self.page.audio_output.setMuted(True)
        self.assertTrue(self.page.btn_mute.isChecked())
        self.assertIn("Unmute", self.page.btn_mute.toolTip())
        self.page.volume_slider.setValue(0)
        self.page.volume_slider.setValue(75)
        self.assertFalse(self.page.audio_output.isMuted())
        self.assertFalse(self.page.btn_mute.isChecked())
        self.assertAlmostEqual(self.page.audio_output.volume(), 0.75, delta=0.02)
        self.start()
        self.page._on_player_tracks_changed()
        self.assertEqual(self.page.player.activeAudioTrack(), 0)
