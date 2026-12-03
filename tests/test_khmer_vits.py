"""Local VITS must remain local through normal, story and subtitle generation."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import tempfile
from threading import Barrier, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from modules.khmer_vits import KhmerVitsError
from modules import khmer_vits
from modules.text_to_speech import TextToSpeech, TextToSpeechError, KIRI_VOICES
from modules.voice_batch import generate_voice_batch


def write_audio(text, voice, path, *args):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(22050)
        wav.writeframes(b"\x01\x00" * 11025)


class KhmerVitsIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tts = TextToSpeech(engine="khmer-vits", api_key="unused-test-key")
        self.label = next(iter(KIRI_VOICES))

    def tearDown(self):
        self.temp.cleanup()

    def test_local_delivery_uses_selected_speaker_even_with_kiri_key(self):
        with patch("modules.khmer_vits.synthesize_to_file", side_effect=write_audio) as local, \
                patch.object(self.tts, "_generate_kiri") as kiri, \
                patch.object(self.tts, "_generate_edge_tts") as edge:
            for label, name in KIRI_VOICES.items():
                result = self.tts.generate("សួស្តី", label, 1.25, 2,
                                           out_path=str(self.root / f"{name}.wav"))
                self.assertEqual(local.call_args.args[1], name)
                self.assertEqual(local.call_args.args[3:5], (1.25, 2))
                self.assertEqual(result.engine_used, "khmer-vits")
                self.assertAlmostEqual(result.duration_sec, 0.5)
            kiri.assert_not_called()
            edge.assert_not_called()

    def test_local_failure_never_substitutes_an_online_speaker(self):
        with patch("modules.khmer_vits.synthesize_to_file", side_effect=KhmerVitsError("Bad checkpoint")), \
                patch.object(self.tts, "_generate_edge_tts") as edge:
            with self.assertRaisesRegex(TextToSpeechError, "Bad checkpoint"):
                self.tts.generate("សួស្តី", self.label)
            edge.assert_not_called()

    def test_story_fast_path_does_not_bypass_vits_for_edge(self):
        with patch("modules.khmer_vits.synthesize_to_file", side_effect=write_audio) as local, \
                patch("modules.edge_speech.synthesize_edge_segments") as edge:
            result = self.tts.generate_with_pacing(
                "សួស្តី។ តើអ្នកសុខសប្បាយទេ?", self.label,
                out_path=str(self.root / "story.wav"), pacing_mode="story")
            self.assertEqual(local.call_count, 2)
            self.assertGreater(result.duration_sec, 0.5)
            edge.assert_not_called()

    def test_subtitle_model_revision_invalidates_cached_audio(self):
        tts = SimpleNamespace(engine="khmer-vits", api_key="", generate=lambda text, voice, speed, pitch,
                              out_path, progress_cb: write_audio(text, voice, out_path))
        first = generate_voice_batch(["សួស្តី"], tts, self.label, cache_dir=self.root)
        cached = generate_voice_batch(["សួស្តី"], tts, self.label, cache_dir=self.root)
        self.assertEqual(cached.reused, 1)
        tts.api_key = "changed-unused-kiri-key"
        self.assertEqual(generate_voice_batch(["សួស្តី"], tts, self.label,
                                             cache_dir=self.root).reused, 1)
        with patch("modules.khmer_vits.CACHE_ID", "new-model-revision"):
            updated = generate_voice_batch(["សួស្តី"], tts, self.label, cache_dir=self.root)
        self.assertEqual(updated.reused, 0)
        self.assertNotEqual(first.audio_paths, updated.audio_paths)

    def test_six_and_eight_subtitles_start_together_and_keep_row_mapping(self):
        for workers in (6, 8):
            barrier = Barrier(workers)

            def generate(text, voice, speed, pitch, out_path, progress_cb):
                barrier.wait(timeout=5)
                Path(out_path).write_bytes(b"ID3" + text.encode() + b"\0" * 1024)

            tts = SimpleNamespace(engine="khmer-vits", api_key="", generate=generate)
            texts = [f"subtitle {i}" for i in range(workers)]
            with patch("modules.khmer_vits.max_parallel_requests", return_value=8):
                result = generate_voice_batch(texts, tts, self.label, max_workers=workers,
                                              cache_dir=self.root / str(workers))
            self.assertFalse(result.errors)
            for text, path in zip(texts, result.audio_paths):
                self.assertIn(text.encode(), Path(path).read_bytes())

    def test_shared_vits_model_actually_runs_eight_inferences_together(self):
        import numpy as np
        import torch  # Import before patch.dict restores the module registry.
        barrier = Barrier(8)
        voices = list(khmer_vits.SPEAKERS)
        model = (object(), {"sample_rate": 22050}, object(), list(khmer_vits.SPEAKERS.values()))
        seen = []
        guard = Lock()

        def synthesize(generator, tokenizer, hp, text, speaker, length_scale):
            with guard:
                seen.append((generator, text, speaker, length_scale))
            barrier.wait(timeout=5)
            return np.full(11025, 0.1 + speaker * 0.1, dtype=np.float32)

        inference = SimpleNamespace(synthesize=synthesize, split_sentences=lambda text: [text])
        normalizer = SimpleNamespace(normalize_khmer=lambda text: text)
        with patch.dict("sys.modules", {"khmer_vits.inference": inference, "khmer_vits.text": normalizer}), \
                patch.object(khmer_vits, "_PARALLEL_LIMIT", None), \
                patch.object(khmer_vits, "_INFERENCE_SLOTS", None), \
                patch.object(khmer_vits.os, "cpu_count", return_value=16), \
                patch("torch.cuda.is_available", return_value=False), \
                patch.object(khmer_vits, "_load_model", return_value=model):
            def run(index):
                path = self.root / f"parallel_{index}.wav"
                khmer_vits.synthesize_to_file(f"line {index}", voices[index % 2], str(path), speed=1.25)
                return path
            with ThreadPoolExecutor(max_workers=8) as pool:
                paths = list(pool.map(run, range(8)))
            self.assertEqual(len(seen), 8)
            self.assertTrue(all(item[0] is model[0] for item in seen))
            self.assertEqual({item[2] for item in seen}, {0, 1})
            self.assertTrue(all(item[3] == 0.8 for item in seen))
            for path in paths:
                with wave.open(str(path), "rb") as wav:
                    self.assertEqual(wav.getnframes(), 11025)

    def test_eight_workers_initialize_the_shared_model_only_once(self):
        import torch
        import time
        bundle = (object(), {}, object(), [])

        def load_generator(*args, **kwargs):
            time.sleep(0.02)
            return bundle

        inference = SimpleNamespace(load_generator=load_generator)
        with patch.dict("sys.modules", {"khmer_vits.inference": inference}), \
                patch.object(khmer_vits, "_MODEL", None), \
                patch.object(khmer_vits, "ensure_model", return_value=khmer_vits.CHECKPOINT) as ensure, \
                patch("torch.cuda.is_available", return_value=False), \
                patch("torch.set_num_threads"):
            with ThreadPoolExecutor(max_workers=8) as pool:
                loaded = list(pool.map(lambda _: khmer_vits._load_model(lambda message: None), range(8)))
            ensure.assert_called_once()
            self.assertTrue(all(item is bundle for item in loaded))

    def test_story_completing_out_of_order_still_joins_in_script_order(self):
        import numpy as np
        from threading import Event
        finished_second = Event()

        def synthesize(text, voice, path, *args):
            if text.startswith("សួស្តី"):
                self.assertTrue(finished_second.wait(5), "Story was serialized")
                sample = 1000
            else:
                sample = 2000
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(22050)
                wav.writeframes(np.full(11025, sample, dtype="<i2").tobytes())
            if sample == 2000:
                finished_second.set()

        with patch("modules.khmer_vits.synthesize_to_file", side_effect=synthesize), \
                patch("modules.khmer_vits.pacing_workers", return_value=8):
            path = self.root / "ordered.wav"
            self.tts.generate_with_pacing("សួស្តី។ អរគុណ។", self.label,
                                          out_path=str(path), pacing_mode="story")
        with wave.open(str(path), "rb") as wav:
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
            self.assertEqual(samples[int(wav.getframerate() * 0.25)], 1000)
            self.assertEqual(samples[int(wav.getframerate() * 0.75)], 2000)


if __name__ == "__main__":
    unittest.main()
