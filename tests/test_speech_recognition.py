"""Regression coverage for recognition model changes and fragmented source speech."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from modules.speech_to_text import SpeechToText, Segment, DEFAULT_MODEL_SIZE, _configure_cuda_runtime
from modules.subtitle_generator import SubtitleGenerator
from modules.subtitle_segmentation import TimedWord, merge_fragmented_cues


def record(text, start=0, end=2, **quality):
    return SimpleNamespace(text=text, start=start, end=end,
                           words=[TimedWord(start, end, text)], **quality)


def model_for(text):
    model = Mock()
    model.transcribe.side_effect = lambda *a, **kw: (
        iter([record(text)]), SimpleNamespace(language="zh"))
    return model


class RecognitionTests(unittest.TestCase):
    def test_changing_model_replaces_loaded_recognizer_and_changes_output(self):
        tiny = model_for("可不了倉運的飛行速度計劃")
        medium = model_for("可不料蒼蠅的飛行速度極快")
        engine = SpeechToText(model_size="tiny")
        with patch("modules.speech_to_text._HAS_FASTER_WHISPER", True), \
                patch("modules.speech_to_text.WhisperModel", side_effect=[tiny, medium]) as load:
            self.assertIn("倉運", engine.transcribe("audio.wav", "zh").text)
            engine.model_size = "medium"
            self.assertIn("蒼蠅", engine.transcribe("audio.wav", "zh").text)
            engine.transcribe("audio.wav", "zh")
        self.assertEqual([call.args[0] for call in load.call_args_list], ["tiny", "medium"])
        self.assertEqual(medium.transcribe.call_count, 2)
        self.assertEqual(medium.transcribe.call_args.kwargs["language"], "zh")

    def test_backend_or_device_change_does_not_reuse_an_incompatible_model(self):
        engine = SpeechToText()
        with patch("modules.speech_to_text.WhisperModel") as faster, \
                patch("modules.speech_to_text.openai_whisper", create=True) as openai, \
                patch("modules.speech_to_text._configure_cuda_runtime"):
            cpu = engine._load_faster_whisper()
            self.assertIs(engine._load_faster_whisper(), cpu)
            engine._load_openai_whisper()
            self.assertEqual(openai.load_model.call_count, 1)
            engine.device = "cuda"
            engine._load_faster_whisper()
            self.assertEqual(faster.call_count, 2)
            self.assertEqual(faster.call_args.kwargs["device"], "cuda")

    def test_large_cuda_uses_low_memory_compute_and_cpu_remains_the_default(self):
        with patch("modules.speech_to_text.WhisperModel") as load, \
                patch("modules.speech_to_text._configure_cuda_runtime") as runtime:
            SpeechToText("large-v3")._load_faster_whisper()
            self.assertEqual(load.call_args.kwargs, {"device": "cpu", "compute_type": "int8"})
            runtime.assert_not_called()
            SpeechToText("large-v3", device="cuda")._load_faster_whisper()
            self.assertEqual(load.call_args.kwargs, {"device": "cuda", "compute_type": "int8_float16"})
            runtime.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows CUDA DLL discovery")
    def test_cuda_runtime_is_added_once_and_existing_path_is_preserved(self):
        with patch.dict(os.environ, {"PATH": "existing"}), \
                patch("modules.speech_to_text.Path.is_file", return_value=True), \
                patch("modules.speech_to_text.os.add_dll_directory") as add, \
                patch("modules.speech_to_text._CUDA_DLL_HANDLES", []):
            _configure_cuda_runtime()
            _configure_cuda_runtime()
            self.assertEqual(os.environ["PATH"].split(os.pathsep)[-1], "existing")
            self.assertIn("seed_cuda_runtime", os.environ["PATH"])
            add.assert_called_once()

    def test_default_and_invalid_model_use_medium(self):
        self.assertEqual(DEFAULT_MODEL_SIZE, "medium")
        self.assertEqual(SpeechToText().model_size, "medium")
        self.assertEqual(SpeechToText("unknown").model_size, "medium")

    def test_both_backends_keep_confidence_markers_after_joining_fragments(self):
        records = [record("可不料", 28, 28.5, avg_logprob=-1.3),
                   record("蒼蠅的飛行速度極快", 28.5, 30, compression_ratio=2.8)]
        faster = Mock()
        faster.transcribe.return_value = (iter(records), SimpleNamespace(language="zh"))
        openai = Mock()
        openai.transcribe.return_value = {"language": "zh", "segments": [
            {**vars(r), "words": [vars(w) for w in r.words]} for r in records]}
        engine = SpeechToText()
        with patch.object(engine, "_load_faster_whisper", return_value=faster), \
                patch.object(engine, "_load_openai_whisper", return_value=openai):
            results = [engine._transcribe_faster_whisper("audio.wav", "zh", None),
                       engine._transcribe_openai_whisper("audio.wav", "zh", None)]
        for result in results:
            self.assertEqual(len(result.segments), 1)
            segment = result.segments[0]
            self.assertEqual((segment.start, segment.end, segment.text),
                             (28, 30, "可不料蒼蠅的飛行速度極快"))
            line = SubtitleGenerator().from_segments(result.segments)[0]
            self.assertEqual(line.review_status, "asr_uncertain")
            self.assertIn("logprob", line.review_note)
            self.assertIn("repetition", line.review_note)

    def test_fragment_merging_preserves_sentences_pauses_and_word_spaces(self):
        cues = [(0, .5, "Hello"), (.5, 1.2, "world."),
                (1.3, 1.8, "Next"), (1.8, 2.4, "sentence!"),
                (4, 4.6, "After"), (4.6, 5.3, "silence")]
        self.assertEqual(merge_fragmented_cues(cues),
                         [(0, 1.2, "Hello world."), (1.3, 2.4, "Next sentence!"),
                          (4, 5.3, "After silence")])
        long = [(i * .5, (i + 1) * .5, "中" * 6) for i in range(20)]
        merged = merge_fragmented_cues(long)
        self.assertEqual("".join(c[2] for c in merged), "中" * 120)
        self.assertTrue(all(end - start <= 6 and len(text) <= 42 for start, end, text in merged))


class GapRescueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "audio.wav"
        self.path.touch()
        self.audio = np.zeros(10 * 16000, dtype=np.float32)
        self.decode = self.enterContext(patch("faster_whisper.audio.decode_audio", return_value=self.audio))
        self.vad = self.enterContext(patch("faster_whisper.vad.get_speech_timestamps",
                                         side_effect=lambda audio, _: [{"start": 0, "end": len(audio)}]))
        self.engine = SpeechToText()
        self.model = Mock()
        self.existing = [Segment(0, 2, "Before."), Segment(8, 10, "After.")]

    def rescue(self, *records):
        self.model.transcribe.return_value = (iter(records), None)
        return self.engine._rescue_missed_gaps(self.model, self.path, self.existing, "zh", None)

    def test_recovers_missing_line_with_absolute_word_times_and_detected_language(self):
        self.model.transcribe.side_effect = [
            (iter([record("Before.", 0, 2), record("After.", 8, 10)]), SimpleNamespace(language="zh")),
            (iter([record("可就当她准备放回包里时", 0.2, 5.8, avg_logprob=-0.4)]), None),
        ]
        progress = Mock()
        with patch.object(self.engine, "_load_faster_whisper", return_value=self.model):
            result = self.engine._transcribe_faster_whisper(str(self.path), None, progress)
        self.assertEqual([(s.start, s.end) for s in result.segments], [(0, 2), (2.2, 7.8), (8, 10)])
        self.assertEqual(result.text, "Before. 可就当她准备放回包里时 After.")
        self.assertEqual(result.language, "zh")
        self.assertTrue(all(a.end <= b.start for a, b in zip(result.segments, result.segments[1:])))
        options = self.model.transcribe.call_args.kwargs
        self.assertEqual(options["language"], "zh")
        self.assertFalse(options["vad_filter"])
        self.assertTrue(options["word_timestamps"])
        self.assertTrue(any("Recovering missed speech" in c.args[0] for c in progress.call_args_list))

    def test_silence_and_brief_vad_noise_do_not_trigger_decoding(self):
        for chunks in ([], [{"start": 0, "end": 8000}]):
            with self.subTest(chunks=chunks):
                self.vad.side_effect = None
                self.vad.return_value = chunks
                self.assertEqual(self.rescue(), [])
                self.model.transcribe.assert_not_called()

    def test_rejects_low_confidence_nonfinite_silence_and_repetition(self):
        for quality in ({"avg_logprob": -1.01}, {"avg_logprob": float("nan")},
                        {"avg_logprob": float("inf")}, {},
                        {"avg_logprob": -0.6, "no_speech_prob": 0.8},
                        {"avg_logprob": -0.2, "compression_ratio": 2.8}):
            with self.subTest(quality=quality):
                self.assertEqual(self.rescue(record("Noise", 0, 2, **quality)), [])

    def test_accepts_confidence_boundary_and_preserves_uncertainty_marker(self):
        rescued = self.rescue(record("Actual speech", 0, 2, avg_logprob=-1.0, no_speech_prob=0.65))
        self.assertEqual(len(rescued), 1)
        self.assertTrue(rescued[0].low_confidence)
        self.assertIn("non-speech", rescued[0].confidence_note)

    def test_clips_to_gap_and_drops_words_already_decoded_without_duplicate_cues(self):
        first = record("First.", -0.5, 3, avg_logprob=-0.3)
        duplicate = record("First.", 0, 3, avg_logprob=-0.3)
        overlap = record("First.Next.", 0, 7, avg_logprob=-0.3)
        overlap.words = [TimedWord(0, 3, "First."), TimedWord(3, 7, "Next.")]
        rescued = self.rescue(first, duplicate, overlap)
        self.assertEqual([(s.start, s.end, s.text) for s in rescued],
                         [(2, 5, "First."), (5, 8, "Next.")])
        self.assertTrue(all(a.end <= b.start for a, b in zip(rescued, rescued[1:])))

    def test_malformed_alignment_is_skipped(self):
        invalid_word = record("Bad", 0, 2, avg_logprob=-0.3)
        invalid_word.words = [TimedWord(float("nan"), 2, "Bad")]
        self.assertEqual(self.rescue(invalid_word, record("Bad", float("nan"), 2, avg_logprob=-0.3)), [])

    def test_incomplete_word_alignment_cannot_silently_drop_speech(self):
        incomplete = record("Missing words", 0, 2, avg_logprob=-0.3)
        incomplete.words = [TimedWord(0, 2, "Missing")]
        self.assertEqual(self.rescue(incomplete), [])

    def test_zero_duration_final_punctuation_is_retained(self):
        punctuated = record("Hello!", 0, 2, avg_logprob=-0.3)
        punctuated.words = [TimedWord(0, 2, "Hello"), TimedWord(2, 2, "!")]
        rescued = self.rescue(punctuated)
        self.assertEqual([(s.start, s.end, s.text) for s in rescued], [(2, 4, "Hello!")])

    def test_zero_duration_boundary_hallucination_is_omitted_and_marked_for_review(self):
        hallucinated = record("Actual speech invented words", 0, 2, avg_logprob=-0.3)
        hallucinated.words = [TimedWord(0, 2, "Actual speech"), TimedWord(2, 2, " invented words")]
        rescued = self.rescue(hallucinated)
        self.assertEqual([(s.start, s.end, s.text) for s in rescued], [(2, 4, "Actual speech")])
        self.assertTrue(rescued[0].low_confidence)
        self.assertIn("gap boundary", rescued[0].confidence_note)

    def test_leading_and_trailing_gaps_use_their_real_offsets(self):
        self.existing = [Segment(2, 8, "Middle.")]
        self.model.transcribe.side_effect = [
            (iter([record("Beginning.", 0, 1.5, avg_logprob=-0.4)]), None),
            (iter([record("Ending.", 0.2, 1.8, avg_logprob=-0.4)]), None),
        ]
        rescued = self.engine._rescue_missed_gaps(self.model, self.path, self.existing, "en", None)
        self.assertEqual([(s.start, s.end) for s in rescued], [(0, 1.5), (8.2, 9.8)])

    def test_short_gaps_and_covered_audio_do_not_trigger_decoding(self):
        self.existing = [Segment(0, 4, "Before."), Segment(5.5, 10, "After.")]
        self.assertEqual(self.rescue(), [])
        self.vad.assert_not_called()
        self.model.transcribe.assert_not_called()

    def test_long_unrecognized_audio_is_rescued_in_windows_below_30_seconds(self):
        self.decode.return_value = np.zeros(60 * 16000, dtype=np.float32)
        self.vad.side_effect = None
        self.vad.return_value = [{"start": 0, "end": 24 * 16000},
                                 {"start": 24 * 16000, "end": 48 * 16000},
                                 {"start": 48 * 16000, "end": 60 * 16000}]
        self.model.transcribe.side_effect = lambda *a, **k: (
            iter([record("Speech.", 0, 2, avg_logprob=-0.4)]), None)
        rescued = self.engine._rescue_missed_gaps(self.model, self.path, [], "en", None)
        self.assertEqual([s.start for s in rescued], [0, 24, 48])
        self.assertTrue(all(len(c.args[0]) <= 24 * 16000 for c in self.model.transcribe.call_args_list))
        self.assertEqual(self.vad.call_args.args[1].max_speech_duration_s, 24)

    def test_missing_mock_paths_and_decode_failures_preserve_primary_results(self):
        self.assertEqual(self.engine._rescue_missed_gaps(self.model, "missing.wav", [], None, None), [])
        self.decode.assert_not_called()
        self.decode.side_effect = RuntimeError("Cannot decode")
        self.assertEqual(self.rescue(), [])
        self.model.transcribe.assert_not_called()


class RecognitionSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_and_editor_share_persisted_model_and_source_language(self):
        from ui.settings_page import SettingsPage
        from ui.subtitle_page import SubtitlePage
        saved = {"stt_model": "large-v3", "stt_language": "zh"}
        database = Mock()
        database.get_setting.side_effect = lambda key, default="": saved.get(key, default)
        database.get_voice_profiles.return_value = []
        database.save_setting.side_effect = lambda key, value: saved.update({key: value})
        with patch("ui.subtitle_page.db", database), patch("ui.settings_page.db", database), \
                patch("ui.subtitle_page.SpeechToText") as recognizer, \
                patch("ui.subtitle_page.Translator"), patch("ui.subtitle_page.TextToSpeech"), \
                patch("ui.subtitle_page.VideoProcessor"), patch("modules.database_manager.db", database):
            page = SubtitlePage()
            settings = SettingsPage()
            self.assertEqual(page.model_combo.currentText(), "large-v3")
            self.assertEqual(page.source_language_combo.currentData(), "zh")
            settings.stt_combo.setCurrentText("medium")
            settings.stt_language_combo.setCurrentIndex(settings.stt_language_combo.findData("en"))
            self.assertEqual(page.model_combo.currentText(), "medium")
            self.assertEqual(page.source_language_combo.currentData(), "en")
            page.video_path = "video.mp4"
            with patch.object(page, "_run_task") as run:
                page.on_transcribe()
            self.assertEqual(recognizer.return_value.model_size, "medium")
            self.assertEqual(run.call_args.kwargs["extra_kwargs"], {"language": "en"})
            self.assertEqual(recognizer.return_value.device, "cpu")
            self.assertEqual(saved["stt_model"], "medium")
            self.assertEqual(saved["stt_language"], "en")
            menus = {a.text(): a.menu() for a in page.editor_menu.actions() if a.menu()}
            models = {a.text(): a for a in menus["Transcription model"].actions()}
            self.assertTrue(models["medium"].isChecked())
            models["large-v3"].trigger()
            self.assertEqual(saved["stt_model"], "large-v3")
            self.assertFalse(models["medium"].isChecked())
            self.assertEqual(settings.stt_device_combo.currentData(), "cpu")
            settings.stt_device_combo.setCurrentIndex(settings.stt_device_combo.findData("cuda"))
            self.assertEqual(saved["stt_device"], "cuda")
            # The setting is picked up on the next job, without changing an
            # engine that may still be transcribing in the background.
            self.assertEqual(recognizer.return_value.device, "cpu")
            with patch.object(page, "_run_task"):
                page.on_transcribe()
            self.assertEqual(recognizer.return_value.device, "cuda")
            saved["stt_device"] = "invalid"
            with patch.object(page, "_run_task"):
                page.on_transcribe()
            self.assertEqual(recognizer.return_value.device, "cpu")
            for widget in (settings, page):
                widget.close()
                widget.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
