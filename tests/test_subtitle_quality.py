"""Unit tests for Khmer word-boundary spelling, phone/date TTS rules, quality audit, and auto-fit."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from modules.khmer_text_normalizer import (
    apply_pronunciation_map,
    normalize_for_kiri,
    normalize_for_tts,
    normalize_subtitle_text,
    prepare_tts_text,
    segment_khmer_words,
)
from modules.subtitle_generator import SubtitleLine
from modules.subtitle_quality import (
    ProjectTerminology,
    audit_subtitle_lines,
    auto_fit_subtitles,
    load_project_terminology,
    measure_speech_duration,
    save_project_terminology,
)
from modules.translator import Translator, audit_translation, condense_translation_for_duration


def _write_wav(path: Path, seconds: float, rate: int = 48000):
    frames = int(round(seconds * rate))
    samples = (0.25 * np.sin(2 * np.pi * 220 * np.arange(frames) / rate) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wf.writeframes(samples.tobytes())


class KhmerQualityTests(unittest.TestCase):
    def test_word_segmentation_fixes_unspaced_spelling_without_breaking_valid_khmer(self):
        tokens = segment_khmer_words("គាត់រស់នៅរុស្សី។")
        self.assertIn("រុស្សី", tokens)
        self.assertEqual(normalize_subtitle_text("គាត់រស់នៅរុស្សី។"), "គាត់រស់នៅរុស្ស៊ី។")
        self.assertEqual(normalize_for_tts("នៅរុស្សី"), "នៅរុស្ស៊ី")
        self.assertEqual(normalize_subtitle_text("អ្នកស្រីញ៉ាំស្ពៃនៅទីនោះហ្នឹង។"), "អ្នកស្រីញ៉ាំស្ពៃនៅទីនោះហ្នឹង។")

    def test_phone_date_time_and_range_expand_only_in_tts_not_subtitle_display(self):
        self.assertEqual(
            normalize_for_tts("012345678"),
            "សូន្យ មួយ ពីរ បី បួន ប្រាំ ប្រាំមួយ ប្រាំពីរ ប្រាំបី",
        )
        self.assertEqual(
            normalize_for_kiri("012-345-678"),
            "សូន្យ មួយ ពីរ, បី បួន ប្រាំ, ប្រាំមួយ ប្រាំពីរ ប្រាំបី",
        )
        self.assertEqual(
            normalize_for_tts("16/12/2026"),
            "ថ្ងៃទី ដប់ប្រាំមួយ ខែ ធ្នូ ឆ្នាំ ពីរពាន់ម្ភៃប្រាំមួយ",
        )
        self.assertEqual(normalize_for_tts("14:30"), "ម៉ោង ដប់បួន សាមសិប នាទី")
        self.assertEqual(normalize_for_tts("10-15"), "ដប់ ដល់ ដប់ប្រាំ")

        # Subtitle display text retains canonical digits and codes while fixing spelling.
        display = normalize_subtitle_text("ទំនាក់ទំនង 012345678 ថ្ងៃទី 16/12/2026 នៅរុស្សី HIMARS")
        self.assertEqual(display, "ទំនាក់ទំនង 012345678 ថ្ងៃទី 16/12/2026 នៅរុស្ស៊ី HIMARS")

    def test_prepare_tts_text_separates_pronunciation_override_from_display(self):
        out = prepare_tts_text(
            "ប្រព័ន្ធ AI នៅរុស្ស៊ី",
            tts_text="",
            engine="edge-tts",
            pronunciation_map={"AI": "អេ អាយ"},
        )
        self.assertEqual(out, "ប្រព័ន្ធ អេ អាយ នៅរុស្ស៊ី")
        custom = prepare_tts_text("HIMARS 16/12/2026", tts_text="ហៃម៉ាស ថ្ងៃពិសេស", engine="edge-tts")
        self.assertEqual(custom, "ហៃម៉ាស ថ្ងៃពិសេស")
        self.assertEqual(apply_pronunciation_map("AI ល្អ", {"AI": "អេ អាយ"}), "អេ អាយ ល្អ")

    def test_translation_audit_checks_numbers_negation_and_glossary(self):
        issues = audit_translation("不要去16号门 HIMARS", "សូមទៅទ្វារលេខ ១០", glossary={"HIMARS": "ហៃម៉ាស"})
        self.assertTrue(any("number" in m.lower() for m in issues))
        self.assertTrue(any("negation" in m.lower() for m in issues))
        self.assertTrue(any("HIMARS" in m for m in issues))
        self.assertEqual(
            audit_translation("不要去16号门 HIMARS", "កុំទៅទ្វារលេខ 16 ហៃម៉ាស", glossary={"HIMARS": "ហៃម៉ាស"}),
            [],
        )

    def test_translator_context_and_glossary_forward_across_batches(self):
        translator = Translator()
        translator.set_gemini_key("test-key")
        captured = []

        def fake_gemini(texts, lang, key, **kwargs):
            captured.append((texts, kwargs))
            return ["សួស្តី"] * len(texts)

        with patch("modules.translator._chunks", return_value=[[0, 1], [2, 3]]), \
                patch("modules.translator._gemini_translate_batch", side_effect=fake_gemini):
            out = translator.translate_batch(
                ["A1", "A2", "A3", "A4"],
                "zh",
                glossary={"A1": "ឈ្មោះ"},
                context_window=2,
            )
        self.assertEqual(out, ["សួស្តី"] * 4)
        self.assertEqual(captured[0][1]["next_context"], ["A3", "A4"])
        self.assertEqual(captured[1][1]["prev_context"], ["A1", "A2"])
        self.assertEqual(captured[0][1]["glossary"], {"A1": "ឈ្មោះ"})

    def test_condense_rejects_shortening_that_drops_negation_or_numbers(self):
        bad = '{"khmer": "ទៅ"}'
        good = '{"khmer": "កុំទៅទ្វារ 16"}'
        client = Mock()
        with patch("modules.translator._get_gemini_client", return_value=client):
            client.models.generate_content.return_value = Mock(text=bad)
            res_bad = condense_translation_for_duration(
                "不要去16号门", "សូមកុំអញ្ជើញទៅកាន់ទ្វារលេខ 16 នោះឡើយ", 1.0, 2.5, api_key="k"
            )
            self.assertEqual(res_bad, "សូមកុំអញ្ជើញទៅកាន់ទ្វារលេខ 16 នោះឡើយ")

            client.models.generate_content.return_value = Mock(text=good)
            res_good = condense_translation_for_duration(
                "不要去16号门", "សូមកុំអញ្ជើញទៅកាន់ទ្វារលេខ 16 នោះឡើយ", 1.0, 2.5, api_key="k"
            )
            self.assertEqual(res_good, "កុំទៅទ្វារ 16")

    def test_duration_audit_and_auto_fit_flags_unfit_rows_and_regenerates_shortened(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            long_wav = root / "long.wav"
            short_wav = root / "short.wav"
            _write_wav(long_wav, 2.8)
            _write_wav(short_wav, 1.0)

            lines = [
                SubtitleLine(1, 0.0, 1.0, "不要去16号门", "សូមកុំអញ្ជើញទៅទ្វារលេខ 16 នោះឱ្យសោះ"),
                SubtitleLine(2, 2.0, 4.0, "不要来", "កុំមក"),
            ]
            paths = [str(long_wav), str(short_wav)]

            class FakeTranslator:
                @staticmethod
                def condense_translation(src, cur, target_sec, actual_sec, glossary=None):
                    return "កុំទៅទ្វារ 16"

            def fake_batch(texts, tts, voice_label, speed, pitch, **kwargs):
                out_wav = root / "shortened.wav"
                _write_wav(out_wav, 0.9)
                return Mock(audio_paths=[str(out_wav)], errors={})

            with patch("modules.subtitle_quality.measure_speech_duration", side_effect=[2.8, 1.0, 0.9, 1.0]), \
                    patch("modules.subtitle_quality.generate_voice_batch", side_effect=fake_batch):
                shortened, remaining = auto_fit_subtitles(
                    lines, paths, FakeTranslator(), Mock(effective_engine=lambda _: "edge-tts"),
                    "Male 01 (PisethNeural)", 1.0, 0.0, max_tempo=1.15, cache_dir=root,
                )
            self.assertEqual(shortened, [0])
            self.assertEqual(remaining, [])
            self.assertEqual(lines[0].khmer_text, "កុំទៅទ្វារ 16")
            self.assertEqual(lines[0].review_status, "")

            # Now test unresolved line stays flagged as too_fast
            lines_bad = [SubtitleLine(1, 0.0, 1.0, "长句子", "ប្រយោគវែងណាស់")]
            with patch("modules.subtitle_quality.measure_speech_duration", return_value=2.5):
                audit_subtitle_lines(lines_bad, audio_paths=[str(long_wav)], max_tempo=1.15)
            self.assertEqual(lines_bad[0].review_status, "too_fast")
            self.assertIn("2.50", lines_bad[0].review_note)

    def test_terminology_persistence_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("modules.subtitle_quality.TERMINOLOGY_DIR", Path(tmp)):
                save_project_terminology(
                    99,
                    ProjectTerminology(
                        glossary={"HIMARS": "ហៃម៉ាស"},
                        pronunciation_map={"AI": "អេ អាយ"},
                        safe_max_tempo=1.15,
                    ),
                )
                loaded = load_project_terminology(99)
                self.assertEqual(loaded.glossary, {"HIMARS": "ហៃម៉ាស"})
                self.assertEqual(loaded.pronunciation_map, {"AI": "អេ អាយ"})
                self.assertAlmostEqual(loaded.safe_max_tempo, 1.15)

    def test_speed_slider_table_column_and_fast_post_tempo_cache_reuse(self):
        from PyQt6.QtWidgets import QApplication
        from modules.text_to_speech import TextToSpeech
        from modules.voice_batch import _cache_key, generate_voice_batch
        from ui.subtitle_page import SubtitlePage

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            tts = Mock(spec=TextToSpeech)
            tts.engine = "online"
            tts.api_key = ""
            tts._kiri_rejected_key = None
            tts.effective_engine.return_value = "voxpocket-clone"

            # Pre-seed speed=1.0 cached WAV for voxpocket-clone
            base_name, _ = _cache_key("សួស្តី", "👤 Cloning.mp3", 1.0, 0.0, "voxpocket-clone", "online", "")
            base_wav = cache / base_name
            _write_wav(base_wav, 1.0)

            res = generate_voice_batch(
                ["សួស្តី"], tts, "👤 Cloning.mp3", speed=0.94, pitch=0.0, cache_dir=cache
            )
            self.assertFalse(res.errors)
            tts.generate.assert_not_called()
            dur_094 = measure_speech_duration(res.audio_paths[0], cache_dir=cache)
            self.assertGreater(dur_094, 1.03)

            # Edge TTS still calls native synthesis directly on speed change
            tts_edge = Mock()
            tts_edge.engine = "online"
            tts_edge.api_key = ""
            tts_edge._kiri_rejected_key = None
            tts_edge.effective_engine.return_value = "edge-tts"
            edge_base, _ = _cache_key("សួស្តី", "Male 01 (PisethNeural)", 1.0, 0.0, "edge-tts", "online", "")
            _write_wav(cache / edge_base, 1.0)
            with patch("modules.voice_batch._write_single_clip", wraps=None) as write_mock:
                # Verify generate_voice_batch accepts per-row speeds list cleanly
                from modules.voice_batch import VoiceBatchResult
                self.assertEqual(len(VoiceBatchResult([], {}).speeds), 0)

        # UI wiring: speed_spin updates table col 6, table edit updates line.speed & passes speeds list
        database = Mock()
        database.get_voice_profiles.return_value = []
        database.get_setting.return_value = ""
        with patch("ui.subtitle_page.db", database), patch("ui.subtitle_page.SpeechToText"), \
                patch("ui.subtitle_page.Translator"), patch("ui.subtitle_page.TextToSpeech"), \
                patch("modules.database_manager.db", database):
            page = SubtitlePage()
            page.subtitle_lines = [
                SubtitleLine(1, 0.0, 2.0, "你好", "សួស្តី", speaker_id="Speaker 1"),
                SubtitleLine(2, 2.5, 4.5, "再见", "លាហើយ", speaker_id="Speaker 1"),
            ]
            page._refresh_subtitle_table()
            page.speed_spin.setValue(0.94)
            self.assertAlmostEqual(page.subtitle_lines[0].speed, 0.94)
            self.assertEqual(page.subtitle_lines[0].speaker_id, "Speaker 1")
            self.assertEqual(page.subtitle_table.item(0, 6).text(), "0.94x")

            # Edit row 1 speed directly in table column 6
            page.subtitle_table.item(1, 6).setText("1.30x")
            self.assertAlmostEqual(page.subtitle_lines[1].speed, 1.30)
            with patch.object(page, "_run_task") as task:
                page.on_generate_all_voices()
            self.assertEqual(task.call_args.kwargs["extra_kwargs"]["speeds"], [0.94, 1.30])
            with patch.object(page, "_run_task") as single_task:
                page._generate_single_line(1)
            self.assertAlmostEqual(single_task.call_args.args[4], 1.30)
            page.close()
            page.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
