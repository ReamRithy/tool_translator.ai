"""Concurrency, connection pooling and duplicate-work regressions; no cloud calls."""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication

from modules.text_to_speech import KIRI_VOICES, TextToSpeech
from modules.voice_batch import generate_voice_batch, MAX_WORKERS
from ui.settings_page import SettingsPage


class VoicePerformanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def ramp(self, fallback=False):
        lock, release = threading.Lock(), threading.Event()
        started = active = peak = 0
        tts = SimpleNamespace(engine="kiri-tts" if fallback else "edge-tts",
                              api_key="test-key" if fallback else "")

        def generate(text, voice, speed, pitch, out_path, progress_cb):
            nonlocal started, active, peak
            with lock:
                started += 1
                ordinal = started
                active += 1
                peak = max(peak, active)
                if active == 8:
                    release.set()
            if ordinal > 12:
                if not release.wait(5):
                    raise AssertionError("Healthy requests never reached eight parallel workers")
            if fallback:
                tts._kiri_rejected_key = tts.api_key
            Path(out_path).write_bytes(b"ID3" + text.encode() + b"\0" * 1024)
            with lock:
                active -= 1

        tts.generate = generate
        texts = [f"line {index:03d}" for index in range(40)]
        result = generate_voice_batch(texts, tts, "voice", cache_dir=self.root, max_workers=MAX_WORKERS)
        self.assertEqual(peak, 8)
        self.assertFalse(result.errors)
        for text, path in zip(texts, result.audio_paths):
            self.assertIn(text.encode(), Path(path).read_bytes())

    def test_healthy_edge_ramps_to_eight_and_preserves_original_row_order(self):
        self.ramp()

    def test_kiri_fallback_adopts_edge_parallelism_during_the_same_batch(self):
        self.ramp(fallback=True)

    def test_user_worker_cap_is_respected(self):
        barrier = threading.Barrier(2)
        lock = threading.Lock()
        active = peak = 0
        def generate(text, voice, speed, pitch, out_path, progress_cb):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(active, peak)
            barrier.wait(timeout=4)
            Path(out_path).write_bytes(b"ID3" + b"\0" * 1024)
            with lock:
                active -= 1
        tts = SimpleNamespace(engine="edge-tts", api_key="", generate=generate)
        result = generate_voice_batch([f"line {i}" for i in range(12)], tts, "voice",
                                      cache_dir=self.root, max_workers=2)
        self.assertFalse(result.errors)
        self.assertEqual(peak, 2)

    def test_longer_work_starts_first_but_result_rows_keep_their_text(self):
        calls = []
        def generate(text, voice, speed, pitch, out_path, progress_cb):
            calls.append(text)
            Path(out_path).write_bytes(b"ID3" + text.encode() + b"\0" * 1024)
        tts = SimpleNamespace(engine="edge-tts", api_key="", generate=generate)
        texts = ["short", "a much longer subtitle passage", "middle text"]
        result = generate_voice_batch(texts, tts, "voice", cache_dir=self.root, max_workers=1)
        self.assertEqual(calls[0], texts[1])
        for text, path in zip(texts, result.audio_paths):
            self.assertIn(text.encode(), Path(path).read_bytes())

    def test_seed_clone_prefetches_only_two_base_voices_and_reports_the_actual_limit(self):
        barrier = threading.Barrier(2)
        messages = []
        def generate(text, voice, speed, pitch, out_path, progress_cb):
            barrier.wait(timeout=5)
            Path(out_path).write_bytes(b"ID3" + text.encode() + b"\0" * 1024)
        tts = SimpleNamespace(engine="seed-vc-clone", api_key="", generate=generate)
        result = generate_voice_batch([f"line {i}" for i in range(4)], tts, "voice",
                                      cache_dir=self.root, max_workers=8, progress_cb=messages.append)
        self.assertFalse(result.errors)
        self.assertIn("2 max workers", messages[0])
        self.assertIn("one converter", messages[0])

    def test_concurrent_batches_share_a_successful_identical_synthesis(self):
        started, finish = threading.Event(), threading.Event()
        calls = []
        def generate(text, voice, speed, pitch, out_path, progress_cb):
            calls.append(text)
            started.set()
            self.assertTrue(finish.wait(4))
            Path(out_path).write_bytes(b"ID3" + b"\0" * 1024)
        tts = SimpleNamespace(engine="edge-tts", api_key="", generate=generate)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(generate_voice_batch, ["same line"], tts, "voice", cache_dir=self.root)
            self.assertTrue(started.wait(2))
            second = pool.submit(generate_voice_batch, ["same line"], tts, "voice", cache_dir=self.root)
            finish.set()
            one, two = first.result(), second.result()
        self.assertEqual(calls, ["same line"])
        self.assertEqual(one.audio_paths, two.audio_paths)
        self.assertEqual(one.reused + two.reused, 1)

    def test_kiri_batch_reuses_two_actual_http_connections_and_closes_pools(self):
        ports, requests = set(), []
        lock = threading.Lock()
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            status = 200
            def log_message(self, *args):
                pass
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with lock:
                    ports.add(self.client_address[1])
                    requests.append(data["input"])
                time.sleep(.01)
                body = b"ID3" + b"\0" * 1024
                self.send_response(self.status)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tts = TextToSpeech(engine="kiri-tts", api_key="local-fixture-key")
        import requests as http
        real_session = http.Session
        sessions = []
        def create_session():
            session = real_session()
            session.trust_env = False
            session.close = Mock(wraps=session.close)
            sessions.append(session)
            return session
        try:
            with patch("modules.text_to_speech.KIRI_API_URL", f"http://127.0.0.1:{server.server_port}/speech"), \
                    patch("modules.text_to_speech._requests.Session", side_effect=create_session), \
                    patch.object(tts, "_get_audio_duration", side_effect=AssertionError("No per-row probe")):
                result = generate_voice_batch([f"សួស្តី {i}" for i in range(8)], tts, next(iter(KIRI_VOICES)), cache_dir=self.root)
            self.assertFalse(result.errors)
            self.assertEqual(len(requests), 8)
            self.assertEqual(len(ports), 2)
            self.assertEqual(len(sessions), 2)
            for session in sessions:
                session.close.assert_called_once()
            # A rejected batch must release its connection pools too.
            Handler.status = 401
            with patch("modules.text_to_speech.KIRI_API_URL", f"http://127.0.0.1:{server.server_port}/speech"), \
                    patch("modules.text_to_speech._requests.Session", side_effect=create_session):
                rejected = generate_voice_batch([f"failed {i}" for i in range(8)], tts, next(iter(KIRI_VOICES)),
                                                cache_dir=self.root / "failed")
            self.assertEqual(len(rejected.errors), 8)
            for session in sessions:
                session.close.assert_called_once()
        finally:
            server.shutdown()
            server.server_close()


class VoicePerformanceSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_fast_eight_is_default_and_user_can_persist_six_or_lower(self):
        database = Mock()
        database.get_setting.side_effect = lambda key, default="": default
        with patch("ui.settings_page.db", database):
            page = SettingsPage()
            self.assertEqual(page.generation_workers_combo.currentData(), 8)
            self.assertEqual(page.voice_mode_combo.currentData(), "online")
            page.generation_workers_combo.setCurrentIndex(page.generation_workers_combo.findData(6))
            database.save_setting.assert_called_with("voice_generation_workers", "6")
            page.generation_workers_combo.setCurrentIndex(page.generation_workers_combo.findData(2))
            database.save_setting.assert_called_with("voice_generation_workers", "2")
            self.assertEqual(page.voice_mode_combo.count(), 1)
            self.assertEqual(page.voice_combo.count(), 2)
            self.assertEqual(page.seed_speed_combo.currentData(), "fast")
            page.seed_speed_combo.setCurrentIndex(page.seed_speed_combo.findData("quality"))
            database.save_setting.assert_called_with("seed_voice_mode", "quality")
            page.close()
            page.deleteLater()
            self.app.processEvents()

    def test_all_three_standard_voice_menus_show_only_the_two_microsoft_voices(self):
        from modules.voice_catalog import VOICES
        from ui.voice_page import VoicePage
        from ui.subtitle_page import SubtitlePage
        database = Mock()
        database.get_setting.side_effect = lambda key, default="": default
        database.get_voice_profiles.return_value = []
        with patch("ui.settings_page.db", database), \
                patch("ui.voice_page.db", database), \
                patch("ui.subtitle_page.db", database), \
                patch("modules.database_manager.db", database), \
                patch("ui.subtitle_page.Translator"), patch("ui.subtitle_page.SpeechToText"):
            pages = [SettingsPage(), VoicePage(), SubtitlePage()]
            try:
                for page in pages:
                    combo = page.voice_combo
                    self.assertEqual([combo.itemText(i) for i in range(combo.count())], list(VOICES))
            finally:
                for page in pages:
                    page.close()
                    page.deleteLater()
                self.app.processEvents()


class VoiceSpeedOptimizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_original_microsoft_audio_skips_per_line_ffmpeg_and_probe(self):
        import shutil
        from modules.voice_catalog import DEFAULT_VOICE
        mp3 = self._valid_mp3()
        output = self.root / "original.mp3"
        tts = TextToSpeech(engine="online", api_key="unused-key")
        with patch("modules.edge_speech.synthesize_edge",
                   side_effect=lambda *a, **kw: shutil.copyfile(mp3, a[3])), \
                patch("modules.text_to_speech.subprocess.run",
                      side_effect=AssertionError("Unnecessary per-line FFmpeg")), \
                patch.object(tts, "_get_audio_duration",
                             side_effect=AssertionError("Unnecessary per-line probe")):
            result = tts.generate("សួស្តី", DEFAULT_VOICE, out_path=str(output),
                                  measure_duration=False)
        self.assertEqual(output.read_bytes(), mp3.read_bytes())
        self.assertEqual(result.engine_used, "edge-tts")

    def test_microsoft_cache_ignores_kiri_key_and_creates_no_kiri_sessions(self):
        from modules.voice_catalog import DEFAULT_VOICE
        tts = TextToSpeech(engine="online", api_key="first-key")
        def generate(text, voice, speed, pitch, out_path, progress_cb, **kwargs):
            Path(out_path).write_bytes(b"ID3" + b"\0" * 1024)
        with patch.object(tts, "generate", side_effect=generate) as speech, \
                patch.object(tts, "begin_batch_worker",
                             side_effect=AssertionError("Microsoft needs no Kiri session")):
            first = generate_voice_batch(["សួស្តី"], tts, DEFAULT_VOICE, cache_dir=self.root)
            tts.set_api_key("second-key")
            second = generate_voice_batch(["សួស្តី"], tts, DEFAULT_VOICE, cache_dir=self.root)
        self.assertEqual(speech.call_count, 1)
        self.assertEqual(first.audio_paths, second.audio_paths)
        self.assertEqual(second.reused, 1)

    def test_voice_generator_can_reuse_cache_and_explicit_regenerate_still_refreshes(self):
        from modules.voice_batch import generate_cached_voice
        from modules.voice_catalog import DEFAULT_VOICE
        tts = TextToSpeech(engine="online", api_key="unused")
        def generate(text, voice, speed, pitch, out_path, progress_cb, **kwargs):
            Path(out_path).write_bytes(b"ID3" + b"\0" * 1024)
        with patch.object(tts, "generate", side_effect=generate) as speech, \
                patch.object(tts, "_get_audio_duration", return_value=1.5):
            options = dict(cache_dir=self.root, force=False, measure_duration=True)
            first = generate_cached_voice("សួស្តី", tts, DEFAULT_VOICE, **options)
            second = generate_cached_voice("សួស្តី", tts, DEFAULT_VOICE, **options)
            self.assertEqual(speech.call_count, 1)
            generate_cached_voice("សួស្តី", tts, DEFAULT_VOICE, cache_dir=self.root)
            self.assertEqual(speech.call_count, 2)
        self.assertEqual(first.file_path, second.file_path)
        self.assertEqual(second.duration_sec, 1.5)
        self.assertEqual(second.engine_used, "edge-tts")

    def _valid_mp3(self, name="valid.mp3"):
        import numpy as np
        from modules.voice_cloning import SAMPLE_RATE, write_wav, _run_ffmpeg
        wav = self.root / (name + ".wav")
        mp3 = self.root / name
        write_wav(wav, (0.2 * np.sin(2 * np.pi * 220 * np.arange(SAMPLE_RATE // 2) / SAMPLE_RATE)).astype(np.float32))
        _run_ffmpeg(["-y", "-i", str(wav), "-c:a", "libmp3lame", str(mp3)])
        return mp3

    def test_story_pacing_synthesizes_sentences_concurrently_in_order(self):
        import asyncio
        import shutil
        mp3 = self._valid_mp3()
        order = []
        active = 0
        peak = 0
        all_started = None

        def communicate(text, voice, **kwargs):
            order.append(text)

            async def save(path):
                nonlocal active, peak, all_started
                if all_started is None:
                    all_started = asyncio.Event()
                active += 1
                peak = max(peak, active)
                if active >= 3:
                    all_started.set()
                await asyncio.wait_for(all_started.wait(), timeout=3)
                shutil.copyfile(mp3, path)
                active -= 1

            return SimpleNamespace(save=save)

        tts = TextToSpeech(engine="edge-tts")
        output = self.root / "story.wav"
        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate):
            result = tts.generate_with_pacing(
                "សួស្តី។ តើអ្នកសុខសប្បាយទេ? ល្អណាស់!",
                out_path=str(output),
                pacing_mode="story",
            )
        self.assertEqual(peak, 3)
        self.assertEqual(order, ["សួស្តី។", "តើអ្នកសុខសប្បាយទេ?", "ល្អណាស់!"])
        self.assertEqual(result.engine_used, "story")
        self.assertGreater(result.duration_sec, 1.0)

    def test_pitch_shifted_edge_voice_uses_single_postprocess_pass(self):
        import shutil
        import subprocess
        mp3 = self._valid_mp3()
        tts = TextToSpeech(engine="edge-tts")
        output = self.root / "preset.mp3"
        with patch("modules.edge_speech.synthesize_edge", side_effect=lambda *a, **kw: shutil.copyfile(mp3, a[3])), \
                patch("modules.text_to_speech.subprocess.run", wraps=subprocess.run) as run_cmd, \
                patch.object(tts, "_postprocess_edge_audio", wraps=tts._postprocess_edge_audio) as combined:
            tts.generate("សួស្តី", "ស្រី Bosba  (បូស្បា)", pitch_semitones=2,
                         out_path=str(output), measure_duration=False)
        combined.assert_called_once()
        self.assertEqual(run_cmd.call_count, 1)
        self.assertGreater(output.stat().st_size, 512)

    def test_cached_reference_and_identity_wav_export_skip_redundant_ffmpeg(self):
        import numpy as np
        from modules.voice_cloning import SAMPLE_RATE, write_wav, prepare_reference_cached, export_clone
        src = self.root / "ref.wav"
        write_wav(src, (0.3 * np.sin(2 * np.pi * 220 * np.arange(SAMPLE_RATE * 8) / SAMPLE_RATE)).astype(np.float32))
        cache_dir = self.root / "ref_cache"
        first = prepare_reference_cached(src, self.root / "prep1.wav", cache_dir=cache_dir)
        self.assertAlmostEqual(first.duration_sec, 8.0, places=1)
        with patch("modules.voice_cloning._run_ffmpeg", side_effect=AssertionError("Should reuse cached reference")):
            second = prepare_reference_cached(src, self.root / "prep2.wav", cache_dir=cache_dir)
            out = self.root / "clone_out.wav"
            export_clone(second.file_path, out, speed=1.0, pitch_semitones=0.0)
        self.assertTrue(out.is_file())
        self.assertGreater(out.stat().st_size, 1000)

    def test_intermittent_no_audio_does_not_throttle_to_one_or_abort_batch(self):
        from modules.text_to_speech import EdgeSpeechUnavailable
        lock = threading.Lock()
        attempts = {}
        active = peak_after_errors = saw_errors = 0

        def generate(text, voice, speed, pitch, out_path, progress_cb):
            nonlocal active, peak_after_errors, saw_errors
            with lock:
                attempts[text] = attempts.get(text, 0) + 1
                attempt = attempts[text]
                active += 1
                if saw_errors >= 5:
                    peak_after_errors = max(peak_after_errors, active)
            try:
                time.sleep(0.02)
                if attempt == 1 and int(text.split()[-1]) < 6:
                    with lock:
                        saw_errors += 1
                    raise EdgeSpeechUnavailable("No audio", failure_kind="no_audio")
                Path(out_path).write_bytes(b"ID3" + text.encode() + b"\0" * 1024)
            finally:
                with lock:
                    active -= 1

        tts = SimpleNamespace(engine="edge-tts", api_key="", generate=generate)
        texts = [f"line {i}" for i in range(20)]
        with patch("modules.voice_batch.sleep", side_effect=AssertionError("no_audio should not stall batch")):
            result = generate_voice_batch(texts, tts, "voice", cache_dir=self.root, max_workers=8)
        self.assertFalse(result.errors)
        self.assertEqual(result.recovered, 6)
        self.assertGreaterEqual(peak_after_errors, 4)


if __name__ == "__main__":
    unittest.main()
