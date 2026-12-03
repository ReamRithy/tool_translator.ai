"""Audio pipeline regression tests; no network or model download required."""

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

from modules.voice_cloning import (
    SAMPLE_RATE, OpenVoiceCloner, VoiceCloningError,
    export_clone, prepare_reference, write_wav, _run_ffmpeg,
)
from modules.text_to_speech import VoiceCloneEngine, TextToSpeech, TextToSpeechError, EdgeSpeechUnavailable


class VoiceCloningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sample = self.root / "reference.wav"
        self.signal = (0.3 * np.sin(2 * np.pi * 220 * np.arange(SAMPLE_RATE * 8) / SAMPLE_RATE)).astype(np.float32)
        write_wav(self.sample, self.signal)

    def tearDown(self):
        self.temporary.cleanup()

    def test_eight_second_reference_is_prepared_as_mono_pcm(self):
        result = prepare_reference(self.sample, self.root / "prepared.wav")
        self.assertAlmostEqual(result.duration_sec, 8)
        self.assertGreater(result.audible_sec, 7.9)
        with wave.open(result.file_path, "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 24000))

    def test_compressed_upload_is_decoded(self):
        compressed = self.root / "recording.ogg"
        _run_ffmpeg(["-y", "-i", str(self.sample), "-c:a", "libvorbis", str(compressed)])
        result = prepare_reference(compressed, self.root / "prepared.wav")
        self.assertAlmostEqual(result.duration_sec, 8, places=1)

    def test_trimmed_profile_can_be_validated_again_for_generation(self):
        padded = self.signal.copy()
        padded[:SAMPLE_RATE * 2] = 0
        padded[SAMPLE_RATE * 6:] = 0
        write_wav(self.sample, padded)
        first = prepare_reference(self.sample, self.root / "first.wav")
        second = prepare_reference(first.file_path, self.root / "second.wav")
        self.assertGreaterEqual(second.duration_sec, 6)
        self.assertGreater(second.audible_sec, 3.5)

    def test_silent_short_and_corrupt_uploads_are_rejected(self):
        for label, audio in (
            ("silent", np.zeros(SAMPLE_RATE * 8)),
            ("short", self.signal[:SAMPLE_RATE * 4]),
        ):
            with self.subTest(label=label):
                src = self.root / (label + ".wav")
                write_wav(src, audio)
                with self.assertRaises(VoiceCloningError):
                    prepare_reference(src, self.root / "out.wav")
        corrupt = self.root / "corrupt.mp3"
        corrupt.write_bytes(b"this is not audio")
        with self.assertRaises(VoiceCloningError):
            prepare_reference(corrupt, self.root / "out.wav")

    def test_recordings_over_thirty_seconds_are_trimmed_and_reusable(self):
        for seconds in (30.9, 32, 90):
            with self.subTest(seconds=seconds):
                src = self.root / f"long_{seconds}.wav"
                signal = np.tile(self.signal, int(np.ceil(seconds / 8)))[:int(seconds * SAMPLE_RATE)]
                write_wav(src, signal)
                original = src.read_bytes()
                prepared = prepare_reference(src, self.root / "trimmed.wav")
                self.assertAlmostEqual(prepared.duration_sec, 30)
                self.assertTrue(any("automatically selected" in warning for warning in prepared.warnings))
                again = prepare_reference(prepared.file_path, self.root / "again.wav")
                self.assertAlmostEqual(again.duration_sec, 30)
                self.assertEqual(src.read_bytes(), original)

    def test_long_recording_with_silent_intro_selects_later_audio(self):
        signal = np.zeros(SAMPLE_RATE * 48, dtype=np.float32)
        signal[SAMPLE_RATE * 40:] = self.signal
        write_wav(self.sample, signal)
        prepared = prepare_reference(self.sample, self.root / "late.wav")
        self.assertGreater(prepared.audible_sec, 7.9)
        self.assertLessEqual(prepared.duration_sec, 30)
        self.assertTrue(any("automatically selected" in warning for warning in prepared.warnings))

    def test_reference_search_is_limited_to_first_two_minutes(self):
        signal = np.zeros(SAMPLE_RATE * 140, dtype=np.float32)
        signal[SAMPLE_RATE * 132:] = self.signal
        write_wav(self.sample, signal)
        with self.assertRaisesRegex(VoiceCloningError, "first two minutes"):
            prepare_reference(self.sample, self.root / "out.wav")

    def test_speed_and_pitch_preserve_expected_duration_and_frequency(self):
        output = self.root / "faster.wav"
        export_clone(self.sample, output, speed=2.0, pitch_semitones=12)
        with wave.open(str(output), "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        self.assertAlmostEqual(duration, 4.0, delta=0.15)
        frequencies = np.fft.rfftfreq(len(samples), 1 / SAMPLE_RATE)
        peak = frequencies[np.argmax(np.abs(np.fft.rfft(samples)))]
        self.assertAlmostEqual(peak, 440.0, delta=4)
        # Also exercise chained atempo for the extreme pitch/speed combination.
        export_clone(self.sample, self.root / "slow.wav", speed=0.5, pitch_semitones=12)
        with wave.open(str(self.root / "slow.wav"), "rb") as wav:
            self.assertAlmostEqual(wav.getnframes() / wav.getframerate(), 16.0, delta=0.2)

    def test_mp3_export_has_correct_encoding(self):
        output = self.root / "clone.mp3"
        export_clone(self.sample, output)
        self.assertNotEqual(output.read_bytes()[:4], b"RIFF")
        self.assertGreater(output.stat().st_size, 1000)
        prepared = prepare_reference(output, self.root / "decoded.wav")
        self.assertAlmostEqual(prepared.duration_sec, 8, delta=0.1)

    def test_missing_model_has_actionable_setup_error(self):
        model = OpenVoiceCloner(self.root / "missing_model")
        with self.assertRaisesRegex(VoiceCloningError, "setup_voice_cloning.py"):
            model.require_available()

    def test_custom_profile_uses_reference_and_ignores_legacy_style_offsets(self):
        output = self.root / "clone.wav"
        profile = dict(name="Test voice", sample_path=str(self.sample), gender="male",
                       pitch_offset=8, speed_offset=0.35)

        def base_speech(text, voice, rate, out_path, progress_cb):
            self.assertEqual(rate, 0)
            shutil.copyfile(self.sample, out_path)

        def convert(source, reference, destination, progress_cb):
            self.assertNotEqual(reference, str(self.sample))
            self.assertTrue(Path(reference).is_file())
            shutil.copyfile(self.sample, destination)

        with patch("modules.voice_cloning.openvoice_cloner.require_available"), \
                patch("modules.voice_cloning.openvoice_cloner.convert", side_effect=convert) as conversion, \
                patch.object(TextToSpeech, "_generate_edge_tts", side_effect=base_speech):
            result = VoiceCloneEngine().generate("Test text", profile, out_path=str(output))
        self.assertEqual(result.engine_used, "openvoice-clone")
        self.assertEqual((result.speed, result.pitch), (1.0, 0.0))
        self.assertTrue(output.is_file())
        conversion.assert_called_once()

    def test_conversion_error_does_not_return_a_substitute_voice(self):
        output = self.root / "clone.wav"
        profile = dict(name="Test voice", sample_path=str(self.sample))
        with patch("modules.voice_cloning.openvoice_cloner.require_available"), \
                patch("modules.voice_cloning.openvoice_cloner.convert", side_effect=VoiceCloningError("Model failed")), \
                patch.object(TextToSpeech, "_generate_edge_tts", side_effect=lambda text, voice, rate, path, cb: shutil.copyfile(self.sample, path)):
            with self.assertRaisesRegex(TextToSpeechError, "Model failed"):
                VoiceCloneEngine().generate("Test text", profile, out_path=str(output))
        self.assertFalse(output.exists())

    def test_story_is_generated_before_reference_conversion(self):
        profile = dict(name="Test voice", sample_path=str(self.sample), gender="male")

        def paced(text, label, **options):
            self.assertEqual(text, "អ្នកទៅណា? ||| ឈប់!")
            self.assertEqual(label, "Male 01 (PisethNeural)")
            self.assertEqual(options["pacing_mode"], "story")
            self.assertEqual(options["dramatic_pause_ms"], 900)
            shutil.copyfile(self.sample, options["out_path"])

        def convert(source, reference, destination, progress_cb):
            self.assertTrue(Path(source).is_file())
            self.assertTrue(Path(reference).is_file())
            shutil.copyfile(self.sample, destination)

        with patch("modules.voice_cloning.openvoice_cloner.require_available"), \
                patch.object(TextToSpeech, "generate_with_pacing", side_effect=paced) as speech, \
                patch("modules.voice_cloning.openvoice_cloner.convert", side_effect=convert) as conversion:
            result = VoiceCloneEngine().generate(
                "អ្នកទៅណា? ||| ឈប់!", profile, out_path=str(self.root / "story_clone.wav"),
                pacing_mode="story", dramatic_pause_ms=900,
            )
        speech.assert_called_once()
        conversion.assert_called_once()
        self.assertEqual(result.engine_used, "openvoice-clone")

    def test_unavailable_base_voice_uses_other_khmer_voice_then_still_clones(self):
        profile = dict(name="Test voice", sample_path=str(self.sample))
        base_voices = []

        def base_speech(text, voice, rate, path, progress_cb):
            base_voices.append(voice)
            if len(base_voices) == 1:
                raise EdgeSpeechUnavailable("Service returned no audio")
            shutil.copyfile(self.sample, path)

        def convert(source, reference, destination, progress_cb):
            self.assertTrue(Path(reference).is_file())
            shutil.copyfile(self.sample, destination)

        with patch("modules.voice_cloning.openvoice_cloner.require_available"), \
                patch.object(TextToSpeech, "_generate_edge_tts", side_effect=base_speech), \
                patch("modules.voice_cloning.openvoice_cloner.convert", side_effect=convert) as conversion:
            result = VoiceCloneEngine().generate("សួស្តី", profile, out_path=str(self.root / "clone.wav"))
        self.assertEqual(base_voices, ["km-KH-SreymomNeural", "km-KH-PisethNeural"])
        self.assertEqual(result.engine_used, "openvoice-clone")
        conversion.assert_called_once()

    def test_both_base_voices_unavailable_never_calls_converter(self):
        output = self.root / "clone.wav"
        with patch("modules.voice_cloning.openvoice_cloner.require_available"), \
                patch.object(TextToSpeech, "_generate_edge_tts", side_effect=EdgeSpeechUnavailable("Service returned no audio")) as base, \
                patch("modules.voice_cloning.openvoice_cloner.convert") as conversion:
            with self.assertRaises(EdgeSpeechUnavailable):
                VoiceCloneEngine().generate("សួស្តី", dict(name="Test voice", sample_path=str(self.sample)), out_path=str(output))
        self.assertEqual(base.call_count, 2)
        conversion.assert_not_called()
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
