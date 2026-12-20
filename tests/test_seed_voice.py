"""Local quality-worker lifecycle, provider identity and atomic audio publication."""

import json
from pathlib import Path
from queue import Queue
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from modules.seed_voice import SeedVoiceCloner, performance_options, conversion_cache_identity, worker_python
from modules.voice_cloning import VoiceCloningError, write_wav
from modules.text_to_speech import VoiceCloneEngine, TextToSpeech, TextToSpeechError
from modules.voice_catalog import available_voices, profile_label
from modules.voice_batch import _cache_key
from modules.voice_quality import speech_chunks


class WorkerProcess:
    def __init__(self, failure=None):
        self.messages = Queue()
        self.stdin = self
        self.stdout = self
        self.alive = True
        self.failure = failure

    def write(self, value):
        request = json.loads(value)
        if request.get("type") == "stop":
            self.alive = False
            self.messages.put(None)
        elif self.failure:
            Path(request["output"]).write_bytes(b"partial")
            self.messages.put("STUDIO_SEED " + json.dumps({"type": "error", "message": self.failure}))
        else:
            shutil.copy2(request["source"], request["output"])
            self.messages.put("STUDIO_SEED " + json.dumps({"type": "done", "output": request["output"]}))

    def flush(self):
        pass

    def poll(self):
        return None if self.alive else 0

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        self.alive = False
        self.messages.put(None)

    def __iter__(self):
        while (message := self.messages.get()) is not None:
            yield message + "\n"


class SeedVoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source.wav"
        write_wav(self.source, .2 * np.sin(2 * np.pi * 180 * np.arange(24000 * 8) / 24000))
        self.reference = self.root / "reference.wav"
        shutil.copy2(self.source, self.reference)
        self.client = SeedVoiceCloner()

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def test_multiple_conversions_reuse_one_isolated_model_worker(self):
        with patch.object(self.client, "require_available"), \
                patch("modules.seed_voice.subprocess.Popen", return_value=WorkerProcess()) as start:
            for index in range(2):
                output = self.root / f"result{index}.wav"
                self.client.convert(self.source, self.reference, output)
                with wave.open(str(output)) as audio:
                    self.assertEqual(audio.getnframes(), 24000 * 8)
            start.assert_called_once()
        self.assertEqual(list(self.root.glob("seed_result_*")), [])

    def test_speed_mode_is_sent_to_worker_and_has_a_distinct_cache_identity(self):
        database = Mock()
        database.get_setting.return_value = "fast"
        with patch("modules.database_manager.db", database):
            self.assertEqual(performance_options(), {"mode": "fast", "diffusion_steps": 8, "reference_seconds": 6})
            first = conversion_cache_identity()
            database.get_setting.return_value = "quality"
            self.assertEqual(performance_options()["diffusion_steps"], 25)
            self.assertNotEqual(conversion_cache_identity(), first)
            database.get_setting.return_value = "invalid"
            self.assertEqual(performance_options()["mode"], "fast")

    def test_cuda_runtime_is_selected_only_after_successful_setup_marker(self):
        import os, sys
        python = self.root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        python.parent.mkdir(parents=True)
        python.touch()
        with patch("modules.seed_voice.CUDA_RUNTIME", self.root):
            self.assertEqual(worker_python(), sys.executable)
            (self.root / "ready.json").write_text('{}')
            self.assertEqual(worker_python(), str(python))

    def test_model_failure_keeps_previous_output_and_never_substitutes_a_voice(self):
        output = self.root / "previous.wav"
        output.write_bytes(b"previous complete audio")
        with patch.object(self.client, "require_available"), \
                patch("modules.seed_voice.subprocess.Popen", return_value=WorkerProcess("model failed")):
            with self.assertRaisesRegex(VoiceCloningError, "model failed"):
                self.client.convert(self.source, self.reference, output)
        self.assertEqual(output.read_bytes(), b"previous complete audio")
        self.assertEqual(list(self.root.glob("seed_result_*")), [])

    def test_source_and_reference_cannot_be_overwritten(self):
        original = self.reference.read_bytes()
        with self.assertRaisesRegex(VoiceCloningError, "different"):
            self.client.convert(self.source, self.reference, self.reference)
        self.assertEqual(self.reference.read_bytes(), original)

    def test_saved_quality_profile_routes_to_seed_without_openvoice_conversion(self):
        profile = dict(name="Quality", sample_path=str(self.reference), provider="seed-vc", gender="male")
        database = Mock()
        database.get_voice_profiles.return_value = [profile]
        database.get_voice_profile.return_value = profile
        label = profile_label("Quality")
        def convert(source, reference, destination, progress_cb):
            shutil.copy2(self.source, destination)
        with patch("modules.database_manager.db", database), \
                patch("modules.seed_voice.seed_voice_cloner.require_available"), \
                patch("modules.seed_voice.seed_voice_cloner.convert", side_effect=convert) as seed, \
                patch("modules.voice_cloning.openvoice_cloner.convert") as old, \
                patch.object(TextToSpeech, "_generate_edge_tts", side_effect=lambda text, voice, rate, out, cb: shutil.copy2(self.source, out)):
            self.assertEqual(available_voices()[label].engine, "seed-vc-clone")
            self.assertEqual(TextToSpeech().effective_engine(label), "seed-vc-clone")
            result = VoiceCloneEngine().generate("សួស្តី", profile, out_path=str(self.root / "quality.wav"))
            self.assertEqual(result.engine_used, "seed-vc-clone")
            name, extension = _cache_key("សួស្តី", label, 1, 0, "seed-vc-clone", "online", "")
            self.assertEqual(extension, ".wav")
        seed.assert_called_once()
        old.assert_not_called()

    def test_offline_pronunciation_never_calls_edge_or_an_online_api(self):
        profile = dict(name="Offline",sample_path=str(self.reference),provider="seed-vc",
                       gender="male",base_engine="khmer-vits")
        def local(text,speaker,output,**kwargs):
            self.assertEqual(speaker,"Arun")
            shutil.copy2(self.source,output)
        with patch("modules.seed_voice.seed_voice_cloner.require_available"), \
                patch("modules.seed_voice.seed_voice_cloner.convert",side_effect=lambda s,r,o,cb: shutil.copy2(s,o)), \
                patch("modules.khmer_vits.CHECKPOINT",self.source), \
                patch("modules.khmer_vits.synthesize_to_file",side_effect=local) as pronunciation, \
                patch("modules.text_to_speech._HAS_EDGE_TTS",False), \
                patch.object(TextToSpeech,"_generate_edge_tts") as edge, \
                patch("modules.text_to_speech._requests.post") as online:
            result=VoiceCloneEngine().generate("សួស្តី",profile,out_path=str(self.root/"offline.wav"))
        self.assertEqual(result.engine_used,"seed-vc-clone")
        pronunciation.assert_called_once()
        edge.assert_not_called()
        online.assert_not_called()

    def test_failed_local_pronunciation_does_not_fall_back_to_online(self):
        from modules.khmer_vits import KhmerVitsError
        profile=dict(name="Offline",sample_path=str(self.reference),provider="seed-vc",base_engine="khmer-vits")
        with patch("modules.seed_voice.seed_voice_cloner.require_available"), \
                patch("modules.khmer_vits.CHECKPOINT",self.source), \
                patch("modules.khmer_vits.synthesize_to_file",side_effect=KhmerVitsError("local model failed")), \
                patch.object(TextToSpeech,"_generate_edge_tts") as edge:
            with self.assertRaisesRegex(TextToSpeechError,"local model failed"):
                VoiceCloneEngine().generate("សួស្តី",profile,out_path=str(self.root/"failed.wav"))
        edge.assert_not_called()

    def test_pronunciation_choice_is_persistent_and_separates_cached_voices(self):
        from modules.database_manager import DatabaseManager
        database=DatabaseManager(str(self.root/"app.db"))
        try:
            database.save_voice_profile("Offline",str(self.reference),provider="seed-vc",base_engine="khmer-vits")
            profile=database.get_voice_profile("Offline")
            self.assertEqual(profile["base_engine"],"khmer-vits")
            with patch("modules.database_manager.db",database):
                first=_cache_key("សួស្តី",profile_label("Offline"),1,0,"seed-vc-clone","online","")
                database.save_voice_profile("Offline",str(self.reference),provider="seed-vc",base_engine="edge-tts")
                self.assertNotEqual(first,_cache_key("សួស្តី",profile_label("Offline"),1,0,"seed-vc-clone","online",""))
        finally:
            database.close()


class ReferencePromptTests(unittest.TestCase):
    def test_voice_prompt_excludes_detected_silence_without_reordering_speech(self):
        samples = np.arange(16000 * 8, dtype=np.float32) / (16000 * 8)
        with patch("faster_whisper.vad.get_speech_timestamps", return_value=[
            {"start": 16000, "end": 48000}, {"start": 80000, "end": 112000}
        ]):
            chunks = speech_chunks(samples, 16000)
        expected = np.concatenate([samples[16000:48000], samples[80000:112000]])
        self.assertEqual(sum(len(chunk) for chunk in chunks), len(expected))
        np.testing.assert_allclose(np.concatenate(chunks), expected, atol=1e-7)

    def test_prompt_duration_is_bounded_for_long_recordings(self):
        samples = np.ones(16000 * 40, dtype=np.float32) * .1
        with patch("faster_whisper.vad.get_speech_timestamps", return_value=[{"start": 0, "end": len(samples)}]):
            chunks = speech_chunks(samples, 16000, max_seconds=10)
        self.assertEqual(sum(len(chunk) for chunk in chunks), 160000)

    def test_invalid_samples_are_rejected_before_model_inference(self):
        for samples in (np.array([], dtype=np.float32), np.array([float("nan")], dtype=np.float32)):
            with self.assertRaises(ValueError):
                speech_chunks(samples, 16000)


class ReferenceFeatureCacheTests(unittest.TestCase):
    def test_repeated_reference_features_are_reused_across_different_source_paths(self):
        from scripts.seed_feature_cache import TensorFunctionCache
        function = Mock(side_effect=lambda values, scale=1: values * scale)
        cache = TensorFunctionCache(function)
        reference = np.arange(8, dtype=np.float32)
        for source in (np.ones(8, np.float32), np.full(8, 2, np.float32), np.full(8, 3, np.float32)):
            np.testing.assert_array_equal(cache(source, scale=2), source * 2)
            np.testing.assert_array_equal(cache(reference.copy(), scale=2), reference * 2)
        self.assertEqual(function.call_count, 4)  # Three sources, one reference.
        self.assertEqual(cache.hits, 2)
        self.assertLessEqual(len(cache.values), 2)
        cache(reference, scale=3)
        self.assertEqual(function.call_count, 5)

    def test_fast_whisper_window_matches_positions_and_restores_quality_model_even_on_error(self):
        from types import SimpleNamespace
        import torch
        from scripts.seed_feature_cache import short_whisper_semantic

        class Encoder(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.config = SimpleNamespace(max_source_positions=1500)
                self.embed_positions = torch.nn.Embedding(1500, 4)
                self.dtype = torch.float32
                self.fail = False
                self.frames = []
            def forward(self, features, **kwargs):
                self.frames.append(features.size(-1))
                assert features.size(-1) == self.config.max_source_positions * 2
                if self.fail:
                    raise RuntimeError("test failure")
                return SimpleNamespace(last_hidden_state=torch.ones(1, self.config.max_source_positions, 4))

        whisper_model = SimpleNamespace(encoder=Encoder())
        whisper_feature_extractor = lambda *a, **kw: SimpleNamespace(input_features=torch.zeros(1, 80, 3000))
        def original(waves):
            return whisper_model.encoder(whisper_feature_extractor().input_features).last_hidden_state
        encoder = whisper_model.encoder
        embedding = encoder.embed_positions
        encode = short_whisper_semantic(original)
        output = encode(torch.zeros(1, 32000))
        self.assertEqual(output.shape, (1, 101, 4))
        self.assertLess(encoder.frames[-1], 3000)
        self.assertEqual(encoder.config.max_source_positions, 1500)
        self.assertIs(encoder.embed_positions, embedding)
        encoder.fail = True
        with self.assertRaisesRegex(RuntimeError, "test failure"):
            encode(torch.zeros(1, 32000))
        self.assertEqual(encoder.config.max_source_positions, 1500)
        self.assertIs(encoder.embed_positions, embedding)


if __name__ == "__main__":
    unittest.main()
