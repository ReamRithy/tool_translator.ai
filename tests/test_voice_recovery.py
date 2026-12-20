"""Recover transient speech failures without cloud calls or real retry delays."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from pathlib import Path
import tempfile
from threading import Barrier, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
from edge_tts.exceptions import ConnectionClosedBeforeAudio, IncompleteAudio, NoAudioReceived

from modules.speech_retry import VoiceRetryPolicy, retry_after_seconds
from modules.text_to_speech import TextToSpeech, SpeechServiceUnavailable, EdgeSpeechUnavailable
from modules.voice_catalog import DEFAULT_VOICE
from modules.voice_batch import generate_voice_batch


class VoiceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.policy = VoiceRetryPolicy(connection_delay=0, rate_limit_delay=0)
        self.counts = Counter()
        self.lock = Lock()
        self.tts = SimpleNamespace(engine="edge-tts", api_key="", generate=self.success)

    def tearDown(self):
        self.temp.cleanup()

    def success(self, text, voice, speed, pitch, out_path, progress_cb):
        Path(out_path).write_bytes(b"ID3" + text.encode() + b"\0" * 1024)

    def batch(self, texts, **kwargs):
        kwargs.setdefault("retry_policy", self.policy)
        return generate_voice_batch(texts, self.tts, "same requested voice", cache_dir=self.root, **kwargs)

    def test_75_row_batch_recovers_intermittent_failures_without_regenerating_successes(self):
        texts = [f"subtitle {index:02d}" for index in range(75)]
        def generate(text, *args, **kwargs):
            with self.lock:
                self.counts[text] += 1
                attempt = self.counts[text]
            if int(text[-2:]) % 3 == 0 and attempt == 1:
                raise EdgeSpeechUnavailable("temporary empty response", failure_kind="no_audio")
            self.success(text, *args, **kwargs)
        self.tts.generate = generate
        result = self.batch(texts)
        self.assertFalse(result.errors)
        self.assertEqual(result.recovered, 25)
        self.assertEqual(sum(self.counts.values()), 100)
        for index, path in enumerate(result.audio_paths):
            self.assertIn(texts[index].encode(), Path(path).read_bytes())
        self.counts.clear()
        resumed = self.batch(texts)
        self.assertEqual(resumed.reused, 75)
        self.assertFalse(self.counts)

    def test_real_edge_batch_uses_three_requests_instead_of_nested_provider_retries(self):
        tts = TextToSpeech(engine="edge-tts")
        for error_type in (ConnectionClosedBeforeAudio, IncompleteAudio, NoAudioReceived):
            calls, progress = [], []

            def communicate(text, voice, **kwargs):
                calls.append((text, voice, kwargs))

                async def save(path):
                    Path(path).write_bytes(b"partial response")
                    raise error_type("interrupted speech")

                return SimpleNamespace(save=save)

            with self.subTest(error=error_type.__name__), \
                    patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate):
                result = generate_voice_batch(
                    ["សួស្តី"], tts, DEFAULT_VOICE, max_workers=1,
                    retry_policy=self.policy, progress_cb=progress.append,
                    cache_dir=self.root / error_type.__name__,
                )
                self.assertEqual(len(calls), self.policy.max_attempts)
                self.assertEqual(result.attempts, {0: self.policy.max_attempts})
                self.assertEqual(set(result.errors), {0})
                self.assertFalse(any("Speech retry (" in msg for msg in progress))
                self.assertTrue(all(call[2]["max_retries"] == 0 for call in calls))
                self.assertFalse(list((self.root / error_type.__name__).glob("*.mp3")))

    def test_edge_connection_failure_releases_worker_for_other_lines_before_recovery(self):
        calls, progress = [], []

        def communicate(text, voice, **kwargs):
            calls.append(text)

            async def save(path):
                if len(calls) == 1:
                    raise ConnectionClosedBeforeAudio("closed before audio")
                Path(path).write_bytes(b"ID3" + text.encode() + b"\0" * 1024)

            return SimpleNamespace(save=save)

        with patch("modules.edge_speech.edge_tts.Communicate", side_effect=communicate):
            result = generate_voice_batch(
                ["a longer passage", "short"], TextToSpeech(engine="edge-tts"), DEFAULT_VOICE,
                max_workers=1, retry_policy=self.policy, cache_dir=self.root,
                progress_cb=progress.append,
            )
        self.assertFalse(result.errors)
        self.assertEqual(calls, ["a longer passage", "short", "a longer passage"])
        self.assertEqual(result.recovered, 1)
        self.assertTrue(any("Retrying missing speech (2/3)" in msg for msg in progress))

    def test_429_waits_for_retry_after_then_resumes_remaining_rows(self):
        times, delays = {"now": 0}, []
        def generate(text, *args, **kwargs):
            self.counts[text] += 1
            if sum(self.counts.values()) == 1:
                raise EdgeSpeechUnavailable("rate limited", failure_kind="rate_limit", retry_after=7)
            self.success(text, *args, **kwargs)
        def sleep(seconds):
            delays.append(seconds)
            times["now"] += seconds
        self.tts.generate = generate
        with patch("modules.voice_batch.monotonic", side_effect=lambda: times["now"]), \
                patch("modules.voice_batch.sleep", side_effect=sleep):
            result = self.batch(["first", "other", "third"], max_workers=1)
        self.assertFalse(result.errors)
        self.assertEqual(delays, [7])
        self.assertEqual(result.recovered, 1)
        self.assertEqual(sum(self.counts.values()), 4)

    def test_burst_failures_reduce_parallelism_to_one_for_the_rest_of_the_batch(self):
        barrier = Barrier(4)
        state = {"started": 0, "active": 0, "recovery_peak": 0}
        def generate(text, *args, **kwargs):
            with self.lock:
                state["started"] += 1
                ordinal = state["started"]
                state["active"] += 1
                if ordinal > 4:
                    state["recovery_peak"] = max(state["recovery_peak"], state["active"])
            try:
                if ordinal <= 4:
                    barrier.wait(3)
                    raise EdgeSpeechUnavailable("connection interrupted", failure_kind="connection")
                self.success(text, *args, **kwargs)
            finally:
                with self.lock:
                    state["active"] -= 1
        self.tts.generate = generate
        result = self.batch([f"line {i:02d}" for i in range(30)], max_workers=8)
        self.assertFalse(result.errors)
        self.assertEqual(result.recovered, 4)
        self.assertEqual(state["recovery_peak"], 1)

    def test_one_permanently_empty_passage_does_not_block_other_healthy_rows(self):
        def generate(text, *args, **kwargs):
            self.counts[text] += 1
            if text == "bad passage":
                raise EdgeSpeechUnavailable("no audio for this passage", failure_kind="no_audio")
            self.success(text, *args, **kwargs)
        self.tts.generate = generate
        result = self.batch(["good", "bad passage", "other"], max_workers=1)
        self.assertEqual(set(result.errors), {1})
        self.assertEqual(self.counts["bad passage"], 3)
        self.assertEqual(sum(bool(path) for path in result.audio_paths), 2)
        self.assertFalse(result.deferred)

    def test_50_empty_first_responses_do_not_leave_38_rows_unrequested(self):
        texts = [f"subtitle {i:02d}" for i in range(50)]
        def generate(text, *args, **kwargs):
            self.counts[text] += 1
            if self.counts[text] == 1:
                raise EdgeSpeechUnavailable("empty response", failure_kind="no_audio")
            self.success(text, *args, **kwargs)
        self.tts.generate = generate
        result = self.batch(texts, max_workers=1)
        self.assertFalse(result.errors)
        self.assertFalse(result.deferred)
        self.assertEqual(result.recovered, 50)
        self.assertEqual(set(self.counts.values()), {2})
        self.assertEqual(sum(bool(path) for path in result.audio_paths), 50)

    def test_many_unreadable_passages_are_bounded_and_do_not_skip_other_rows(self):
        texts = [f"bad passage {i:02d}" for i in range(20)] + ["readable passage"]
        def generate(text, *args, **kwargs):
            self.counts[text] += 1
            if text.startswith("bad"):
                raise EdgeSpeechUnavailable("unreadable", failure_kind="no_audio")
            self.success(text, *args, **kwargs)
        self.tts.generate = generate
        result = self.batch(texts, max_workers=1)
        self.assertFalse(result.deferred)
        self.assertEqual(set(result.errors), set(range(20)))
        self.assertTrue(result.audio_paths[-1])
        self.assertTrue(all(self.counts[text] == self.policy.max_attempts for text in texts[:-1]))
        self.assertEqual(self.counts[texts[-1]], 1)

    def test_persistent_outage_stops_after_bounded_checks_and_marks_unrequested_rows_waiting(self):
        self.tts.generate = Mock(side_effect=EdgeSpeechUnavailable("offline", failure_kind="connection"))
        result = self.batch([f"line {i:02d}" for i in range(75)])
        self.assertLessEqual(self.tts.generate.call_count, 6)
        self.assertEqual(len(result.errors), 75)
        self.assertGreaterEqual(len(result.deferred), 69)
        self.assertTrue(all(index not in result.attempts for index in result.deferred))

    def test_long_server_wait_is_not_shortened_or_retried_early(self):
        self.tts.generate = Mock(side_effect=SpeechServiceUnavailable("429", failure_kind="rate_limit", retry_after=120))
        with patch("modules.voice_batch.sleep") as sleep:
            result = self.batch(["one", "two", "three"], max_workers=1)
        self.tts.generate.assert_called_once()
        sleep.assert_not_called()
        # The longest passage is submitted first; the shorter rows were never sent.
        self.assertEqual(result.deferred, {0, 1})
        self.assertIn("120s", result.errors[2])

    def test_permanent_auth_or_unconfirmed_request_is_not_resubmitted(self):
        for kind in ("auth", "quota", "connection"):
            with self.subTest(kind=kind):
                self.tts.generate = Mock(side_effect=SpeechServiceUnavailable("check account", failure_kind=kind, retryable=False))
                result = self.batch([kind + " one", kind + " two"], max_workers=1)
                self.tts.generate.assert_called_once()
                self.assertEqual(len(result.errors), 2)

    def test_report_preserves_error_reasons_and_redacts_api_key(self):
        self.tts.api_key = "private-key-123"
        self.tts.generate = Mock(side_effect=SpeechServiceUnavailable("Invalid private-key-123", failure_kind="auth"))
        result = self.batch(["private script"], max_workers=1)
        report_text = Path(result.report_path).read_text(encoding="utf-8")
        report = json.loads(report_text)
        self.assertNotIn(self.tts.api_key, report_text)
        self.assertNotIn("private script", report_text)
        self.assertEqual(report["errors"]["1"], "Invalid [redacted]")

    def test_intermittent_connection_drops_never_stall_or_defer_remaining_lines(self):
        texts = [f"subtitle {index:02d}" for index in range(60)]

        def generate(text, *args, **kwargs):
            with self.lock:
                self.counts[text] += 1
                attempt = self.counts[text]
            # Fail 1st attempt on every 2nd line; successes are interleaved so outage is non-consecutive.
            if int(text[-2:]) % 2 == 0 and attempt == 1:
                raise EdgeSpeechUnavailable("Microsoft closed the connection", failure_kind="connection")
            self.success(text, *args, **kwargs)

        self.tts.generate = generate
        with patch("modules.voice_batch.sleep") as sleep:
            result = self.batch(texts, max_workers=8)
        self.assertFalse(result.errors)
        self.assertFalse(result.deferred)
        self.assertEqual(result.recovered, 30)
        self.assertEqual(sum(bool(p) for p in result.audio_paths), 60)
        sleep.assert_not_called()

    def test_sustained_interrupted_burst_backs_off_instead_of_deferring_remaining_lines(self):
        texts = [f"subtitle {index:03d}" for index in range(125)]
        calls = 0

        def generate(text, *args, **kwargs):
            nonlocal calls
            with self.lock:
                calls += 1
                seq = calls
            # Simulate 20 consecutive WebSocket drops (lines 21..40) mid-batch, then recovery.
            if 20 < seq <= 40:
                raise EdgeSpeechUnavailable(
                    "Microsoft closed the connection before complete speech arrived.",
                    failure_kind="connection", interrupted=True,
                )
            self.success(text, *args, **kwargs)

        self.tts.generate = generate
        with patch("modules.voice_batch.sleep") as sleep:
            result = generate_voice_batch(texts, self.tts, "female", cache_dir=self.root, max_workers=8)
        self.assertFalse(result.errors)
        self.assertFalse(result.deferred)
        self.assertEqual(sum(bool(p) for p in result.audio_paths), 125)
        self.assertTrue(sleep.called)


class SpeechProviderRecoveryTests(unittest.TestCase):
    def test_retry_after_parses_seconds_and_http_dates(self):
        now = datetime(2026, 11, 27, tzinfo=timezone.utc)
        self.assertEqual(retry_after_seconds("12"), 12)
        self.assertEqual(retry_after_seconds(format_datetime(now + timedelta(seconds=15)), now=now), 15)
        for value in (None, "garbage", "nan", "inf"):
            self.assertIsNone(retry_after_seconds(value))

    def test_kiri_rate_limit_preserves_server_retry_after(self):
        tts = TextToSpeech(api_key="fake-test-key")
        response = Mock(status_code=429, headers={"Retry-After": "13"},
                        json=Mock(return_value={"detail": "Too many requests"}))
        with tempfile.TemporaryDirectory() as temp, \
                patch("modules.text_to_speech._requests.post", return_value=response):
            with self.assertRaises(SpeechServiceUnavailable) as error:
                tts._generate_kiri("សួស្តី", "Bosba", str(Path(temp) / "voice.mp3"), None)
        self.assertEqual(error.exception.failure_kind, "rate_limit")
        self.assertEqual(error.exception.retry_after, 13)

    def test_kiri_read_timeout_is_not_safe_to_resubmit_automatically(self):
        tts = TextToSpeech(api_key="fake-test-key")
        with tempfile.TemporaryDirectory() as temp, \
                patch("modules.text_to_speech._requests.post", side_effect=requests.exceptions.ReadTimeout):
            with self.assertRaises(SpeechServiceUnavailable) as error:
                tts._generate_kiri("សួស្តី", "Bosba", str(Path(temp) / "voice.mp3"), None)
        self.assertFalse(error.exception.retryable)

    def test_kiri_retries_existing_audio_download_without_another_paid_post(self):
        tts = TextToSpeech(api_key="fake-test-key")
        response = Mock(status_code=200, headers={"Content-Type": "application/json"},
                        json=Mock(return_value={"audio_url": "https://audio.invalid/completed.mp3"}))
        audio = Mock(content=b"ID3" + b"\0" * 1024)
        with tempfile.TemporaryDirectory() as temp, \
                patch("modules.text_to_speech._requests.post", return_value=response) as post, \
                patch("modules.text_to_speech._requests.get", side_effect=[requests.ConnectionError(), audio]) as get, \
                patch("modules.text_to_speech.sleep"):
            output = Path(temp) / "voice.mp3"
            tts._generate_kiri("សួស្តី", "Bosba", str(output), None)
            self.assertTrue(output.read_bytes().startswith(b"ID3"))
        post.assert_called_once()
        self.assertEqual(get.call_count, 2)

    def test_failed_download_is_bounded_and_cannot_trigger_another_speech_request(self):
        tts = TextToSpeech(api_key="fake-test-key")
        response = Mock(status_code=200, headers={"Content-Type": "application/json"},
                        json=Mock(return_value={"audio_url": "https://audio.invalid/completed.mp3"}))
        with tempfile.TemporaryDirectory() as temp, \
                patch("modules.text_to_speech._requests.post", return_value=response) as post, \
                patch("modules.text_to_speech._requests.get", side_effect=requests.ConnectionError()) as get, \
                patch("modules.text_to_speech.sleep"):
            with self.assertRaises(SpeechServiceUnavailable) as error:
                tts._generate_kiri("សួស្តី", "Bosba", str(Path(temp) / "voice.mp3"), None)
        post.assert_called_once()
        self.assertEqual(get.call_count, 3)
        self.assertFalse(error.exception.retryable)


if __name__ == "__main__":
    unittest.main()
