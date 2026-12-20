"""A failed subtitle must not discard successful speech or restart a batch."""

from pathlib import Path
import tempfile
from threading import Barrier, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from modules.text_to_speech import EdgeSpeechUnavailable, SpeechServiceUnavailable
from modules.voice_batch import generate_voice_batch, generate_cached_voice, VoiceBatchResult
from modules.speech_retry import VoiceRetryPolicy
from ui.subtitle_page import SubtitlePage


class VoiceBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.calls = []
        self.tts = SimpleNamespace(engine="edge-tts", api_key="", generate=self.generate)
        self.policy = VoiceRetryPolicy(connection_delay=0, rate_limit_delay=0)

    def tearDown(self):
        self.temp.cleanup()

    def generate(self, text, voice, speed, pitch, out_path, progress_cb):
        self.calls.append(text)
        Path(out_path).write_bytes(b"ID3" + b"\x00" * 1024)

    def run_batch(self, texts, **kwargs):
        kwargs.setdefault("retry_policy", self.policy)
        return generate_voice_batch(texts, self.tts, "female", cache_dir=self.root, **kwargs)

    def test_line_18_of_36_failure_saves_35_and_resume_requests_only_line_18(self):
        texts = [f"subtitle {index}" for index in range(1, 37)]

        def fail_18(text, *args, **kwargs):
            if text == "subtitle 18":
                self.calls.append(text)
                raise EdgeSpeechUnavailable("No audio", failure_kind="no_audio")
            self.generate(text, *args, **kwargs)

        self.tts.generate = fail_18
        result = self.run_batch(texts)
        self.assertEqual(sum(path is not None for path in result.audio_paths), 35)
        self.assertEqual(list(result.errors), [17])
        self.assertEqual(set(self.calls), set(texts))
        self.calls.clear()
        # Simulate reopening the application: no in-memory cache is needed.
        self.tts = SimpleNamespace(engine="edge-tts", api_key="", generate=self.generate)
        resumed = self.run_batch(texts)
        self.assertEqual(self.calls, ["subtitle 18"])
        self.assertEqual(resumed.reused, 35)
        self.assertFalse(resumed.errors)
        self.assertTrue(all(resumed.audio_paths))
        self.assertEqual(list(self.root.glob("voice_pending_*")), [])

    def test_duplicates_and_blank_lines_preserve_row_alignment(self):
        result = self.run_batch(["first", "", "first", "second"])
        self.assertEqual(sorted(self.calls), ["first", "second"])
        self.assertIsNone(result.audio_paths[1])
        self.assertEqual(result.audio_paths[0], result.audio_paths[2])
        self.assertNotEqual(result.audio_paths[0], result.audio_paths[3])

    def test_changed_text_speed_pitch_voice_engine_or_key_misses_cache(self):
        self.run_batch(["original"])
        self.run_batch(["original"])
        self.assertEqual(len(self.calls), 1)
        self.run_batch(["edited"])
        self.run_batch(["original"], speed=1.1)
        self.run_batch(["original"], pitch=1.0)
        generate_voice_batch(["original"], self.tts, "male", cache_dir=self.root)
        self.tts.engine = "kiri-tts"
        self.run_batch(["original"])
        self.tts.api_key = "private-test-key"
        self.run_batch(["original"])
        self.assertEqual(len(self.calls), 7)
        self.assertFalse(any("private" in path.name for path in self.root.iterdir()))

    def test_corrupt_cache_and_partial_failed_files_are_not_reused(self):
        first = self.run_batch(["first"])
        Path(first.audio_paths[0]).write_bytes(b"bad data" * 200)
        self.run_batch(["first"])
        self.assertEqual(len(self.calls), 2)

        def partial(text, voice, speed, pitch, out_path, progress_cb):
            Path(out_path).write_bytes(b"ID3" + b"\x00" * 1024)
            raise EdgeSpeechUnavailable("Interrupted", failure_kind="connection")

        self.tts.generate = partial
        result = self.run_batch(["failed"])
        self.assertIsNone(result.audio_paths[0])
        self.assertEqual(len(list(self.root.glob("*.mp3"))), 1)
        self.assertEqual(list(self.root.glob("voice_pending_*")), [])

    def test_four_edge_requests_overlap_and_results_stay_in_original_order(self):
        barrier, lock = Barrier(4), Lock()
        active, peak = 0, 0

        def generate(text, *args, **kwargs):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            barrier.wait(timeout=3)
            self.generate(text, *args, **kwargs)
            with lock:
                active -= 1

        self.tts.generate = generate
        result = self.run_batch(["first", "second", "third", "fourth"])
        self.assertEqual(peak, 4)
        self.assertFalse(result.errors)
        self.assertTrue(all(result.audio_paths))

    def test_service_outage_is_bounded_instead_of_retrying_every_line(self):
        def unavailable(*args, **kwargs):
            self.calls.append(args[0])
            raise EdgeSpeechUnavailable("offline", failure_kind="connection")

        self.tts.generate = unavailable
        result = self.run_batch([f"line {i}" for i in range(36)])
        self.assertLessEqual(len(self.calls), 7)
        self.assertEqual(len(result.errors), 36)
        self.assertFalse(any(result.audio_paths))

    def test_sustained_no_audio_outage_throttles_and_defers_remaining_rows(self):
        def all_no_audio(text, *args, **kwargs):
            self.calls.append(text)
            raise EdgeSpeechUnavailable("Microsoft completed this request without audio.", failure_kind="no_audio")

        self.tts.generate = all_no_audio
        with patch("modules.voice_batch.sleep"):
            result = generate_voice_batch(
                [f"line {i}" for i in range(40)],
                self.tts,
                "male",
                cache_dir=self.root,
                retry_policy=VoiceRetryPolicy(connection_delay=0.4, rate_limit_delay=3.0),
            )
        self.assertEqual(len(result.errors), 40)
        self.assertGreater(len(result.deferred), 25)
        self.assertLess(len(self.calls), 60)

    def test_persistent_rate_limit_uses_only_bounded_recovery_requests(self):
        def limited(*args, **kwargs):
            self.calls.append(args[0])
            raise EdgeSpeechUnavailable("429", failure_kind="rate_limit")

        self.tts.generate = limited
        result = self.run_batch([f"line {i}" for i in range(36)])
        self.assertLessEqual(len(self.calls), 6)
        self.assertEqual(len(result.errors), 36)
        self.assertGreater(len(result.deferred), 20)

    def test_kiri_credit_key_errors_stop_and_rate_limit_recovery_is_bounded(self):
        self.tts.engine = "kiri-tts"
        self.tts.api_key = "test-key"
        for kind in ("quota", "auth", "rate_limit"):
            self.calls.clear()
            def unavailable(text, *args, **kwargs):
                self.calls.append(text)
                raise SpeechServiceUnavailable("Kiri unavailable", failure_kind=kind)
            self.tts.generate = unavailable
            result = self.run_batch([f"line {i}" for i in range(36)])
            self.assertLessEqual(len(self.calls), 2 if kind in {"quota", "auth"} else 6)
            self.assertEqual(len(result.errors), 36)

    def test_plan_fallback_does_not_change_cache_identity_between_batches(self):
        self.tts.engine = "kiri-tts"
        self.tts.api_key = "test-key"
        def fallback(text, *args, **kwargs):
            self.tts._kiri_rejected_key = self.tts.api_key
            self.generate(text, *args, **kwargs)
        self.tts.generate = fallback
        self.run_batch(["first", "second"], speed=.95)
        self.calls.clear()
        result = self.run_batch(["first", "second"], speed=.95)
        self.assertEqual(result.reused, 2)
        self.assertEqual(self.calls, [])

    def test_single_regeneration_updates_cache_and_failed_regeneration_keeps_previous_audio(self):
        result = self.run_batch(["first"])
        path = Path(result.audio_paths[0])

        def fresh(text, voice, speed, pitch, out_path, progress_cb):
            Path(out_path).write_bytes(b"ID3fresh" + b"\x00" * 1024)

        self.tts.generate = fresh
        regenerated = generate_cached_voice("first", self.tts, "female", cache_dir=self.root, retry_policy=self.policy)
        self.assertEqual(regenerated.file_path, str(path))
        self.assertTrue(path.read_bytes().startswith(b"ID3fresh"))
        self.tts.generate = Mock(side_effect=EdgeSpeechUnavailable("offline"))
        resumed = self.run_batch(["first"])
        self.assertEqual(resumed.reused, 1)
        self.tts.generate.assert_not_called()
        with self.assertRaisesRegex(Exception, "offline"):
            generate_cached_voice("first", self.tts, "female", cache_dir=self.root, retry_policy=self.policy)
        self.assertTrue(path.read_bytes().startswith(b"ID3fresh"))


class SubtitleVoiceResultTests(unittest.TestCase):
    def test_large_partial_result_distinguishes_waiting_rows_and_shows_real_ids_in_details(self):
        page = SimpleNamespace(
            subtitle_lines=[SimpleNamespace(index=i + 101, status="Pending") for i in range(75)],
            _voice_batch_settings=("female", 1.0), _refresh_subtitle_table=Mock(), log=Mock(),
            _current_dub_signature=Mock(return_value=None),
        )
        result = VoiceBatchResult(["ready.mp3"] * 20 + [None] * 55,
                                  {i: "HTTP 429: rate limit" for i in range(20, 75)},
                                  deferred=set(range(24, 75)))
        with patch("ui.subtitle_page.QMessageBox") as dialog:
            SubtitlePage._on_generate_all_done(page, result)
        text = dialog.return_value.setText.call_args.args[0]
        details = dialog.return_value.setDetailedText.call_args.args[0]
        self.assertIn("HTTP 429", text)
        self.assertLess(len(text), 650)
        self.assertIn("ID 175: HTTP 429", details)
        self.assertIn("Failed", page.subtitle_lines[20].status)
        self.assertIn("Waiting", page.subtitle_lines[24].status)
        self.assertEqual(page.subtitle_lines[0].status, "Generated")

    def test_partial_result_shows_warning_and_keeps_successful_paths(self):
        page = SimpleNamespace(
            subtitle_lines=[SimpleNamespace(status="Pending") for _ in range(3)],
            _voice_batch_settings=("female", 1.0),
            _refresh_subtitle_table=Mock(), log=Mock(),
            _current_dub_signature=Mock(return_value=None),
        )
        result = VoiceBatchResult(["first.mp3", None, "third.mp3"], {1: "no audio"}, reused=1)
        with patch("ui.subtitle_page.QMessageBox") as dialog:
            SubtitlePage._on_generate_all_done(page, result)
        self.assertEqual(page._line_audio_paths, result.audio_paths)
        self.assertEqual(page.subtitle_lines[0].status, "Generated")
        self.assertIn("Failed", page.subtitle_lines[1].status)
        self.assertEqual(page.subtitle_lines[2].status, "Generated")
        dialog.information.assert_not_called()
        dialog.return_value.exec.assert_called_once()
        self.assertIn("no audio", dialog.return_value.setText.call_args.args[0])
        self.assertIn("ID 2: no audio", dialog.return_value.setDetailedText.call_args.args[0])

    def test_merge_requires_all_nonempty_lines_to_have_audio(self):
        page = SimpleNamespace(
            subtitle_lines=[SimpleNamespace(source_text="one", khmer_text=""), SimpleNamespace(source_text="two", khmer_text="")],
            _line_audio_paths=[__file__, None], video_path="video.mp4", _warn=Mock(), _run_task=Mock(),
        )
        SubtitlePage.on_merge_audio(page)
        page._warn.assert_called_once()
        page._run_task.assert_not_called()

    def test_edit_invalidates_only_that_line_and_derived_track(self):
        page = SimpleNamespace(subtitle_lines=[SimpleNamespace(status="Generated") for _ in range(2)],
                               _line_audio_paths=["one.mp3", "two.mp3"], _dubbed_audio_path="track.wav")
        SubtitlePage._invalidate_line_audio(page, 1)
        self.assertEqual(page._line_audio_paths, ["one.mp3", None])
        self.assertEqual(page.subtitle_lines[1].status, "Pending")
        self.assertIsNone(page._dubbed_audio_path)


if __name__ == "__main__":
    unittest.main()
