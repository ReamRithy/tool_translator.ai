"""Every selectable voice must reach its named provider without substitution."""

from collections import Counter
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from modules.voice_catalog import VOICES, speaker_voices
from modules.text_to_speech import TextToSpeech, TextToSpeechError, SpeechServiceUnavailable
from modules.voice_batch import generate_voice_batch


def wav_bytes():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"\x01\x00" * 12000)
    return stream.getvalue()


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_two_microsoft_voices_always_route_to_their_original_speaker(self):
        self.assertEqual([(v.engine, v.speaker) for v in VOICES.values()], [
            ("edge-tts", "km-KH-PisethNeural"),
            ("edge-tts", "km-KH-SreymomNeural"),
        ])
        for mode in ("auto", "online", "kiri-tts", "khmer-vits"):
            tts = TextToSpeech(engine=mode, api_key="test-key")
            for label, voice in VOICES.items():
                with self.subTest(mode=mode, voice=label), \
                        patch.object(TextToSpeech, "_generate_kiri") as kiri, \
                        patch.object(TextToSpeech, "_generate_edge_tts") as edge:
                    result = tts.generate("សួស្តី", label, out_path=str(self.root / "speech.mp3"),
                                          measure_duration=False)
                    self.assertEqual(result.engine_used, "edge-tts")
                    self.assertEqual(tts.effective_engine(label), "edge-tts")
                    edge.assert_called_once()
                    self.assertEqual(edge.call_args.args[1], voice.speaker)
                    kiri.assert_not_called()

    def test_missing_edge_dependency_never_substitutes_a_local_voice(self):
        with patch("modules.text_to_speech._HAS_EDGE_TTS", False), \
                patch("modules.khmer_vits.synthesize_to_file", side_effect=AssertionError("Never substitute local VITS")):
            with self.assertRaisesRegex(TextToSpeechError, "No TTS engine"):
                TextToSpeech(engine="online").generate("សួស្តី", next(iter(VOICES)))

    def test_identical_text_for_different_speakers_has_distinct_cached_audio(self):
        calls = []
        def generate(text, voice, speed, pitch, out_path, progress_cb):
            calls.append(voice)
            Path(out_path).write_bytes(wav_bytes())
        tts = SimpleNamespace(engine="edge-tts", api_key="", generate=generate)
        labels = ["first", "second", "first"]
        result = generate_voice_batch(["same"] * 3, tts, "first", voice_labels=labels, cache_dir=self.root)
        self.assertFalse(result.errors)
        self.assertEqual(Counter(calls), {"first": 1, "second": 1})
        self.assertEqual(result.audio_paths[0], result.audio_paths[2])
        self.assertNotEqual(result.audio_paths[0], result.audio_paths[1])
        self.assertEqual(result.voices, labels)

    def test_speaker_assignments_are_consistent_and_start_with_selected_voice(self):
        selected = list(VOICES)[1]
        result = speaker_voices(selected, ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 3"])
        self.assertEqual(result[0], selected)
        self.assertEqual(result[0], result[2])
        self.assertEqual(len(set(result)), 2)
        self.assertEqual(result[0], result[3])
        self.assertTrue(all(VOICES[label].engine == "edge-tts" for label in result))

    def test_azure_ssml_escapes_text_and_writes_valid_wav(self):
        from modules.azure_speech import synthesize_to_file
        response = Mock(status_code=200, content=wav_bytes())
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        path = self.root / "azure.wav"
        with patch("modules.azure_speech.credentials", return_value=("test-key", "southeastasia")), \
                patch("requests.post", return_value=response) as post:
            synthesize_to_file("សួស្តី & <voice>", "km-KH-PisethNeural", str(path))
        self.assertEqual(post.call_args.args[0], "https://southeastasia.tts.speech.microsoft.com/cognitiveservices/v1")
        self.assertIn(b"&amp; &lt;voice&gt;", post.call_args.kwargs["data"])
        with wave.open(str(path), "rb") as wav:
            self.assertEqual(wav.getnframes(), 12000)

    def test_online_mode_routes_all_voices_over_internet_without_local_models(self):
        tts = TextToSpeech(engine="online", api_key="")
        for label, voice in VOICES.items():
            with self.subTest(voice=label):
                path = str(self.root / "online.wav")
                with patch("modules.khmer_vits.synthesize_to_file", side_effect=AssertionError("No local VITS")), \
                        patch("modules.hf_speech.synthesize_to_file", side_effect=AssertionError("No local HF")), \
                        patch("modules.azure_speech.synthesize_to_file") as azure, \
                        patch.object(TextToSpeech, "_generate_edge_tts") as edge:
                    result = tts.generate("សួស្តី", label, out_path=path, measure_duration=False)
                if voice.engine == "azure-tts":
                    self.assertEqual(result.engine_used, "azure-tts")
                    azure.assert_called_once()
                    edge.assert_not_called()
                else:
                    self.assertEqual(result.engine_used, "edge-tts")
                    edge.assert_called_once()
                    expected_speaker = "km-KH-PisethNeural" if voice.gender == "male" else "km-KH-SreymomNeural"
                    self.assertEqual(edge.call_args.args[1], expected_speaker)

    def test_online_mode_rejects_removed_voice_instead_of_substituting_kiri(self):
        tts = TextToSpeech(engine="online", api_key="test-key")
        with patch.object(TextToSpeech, "_generate_kiri") as kiri, \
                patch.object(TextToSpeech, "_generate_edge_tts") as edge:
            with self.assertRaisesRegex(TextToSpeechError, "Choose an available voice"):
                tts.generate("សួស្តី", "ស្រី Bosba  (បូស្បា)",
                             out_path=str(self.root / "kiri.mp3"), measure_duration=False)
        kiri.assert_not_called()
        edge.assert_not_called()


if __name__ == "__main__":
    unittest.main()
