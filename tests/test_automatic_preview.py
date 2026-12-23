"""Generate -> merge -> video playback must run without extra user clicks."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication

from modules.subtitle_generator import SubtitleLine
from modules.text_to_speech import TTSResult
from modules.voice_batch import VoiceBatchResult
from modules.video_masks import VideoMask
from ui.subtitle_page import SubtitlePage
from ui.worker import Worker


class AutomaticPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        database = Mock()
        database.get_setting.return_value = ""
        self.patches = [
            patch("ui.subtitle_page.db", database),
            patch("ui.subtitle_page.SpeechToText"),
            patch("ui.subtitle_page.Translator"),
            patch("ui.subtitle_page.TextToSpeech"),
            patch("ui.subtitle_page.AUDIO_DIR", str(self.root)),
            patch("ui.subtitle_page.QMessageBox"),
        ]
        for item in self.patches:
            item.start()
        self.page = SubtitlePage()
        # This suite exercises the selectable-subtitle preview path.
        self.page.chk_burn_subtitles.setChecked(False)
        self.page.player = Mock()
        self.page.subtitle_lines = [SubtitleLine(1, 0, 1, "one"), SubtitleLine(2, 1, 2, "two")]
        self.page.video_path = str(self.root / "source.mp4")
        Path(self.page.video_path).write_bytes(b"source video")
        self.clips = []
        for index in range(2):
            path = self.root / f"voice_{index}.mp3"
            path.write_bytes(b"audio")
            self.clips.append(str(path))
        self.events = []
        self.backend = Mock()
        self.backend.get_duration.return_value = 3.0
        self.backend.build_dubbed_track.side_effect = self.build_track
        self.backend.merge_audio_into_video.side_effect = self.build_video
        self.page.video_proc = self.backend

    def tearDown(self):
        if self.page._worker is not None and self.page._worker.isRunning():
            self.page._worker.wait(5000)
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def build_track(self, segments, duration, progress_cb=None):
        self.events.append("merge")
        self.assertEqual(segments, [(0, 1, self.clips[0]), (1, 2, self.clips[1])])
        self.assertEqual(duration, 3.0)
        path = self.root / "dubbed.wav"
        path.write_bytes(b"complete audio")
        return str(path)

    def build_video(self, source, audio, output, burn_subtitles=False, progress_cb=None, srt_path=None,
                    normalize_audio=True, preserve_background=False, background_volume=.5, video_masks=None,
                    dialogue_intervals=None, original_audio_ranges=None,
                    caption_style="rounded_box_pop", caption_language="km"):
        self.events.append("video")
        self.assertEqual(source, self.page.video_path)
        self.assertTrue(Path(audio).is_file())
        self.assertFalse(burn_subtitles)
        self.assertIsNotNone(srt_path)
        self.assertTrue(Path(srt_path).is_file())
        self.assertFalse(normalize_audio)
        Path(output).write_bytes(b"dubbed video")
        return output

    def test_mask_change_keeps_voice_and_changes_preview_signature(self):
        self.page._line_audio_paths = self.clips.copy()
        self.page._dubbed_audio_path = "complete.wav"
        previous = self.page._current_dub_signature()
        self.page._preview_video_path = "old.mp4"
        self.page._exported_video_path = "old_export.mp4"
        self.page._video_masks = [VideoMask()]
        self.page.chk_video_masks.setChecked(True)
        self.assertEqual(self.page._line_audio_paths, self.clips)
        self.assertEqual(self.page._dubbed_audio_path, "complete.wav")
        self.assertIsNone(self.page._preview_video_path)
        self.assertIsNone(self.page._exported_video_path)
        self.assertNotEqual(previous, self.page._current_dub_signature())

    def test_format_change_keeps_voice_invalidates_preview_and_reaches_export(self):
        self.page._line_audio_paths = self.clips.copy()
        self.page._dubbed_audio_path = self.clips[0]
        previous = self.page._current_dub_signature()
        self.page._preview_video_path = "old.mp4"
        self.page._exported_video_path = "old_export.mp4"
        vertical = next(a for a in self.page.video_format_picker.menu().actions()
                        if a.data() == (1080, 1920))
        vertical.trigger()
        self.page.video_fit_combo.setCurrentIndex(1)
        self.assertEqual(self.page._line_audio_paths, self.clips)
        self.assertEqual(self.page._dubbed_audio_path, self.clips[0])
        self.assertIsNone(self.page._preview_video_path)
        self.assertIsNone(self.page._exported_video_path)
        self.assertNotEqual(previous, self.page._current_dub_signature())
        with patch.object(self.page, "_run_task") as task:
            self.page.on_preview_dubbed()
        expected = {"video_size": (1080, 1920), "video_fit": "fill"}
        for key, value in expected.items():
            self.assertEqual(task.call_args.kwargs["extra_kwargs"][key], value)
        with patch("ui.subtitle_page.QFileDialog.getSaveFileName", return_value=(str(self.root / "final.mp4"), "")), \
                patch.object(self.page, "_run_task") as task:
            self.page.on_export_video()
        for key, value in expected.items():
            self.assertEqual(task.call_args.args[0].keywords[key], value)
        self.page._set_toolbar_enabled(False)
        self.assertFalse(self.page.video_format_picker.isEnabled())
        self.assertFalse(self.page.video_fit_combo.isEnabled())
        self.page._set_toolbar_enabled(True)
        self.assertTrue(self.page.video_fit_combo.isEnabled())
        self.page.video_format_picker.original_action.trigger()
        self.assertFalse(self.page.video_fit_combo.isEnabled())
        self.assertEqual(self.page._video_format_kwargs(), {})

    def test_format_preview_and_original_audio_export_need_no_generated_voice(self):
        self.assertFalse(self.page._dubbed_audio_path)
        picker = self.page.video_format_picker
        next(a for a in picker.menu().actions() if a.data() == (1080, 1080)).trigger()
        expected = {"video_size": (1080, 1080), "video_fit": "fit"}
        with patch.object(self.page, "_run_task") as task:
            self.page.on_preview_video_format()
        self.assertIs(task.call_args.args[0], self.backend.export_formatted_video)
        self.assertEqual(task.call_args.kwargs["extra_kwargs"], expected)
        with patch("ui.subtitle_page.QFileDialog.getSaveFileName", return_value=(str(self.root / "square.mp4"), "")), \
                patch.object(self.page, "_run_task") as task:
            self.page.on_export_video_format()
        self.assertEqual(task.call_args.kwargs["extra_kwargs"], expected)
        self.backend.build_dubbed_track.assert_not_called()

    def test_mask_preview_and_export_share_regions_and_lock_controls(self):
        masks = [VideoMask(), VideoMask(.8, .02, .18, .15, "solid")]
        self.page._video_masks = masks
        self.page.chk_video_masks.setChecked(True)
        path = self.root / "dubbed.wav"
        path.write_bytes(b"audio")
        self.page._dubbed_audio_path = str(path)
        self.page.on_preview_dubbed()
        self.assertFalse(self.page.chk_video_masks.isEnabled())
        self.assertFalse(self.page.btn_video_masks.isEnabled())
        self.wait_until(lambda: bool(self.page._preview_video_path))
        expected = [m.to_dict() for m in masks]
        self.assertEqual(self.backend.merge_audio_into_video.call_args.kwargs["video_masks"], expected)
        self.assertTrue(self.page.btn_video_masks.isEnabled())
        with patch("ui.subtitle_page.QFileDialog.getSaveFileName", return_value=(str(self.root / "final.mp4"), "")), \
                patch.object(self.page, "_run_task") as task:
            self.page.on_export_video()
        self.assertEqual(task.call_args.args[0].keywords["video_masks"], expected)

    def test_standalone_mask_export_does_not_require_generated_voice(self):
        self.page._video_masks = [VideoMask()]
        self.page.chk_video_masks.setChecked(True)
        with patch("ui.subtitle_page.QFileDialog.getSaveFileName", return_value=(str(self.root / "mask.mp4"), "")), \
                patch.object(self.page, "_run_task") as task:
            self.page.on_export_masked_video()
        self.assertIs(task.call_args.args[0], self.backend.export_masked_video)
        self.assertEqual(task.call_args.kwargs["extra_kwargs"],
                         {"video_masks": [VideoMask().to_dict()]})
        self.backend.build_dubbed_track.assert_not_called()

    def test_background_change_keeps_generated_voice_and_invalidates_old_preview(self):
        self.page._line_audio_paths = self.clips.copy()
        self.page._dubbed_audio_path = "complete.wav"
        self.page._preview_video_path = "old_preview.mp4"
        self.page._exported_video_path = "old_export.mp4"
        self.page._ready_preview_signature = self.page._current_dub_signature()
        previous = self.page._ready_preview_signature
        self.page.chk_preserve_background.setChecked(True)
        self.page.background_volume_spin.setValue(35)
        self.assertEqual(self.page._line_audio_paths, self.clips)
        self.assertEqual(self.page._dubbed_audio_path, "complete.wav")
        self.assertIsNone(self.page._preview_video_path)
        self.assertIsNone(self.page._exported_video_path)
        self.assertIsNone(self.page._ready_preview_signature)
        self.assertNotEqual(previous, self.page._current_dub_signature())
        self.assertEqual(self.page._background_mix_kwargs(),
                         {"preserve_background": True, "background_volume": .35,
                          "dialogue_intervals": [(0, 1), (1, 2)]})

    def test_preview_passes_background_settings_to_muxer_and_locks_controls(self):
        self.page.chk_preserve_background.setChecked(True)
        self.page.background_volume_spin.setValue(40)
        path = self.root / "dubbed.wav"
        path.write_bytes(b"complete audio")
        self.page._dubbed_audio_path = str(path)
        self.page.on_preview_dubbed()
        self.assertFalse(self.page.chk_preserve_background.isEnabled())
        self.assertFalse(self.page.background_volume_spin.isEnabled())
        self.wait_until(lambda: bool(self.page._preview_video_path))
        kwargs = self.backend.merge_audio_into_video.call_args.kwargs
        self.assertTrue(kwargs["preserve_background"])
        self.assertEqual(kwargs["background_volume"], .4)
        self.assertTrue(self.page.background_volume_spin.isEnabled())
        self.page.chk_preserve_background.setChecked(False)
        self.assertFalse(self.page.background_volume_spin.isEnabled())

    def test_export_passes_same_background_settings(self):
        self.page._dubbed_audio_path = self.clips[0]
        self.page.chk_preserve_background.setChecked(True)
        self.page.background_volume_spin.setValue(65)
        with patch("ui.subtitle_page.QFileDialog.getSaveFileName", return_value=(str(self.root / "final.mp4"), "")), \
                patch.object(self.page, "_run_task") as task:
            self.page.on_export_video()
        callback = task.call_args.args[0]
        self.assertTrue(callback.keywords["preserve_background"])
        self.assertEqual(callback.keywords["background_volume"], .65)

    def wait_until(self, predicate):
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        timer.start(5)
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(5000)
        if not predicate():
            loop.exec()
        timer.stop()
        deadline.stop()
        self.assertTrue(predicate(), "Automatic preview did not finish")

    def test_generate_merges_and_plays_a_video_without_dialogs_or_export(self):
        def generate(*args, progress_cb=None, **kwargs):
            self.events.append("generate")
            return VoiceBatchResult(self.clips, {})

        with patch("ui.subtitle_page.generate_voice_batch", side_effect=generate), \
                patch("ui.subtitle_page.QMessageBox") as dialog:
            self.page.on_generate_all_voices()
            self.wait_until(lambda: bool(self.page._preview_video_path))
        self.assertEqual(self.events, ["generate", "merge", "video"])
        self.assertEqual(Path(self.page.player.setSource.call_args.args[0].toLocalFile()), Path(self.page._preview_video_path))
        self.page.player.play.assert_called_once()
        self.assertTrue(self.page._preview_video_path.endswith(".mp4"))
        self.assertTrue(self.page.btn_generate_voice.isEnabled())
        dialog.information.assert_not_called()
        dialog.warning.assert_not_called()
        self.assertIsNone(self.page._exported_video_path)
        self.assertTrue(all(line.status == "Synchronized" for line in self.page.subtitle_lines))

    def test_operation_error_shows_readable_message_and_keeps_traceback_in_details(self):
        error = ('Traceback (most recent call last):\n'
                 '  File "worker.py", line 61, in run\n'
                 'modules.video_processor.VideoProcessorError: Invalid subtitle start/end time.')
        with patch("ui.subtitle_page.QMessageBox") as dialog:
            self.page._task_failed(error)
        dialog.return_value.setText.assert_called_once_with("Invalid subtitle start/end time.")
        dialog.return_value.setDetailedText.assert_called_once_with(error)

    def test_repeat_generation_reuses_ready_preview_without_merge_or_mux(self):
        def generate(*args, **kwargs):
            self.events.append("generate")
            return VoiceBatchResult(self.clips, {}, reused=2)
        with patch("ui.subtitle_page.generate_voice_batch", side_effect=generate):
            self.page.on_generate_all_voices()
            self.wait_until(lambda: bool(self.page._preview_video_path))
            self.page.on_generate_all_voices()
            self.wait_until(lambda: self.page._worker is None)
        self.assertEqual(self.events, ["generate", "merge", "video", "generate"])
        self.assertEqual(self.page.player.play.call_count, 2)

    def test_subtitle_overlay_follows_audio_clock_and_seeking(self):
        self.page.subtitle_lines = [SubtitleLine(1, .2, 1, "one", "មួយ"),
                                    SubtitleLine(2, 1.5, 2, "two", "ពីរ")]
        self.page._refresh_subtitle_table()
        self.page._show_dubbed_subtitles = True
        for position, expected in [(0, ""), (200, "មួយ"), (999, "មួយ"), (1000, ""),
                                    (1500, "ពីរ"), (2000, ""), (500, "មួយ")]:
            self.page._update_subtitle_overlay(position)
            self.assertEqual(self.page.subtitle_overlay.text(), expected)
        self.page._show_dubbed_subtitles = False
        self.page._update_subtitle_overlay(500)
        self.assertEqual(self.page.subtitle_overlay.text(), "")

    def test_voice_speed_change_invalidates_old_audio_but_keeps_cached_files(self):
        self.page._line_audio_paths = self.clips.copy()
        self.page._dubbed_audio_path = "old.wav"
        self.page.speed_spin.setValue(1.2)
        self.assertEqual(self.page._line_audio_paths, [])
        self.assertIsNone(self.page._dubbed_audio_path)
        self.assertTrue(all(Path(path).is_file() for path in self.clips))

    def test_generation_uses_the_processing_limit_saved_in_settings(self):
        def setting(key, default=""):
            return "4" if key == "voice_generation_workers" else ""
        with patch("ui.subtitle_page.db.get_setting", side_effect=setting), \
                patch.object(self.page, "_run_task") as task:
            self.page.on_generate_all_voices()
        self.assertEqual(task.call_args.kwargs["extra_kwargs"], {"max_workers": 4})

    def test_partial_generation_does_not_merge_or_play_incomplete_dialogue(self):
        with patch("ui.subtitle_page.generate_voice_batch", return_value=VoiceBatchResult([self.clips[0], None], {1: "offline"})), \
                patch("ui.subtitle_page.QMessageBox") as dialog:
            self.page.on_generate_all_voices()
            self.wait_until(lambda: self.page._worker is None)
        self.backend.build_dubbed_track.assert_not_called()
        self.page.player.play.assert_not_called()
        dialog.return_value.exec.assert_called_once()

    def test_single_regenerated_line_merges_when_all_lines_are_ready(self):
        self.page._line_audio_paths = self.clips.copy()
        self.page._refresh_subtitle_table()
        self.page._on_single_line_done(1, TTSResult(self.clips[1], "voice", 1, 0))
        self.wait_until(lambda: bool(self.page._preview_video_path))
        self.assertEqual(self.events, ["merge", "video"])
        self.page.player.play.assert_called_once()

    def test_no_video_keeps_generated_audio_without_starting_preview(self):
        self.page.video_path = None
        self.page._line_audio_paths = self.clips.copy()
        self.assertFalse(self.page._auto_merge_if_ready())
        self.backend.build_dubbed_track.assert_not_called()
        self.page.player.play.assert_not_called()

    def test_preview_button_muxes_a_video_instead_of_playing_the_wav(self):
        path = self.root / "dubbed.wav"
        path.write_bytes(b"complete audio")
        self.page._dubbed_audio_path = str(path)
        self.page.on_preview_dubbed()
        self.wait_until(lambda: bool(self.page._preview_video_path))
        self.assertTrue(self.page.player.setSource.call_args.args[0].toLocalFile().endswith(".mp4"))

    def test_preview_failure_keeps_merged_audio_and_removes_partial_video(self):
        path = self.root / "dubbed.wav"
        path.write_bytes(b"complete audio")
        self.page._dubbed_audio_path = str(path)

        def fail(source, audio, output, **kwargs):
            Path(output).write_bytes(b"partial video")
            raise RuntimeError("Preview mux failed")

        self.backend.merge_audio_into_video.side_effect = fail
        with patch("ui.subtitle_page.QMessageBox") as dialog:
            self.page._start_video_preview()
            self.wait_until(lambda: self.page._worker is None)
        self.assertTrue(path.is_file())
        self.assertIsNone(self.page._preview_video_path)
        self.assertEqual(list((self.root / "previews").glob("*.mp4")), [])
        self.page.player.play.assert_not_called()
        self.assertTrue(self.page.btn_generate_voice.isEnabled())
        dialog.return_value.exec.assert_called_once()

    def test_next_stage_waits_for_worker_thread_to_finish(self):
        release = Event()

        class FinishingWorker(Worker):
            def run(self):
                self.finished_ok.emit("ready")
                release.wait(2)

        completed = Mock()
        with patch("ui.subtitle_page.Worker", FinishingWorker):
            self.page._run_task(lambda: None, on_done=completed, busy_text="Testing handoff")
            loop = QEventLoop()
            QTimer.singleShot(50, loop.quit)
            loop.exec()
            self.assertTrue(self.page._worker.isRunning())
            completed.assert_not_called()
            release.set()
            self.wait_until(lambda: completed.called)
        completed.assert_called_once_with("ready")


if __name__ == "__main__":
    unittest.main()
