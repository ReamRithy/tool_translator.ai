"""Saved profiles in the studio must synthesize their own voice and cache it safely."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from PyQt6.QtWidgets import QStyleOptionViewItem

from modules.voice_catalog import VOICES, available_voices, profile_label, voice_for, speaker_voices
from modules.text_to_speech import TextToSpeech, TextToSpeechError, TTSResult
from modules.voice_batch import generate_voice_batch, _cache_key
import test_automatic_preview as automatic


class CustomVoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sample = self.root / "reference.wav"
        with wave.open(str(self.sample), "wb") as output:
            output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            output.writeframes(b"\x01\x00" * 24000)
        self.profile = dict(name="Sample", sample_path=str(self.sample), provider="openvoice", gender="neutral")
        self.label = profile_label(self.profile["name"])
        self.database = Mock()
        self.database.get_voice_profiles.return_value = [self.profile]
        self.database.get_voice_profile.side_effect = lambda name: self.profile if name == "Sample" else None
        self.patcher = patch("modules.database_manager.db", self.database)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def fake_clone(self, text, profile, speed, pitch, out_path=None, **options):
        self.assertEqual(profile, self.profile)
        shutil.copyfile(self.sample, out_path)
        return TTSResult(str(out_path), profile["name"], speed, pitch, 1, engine_used="openvoice-clone")

    def test_saved_profiles_join_native_catalog_without_relabeling_microsoft_voices(self):
        voices = available_voices()
        self.assertEqual(list(voices)[:2], list(VOICES))
        self.assertEqual(voice_for(self.label).engine, "openvoice-clone")
        self.assertEqual(speaker_voices(self.label, ["Speaker 1", "Speaker 2"]), [self.label, self.label])
        self.assertEqual(len(VOICES), 2)

    def test_selected_clone_receives_text_reference_speed_and_pitch(self):
        tts = TextToSpeech(engine="online", api_key="test-key")
        with patch("modules.text_to_speech.voice_clone_engine.generate", side_effect=self.fake_clone) as clone, \
                patch.object(tts, "_generate_edge_tts") as native:
            result = tts.generate("សួស្តី", self.label, 1.1, 2, str(self.root / "result.wav"))
        self.assertEqual(result.voice, self.label)
        self.assertEqual(result.engine_used, "openvoice-clone")
        self.assertEqual(clone.call_args.args[:4], ("សួស្តី", self.profile, 1.1, 2))
        native.assert_not_called()

    def test_missing_profile_never_substitutes_a_native_speaker(self):
        with patch("modules.text_to_speech.voice_clone_engine.generate") as clone, \
                patch.object(TextToSpeech, "_generate_edge_tts") as native:
            with self.assertRaisesRegex(TextToSpeechError, "removed"):
                TextToSpeech().generate("សួស្តី", profile_label("Removed"))
        clone.assert_not_called()
        native.assert_not_called()

    def test_batch_reuses_custom_audio_and_refreshes_after_reference_replacement(self):
        tts = TextToSpeech(engine="online", api_key="test-key")
        with patch("modules.text_to_speech.voice_clone_engine.generate", side_effect=self.fake_clone) as clone:
            first = generate_voice_batch(["សួស្តី", "សួស្តី", ""], tts, self.label, cache_dir=self.root / "cache")
            self.assertFalse(first.errors)
            self.assertEqual(first.audio_paths[0], first.audio_paths[1])
            self.assertTrue(first.audio_paths[0].endswith(".wav"))
            second = generate_voice_batch(["សួស្តី"], tts, self.label, cache_dir=self.root / "cache")
            self.assertEqual(second.reused, 1)
            clone.assert_called_once()
            with self.sample.open("ab") as sample:
                sample.write(b"\x02\x00" * 100)
            third = generate_voice_batch(["សួស្តី"], tts, self.label, cache_dir=self.root / "cache")
            self.assertFalse(third.errors)
            self.assertNotEqual(first.audio_paths[0], third.audio_paths[0])
            self.assertEqual(clone.call_count, 2)

    def test_kiri_clone_cache_changes_with_provider_voice_id(self):
        self.profile.update(provider="kiri", kiri_voice_id="clone-1")
        first = _cache_key("សួស្តី", self.label, 1, 0, "kiri-clone", "online", "key")
        self.profile["kiri_voice_id"] = "clone-2"
        self.assertNotEqual(first, _cache_key("សួស្តី", self.label, 1, 0, "kiri-clone", "online", "key"))

    def test_story_pacing_is_applied_before_reference_conversion(self):
        tts = TextToSpeech(engine="online", api_key="test-key")
        with patch("modules.text_to_speech.voice_clone_engine.generate", side_effect=self.fake_clone) as clone:
            result = tts.generate_with_pacing("សួស្តី", self.label, out_path=str(self.root / "story.wav"),
                                              pacing_mode="story", dramatic_pause_ms=900)
        self.assertEqual(clone.call_args.kwargs["pacing_mode"], "story")
        self.assertEqual(clone.call_args.kwargs["dramatic_pause_ms"], 900)
        self.assertEqual(result.voice, self.label)


class StudioCustomVoiceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        automatic.AutomaticPreviewTests.setUpClass()

    def setUp(self):
        self.profile = dict(name="Studio sample", provider="openvoice", gender="neutral")
        self.label = profile_label(self.profile["name"])
        self.fixture = automatic.AutomaticPreviewTests()
        self.fixture.setUp()
        self.page = self.fixture.page
        self.database = Mock()
        self.database.get_voice_profiles.return_value = [self.profile]
        self.database.get_voice_profile.return_value = self.profile
        self.patcher = patch("modules.database_manager.db", self.database)
        self.patcher.start()
        self.page._refresh_my_voice_combo()

    def tearDown(self):
        self.patcher.stop()
        self.fixture.tearDown()

    def test_dropdown_and_per_row_editor_include_saved_voice(self):
        self.assertGreaterEqual(self.page.voice_combo.findText(self.label), 0)
        self.page._refresh_subtitle_table()
        table = self.page.subtitle_table
        editor = table.itemDelegate().createEditor(table, QStyleOptionViewItem(), table.model().index(0, 4))
        self.assertGreaterEqual(editor.findData(self.label), 0)
        editor.deleteLater()

    def test_selected_profile_reaches_bulk_and_single_line_generation(self):
        self.page.voice_combo.setCurrentText(self.label)
        self.assertTrue(self.page._background_mix_kwargs()["duck_background"])
        with patch.object(self.page, "_run_task") as task:
            self.page.on_generate_all_voices()
        self.assertEqual(task.call_args.args[3], self.label)
        with patch.object(self.page, "_run_task") as task:
            self.page._generate_single_line(0)
        self.assertEqual(task.call_args.args[3], self.label)

    def test_refresh_preserves_selection_and_prepared_voices_when_adding_profile(self):
        self.page.voice_combo.setCurrentText(self.label)
        self.page._line_audio_paths = list(self.fixture.clips)
        self.database.get_voice_profiles.return_value = [self.profile, dict(name="Added", provider="openvoice")]
        self.page._refresh_my_voice_combo()
        self.assertEqual(self.page.voice_combo.currentText(), self.label)
        self.assertEqual(self.page._line_audio_paths, self.fixture.clips)

    def test_custom_voice_sync_reports_crowded_rows_instead_of_extreme_speedups(self):
        self.page.voice_combo.setCurrentText(self.label)
        self.fixture.backend.build_dubbed_track.side_effect = None
        self.page._build_track_for_video([(0, 1, self.fixture.clips[0])], self.page.video_path)
        self.assertEqual(self.fixture.backend.build_dubbed_track.call_args.kwargs["max_tempo"], 1.5)


if __name__ == "__main__":
    unittest.main()
