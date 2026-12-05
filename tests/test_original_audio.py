"""Original-sound selection must bypass translation/TTS and reach video mixing."""

import json
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt

from modules.original_audio import is_sound_cue, validated_ranges
from modules.subtitle_generator import SubtitleLine, SubtitleGenerator
from modules.speech_to_text import Segment
from modules.gemini_handoff import GeminiHandoff, GeminiHandoffError
from modules.speaker_detection import generate_detected_voices
from modules.voice_batch import VoiceBatchResult
from modules.voice_catalog import VOICES
import test_automatic_preview as automatic


class SoundCueTests(unittest.TestCase):
    def test_only_explicit_sound_annotations_are_automatically_selected(self):
        for text in ("[screaming]", "(laughter)", "[打斗声]", "【尖叫】", "[ស្រែក]", "[grunting] [punches]"):
            self.assertTrue(is_sound_cue(text), text)
        for text in ("Ah! Help me!", "[Don't go]", "[screaming] Run away!", "Fight for your family", "", "(你好)"):
            self.assertFalse(is_sound_cue(text), text)
        lines = SubtitleGenerator().from_segments([Segment(0, 1, "[screaming]"), Segment(1, 2, "Help!")])
        self.assertEqual([line.keep_original_audio for line in lines], [True, False])

    def test_ranges_merge_overlap_and_reject_invalid_times(self):
        self.assertEqual(validated_ranges([(2, 3), (0, 1), (.5, 2)]), [(0, 3)])
        for ranges in ([(-1, 1)], [(1, 1)], [(0, float("inf"))]):
            with self.assertRaises(ValueError):
                validated_ranges(ranges)

    def test_gemini_retains_row_ids_but_never_translates_original_sounds(self):
        lines = [SubtitleLine(7, 0, 1, "[screaming]", keep_original_audio=True),
                 SubtitleLine(42, 1, 2, "你好")]
        handoff = GeminiHandoff.from_lines(lines)
        payload = json.loads(handoff.prompt().split("SUBTITLE DATA:\n", 1)[1])
        self.assertEqual(payload["rows"][0]["source_text"], "")
        self.assertTrue(payload["rows"][0]["keep_original_audio"])
        body = {"request_id": handoff.request_id, "translations": [
            {"id": row.id, "start_ms": row.start_ms, "end_ms": row.end_ms,
             "khmer_text": "" if row.keep_original_audio else "សួស្តី"} for row in handoff.rows]}
        self.assertEqual(handoff.translations_from_clipboard(json.dumps(body)), ["", "សួស្តី"])
        body["translations"][0]["khmer_text"] = "ស្រែក"
        with self.assertRaises(GeminiHandoffError):
            handoff.translations_from_clipboard(json.dumps(body))
        lines[0].keep_original_audio = False
        self.assertFalse(handoff.matches(lines))

    def test_speaker_detection_ignores_rows_without_generated_speech(self):
        with patch("modules.speaker_detection.detect_speakers", return_value=["Speaker 1"]) as detect, \
                patch("modules.voice_batch.generate_voice_batch", return_value=VoiceBatchResult([], {})):
            result = generate_detected_voices(["", "សួស្តី"], None, next(iter(VOICES)), 1, 0,
                                             "source.wav", [(0, 1), (1, 2)])
        self.assertEqual(detect.call_args.args[1], [(1, 2)])
        self.assertEqual(result.speakers, ["", "Speaker 1"])


class OriginalAudioUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        automatic.AutomaticPreviewTests.setUpClass()

    def setUp(self):
        self.fixture = automatic.AutomaticPreviewTests()
        self.fixture.setUp()
        self.page = self.fixture.page
        self.page.subtitle_lines[1].keep_original_audio = True
        self.page._refresh_subtitle_table()

    def tearDown(self):
        self.fixture.tearDown()

    def test_source_checkbox_invalidates_old_audio_and_can_be_unchecked(self):
        self.page._line_audio_paths = self.fixture.clips.copy()
        self.page._dubbed_audio_path = "old.wav"
        self.page.subtitle_table.item(0, 2).setCheckState(Qt.CheckState.Checked)
        self.assertTrue(self.page.subtitle_lines[0].keep_original_audio)
        self.assertIsNone(self.page._line_audio_paths[0])
        self.assertIsNone(self.page._dubbed_audio_path)
        self.assertFalse(self.page.subtitle_table.cellWidget(0, 7).isEnabled())
        self.page.subtitle_table.item(0, 2).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(self.page.subtitle_lines[0].keep_original_audio)
        self.assertTrue(self.page.subtitle_table.cellWidget(0, 7).isEnabled())

    def test_translation_and_tts_receive_only_dialogue_text(self):
        with patch.object(self.page, "_run_task") as task:
            self.page.on_translate_all()
        self.assertEqual(task.call_args.args[1], ["one", ""])
        with patch.object(self.page, "_run_task") as task:
            self.page.on_generate_all_voices()
        self.assertEqual(task.call_args.args[1], ["one", ""])
        with patch.object(self.page, "_run_task") as task:
            self.page._generate_single_line(1)
        task.assert_not_called()

    def test_original_rows_do_not_block_merge_and_ranges_reach_preview(self):
        self.page._line_audio_paths = [self.fixture.clips[0], None]
        with patch.object(self.page, "_run_task") as task:
            self.page.on_merge_audio()
        self.assertEqual(task.call_args.args[1], [(0, 1, self.fixture.clips[0])])
        self.assertEqual(self.page._background_mix_kwargs()["dialogue_intervals"], [(0, 1)])
        self.assertEqual(self.page._background_mix_kwargs()["original_audio_ranges"], [(1, 2)])
        self.page._dubbed_audio_path = self.fixture.clips[0]
        with patch.object(self.page, "_run_task") as task:
            self.page._start_video_preview()
        self.assertEqual(task.call_args.kwargs["extra_kwargs"]["original_audio_ranges"], [(1, 2)])
        self.page.chk_preserve_background.setChecked(False)
        self.assertEqual(self.page._background_mix_kwargs(), {"original_audio_ranges": [(1, 2)]})
        self.assertFalse(self.page.chk_preserve_original_gaps.isEnabled())

    def test_sound_srt_import_selects_original_and_export_retains_source_caption(self):
        path = str(self.fixture.root / "sounds.srt")
        line = SubtitleLine(8, 0, 1, "[laughter]", "old translation", keep_original_audio=True)
        self.page.subgen.export_srt([line], path)
        parsed = self.page.subgen.parse_srt(path)
        self.assertEqual(parsed[0].source_text, "[laughter]")
        self.assertTrue(parsed[0].keep_original_audio)


if __name__ == "__main__":
    unittest.main()
