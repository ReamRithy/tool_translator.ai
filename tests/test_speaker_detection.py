"""Speaker grouping, row assignment and checkbox integration."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import numpy as np

from modules.speaker_detection import cluster_embeddings, generate_detected_voices
from modules.voice_catalog import VOICES
from modules.voice_batch import VoiceBatchResult
import test_automatic_preview as automatic


class SpeakerDetectionTests(unittest.TestCase):
    def test_repeated_speakers_get_stable_ids_in_first_appearance_order(self):
        vectors = [np.array([0., 1., 0.]), np.array([1., 0., 0.]),
                   np.array([.01, .99, 0.]), np.array([.99, .01, 0.])]
        self.assertEqual(cluster_embeddings(vectors), ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"])

    def test_detection_passes_each_assigned_voice_into_the_cached_batch(self):
        selected = next(iter(VOICES))
        with patch("modules.speaker_detection.detect_speakers", return_value=["Speaker 1", "Speaker 2", "Speaker 1"]), \
                patch("modules.voice_batch.generate_voice_batch", return_value=VoiceBatchResult([], {})) as batch:
            result = generate_detected_voices(["one", "two", "three"], Mock(), selected, 1, 0,
                                              "source.wav", [(0, 1), (1, 2), (2, 3)])
        assigned = batch.call_args.kwargs["voice_labels"]
        self.assertEqual(assigned[0], assigned[2])
        self.assertNotEqual(assigned[0], assigned[1])
        self.assertEqual(result.speakers, ["Speaker 1", "Speaker 2", "Speaker 1"])


class SpeakerCheckboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        automatic.AutomaticPreviewTests.setUpClass()

    def setUp(self):
        self.fixture = automatic.AutomaticPreviewTests()
        self.fixture.setUp()
        self.page = self.fixture.page
        self.root = self.fixture.root
        self.backend = self.fixture.backend

    def tearDown(self):
        self.fixture.tearDown()

    def test_checkbox_routes_generation_through_audio_detection(self):
        self.page.chk_auto_detect_speaker.setChecked(True)
        with patch.object(self.page, "_run_task") as task:
            self.page.on_generate_all_voices()
        self.assertIs(task.call_args.args[0], generate_detected_voices)
        self.assertEqual(task.call_args.args[-2], self.page.video_path)
        self.assertEqual(task.call_args.args[-1], [(0, 1), (1, 2)])

    def test_original_audio_export_honors_both_burn_states_without_generated_voice(self):
        self.page._dubbed_audio_path = None
        self.page._line_audio_paths = []
        for burn in (False, True):
            self.page.chk_burn_subtitles.setChecked(burn)
            with patch("ui.subtitle_page.QFileDialog.getSaveFileName", return_value=(str(self.root / f"burn_{burn}.mp4"), "")), \
                    patch.object(self.page, "_run_task") as task:
                self.page.on_export_video()
            fn = task.call_args.args[0]
            self.assertEqual(fn.func, self.backend.export_timeline_video)
            self.assertEqual(fn.keywords["burn_subtitles"], burn)
            self.assertTrue(Path(fn.keywords["srt_path"]).is_file())

    def test_clicking_switch_triggers_detection_and_updates_table_assignments(self):
        self.page.chk_auto_detect_speaker.setChecked(True)
        with patch.object(self.page, "_run_task") as task:
            self.page._on_auto_detect_speaker_clicked(True)
        self.assertEqual(task.call_args.args[0].__name__, "detect_speaker_assignments")
        voices = list(VOICES)
        self.page._on_detect_speakers_done((["Speaker 1", "Speaker 2"], [voices[0], voices[1]]))
        self.assertEqual(self.page.subtitle_lines[0].speaker_id, "Speaker 1")
        self.assertEqual(self.page.subtitle_lines[1].speaker_id, "Speaker 2")
        self.assertEqual(self.page.subtitle_lines[0].voice, voices[0])
        self.assertEqual(self.page.subtitle_lines[1].voice, voices[1])
        self.assertEqual(self.page.subtitle_lines[0].status, "Speaker 1 — ready")


if __name__ == "__main__":
    unittest.main()
