"""Regression checks for empty audio, safe Khmer requests and partial files."""

import asyncio
from pathlib import Path
import shutil
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import unicodedata
import wave
from xml.sax.saxutils import escape

import numpy as np
import aiohttp
from edge_tts.exceptions import ConnectionClosedBeforeAudio, IncompleteAudio, NoAudioReceived

from modules.edge_speech import (
    EdgeSpeechError, MAX_ATTEMPTS, MAX_REQUEST_BYTES,
    clean_speech_text, split_speech_text, synthesize_edge,
)
from modules.voice_cloning import SAMPLE_RATE, write_wav, _run_ffmpeg, export_clone
from modules.text_to_speech import TextToSpeech, EdgeSpeechUnavailable, _KiriPlanError, KIRI_VOICES
from modules.voice_batch import generate_voice_batch
from modules.voice_catalog import DEFAULT_VOICE


class EdgeSpeechTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        root = Path(cls.fixtures.name)
        audio = 0.3 * np.sin(2 * np.pi * 200 * np.arange(SAMPLE_RATE) / SAMPLE_RATE)
        write_wav(root / "tone.wav", audio)
        cls.valid_mp3 = root / "tone.mp3"
        _run_ffmpeg(["-y", "-i", str(root / "tone.wav"), "-c:a", "libmp3lame", str(cls.valid_mp3)])

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "speech.mp3"

    def tearDown(self):
        self.temp.cleanup()

    def test_long_unbroken_khmer_respects_byte_limit_and_character_sequences(self):
        text = "សួស្តីនេះគឺជាការសាកល្បងសំឡេងខ្មែរ។" * 100
        parts = split_speech_text(text)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(parts), unicodedata.normalize("NFC", text))
        for part in parts:
            self.assertLessEqual(len(escape(part).encode("utf-8")), MAX_REQUEST_BYTES)
            self.assertFalse(unicodedata.category(part[0]).startswith("M"))
            self.assertNotEqual(part[-1], "\u17d2")

    def test_xml_escaping_is_included_in_request_budget(self):
        text = "x<&>" * 1000
        parts = split_speech_text(text)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(len(escape(part).encode()) <= MAX_REQUEST_BYTES for part in parts))

    def test_invisible_or_symbol_only_input_is_rejected_before_network(self):
        with patch("modules.edge_speech.edge_tts.Communicate") as request:
            for text in ("", "\u200b\ufeff\x00", "!!! ||| 😀"):
                with self.subTest(text=text), self.assertRaises(EdgeSpeechError):
                    synthesize_edge(text, "km-KH-SreymomNeural", "+0%", self.output)
            request.assert_not_called()
        self.assertEqual(clean_speech_text("សួស្តី\x00\ufeff\u200bខ្មែរ"), "សួស្តី ខ្មែរ")

    def test_no_audio_retry_discards_partial_file_and_preserves_requested_rate(self):
        calls = []

        def communicate(text, voice, **kwargs):
            calls.append((text, voice, kwargs))

            async def save(path):
                self.assertFalse(Path(path).exists())
                if len(calls) == 1:
                    Path(path).write_bytes(b"partial failed request")
                    raise NoAudioReceived("No audio")
                shutil.copyfile(self.valid_mp3, path)

            return SimpleNamespace(save=save)

        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock) as sleep:
            synthesize_edge("សួស្តី", "km-KH-PisethNeural", "+20%", self.output, pitch="+12Hz")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(call[2]["rate"] == "+20%" for call in calls))
        self.assertTrue(all(call[2]["pitch"] == "+12Hz" for call in calls))
        sleep.assert_awaited_once_with(0.08)
        self.assertGreater(self.output.stat().st_size, 512)

    def test_failed_later_segment_does_not_publish_incomplete_speech(self):
        self.output.write_bytes(b"previous complete result")
        # Distinct chunks make it possible to verify only the failed segment is retried.
        with patch("modules.edge_speech.split_speech_text", return_value=["first", "second"]), \
                patch("modules.edge_speech.edge_tts.Communicate", side_effect=lambda text, voice, **kw: SimpleNamespace(
                    save=AsyncMock(side_effect=(lambda path: shutil.copyfile(self.valid_mp3, path)) if text == "first" else NoAudioReceived("No audio"))
                )) as request, \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock):
            with self.assertRaises(EdgeSpeechError) as error:
                synthesize_edge("input", "km-KH-SreymomNeural", "+0%", self.output)
        self.assertTrue(error.exception.service_unavailable)
        self.assertEqual(request.call_count, 1 + MAX_ATTEMPTS)
        self.assertEqual(self.output.read_bytes(), b"previous complete result")
        self.assertEqual(list(self.root.glob("edge_speech_*")), [])

    def test_all_segments_are_assembled(self):
        async def save(path):
            shutil.copyfile(self.valid_mp3, path)

        with patch("modules.edge_speech.split_speech_text", return_value=["first", "second"]), \
                patch("modules.edge_speech.edge_tts.Communicate", return_value=SimpleNamespace(save=save)) as request:
            synthesize_edge("input", "km-KH-SreymomNeural", "+0%", self.output)
        decoded = _run_ffmpeg(["-i", str(self.output), "-f", "s16le", "-ar", "24000", "-ac", "1", "pipe:1"])
        self.assertGreater(len(decoded.stdout) / 2 / SAMPLE_RATE, 1.8)
        self.assertEqual(request.call_count, 2)

    def test_invalid_voice_is_not_retried_as_a_network_error(self):
        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=ValueError("Invalid voice")) as request:
            with self.assertRaisesRegex(EdgeSpeechError, "Invalid speech request") as error:
                synthesize_edge("សួស្តី", "invalid", "+0%", self.output)
        self.assertFalse(error.exception.service_unavailable)
        request.assert_called_once()

    def test_repeated_no_audio_recovers_with_shorter_same_voice_requests(self):
        text = "សួស្តីនេះជាការសាកល្បងសំឡេងខ្មែរ។" * 12
        calls = []

        def communicate(phrase, voice, **kwargs):
            calls.append((phrase, voice, kwargs))

            async def save(path):
                if len(escape(phrase).encode("utf-8")) > 600:
                    raise NoAudioReceived("Complex passage returned no audio")
                shutil.copyfile(self.valid_mp3, path)

            return SimpleNamespace(save=save)

        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock):
            synthesize_edge(text, "km-KH-SreymomNeural", "+15%", self.output, pitch="-8Hz")
        self.assertGreater(self.output.stat().st_size, 512)
        self.assertTrue(all(voice == "km-KH-SreymomNeural" and kw["rate"] == "+15%" for _, voice, kw in calls))
        self.assertTrue(all(kw["pitch"] == "-8Hz" for _, _, kw in calls))
        self.assertTrue(any(len(escape(phrase).encode()) <= 600 for phrase, _, _ in calls))

    def test_no_audio_message_distinguishes_service_response_from_connection(self):
        with patch("modules.edge_speech.edge_tts.Communicate", return_value=SimpleNamespace(save=AsyncMock(side_effect=NoAudioReceived("No audio")))), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock):
            with self.assertRaisesRegex(EdgeSpeechError, "completed this request without audio"):
                synthesize_edge("សួស្តី", "km-KH-SreymomNeural", "+0%", self.output)

    def test_early_connection_close_retries_same_passage_without_splitting_text(self):
        text = "សួស្តី។ នេះជាសំឡេងភាសាខ្មែរ។" * 5
        calls = []
        def communicate(phrase, voice, **kwargs):
            calls.append((phrase, voice, kwargs))
            async def save(path):
                if len(calls) == 1:
                    raise ConnectionClosedBeforeAudio("closed", close_code=1006)
                shutil.copyfile(self.valid_mp3, path)
            return SimpleNamespace(save=save)
        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock):
            synthesize_edge(text, "km-KH-SreymomNeural", "+0%", self.output)
        self.assertEqual([call[0] for call in calls], [text, text])
        self.assertTrue(all(call[2]["max_retries"] == 0 for call in calls))
        self.assertEqual(self.output.read_bytes(), self.valid_mp3.read_bytes())

    def test_standalone_connection_retry_waits_before_requesting_again(self):
        attempts = 0

        async def save(path):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ConnectionClosedBeforeAudio("service overloaded")
            shutil.copyfile(self.valid_mp3, path)

        with patch("modules.edge_speech.edge_tts.Communicate", return_value=SimpleNamespace(save=save)), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock) as sleep:
            synthesize_edge("សួស្តី", "km-KH-PisethNeural", "+0%", self.output)
        sleep.assert_awaited_once_with(0.4)
        self.assertEqual(self.output.read_bytes(), self.valid_mp3.read_bytes())

    def test_long_subtitles_share_worker_limit_instead_of_multiplying_chunk_requests(self):
        lock = threading.Lock()
        active = peak = 0
        overlap = threading.Event()

        def communicate(text, voice, **kwargs):
            async def save(path):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    if active >= 2:
                        overlap.set()
                try:
                    self.assertTrue(await asyncio.to_thread(overlap.wait, 3))
                    await asyncio.sleep(0.02)
                    shutil.copyfile(self.valid_mp3, path)
                finally:
                    with lock:
                        active -= 1
            return SimpleNamespace(save=save)

        with patch("modules.edge_speech.split_speech_text", side_effect=lambda text: [text + " first", text + " second"]), \
                patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate):
            result = generate_voice_batch(
                [f"passage {i}" for i in range(4)], TextToSpeech(engine="edge-tts"),
                DEFAULT_VOICE, cache_dir=self.root, max_workers=2,
            )
        self.assertFalse(result.errors)
        self.assertTrue(all(result.audio_paths))
        self.assertEqual(peak, 2)

    def test_interrupted_response_is_a_connection_error_not_empty_text(self):
        with patch("modules.edge_speech.edge_tts.Communicate",
                   return_value=SimpleNamespace(save=AsyncMock(side_effect=ConnectionClosedBeforeAudio("closed")))), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock):
            with self.assertRaises(EdgeSpeechError) as error:
                synthesize_edge("សួស្តី", "km-KH-SreymomNeural", "+0%", self.output)
        self.assertEqual(error.exception.failure_kind, "connection")
        self.assertIn("closed the connection", str(error.exception))

    def test_truncated_audio_is_discarded_before_retrying_complete_same_voice(self):
        calls = []
        def communicate(phrase, voice, **kwargs):
            calls.append(voice)
            async def save(path):
                self.assertFalse(Path(path).exists())
                if len(calls) == 1:
                    Path(path).write_bytes(self.valid_mp3.read_bytes()[:1000])
                    raise IncompleteAudio("audio was cut off", close_code=1006)
                shutil.copyfile(self.valid_mp3, path)
            return SimpleNamespace(save=save)
        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock):
            synthesize_edge("សួស្តី", "km-KH-SreymomNeural", "+0%", self.output)
        self.assertEqual(calls, ["km-KH-SreymomNeural"] * 2)
        self.assertEqual(self.output.read_bytes(), self.valid_mp3.read_bytes())

    def test_short_multiple_sentences_recover_immediately_using_same_voice(self):
        text = "សួស្តី។ នេះជាសំឡេងភាសាខ្មែរ។"
        calls = []
        def communicate(phrase, voice, **kwargs):
            calls.append((phrase, voice, kwargs))
            async def save(path):
                if phrase == text:
                    raise NoAudioReceived("No audio")
                shutil.copyfile(self.valid_mp3, path)
            return SimpleNamespace(save=save)
        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock) as sleep:
            synthesize_edge(text, "km-KH-SreymomNeural", "+0%", self.output)
        self.assertEqual([call[0] for call in calls], [text, "សួស្តី។", "នេះជាសំឡេងភាសាខ្មែរ។"])
        self.assertTrue(all(call[1] == "km-KH-SreymomNeural" for call in calls))
        sleep.assert_not_awaited()
        self.assertGreater(self.output.stat().st_size, 512)

    def test_shorter_than_old_recovery_limit_recovers_immediately_and_preserves_all_text(self):
        text = "សួស្តីនេះជាការសាកល្បងសំឡេងខ្មែរ។" * 5
        calls, spoken = [], []

        def communicate(phrase, voice, **kwargs):
            calls.append(phrase)

            async def save(path):
                if len(escape(phrase).encode("utf-8")) > 160:
                    raise NoAudioReceived("No audio")
                spoken.append(phrase)
                shutil.copyfile(self.valid_mp3, path)

            return SimpleNamespace(save=save)

        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate), \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock) as sleep:
            synthesize_edge(text, "km-KH-SreymomNeural", "+0%", self.output)
        self.assertEqual(calls.count(text), 1)
        self.assertEqual("".join(spoken), text)
        sleep.assert_not_awaited()
        self.assertGreater(self.output.stat().st_size, 512)

    def test_rate_limit_is_not_retried_repeatedly(self):
        error = aiohttp.ClientResponseError(request_info=None, history=(), status=429)
        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=error) as request, \
                patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock) as sleep:
            with self.assertRaises(EdgeSpeechError) as failure:
                synthesize_edge("សួស្តី", "km-KH-SreymomNeural", "+0%", self.output)
        request.assert_called_once()
        sleep.assert_not_awaited()
        self.assertEqual(failure.exception.failure_kind, "rate_limit")

    def test_rate_limit_and_maintenance_preserve_retry_after_for_shared_batch_cooldown(self):
        for status in (429, 503):
            error = aiohttp.ClientResponseError(request_info=None, history=(), status=status,
                                               headers={"Retry-After": "17"})
            with self.subTest(status=status), \
                    patch("modules.edge_speech.edge_tts.Communicate", side_effect=error) as request, \
                    patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock) as sleep:
                with self.assertRaises(EdgeSpeechError) as failure:
                    synthesize_edge("សួស្តី", "km-KH-SreymomNeural", "+0%", self.output)
            request.assert_called_once()
            sleep.assert_not_awaited()
            self.assertEqual(failure.exception.retry_after, 17)

    def test_denied_service_access_is_reported_without_repeating_requests(self):
        for status in (401, 403):
            error = aiohttp.ClientResponseError(request_info=None, history=(), status=status)
            with self.subTest(status=status), \
                    patch("modules.edge_speech.edge_tts.Communicate", side_effect=error) as request, \
                    patch("modules.edge_speech.asyncio.sleep", new_callable=AsyncMock) as sleep:
                with self.assertRaisesRegex(EdgeSpeechError, f"HTTP {status}") as failure:
                    synthesize_edge("សួស្តី", "km-KH-SreymomNeural", "+0%", self.output)
            request.assert_called_once()
            sleep.assert_not_awaited()
            self.assertEqual(failure.exception.failure_kind, "auth")

    def test_kiri_plan_rejection_is_remembered_until_key_is_updated(self):
        tts = TextToSpeech(api_key="test-key")
        with patch.object(tts, "_generate_kiri", side_effect=_KiriPlanError("403")) as kiri, \
                patch.object(tts, "_generate_edge_tts"), \
                patch.object(tts, "_get_audio_duration", return_value=1):
            tts.generate("សួស្តី", next(iter(KIRI_VOICES)), out_path=str(self.output))
            tts.generate("សួស្តី", next(iter(KIRI_VOICES)), out_path=str(self.output))
            self.assertEqual(kiri.call_count, 1)
            tts.set_api_key("new-key")
            tts.generate("សួស្តី", next(iter(KIRI_VOICES)), out_path=str(self.output))
            self.assertEqual(kiri.call_count, 2)

    def test_pacing_joins_speech_and_real_pause_with_matching_formats(self):
        tts = TextToSpeech(engine="edge-tts")
        progress = []

        def generate(text, voice, speed, pitch, out_path, progress_cb):
            self.assertIsNotNone(progress_cb)
            progress_cb("retry progress visible")
            shutil.copyfile(self.valid_mp3, out_path)

        with patch.object(tts, "generate", side_effect=generate), \
                patch("shutil.which", return_value=None):
            result = tts.generate_with_pacing("first ||| second", out_path=str(self.output),
                                              pacing_mode="dramatic", dramatic_pause_ms=700,
                                              progress_cb=progress.append)
        decoded = _run_ffmpeg(["-i", result.file_path, "-f", "s16le", "-ar", "24000", "-ac", "1", "pipe:1"])
        signal = np.frombuffer(decoded.stdout, dtype=np.int16)
        duration = len(signal) / 24000
        self.assertGreater(duration, 2.6)
        self.assertLess(duration, 3.0)
        self.assertLess(np.max(np.abs(signal[int(1.2 * 24000):int(1.5 * 24000)])), 10)
        self.assertIn("retry progress visible", progress)
        self.assertEqual(list(self.root.glob("pacing_*")), [])

    def test_pacing_failure_preserves_existing_output_and_cleans_temp(self):
        self.output.write_bytes(b"previous complete result")
        tts = TextToSpeech(engine="edge-tts")
        with patch.object(tts, "generate", side_effect=EdgeSpeechUnavailable("offline")):
            with self.assertRaises(EdgeSpeechUnavailable):
                tts.generate_with_pacing("first ||| second", out_path=str(self.output), pacing_mode="dramatic")
        self.assertEqual(self.output.read_bytes(), b"previous complete result")
        self.assertEqual(list(self.root.glob("pacing_*")), [])

    def test_explicit_edge_engine_does_not_call_kiri_when_key_is_saved(self):
        tts = TextToSpeech(engine="edge-tts", api_key="saved-kiri-key")
        with patch.object(tts, "_generate_kiri") as kiri, \
                patch.object(tts, "_generate_edge_tts") as edge, \
                patch.object(tts, "_get_audio_duration", return_value=1.0):
            result = tts.generate("សួស្តី", "Female 01 (SreymomNeural)", out_path=str(self.output))
        kiri.assert_not_called()
        edge.assert_called_once()
        self.assertEqual(result.engine_used, "edge-tts")

    def test_story_sends_punctuation_pitch_and_rate_to_engine_and_exports_real_wav(self):
        calls = []

        def communicate(text, voice, **kwargs):
            calls.append((text, kwargs))
            return SimpleNamespace(save=AsyncMock(side_effect=lambda path: shutil.copyfile(self.valid_mp3, path)))

        output = self.root / "story.wav"
        tts = TextToSpeech(engine="edge-tts")
        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate), \
                patch.object(tts, "_apply_pitch_shift") as shifted:
            result = tts.generate_with_pacing("អ្នកទៅណា? ||| ឈប់!", out_path=str(output), pacing_mode="story")
        self.assertEqual([text for text, _ in calls], ["អ្នកទៅណា?", "ឈប់!"])
        self.assertNotEqual(calls[0][1]["rate"], calls[1][1]["rate"])
        self.assertNotEqual(calls[0][1]["pitch"], calls[1][1]["pitch"])
        shifted.assert_not_called()
        self.assertEqual(result.engine_used, "story")
        with wave.open(str(output), "rb") as wav:
            self.assertEqual(wav.getframerate(), 48000)
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        self.assertGreater(len(samples) / 48000, 2.6)
        self.assertLess(np.max(np.abs(samples[int(1.2 * 48000):int(1.5 * 48000)])), 10)
        self.assertEqual(list(self.root.glob("pacing_*")), [])

    def test_kiri_story_applies_delivery_but_normal_kiri_keeps_raw_audio(self):
        tts = TextToSpeech(api_key="test-key")

        def kiri(text, voice, path, cb):
            shutil.copyfile(self.valid_mp3, path)

        with patch.object(tts, "_generate_kiri", side_effect=kiri), \
                patch("modules.voice_cloning.export_clone", wraps=export_clone) as delivery:
            tts.generate("សួស្តី", next(iter(KIRI_VOICES)), speed=0.9, out_path=str(self.output))
            delivery.assert_not_called()
            tts.generate("សួស្តី", next(iter(KIRI_VOICES)), speed=0.9, pitch_semitones=1.2,
                         out_path=str(self.output), native_prosody=True)
            delivery.assert_called_once()
        self.assertGreater(self.output.stat().st_size, 512)

    def test_subtitle_kiri_speed_is_applied_without_a_duration_probe_per_row(self):
        tts = TextToSpeech(api_key="test-key")
        def kiri(text, voice, path, cb):
            shutil.copyfile(self.valid_mp3, path)
        with patch.object(tts, "_generate_kiri", side_effect=kiri), \
                patch("modules.voice_cloning.export_clone", wraps=export_clone) as delivery, \
                patch.object(tts, "_get_audio_duration", side_effect=AssertionError("Do not probe subtitle rows")):
            tts.generate("សួស្តី", next(iter(KIRI_VOICES)), speed=1.2, out_path=str(self.output),
                         apply_delivery=True, measure_duration=False)
        self.assertEqual(delivery.call_args.args[2:], (1.2, 0.0))


if __name__ == "__main__":
    unittest.main()
