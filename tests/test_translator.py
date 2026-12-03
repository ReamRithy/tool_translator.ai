"""Offline regression coverage for alignment, fast batches and API failures."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, call, patch
from threading import Barrier

from modules import translator as tr

KHMER = "សួស្តី"


class TranslatorTests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch.object(tr, "_load_gemini_key_from_db", return_value="test-key"),
            patch.object(tr, "_HAS_GEMINI", True),
            patch.object(tr, "_HAS_GOOGLE_TRANSLATE", True),
            patch.object(tr, "_HAS_OFFLINE_TRANSLATE", False),
            patch.object(tr, "_GOOGLE_NEXT_REQUEST", 0.0),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.translator = tr.Translator()

    def google_clock(self):
        clock = SimpleNamespace(now=100.0)

        def advance(seconds):
            clock.now += seconds

        self.enterContext(patch.object(tr.time, "monotonic", side_effect=lambda: clock.now))
        sleep = self.enterContext(patch.object(tr.time, "sleep", side_effect=advance))
        return clock, sleep

    def google_response(self, status=200, text=KHMER, headers=None):
        response = Mock(status_code=status, headers=headers or {})
        response.json.return_value = [[[text]]]
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        return response

    def response(self, rows, finish="STOP"):
        return SimpleNamespace(text=json.dumps({"translations": rows}),
                               candidates=[SimpleNamespace(finish_reason=finish)])

    def test_json_ids_preserve_multiline_and_out_of_order_results(self):
        client = Mock()
        client.models.generate_content.return_value = self.response([
            {"id": 1, "text": "អរគុណ\nសួស្តី"}, {"id": 0, "text": KHMER},
        ])
        with patch.object(tr, "_get_gemini_client", return_value=client):
            result = tr._gemini_translate_batch(["你好", "谢谢\n你好"], "zh-CN", "key")
        self.assertEqual(result, [KHMER, "អរគុណ\nសួស្តី"])
        args = client.models.generate_content.call_args.kwargs
        self.assertEqual(args["model"], tr.GEMINI_MODEL)
        self.assertEqual(args["config"].thinking_config.thinking_budget, 0)
        self.assertEqual(args["config"].response_mime_type, "application/json")

    def test_missing_item_does_not_shift_next_subtitle(self):
        client = Mock()
        client.models.generate_content.return_value = self.response([{"id": 1, "text": KHMER}])
        with patch.object(tr, "_get_gemini_client", return_value=client):
            self.assertEqual(tr._gemini_translate_batch(["一", "二"], "zh-CN", "key"), ["", KHMER])

    def test_duplicate_ids_and_truncated_responses_are_rejected(self):
        client = Mock()
        for rows, finish in (([{"id": 0, "text": KHMER}] * 2, "STOP"),
                             ([{"id": 0, "text": KHMER}], "MAX_TOKENS"),
                             ([{"id": True, "text": KHMER}], "STOP")):
            client.models.generate_content.return_value = self.response(rows, finish)
            with self.subTest(rows=rows, finish=finish), \
                    patch.object(tr, "_get_gemini_client", return_value=client), \
                    self.assertRaises(ValueError):
                tr._gemini_translate_batch(["你好"], "zh-CN", "key")

    def test_blanks_duplicates_khmer_and_numbers_keep_their_indices(self):
        progress = []
        with patch.object(tr, "_gemini_translate_batch", return_value=[KHMER]) as request, \
                patch.object(tr, "_gt_translate_one") as fallback:
            result = self.translator.translate_batch(["", "你好", "你好", KHMER, "123", "!!!"], "zh", progress.append)
        self.assertEqual(result, ["", KHMER, KHMER, KHMER, "123", "!!!"])
        request.assert_called_once_with(["你好"], "zh-CN", "test-key")
        fallback.assert_not_called()
        self.assertEqual(progress[-1], "Translating 6/6… (6 translated, 0 failed)")

    def test_completed_flash_translation_is_reused(self):
        with patch.object(tr, "_gemini_translate_batch", return_value=[KHMER]) as request:
            self.translator.translate("你好", "zh")
            self.assertEqual(self.translator.translate("你好", "zh"), ("zh-CN", KHMER))
        request.assert_called_once()
        self.assertEqual(self.translator.last_engine, "Gemini Flash")

    def test_key_change_invalidates_cached_results(self):
        with patch.object(tr, "_gemini_translate_batch", return_value=[KHMER]) as request:
            self.translator.translate("你好", "zh")
            self.translator.set_gemini_key("new-key")
            self.translator.translate("你好", "zh")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.args[-1], "new-key")

    def test_partial_batch_retries_only_missing_items(self):
        with patch.object(tr, "_gemini_translate_batch", return_value=[KHMER]) as request, \
                patch.object(tr, "_gt_translate_one", return_value="អរគុណ") as fallback:
            result = self.translator.translate_batch(["你好", "谢谢"], "zh")
        self.assertEqual(result, [KHMER, "អរគុណ"])
        fallback.assert_called_once_with("谢谢", "zh-CN", "km", progress_cb=ANY)
        self.assertIn("Google Translate", self.translator.last_engine)
        self.assertTrue(self.translator.last_warning)

    def test_quota_failure_does_not_repeat_gemini_for_every_line(self):
        error = RuntimeError("private-api-key-must-not-appear")
        error.code = 429
        with patch.object(tr, "_BATCH_CHUNK_SIZE", 1), \
                patch.object(tr, "_gemini_translate_batch", side_effect=error) as request, \
                patch.object(tr, "_gt_translate_one", return_value=KHMER):
            result = self.translator.translate_batch(["你好" + str(i) for i in range(10)], "zh")
        self.assertEqual(result, [KHMER] * 10)
        self.assertEqual(request.call_count, 2)
        self.assertIn("quota", self.translator.last_warning)
        self.assertNotIn("private-api-key", self.translator.last_warning)
        self.assertEqual(self.translator.last_engine, "Google Translate")

    def test_two_batches_can_run_together_without_reordering(self):
        barrier = Barrier(2)

        def translate(texts, lang, key):
            barrier.wait(timeout=5)
            return [KHMER + text[-1] for text in texts]

        with patch.object(tr, "_BATCH_CHUNK_SIZE", 1), \
                patch.object(tr, "_gemini_translate_batch", side_effect=translate):
            self.assertEqual(self.translator.translate_batch(["你好1", "你好2"], "zh"), [KHMER + "1", KHMER + "2"])

    def test_untranslated_chinese_in_response_is_rejected(self):
        with patch.object(tr, "_gemini_translate_batch", return_value=[KHMER + "你好"]), \
                patch.object(tr, "_gt_translate_one", return_value=KHMER) as fallback:
            self.assertEqual(self.translator.translate("你好", "zh")[1], KHMER)
        fallback.assert_called_once()

    def test_sdk_missing_is_reported_and_fallback_used(self):
        with patch.object(tr, "_HAS_GEMINI", False), \
                patch.object(tr, "_gt_translate_one", return_value=KHMER):
            self.assertEqual(self.translator.translate("你好", "zh")[1], KHMER)
        self.assertIn("SDK missing", self.translator.last_warning)

    def test_19_chinese_lines_use_offline_engine_without_google_or_api_key(self):
        self.translator.set_gemini_key("")
        texts = ["你好" + str(i) for i in range(19)]
        progress = []
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr, "_HAS_OFFLINE_TRANSLATE", True), \
                patch.object(tr, "_offline_translate_batch", return_value=[KHMER + str(i) for i in range(19)]) as local, \
                patch.object(tr, "_gt_translate_one", side_effect=AssertionError("Google must not be called")) as google, \
                patch.object(tr, "_gemini_translate_batch") as gemini:
            result = self.translator.translate_batch(texts, "zh", progress.append)
        self.assertEqual(result, [KHMER + str(i) for i in range(19)])
        local.assert_called_once_with(texts, "zh-CN", progress.append)
        google.assert_not_called()
        gemini.assert_not_called()
        self.assertEqual(self.translator.last_engine, "Offline NLLB")
        self.assertEqual(self.translator.last_warning, "")
        self.assertEqual(progress[-1], "Translating 19/19… (19 translated, 0 failed)")

    def test_gemini_failure_falls_back_to_offline_before_google(self):
        with patch.object(tr, "_HAS_OFFLINE_TRANSLATE", True), \
                patch.object(tr, "_gemini_translate_batch", side_effect=RuntimeError("offline")), \
                patch.object(tr, "_offline_translate_batch", return_value=[KHMER]), \
                patch.object(tr, "_gt_translate_one") as google:
            self.assertEqual(self.translator.translate("你好", "zh")[1], KHMER)
        google.assert_not_called()
        self.assertEqual(self.translator.last_engine, "Offline NLLB")

    def test_offline_partial_result_falls_back_only_for_missing_rows(self):
        self.translator.set_gemini_key("")
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr, "_HAS_OFFLINE_TRANSLATE", True), \
                patch.object(tr, "_offline_translate_batch", return_value=[KHMER, ""]), \
                patch.object(tr, "_gt_translate_one", return_value=KHMER) as google:
            self.assertEqual(self.translator.translate_batch(["你好", "谢谢"], "zh"), [KHMER, KHMER])
        google.assert_called_once_with("谢谢", "zh-CN", "km", progress_cb=ANY)

    def test_offline_auto_detect_passes_detected_source_language(self):
        self.translator.set_gemini_key("")
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr, "_HAS_OFFLINE_TRANSLATE", True), \
                patch.object(self.translator, "detect_language", return_value="zh-CN"), \
                patch.object(tr, "_offline_translate_batch", return_value=[KHMER]) as local:
            self.assertEqual(self.translator.translate_batch(["你好"], "auto"), [KHMER])
        self.assertEqual(local.call_args.args[1], "zh-CN")

    def test_offline_failure_is_reported_once_before_google_fallback(self):
        self.translator.set_gemini_key("")
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr, "_HAS_OFFLINE_TRANSLATE", True), \
                patch.object(tr, "_BATCH_CHUNK_SIZE", 1), \
                patch.object(tr, "_offline_translate_batch", side_effect=tr.OfflineTranslationError("Model unavailable")) as local, \
                patch.object(tr, "_gt_translate_one", return_value=KHMER):
            self.assertEqual(self.translator.translate_batch(["你好", "谢谢"], "zh"), [KHMER, KHMER])
        local.assert_called_once()
        self.assertIn("Model unavailable", self.translator.last_warning)

    def test_total_failure_is_explicit_and_contains_no_source_echo(self):
        with patch.object(tr, "_gemini_translate_batch", side_effect=RuntimeError("offline")), \
                patch.object(tr, "_gt_translate_one", side_effect=RuntimeError("offline")):
            with self.assertRaises(tr.TranslationError):
                self.translator.translate("你好", "zh")

    def test_long_input_is_bounded_and_partial_result_is_not_published(self):
        text = "你好。" * 2500
        calls = []

        def translate(texts, lang, key):
            calls.extend(texts)
            return [KHMER for _ in texts]

        with patch.object(tr, "_gemini_translate_batch", side_effect=translate):
            result = self.translator.translate(text, "zh")[1]
        self.assertTrue(result)
        self.assertTrue(all(len(part) <= tr._BATCH_MAX_CHARS for part in calls))
        self.assertEqual("".join(tr._split_long_text(text)), text)
        with patch.object(tr, "_gemini_translate_batch", side_effect=lambda texts, *args: ["" if text == "二" else KHMER for text in texts]), \
                patch.object(tr, "_HAS_GOOGLE_TRANSLATE", False):
            # Distinct pieces avoid deduplication of identical repeated phrases.
            self.translator._cache.clear()
            self.assertEqual(self.translator.translate_batch(["一" * 3000 + "二"], "zh"), [""])

    def test_no_sleep_after_last_fallback_failure(self):
        with patch.object(tr, "_google_translate_request", side_effect=tr._GoogleTranslateError("offline", retryable=True)), \
                patch.object(tr.time, "sleep") as sleep:
            with self.assertRaises(RuntimeError):
                tr._gt_translate_one("你好", "zh-CN", "km")
        sleep.assert_called_once_with(1)

    def test_google_json_transport_joins_all_segments_and_has_timeout(self):
        with patch.object(tr.requests, "get") as request, patch.object(tr, "_wait_google_slot"):
            response = request.return_value.__enter__.return_value
            response.status_code = 200
            response.json.return_value = [[["សួស្តី", "你好"], ["អរគុណ", "谢谢"]], None, "zh-CN"]
            self.assertEqual(tr._gt_translate_one("你好谢谢", "zh-CN", "km"), "សួស្តីអរគុណ")
        self.assertEqual(request.call_args.args[0], "https://translate.googleapis.com/translate_a/single")
        self.assertEqual(request.call_args.kwargs["timeout"], (5, 20))
        self.assertEqual(request.call_args.kwargs["params"]["sl"], "zh-CN")
        request.return_value.__exit__.assert_called_once()

    def test_google_persistent_429_has_bounded_backoff_and_is_actionable(self):
        clock, sleep = self.google_clock()
        progress = []
        with patch.object(tr.requests, "get", return_value=self.google_response(429)) as request:
            with self.assertRaisesRegex(tr._GoogleTranslateError, "HTTP 429.*Gemini") as error:
                tr._gt_translate_one("你好", "zh-CN", "km", progress_cb=progress.append)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(15.0), call(30.0)])
        self.assertTrue(error.exception.service_unavailable)
        self.assertFalse(error.exception.retryable)
        self.assertEqual(tr._GOOGLE_NEXT_REQUEST - clock.now, 60)
        self.assertEqual(sum("retrying" in message for message in progress), 2)

    def test_exhausted_google_rate_limit_stops_before_sending_other_lines(self):
        self.translator.set_gemini_key("")
        progress = []
        error = tr._GoogleTranslateError("Google Translate rate limit reached (HTTP 429). Configure Gemini Flash.", service_unavailable=True)
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr, "_gt_translate_one", side_effect=error) as request:
            result = self.translator.translate_batch(["你好" + str(i) for i in range(34)], "zh", progress.append)
        self.assertEqual(result, [""] * 34)
        request.assert_called_once()
        self.assertEqual(progress[-1], "Translating 34/34… (0 translated, 34 failed)")
        self.assertTrue(any("not configured" in message for message in progress))
        self.assertTrue(any("HTTP 429" in message for message in progress))
        self.assertEqual(self.translator.last_engine, "Translation unavailable")

    def test_89_lines_recover_from_429_without_losing_alignment(self):
        self.google_clock()
        self.translator.set_gemini_key("")
        texts = ["你好" + str(i) for i in range(89)]
        progress, requested = [], []

        def response(*args, **kwargs):
            text = kwargs["params"]["q"]
            requested.append(text)
            # Rate limits at the start and halfway through the batch.
            if len(requested) in (1, 43):
                return self.google_response(429)
            return self.google_response(text=KHMER + text[2:])

        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr.requests, "get", side_effect=response) as request:
            result = self.translator.translate_batch(texts, "zh", progress.append)
        self.assertEqual(result, [KHMER + str(i) for i in range(89)])
        self.assertEqual(request.call_count, 91)
        self.assertEqual(requested[:2], [texts[0], texts[0]])
        self.assertEqual(requested[42:44], [texts[41], texts[41]])
        self.assertEqual(progress[-1], "Translating 89/89… (89 translated, 0 failed)")
        self.assertEqual(self.translator.last_engine, "Google Translate")
        self.assertEqual(self.translator.last_warning, "")

    def test_google_honors_retry_after_seconds(self):
        clock, sleep = self.google_clock()
        with patch.object(tr.requests, "get", side_effect=[
            self.google_response(429, headers={"Retry-After": "42"}), self.google_response(),
        ]):
            self.assertEqual(tr._gt_translate_one("你好", "zh-CN", "km"), KHMER)
        sleep.assert_called_once_with(42.0)

    def test_google_retry_after_dates_and_malformed_values(self):
        now = datetime(2026, 11, 10, tzinfo=timezone.utc)
        with patch.object(tr, "datetime") as dt:
            dt.now.return_value = now
            self.assertEqual(tr._google_retry_after("Tue, 10 Nov 2026 00:00:45 GMT"), 45)
            self.assertEqual(tr._google_retry_after("Mon, 09 Nov 2026 00:00:00 GMT"), 0)
        for value in (None, "", "invalid", "-5", "NaN", "inf", "1.5"):
            with self.subTest(value=value):
                self.assertEqual(tr._google_retry_after(value), 0)

    def test_long_server_cooldown_is_shared_across_translator_instances(self):
        clock, sleep = self.google_clock()
        self.translator.set_gemini_key("")
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr.requests, "get", return_value=self.google_response(429, headers={"Retry-After": "600"})) as request:
            self.assertEqual(self.translator.translate_batch(["你好1", "你好2"], "zh"), ["", ""])
            other = tr.Translator()
            self.assertEqual(other.translate_batch(["你好3"], "zh"), [""])
        request.assert_called_once()
        sleep.assert_not_called()
        self.assertEqual(tr._GOOGLE_NEXT_REQUEST - clock.now, 600)
        self.assertIn("600 seconds", other.last_warning)

    def test_retry_keeps_completed_lines_cached_after_persistent_rate_limit(self):
        self.google_clock()
        self.translator.set_gemini_key("")
        texts = ["你好1", "你好2", "你好3"]
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr.requests, "get", side_effect=[self.google_response()] + [self.google_response(429)] * 3):
            self.assertEqual(self.translator.translate_batch(texts, "zh"), [KHMER, "", ""])
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr.requests, "get", return_value=self.google_response()) as request:
            self.assertEqual(self.translator.translate_batch(texts, "zh"), [KHMER] * 3)
        self.assertEqual([item.kwargs["params"]["q"] for item in request.call_args_list], texts[1:])

    def test_google_requests_are_at_least_one_second_apart(self):
        clock, sleep = self.google_clock()
        starts = []

        def response(*args, **kwargs):
            starts.append(clock.now)
            return self.google_response()

        with patch.object(tr.requests, "get", side_effect=response):
            for i in range(3):
                tr._gt_translate_one("你好" + str(i), "zh-CN", "km")
        self.assertEqual(starts, [100.0, 101.0, 102.0])

    def test_access_denial_is_not_retried(self):
        self.google_clock()
        with patch.object(tr.requests, "get", return_value=self.google_response(403)) as request:
            with self.assertRaisesRegex(tr._GoogleTranslateError, "HTTP 403"):
                tr._gt_translate_one("你好", "zh-CN", "km")
        request.assert_called_once()

    def test_google_json_transport_rejects_bad_shapes_and_source_echo(self):
        for payload in (None, [], [None], [[None]], [[[]]], [[[None]]], [[["你好"]]]):
            with self.subTest(payload=payload), patch.object(tr.requests, "get") as request, \
                    patch.object(tr, "_wait_google_slot"):
                response = request.return_value.__enter__.return_value
                response.status_code = 200
                response.json.return_value = payload
                with self.assertRaises(tr._GoogleTranslateError):
                    tr._gt_translate_one("你好", "zh-CN", "km")

    def test_google_timeout_has_one_retry_and_no_private_url_in_message(self):
        with patch.object(tr.requests, "get", side_effect=tr.requests.Timeout("private-source-in-url")) as request, \
                patch.object(tr, "_wait_google_slot"), patch.object(tr.time, "sleep") as sleep:
            with self.assertRaisesRegex(tr._GoogleTranslateError, "timed out") as error:
                tr._gt_translate_one("你好", "zh-CN", "km")
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(1)
        self.assertNotIn("private-source", str(error.exception))

    def test_missing_key_can_translate_34_lines_without_html_scraper(self):
        self.translator.set_gemini_key("")
        texts = ["你好" + str(i) for i in range(34)]
        progress = []
        with patch.object(tr, "_load_gemini_key_from_db", return_value=""), \
                patch.object(tr, "_google_translate_request", side_effect=lambda text, *args: KHMER + text[2:]) as request:
            result = self.translator.translate_batch(texts, "zh", progress.append)
        self.assertEqual(result, [KHMER + str(i) for i in range(34)])
        self.assertEqual(request.call_count, 34)
        self.assertEqual(self.translator.last_engine, "Google Translate")
        self.assertEqual(progress[-1], "Translating 34/34… (34 translated, 0 failed)")


if __name__ == "__main__":
    unittest.main()
