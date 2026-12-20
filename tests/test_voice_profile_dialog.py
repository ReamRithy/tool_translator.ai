"""Check reference upload state and worker completion without changing user data."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PyQt6.QtCore import QEventLoop, QTimer, Qt
from PyQt6.QtWidgets import QApplication, QListWidgetItem

from modules.voice_cloning import SAMPLE_RATE, write_wav
from ui.voice_profile_dialog import VoiceProfileDialog
from ui.voice_page import _error_summary


class VoiceProfileDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = Mock()
        self.database.get_voice_profiles.return_value = []
        self.patches = [
            patch("ui.voice_profile_dialog.db", self.database),
            patch("ui.voice_profile_dialog.VOICES_DIR", str(self.root)),
        ]
        for item in self.patches:
            item.start()
        self.dialog = VoiceProfileDialog()
        self.dialog.provider_combo.setCurrentIndex(self.dialog.provider_combo.findData("openvoice"))
        signal = 0.3 * np.sin(2 * np.pi * 200 * np.arange(SAMPLE_RATE * 8) / SAMPLE_RATE)
        self.reference = self.root / "original.wav"
        write_wav(self.reference, signal)

    def tearDown(self):
        if self.dialog._task_worker:
            self.dialog._task_worker.wait(10000)
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.processEvents()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def stage_and_wait(self, path):
        self.dialog._stage_sample(str(path))
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        self.dialog._task_worker.finished.connect(loop.quit)
        timer.start(10000)
        loop.exec()
        self.assertFalse(self.dialog._task_worker.isRunning(), "Audio worker timed out")
        self.app.processEvents()

    def test_eight_second_upload_saves_prepared_reference(self):
        self.stage_and_wait(self.reference)
        self.assertTrue(Path(self.dialog._sample_path).is_file())
        self.assertNotEqual(Path(self.dialog._sample_path), self.reference)
        self.assertIn("8.0s", self.dialog.sample_label.text())
        self.dialog.name_input.setText("My test voice")
        self.dialog._on_save_profile()
        saved = self.database.save_voice_profile.call_args.kwargs
        self.assertEqual(saved["sample_path"], self.dialog._sample_path)
        self.assertEqual(saved["pitch_offset"], 0)
        self.assertEqual(saved["base_engine"], "khmer-vits")
        self.assertTrue(self.dialog.btn_upload.isEnabled())

    def test_voxpocket_profile_requires_and_saves_reference_transcript(self):
        self.stage_and_wait(self.reference)
        self.dialog.provider_combo.setCurrentIndex(self.dialog.provider_combo.findData("voxpocket"))
        self.dialog.name_input.setText("VoxPocket test")
        self.assertFalse(self.dialog.base_engine_combo.isEnabled())
        self.assertFalse(self.dialog.reference_text_edit.isHidden())
        self.dialog._on_save_profile()
        self.database.save_voice_profile.assert_not_called()
        self.assertIn("exact words", self.dialog.status_label.text())
        self.dialog.reference_text_edit.setPlainText("你好，朋友。")
        self.dialog._on_save_profile()
        profile = self.database.save_voice_profile.call_args.kwargs
        self.assertEqual(profile["provider"], "voxpocket")
        self.assertEqual(profile["reference_text"], "你好，朋友。")

    def test_voxpocket_rejects_long_reference_instead_of_mismatching_its_transcript(self):
        tone = 0.3 * np.sin(2 * np.pi * 200 * np.arange(SAMPLE_RATE * 12) / SAMPLE_RATE)
        write_wav(self.reference, tone)
        self.stage_and_wait(self.reference)
        self.dialog.provider_combo.setCurrentIndex(self.dialog.provider_combo.findData("voxpocket"))
        self.dialog.name_input.setText("Long reference")
        self.dialog.reference_text_edit.setPlainText("Exact words")
        self.dialog._on_save_profile()
        self.database.save_voice_profile.assert_not_called()
        self.assertIn("6–9", self.dialog.status_label.text())

    def test_kiri_save_waits_for_server_and_stores_returned_id(self):
        self.stage_and_wait(self.reference)
        self.dialog.provider_combo.setCurrentIndex(self.dialog.provider_combo.findData("kiri"))
        self.dialog.name_input.setText("My Kiri Voice")
        self.database.get_setting.return_value = "test-key"
        with patch("ui.voice_profile_dialog.create_voice_clone", return_value="Server Voice ID") as create:
            self.dialog._on_save_profile()
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            self.dialog._task_worker.finished.connect(loop.quit)
            timer.start(10000)
            loop.exec()
            self.app.processEvents()
        self.assertFalse(self.dialog._task_worker.isRunning())
        saved = self.database.save_voice_profile.call_args.kwargs
        self.assertEqual(saved["provider"], "kiri")
        self.assertEqual(saved["kiri_voice_id"], "Server Voice ID")
        self.assertTrue(self.dialog.btn_save_profile.isEnabled())
        create.assert_called_once()
        with patch("ui.voice_profile_dialog.create_voice_clone") as create_again:
            self.dialog._on_save_profile()
        create_again.assert_not_called()

    def test_kiri_upload_failure_preserves_sample_and_does_not_save(self):
        self.stage_and_wait(self.reference)
        sample_path = self.dialog._sample_path
        self.dialog.provider_combo.setCurrentIndex(self.dialog.provider_combo.findData("kiri"))
        self.dialog.name_input.setText("Failed Kiri Voice")
        self.database.get_setting.return_value = "test-key"
        with patch("ui.voice_profile_dialog.create_voice_clone", side_effect=RuntimeError("Kiri access denied")):
            self.dialog._on_save_profile()
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            self.dialog._task_worker.finished.connect(loop.quit)
            timer.start(10000)
            loop.exec()
            self.app.processEvents()
        self.database.save_voice_profile.assert_not_called()
        self.assertEqual(self.dialog._sample_path, sample_path)
        self.assertIn("Kiri access denied", self.dialog.status_label.text())
        self.assertTrue(self.dialog.btn_save_profile.isEnabled())

    def test_invalid_replacement_cannot_save_the_previous_voice(self):
        self.stage_and_wait(self.reference)
        silent = self.root / "silent.wav"
        write_wav(silent, np.zeros(SAMPLE_RATE * 8))
        self.stage_and_wait(silent)
        self.assertEqual(self.dialog._sample_path, "")
        self.dialog.name_input.setText("Should not save")
        self.dialog._on_save_profile()
        self.database.save_voice_profile.assert_not_called()

    def test_clone_error_displays_message_without_python_exception_prefix(self):
        self.dialog._on_clone_error(
            'Traceback (most recent call last):\n'
            'modules.kiri_api.KiriAPIError: Your Kiri plan does not include API access.'
        )
        self.assertEqual(self.dialog.status_label.text(), "Your Kiri plan does not include API access.")

    def test_long_upload_prepares_thirty_second_reference(self):
        signal = 0.3 * np.sin(2 * np.pi * 200 * np.arange(int(SAMPLE_RATE * 30.9)) / SAMPLE_RATE)
        write_wav(self.reference, signal)
        self.stage_and_wait(self.reference)
        self.assertTrue(Path(self.dialog._sample_path).is_file())
        self.assertIn("30.0s", self.dialog.sample_label.text())
        self.assertIn("automatically selected", self.dialog.status_label.text())

    def test_generation_error_summary_hides_tracebacks_and_keeps_instructions(self):
        traceback = (
            'Traceback (most recent call last):\n  File "worker.py", line 61, in run\n'
            '    raise VoiceCloningError("sample error")\n'
            'modules.voice_cloning.VoiceCloningError: sample error\n\n'
            'The above exception was the direct cause of the following exception:\n\n'
            'Traceback (most recent call last):\n  File "text_to_speech.py", line 217, in generate\n'
            '    raise TextToSpeechError(str(exc)) from exc\n'
            'modules.text_to_speech.TextToSpeechError: Sample has no audible content.\n'
            'Please upload a clear recording.'
        )
        self.assertEqual(_error_summary(traceback),
                         "Sample has no audible content.\nPlease upload a clear recording.")
        self.assertEqual(_error_summary("Please upload a recording."), "Please upload a recording.")

    def test_loading_profile_with_missing_sample_clears_previous_reference(self):
        self.stage_and_wait(self.reference)
        self.database.get_voice_profile.return_value = dict(name="Missing", sample_path=str(self.root / "missing.wav"))
        item = QListWidgetItem("Missing")
        item.setData(Qt.ItemDataRole.UserRole, "Missing")
        self.dialog.profile_list.addItem(item)
        self.dialog.profile_list.setCurrentItem(item)
        self.dialog._on_load_selected()
        self.assertEqual(self.dialog._sample_path, "")

    def test_editing_a_tuned_voice_preserves_its_weights_only_for_the_original_sample(self):
        self.database.get_voice_profile.return_value = dict(
            name="Narrator", sample_path=str(self.reference), provider="seed-vc",
            base_engine="khmer-vits", seed_checkpoint="a" * 64)
        item = QListWidgetItem("Narrator")
        item.setData(Qt.ItemDataRole.UserRole, "Narrator")
        self.dialog.profile_list.addItem(item)
        self.dialog.profile_list.setCurrentItem(item)
        self.dialog._on_load_selected()
        self.dialog.notes_input.setPlainText("Updated notes")
        self.dialog._on_save_profile()
        saved = self.database.save_voice_profile.call_args.kwargs
        self.assertEqual(saved["sample_path"], str(self.reference))
        self.assertEqual(saved["seed_checkpoint"], "a" * 64)
        self.stage_and_wait(self.reference)
        self.dialog._on_save_profile()
        self.assertEqual(self.database.save_voice_profile.call_args.kwargs["seed_checkpoint"], "")


if __name__ == "__main__":
    unittest.main()
