"""Script preservation and punctuation-led delivery, without online requests."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication

from modules.khmer_text_normalizer import normalize_for_kiri, normalize_for_tts, normalize_proper_nouns
from modules.speech_pacing import split_sentences, story_cues
from modules.text_to_speech import TextToSpeech, TextToSpeechError
from ui.voice_page import VoicePage


class SpeechTextTests(unittest.TestCase):
    def test_valid_khmer_words_and_country_mentions_keep_their_meaning(self):
        text = "អ្នកស្រីញ៉ាំស្ពៃនៅទីនោះហ្នឹង។ ក្នុងកម្ពុជា គាត់រៀនភាសាថៃ។ ប្រទេសរុស្ស៊ី។"
        for normalize in (normalize_proper_nouns, normalize_for_tts, normalize_for_kiri):
            with self.subTest(normalizer=normalize.__name__):
                self.assertEqual(normalize(text), text)

    def test_sentence_and_dialogue_punctuation_survives_both_engines(self):
        text = '«ទៅណា?» គាត់សួរ។ «ឈប់!» នាងស្រែក… ហើយបន្ត, យឺតៗ។'
        for normalize in (normalize_for_tts, normalize_for_kiri):
            self.assertEqual(normalize(text), text)

    def test_decimals_and_currency_keep_digits_and_sentence_final_period(self):
        for normalize in (normalize_for_tts, normalize_for_kiri):
            self.assertEqual(normalize("$12.05."), "ដប់ពីរចុចសូន្យ ប្រាំដុល្លារ.")
            self.assertEqual(normalize("១២.០៥?"), "ដប់ពីរចុចសូន្យ ប្រាំ?")

    def test_numbered_codes_are_not_misread_or_stripped_for_kiri(self):
        self.assertEqual(normalize_for_tts("MiG-29"), "មីហ្គ ម្ភៃប្រាំបួន")
        self.assertEqual(normalize_for_kiri("F-16"), "F-16")

    def test_kiri_units_do_not_replace_letters_inside_words(self):
        self.assertEqual(normalize_for_kiri("2kg 3km bookmark"), "ពីរ គីឡូក្រាម បី គីឡូម៉ែត្រ bookmark")

    def test_sentences_keep_decimals_ellipses_quotes_and_unspaced_khmer(self):
        text = 'តម្លៃ 3.14។«ទៅណា?!» រង់ចាំ...\nតោះ！'
        self.assertEqual(split_sentences(text), ['តម្លៃ 3.14។', '«ទៅណា?!»', 'រង់ចាំ...', 'តោះ！'])

    def test_story_changes_delivery_without_rewriting_dialogue(self):
        cues = story_cues('មួយថ្ងៃ។ «ទៅណា?» «ឈប់!» រង់ចាំ… ||| ចប់។')
        speech = [cue for cue in cues if cue.text]
        self.assertEqual([cue.text for cue in speech], ['មួយថ្ងៃ។', '«ទៅណា?»', '«ឈប់!»', 'រង់ចាំ…', 'ចប់។'])
        narration, question, exclamation, suspense, _ = speech
        self.assertGreater(question.pitch_semitones, narration.pitch_semitones)
        self.assertGreater(exclamation.speed_factor, question.speed_factor)
        self.assertLess(suspense.speed_factor, narration.speed_factor)
        self.assertEqual([cue.pause_ms for cue in cues if cue.pause_ms][-1], 700)

    def test_paragraph_and_custom_pause_are_distinct(self):
        self.assertEqual([cue.pause_ms for cue in story_cues("ដើម។\nបន្ត។ ||| ចប់។", 900) if cue.pause_ms], [360, 900])

    def test_story_does_not_double_native_sentence_pauses(self):
        self.assertFalse(any(cue.pause_ms for cue in story_cues("ដើម។ ទៅណា? ឈប់! រង់ចាំ…")))

    def test_invalid_story_inputs_never_call_an_engine(self):
        tts = TextToSpeech(engine="edge-tts")
        with patch.object(tts, "generate") as generate:
            for options in ({"text": "||| …"}, {"text": "សួស្តី", "speed": float("nan")},
                            {"text": "សួស្តី", "pitch_semitones": 13}):
                with self.subTest(options=options), self.assertRaises(TextToSpeechError):
                    tts.generate_with_pacing(pacing_mode="story", **options)
        generate.assert_not_called()


class StoryVoicePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.database = Mock()
        self.database.get_voice_profiles.return_value = []
        self.database.get_setting.return_value = ""
        self.database.get_voice_profile.return_value = {"name": "Test voice"}
        self.db_patch = patch("ui.voice_page.db", self.database)
        self.db_patch.start()
        self.page = VoicePage()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.db_patch.stop()

    def test_story_is_default_and_pause_controls_follow_mode(self):
        self.assertEqual(self.page._pacing_mode_key(), "story")
        self.assertFalse(self.page.spin_pause_ms.isHidden())
        self.assertTrue(self.page.spin_hook_sentences.isHidden())
        self.page.pacing_combo.setCurrentIndex(self.page.pacing_combo.findData("normal"))
        self.assertTrue(self.page.spin_pause_ms.isHidden())

    def test_generation_passes_selected_story_mode_to_worker(self):
        self.page.text_input.setPlainText("អ្នកទៅណា?")
        with patch("ui.voice_page.Worker") as worker:
            self.page.on_generate()
        self.assertEqual(worker.call_args.kwargs["pacing_mode"], "story")
        self.assertEqual(worker.call_args.args[0], self.page.tts.generate_with_pacing)

    def test_clone_wrapper_forwards_story_options(self):
        with patch("ui.voice_page.voice_clone_engine.generate") as generate:
            self.page._clone_generate_wrapper({"name": "Test voice"}, "សួស្តី", 1, 0,
                                              pacing_options={"pacing_mode": "story", "dramatic_pause_ms": 900})
        self.assertEqual(generate.call_args.kwargs["pacing_mode"], "story")
        self.assertEqual(generate.call_args.kwargs["dramatic_pause_ms"], 900)


if __name__ == "__main__":
    unittest.main()
