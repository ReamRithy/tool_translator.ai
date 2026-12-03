"""Phrase captions retain the speech text and use aligned word boundaries."""

import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from modules.speech_to_text import SpeechToText, SpeechToTextError
from modules.subtitle_segmentation import TimedWord, phrase_cues
from modules.subtitle_generator import SubtitleGenerator


class SubtitleSegmentationTests(unittest.TestCase):
    def assert_text_retained(self, expected, cues):
        compact = lambda text: re.sub(r"\s+", "", text)
        self.assertEqual(compact("".join(cue[2] for cue in cues)), compact(expected))

    def test_30_second_chinese_block_becomes_separate_short_captions(self):
        text = "兩人當堂金玉當中玉鋼一路通過雲層對中火車就是一段全新的故事" * 2
        words = [TimedWord(i * .5, (i + 1) * .5, char) for i, char in enumerate(text)]
        cues = phrase_cues(text, 0, len(text) * .5, words)
        self.assertGreater(len(cues), 4)
        self.assertTrue(all(0 < end - start <= 6 for start, end, _ in cues))
        boundaries = {w.start for w in words} | {w.end for w in words}
        self.assertTrue(all(start in boundaries and end in boundaries for start, end, _ in cues))
        self.assert_text_retained(text, cues)

    def test_sentence_punctuation_and_actual_silence_split_individual_utterances(self):
        words = [TimedWord(1, 1.4, "Hello"), TimedWord(1.4, 2, " world."),
                 TimedWord(2.1, 2.4, " Next"), TimedWord(2.4, 2.8, " one!"),
                 TimedWord(4, 4.3, " After"), TimedWord(4.3, 4.8, " silence")]
        cues = phrase_cues("Hello world. Next one! After silence", 0, 30, words)
        self.assertEqual(cues, [(1, 2, "Hello world."), (2.1, 2.8, "Next one!"),
                                (4, 4.8, "After silence")])

    def test_khmer_punctuation_and_decimal_numbers_keep_their_text(self):
        words = [TimedWord(0, .5, "តម្លៃ"), TimedWord(.5, 1, " 3.14"), TimedWord(1, 2, " ដុល្លារ។"),
                 TimedWord(2.1, 3, " តើអ្នកយល់ទេ?")]
        cues = phrase_cues("តម្លៃ 3.14 ដុល្លារ។ តើអ្នកយល់ទេ?", 0, 30, words)
        self.assertEqual(len(cues), 2)
        self.assertIn("3.14", cues[0][2])
        self.assert_text_retained("តម្លៃ 3.14 ដុល្លារ។ តើអ្នកយល់ទេ?", cues)

    def test_incomplete_or_missing_alignment_cannot_silently_create_a_30_second_row(self):
        with self.assertRaisesRegex(ValueError, "Word timestamps are missing"):
            phrase_cues("A complete paragraph.", 0, 30, [])
        with self.assertRaisesRegex(ValueError, "complete transcript"):
            phrase_cues("Missing words here.", 0, 30, [TimedWord(0, 1, "Missing")])
        self.assertEqual(phrase_cues("Short caption", 1, 3, []), [(1, 3, "Short caption")])

    def test_bad_timing_is_reported_and_zero_duration_punctuation_is_retained(self):
        for words in ([TimedWord(2, 1, "word")], [TimedWord(float("nan"), 1, "word")],
                      [TimedWord(2, 3, "one"), TimedWord(1, 2, " two")]):
            with self.assertRaises(ValueError):
                phrase_cues(" ".join(w.word for w in words), 0, 30, words)
        cues = phrase_cues("Hello!", 0, 30, [TimedWord(0, 1, "Hello"), TimedWord(1, 1, "!")])
        self.assertEqual(cues, [(0, 1, "Hello!")])


class SpeechEnginePhraseTests(unittest.TestCase):
    def setUp(self):
        self.words = [TimedWord(0, 1, "First"), TimedWord(1, 2, " phrase."),
                      TimedWord(3, 4, " Second"), TimedWord(4, 5, " phrase.")]
        self.text = "First phrase. Second phrase."

    def test_faster_whisper_requests_word_alignment_and_exports_each_phrase(self):
        model = Mock()
        model.transcribe.return_value = (iter([SimpleNamespace(start=0, end=30, text=self.text, words=self.words)]),
                                         SimpleNamespace(language="en"))
        engine = SpeechToText()
        with patch.object(engine, "_load_faster_whisper", return_value=model):
            result = engine._transcribe_faster_whisper("audio.wav", None, None)
        self.assertTrue(model.transcribe.call_args.kwargs["word_timestamps"])
        lines = SubtitleGenerator().from_segments(result.segments)
        self.assertEqual([(line.start, line.end, line.source_text) for line in lines],
                         [(0, 2, "First phrase."), (3, 5, "Second phrase.")])
        self.assertEqual(result.language, "en")

    def test_openai_whisper_fallback_also_returns_each_phrase(self):
        model = Mock()
        model.transcribe.return_value = {"text": self.text, "language": "en", "segments": [
            {"start": 0, "end": 30, "text": self.text,
             "words": [{"start": w.start, "end": w.end, "word": w.word} for w in self.words]}]}
        engine = SpeechToText()
        with patch.object(engine, "_load_openai_whisper", return_value=model):
            result = engine._transcribe_openai_whisper("audio.wav", "en", None)
        self.assertTrue(model.transcribe.call_args.kwargs["word_timestamps"])
        self.assertEqual([(s.start, s.end, s.text) for s in result.segments],
                         [(0, 2, "First phrase."), (3, 5, "Second phrase.")])

    def test_missing_alignment_error_reaches_the_ui_instead_of_long_rows(self):
        model = Mock()
        model.transcribe.return_value = (iter([SimpleNamespace(start=0, end=30, text=self.text, words=[])]), None)
        engine = SpeechToText()
        with patch.object(engine, "_load_faster_whisper", return_value=model), self.assertRaises(SpeechToTextError):
            engine._transcribe_faster_whisper("audio.wav", None, None)
