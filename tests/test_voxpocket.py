"""Optional provider routing, audio publication and profile persistence; no model download."""
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from modules.database_manager import DatabaseManager
from modules.text_to_speech import VoiceCloneEngine, TextToSpeechError
from modules.voice_catalog import DEFAULT_VOICE, VOICES, profile_cache_identity, voice_for
from modules.voxpocket import (
    VoxPocketEngine,
    VoxPocketError,
    cache_identity,
    clean_checkpoint,
    validate_reference,
)
from scripts.voxpocket_worker import synthesize


def tone(path, duration=.2, rate=44100):
    samples = (np.sin(2 * np.pi * 220 * np.arange(round(duration * rate)) / rate) * 8000).astype("<i2")
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(samples.tobytes())


class VoxPocketTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.reference = self.root / "reference.wav"
        tone(self.reference, 8, 24000)
        self.profile = dict(name="Vox test", provider="voxpocket", sample_path=str(self.reference),
                            reference_text="你好，朋友。", base_engine="edge-tts")

    def tearDown(self):
        self.temp.cleanup()

    def test_reference_requires_exact_transcript_and_short_clip(self):
        validate_reference(self.reference, self.profile["reference_text"])
        with self.assertRaisesRegex(VoxPocketError, "exact words"):
            validate_reference(self.reference, "")
        tone(self.reference, 10)
        with self.assertRaisesRegex(VoxPocketError, "6–9"):
            validate_reference(self.reference, "spoken text")

    def test_worker_uses_actual_sample_rate_and_transcript_without_external_normalizer(self):
        model = SimpleNamespace(tts_model=SimpleNamespace(sample_rate=44100),
                                generate=Mock(return_value=np.full(4410, .2)))
        output = self.root / "speech.wav"
        synthesize(model, {"text": "សួស្តី", "reference": str(self.reference),
                           "transcript": self.profile["reference_text"], "output": str(output)})
        self.assertEqual(model.generate.call_args.kwargs["prompt_text"], self.profile["reference_text"])
        self.assertEqual(model.generate.call_args.kwargs["cfg_value"], 2.0)
        self.assertEqual(model.generate.call_args.kwargs["inference_timesteps"], 20)
        self.assertFalse(model.generate.call_args.kwargs["normalize"])
        self.assertFalse(model.generate.call_args.kwargs["denoise"])
        with wave.open(str(output), "rb") as audio:
            self.assertEqual((audio.getframerate(), audio.getnframes(), audio.getsampwidth()), (44100, 4410, 2))
        model.generate.return_value = np.zeros(100)
        with self.assertRaisesRegex(ValueError, "silent"):
            synthesize(model, {"text": "សួស្តី", "reference": str(self.reference),
                               "transcript": "words", "output": str(output)})

    def test_provider_generates_sentences_and_applies_speed_and_pitch_without_edge(self):
        def generate(text, reference, transcript, output, notify):
            self.assertEqual((reference, transcript), (str(self.reference), self.profile["reference_text"]))
            tone(output)

        output = self.root / "speech.wav"
        original = self.reference.read_bytes()
        with patch("modules.voxpocket.voxpocket_engine.synthesize", side_effect=generate) as local, \
                patch("modules.text_to_speech.TextToSpeech._generate_edge_tts") as edge:
            result = VoiceCloneEngine().generate("សួស្តី។ អរគុណ!", self.profile, 1.1, 2, out_path=str(output))
        self.assertEqual(local.call_count, 2)
        edge.assert_not_called()
        self.assertEqual(result.engine_used, "voxpocket-clone")
        self.assertAlmostEqual(result.duration_sec, .4 / 1.1, delta=.06)
        self.assertEqual(self.reference.read_bytes(), original)

    def test_missing_setup_preserves_previous_output_and_never_falls_back(self):
        output = self.root / "previous.wav"
        output.write_bytes(b"previous result")
        with patch("modules.voxpocket.voxpocket_engine.synthesize", side_effect=VoxPocketError("Set up VoxPocket")), \
                patch("modules.text_to_speech.TextToSpeech._generate_edge_tts") as edge:
            with self.assertRaisesRegex(TextToSpeechError, "Set up VoxPocket"):
                VoiceCloneEngine().generate("សួស្តី", self.profile, out_path=str(output))
        self.assertEqual(output.read_bytes(), b"previous result")
        edge.assert_not_called()

    def test_catalog_and_cache_include_reference_transcript_and_preserve_native_default(self):
        database = Mock()
        database.get_voice_profile.return_value = self.profile
        with patch("modules.database_manager.db", database):
            before = profile_cache_identity("👤 Vox test")
            self.assertEqual(voice_for("👤 Vox test").engine, "voxpocket-clone")
            self.profile["reference_text"] = "new exact words"
            self.assertNotEqual(profile_cache_identity("👤 Vox test"), before)
        self.assertEqual(len(VOICES), 2)
        self.assertEqual(VOICES[DEFAULT_VOICE].speaker, "km-KH-PisethNeural")

    def test_database_migration_preserves_existing_profiles_and_saves_transcript(self):
        path = self.root / "old.db"
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE voice_profiles (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sample_path TEXT, "
                               "gender TEXT, pitch_offset REAL, speed_offset REAL, notes TEXT, created_at TEXT)")
            connection.execute("INSERT INTO voice_profiles VALUES (1,'Old','old.wav','neutral',0,0,'','now')")
        connection.close()
        database = DatabaseManager(str(path))
        try:
            self.assertEqual(database.get_voice_profile("Old")["provider"], "openvoice")
            self.assertEqual(database.get_voice_profile("Old")["reference_text"], "")
            database.save_voice_profile(**self.profile)
            self.assertEqual(database.get_voice_profile("Vox test")["reference_text"], "你好，朋友。")
        finally:
            database.close()

    def test_persistent_worker_protocol_publishes_complete_audio_and_keeps_previous_on_error(self):
        worker = self.root / "fake_worker.py"
        worker.write_text('''import json,sys,wave
for line in sys.stdin:
 job=json.loads(line)
 if job['text']=='fail':
  print('STUDIO_VOXPOCKET '+json.dumps({'type':'error','message':'test failure'}),flush=True)
  continue
 with wave.open(job['output'],'wb') as audio:
  audio.setparams((1,2,44100,0,'NONE','not compressed'))
  audio.writeframes(b'\\x01\\x02'*4410)
 print('STUDIO_VOXPOCKET '+json.dumps({'type':'done'}),flush=True)
''', encoding="utf-8")
        engine = VoxPocketEngine()
        output = self.root / "output.wav"
        with patch("modules.voxpocket.RUNTIME_PYTHON", Path(sys.executable)), \
                patch("modules.voxpocket.WORKER_SCRIPT", worker), \
                patch.object(engine, "availability", return_value=(True, "ready")):
            try:
                engine.synthesize("first", self.reference, "words", output)
                process = engine._process
                engine.synthesize("second", self.reference, "words", output)
                self.assertIs(engine._process, process)
                original = output.read_bytes()
                with self.assertRaisesRegex(VoxPocketError, "test failure"):
                    engine.synthesize("fail", self.reference, "words", output)
                self.assertEqual(output.read_bytes(), original)
                self.assertIsNone(engine._process)
            finally:
                engine.close()

    def test_checkpoint_identity_validation_and_provider_dispatch(self):
        ckpt = "a" * 64
        self.assertEqual(clean_checkpoint(ckpt.upper()), ckpt)
        with self.assertRaisesRegex(VoxPocketError, "Invalid VoxPocket"):
            clean_checkpoint("bad-key")
        self.assertNotEqual(cache_identity(ckpt), cache_identity())

        database = Mock()
        database.get_voice_profile.return_value = dict(self.profile)
        with patch("modules.database_manager.db", database):
            base_id = profile_cache_identity("👤 Vox test")
            database.get_voice_profile.return_value = dict(self.profile, voxpocket_checkpoint=ckpt)
            lora_id = profile_cache_identity("👤 Vox test")
        self.assertNotEqual(base_id, lora_id)

        def generate(text, reference, transcript, output, notify, checkpoint=""):
            self.assertEqual(checkpoint, ckpt)
            tone(output)

        finetuned_profile = dict(self.profile, voxpocket_checkpoint=ckpt)
        output = self.root / "lora_speech.wav"
        with patch("modules.voxpocket.voxpocket_engine.synthesize", side_effect=generate):
            result = VoiceCloneEngine().generate("សួស្តី", finetuned_profile, out_path=str(output))
        self.assertEqual(result.engine_used, "voxpocket-clone")
        self.assertTrue(output.is_file())

    def test_database_saves_and_clears_voxpocket_checkpoint_by_provider(self):
        path = self.root / "profiles.db"
        database = DatabaseManager(str(path))
        ckpt = "b" * 64
        try:
            database.save_voice_profile(**dict(self.profile, voxpocket_checkpoint=ckpt))
            loaded = database.get_voice_profile("Vox test")
            self.assertEqual(loaded["voxpocket_checkpoint"], ckpt)
            database.save_voice_profile(**dict(self.profile, provider="seed-vc", voxpocket_checkpoint=ckpt))
            self.assertEqual(database.get_voice_profile("Vox test")["voxpocket_checkpoint"], "")
        finally:
            database.close()

    def test_voxpocket_normalizer_expands_repetitions_and_preserves_sample_rate(self):
        from modules.khmer_text_normalizer import normalize_for_voxpocket, prepare_tts_text
        from modules.voice_cloning import export_clone
        self.assertEqual(
            prepare_tts_text("កាំជណ្ដើរនីមួយៗ និងភ្លាមៗ បន្តិចម្ដងៗ", engine="voxpocket-clone"),
            "កាំជណ្ដើរនីមួយនីមួយ និងភ្លាមភ្លាម បន្តិចម្ដងម្ដង",
        )
        self.assertNotIn("ៗ", normalize_for_voxpocket("ដើរសន្សឹមៗ"))
        src = self.root / "hd44.wav"
        dst = self.root / "hd44_slow.wav"
        tone(src, duration=0.6, rate=44100)
        export_clone(src, dst, speed=0.9)
        with wave.open(str(dst), "rb") as wav:
            self.assertEqual(wav.getframerate(), 44100)

    def test_clarity_mastering_preserves_format_and_lifts_presence(self):
        from modules.voxpocket import apply_clarity_mastering
        sr = 44100
        t = np.arange(sr // 2) / sr
        sig = (0.25 * np.sin(2 * np.pi * 280 * t) + 0.08 * np.sin(2 * np.pi * 3200 * t) + 0.04 * np.sin(2 * np.pi * 7000 * t))
        pcm = (sig * 32767).astype("<i2")
        src = self.root / "dull.wav"
        dst = self.root / "clear.wav"
        with wave.open(str(src), "wb") as wav:
            wav.setparams((1, 2, sr, 0, "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes())
        apply_clarity_mastering(src, dst)
        with wave.open(str(dst), "rb") as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (sr, 1, 2))
            out_frames = wav.getnframes()
            out = np.frombuffer(wav.readframes(out_frames), dtype="<i2").astype(np.float32) / 32768.0
        self.assertEqual(out_frames, sr // 2)
        in_spec = np.abs(np.fft.rfft(sig))
        out_spec = np.abs(np.fft.rfft(out))
        freqs = np.fft.rfftfreq(len(sig), 1.0 / sr)
        low_in = in_spec[np.argmin(np.abs(freqs - 280))]
        low_out = out_spec[np.argmin(np.abs(freqs - 280))]
        hi_in = in_spec[np.argmin(np.abs(freqs - 3200))]
        hi_out = out_spec[np.argmin(np.abs(freqs - 3200))]
        self.assertGreater(hi_out / low_out, hi_in / low_in)


if __name__ == "__main__":
    unittest.main()
