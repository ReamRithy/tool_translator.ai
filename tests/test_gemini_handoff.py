"""Atomic row alignment and clipboard integration; no Gemini account required."""

import copy
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QEventLoop, QTimer, Qt
from PyQt6.QtWidgets import QApplication

from modules.gemini_handoff import GeminiHandoff, GeminiHandoffError
from modules.subtitle_generator import SubtitleLine
from ui.subtitle_page import SubtitlePage


def lines():
    return [SubtitleLine(7, 0.123456, 1.987654, "你好", "មុន"),
            SubtitleLine(42, 2.010101, 4.999999, "再见\n朋友", "ចាស់")]


def response(handoff):
    return {"request_id": handoff.request_id, "translations": [
        {"id": row.id, "start_ms": row.start_ms, "end_ms": row.end_ms,
         "khmer_text": "សួស្តី" if row.id == 1 else "លាហើយ\nមិត្តភក្ដិ"}
        for row in handoff.rows]}


class GeminiHandoffTests(unittest.TestCase):
    def setUp(self):
        self.lines = lines()
        self.handoff = GeminiHandoff.from_lines(self.lines)

    def test_prompt_contains_every_row_and_preserves_multiline_chinese(self):
        prompt = self.handoff.prompt()
        data = json.loads(prompt.split("SUBTITLE DATA:\n", 1)[1])
        self.assertEqual(len(data["rows"]), 2)
        self.assertEqual(data["rows"][1]["source_text"], "再见\n朋友")
        self.assertEqual(data["rows"][0]["start_ms"], 123)
        self.assertIsNone(self.handoff.translations_from_clipboard(prompt))

    def test_batches_are_capped_at_100_and_have_independent_request_and_row_ids(self):
        for count, expected in ((100, [100]), (101, [100, 1]), (250, [100, 100, 50])):
            with self.subTest(count=count):
                source = [SubtitleLine(1000 + row, row + .123, row + .987, "你好") for row in range(count)]
                batches = GeminiHandoff.from_lines(source).batches()
                self.assertEqual([len(batch.rows) for batch in batches], expected)
                self.assertEqual(len({batch.request_id for batch in batches}), len(expected))
                self.assertEqual([row.index for batch in batches for row in batch.rows],
                                 [line.index for line in source])
                for batch in batches:
                    self.assertEqual([row.id for row in batch.rows], list(range(1, len(batch.rows) + 1)))
                    self.assertEqual(len(json.loads(batch.prompt().split("SUBTITLE DATA:\n")[1])["rows"]),
                                     len(batch.rows))

    def test_out_of_order_reply_is_mapped_by_id_with_original_float_timestamps(self):
        body = response(self.handoff)
        body["translations"].reverse()
        result = self.handoff.translations_from_clipboard("```json\n" + json.dumps(body, ensure_ascii=False) + "\n```")
        self.assertEqual(result, ["សួស្តី", "លាហើយ\nមិត្តភក្ដិ"])
        self.assertEqual(self.lines[0].start, 0.123456)
        self.assertEqual(self.lines[1].index, 42)

    def test_other_clipboard_data_and_old_requests_are_ignored(self):
        self.assertIsNone(self.handoff.translations_from_clipboard("copied a URL"))
        other = response(GeminiHandoff.from_lines(self.lines))
        self.assertIsNone(self.handoff.translations_from_clipboard(json.dumps(other)))

    def test_missing_extra_duplicate_unknown_and_boolean_ids_are_rejected(self):
        bodies = []
        for change in (lambda rows: rows.pop(), lambda rows: rows.append(copy.deepcopy(rows[0])),
                       lambda rows: rows[1].update(id=1), lambda rows: rows[1].update(id=10),
                       lambda rows: rows[0].update(id=True)):
            body = response(self.handoff)
            change(body["translations"])
            bodies.append(body)
        for body in bodies:
            with self.subTest(body=body), self.assertRaises(GeminiHandoffError):
                self.handoff.translations_from_clipboard(json.dumps(body))

    def test_invalid_translation_or_changed_timeline_rejects_whole_reply(self):
        for update in ({"start_ms": 999}, {"end_ms": "1988"}, {"khmer_text": ""},
                       {"khmer_text": "你好"}, {"khmer_text": "សួស្តី你好"}, {"khmer_text": None}):
            body = response(self.handoff)
            body["translations"][0].update(update)
            with self.subTest(update=update), self.assertRaises(GeminiHandoffError):
                self.handoff.translations_from_clipboard(json.dumps(body))

    def test_truncated_and_duplicate_json_fields_are_rejected(self):
        body = json.dumps(response(self.handoff))
        for invalid in (body[:-3], body.replace('"id": 1', '"id": 1, "id": 2')):
            with self.assertRaises(GeminiHandoffError):
                self.handoff.translations_from_clipboard(invalid)

    def test_partial_mode_preserves_usable_khmer_and_marks_bad_dialogue_pending(self):
        for value in ("", "你好", "សួស្តី你好", "English only"):
            body = response(self.handoff)
            body["translations"][1]["khmer_text"] = value
            body["translations"].reverse()
            with self.subTest(value=value):
                self.assertEqual(self.handoff.translations_from_clipboard(
                    json.dumps(body), allow_partial=True), ["សួស្តី", None])

    def test_partial_mode_still_rejects_unsafe_row_mapping_and_malformed_fields(self):
        for update in ({"start_ms": 999}, {"id": 1}, {"end_ms": True}, {"khmer_text": None}):
            body = response(self.handoff)
            body["translations"][0]["khmer_text"] = ""
            body["translations"][1].update(update)
            with self.subTest(update=update), self.assertRaises(GeminiHandoffError):
                self.handoff.translations_from_clipboard(json.dumps(body), allow_partial=True)
        body = response(self.handoff)
        body["translations"].pop()
        with self.assertRaises(GeminiHandoffError):
            self.handoff.translations_from_clipboard(json.dumps(body), allow_partial=True)

    def test_empty_source_is_kept_empty_and_numbers_can_stay_unchanged(self):
        handoff = GeminiHandoff.from_lines([SubtitleLine(1, 0, 1, ""), SubtitleLine(2, 1, 2, "123")])
        body = response(handoff)
        body["translations"][0]["khmer_text"] = ""
        body["translations"][1]["khmer_text"] = "123"
        self.assertEqual(handoff.translations_from_clipboard(json.dumps(body)), ["", "123"])

    def test_changes_to_source_timeline_order_or_existing_edits_are_detected(self):
        for field, value in (("source_text", "changed"), ("khmer_text", "new edit"),
                             ("start", 0.5), ("index", 99)):
            changed = copy.deepcopy(self.lines)
            setattr(changed[0], field, value)
            self.assertFalse(self.handoff.matches(changed))
        self.assertFalse(self.handoff.matches(list(reversed(self.lines))))
        self.assertTrue(self.handoff.matches(self.lines))


class GeminiClipboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        database = Mock()
        database.get_setting.return_value = ""
        self.patches = [patch("ui.subtitle_page.db", database), patch("ui.subtitle_page.SpeechToText"),
                        patch("ui.subtitle_page.Translator"), patch("ui.subtitle_page.TextToSpeech"),
                        patch("ui.subtitle_page.QDesktopServices.openUrl", return_value=True),
                        patch("ui.subtitle_page.GeminiManagedBrowser"), patch("ui.subtitle_page.QMessageBox")]
        self.mocks = [item.start() for item in self.patches]
        self.mocks[5].return_value.state = ("waiting", "")
        self.page = SubtitlePage()
        self.page.subtitle_lines = lines()
        self.page._line_audio_paths = ["old-one.mp3", "old-two.mp3"]
        self.page._dubbed_audio_path = "old.wav"
        self.page._refresh_subtitle_table()

    def tearDown(self):
        self.page._cancel_gemini_handoff()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        for item in reversed(self.patches):
            item.stop()

    def wait_clipboard(self):
        loop = QEventLoop()
        QTimer.singleShot(250, loop.quit)
        loop.exec()

    def many_lines(self, count=250):
        self.page.subtitle_lines = [SubtitleLine(1000 + row, row + .123, row + .987, "你好", "មុន")
                                    for row in range(count)]
        self.page._line_audio_paths = ["old.mp3"] * count
        self.page._refresh_subtitle_table()

    def test_250_rows_import_directly_in_100_100_50_batches_and_reuse_browser(self):
        self.many_lines()
        original = [(line.index, line.start, line.end, line.source_text) for line in self.page.subtitle_lines]
        self.page.on_translate_with_gemini()
        browser = self.mocks[5].return_value
        for number, size in enumerate((100, 100, 50)):
            handoff = self.page._gemini_handoff
            self.assertEqual(len(handoff.rows), size)
            self.assertEqual(self.page._gemini_batch_index, number)
            body = response(handoff)
            body["translations"].reverse()
            browser.response = json.dumps(body, ensure_ascii=False)
            self.page._check_gemini_bridge()
            completed = min((number + 1) * 100, 250)
            self.assertTrue(all(line.khmer_text != "មុន" for line in self.page.subtitle_lines[:completed]))
            self.assertEqual(self.page._line_audio_paths[:completed], [None] * completed)
            self.assertTrue(all(line.khmer_text == "មុន" for line in self.page.subtitle_lines[completed:]))
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual([(line.index, line.start, line.end, line.source_text)
                          for line in self.page.subtitle_lines], original)
        self.mocks[5].assert_called_once()
        self.assertEqual(browser.start_batch.call_count, 2)
        self.assertIn("250", self.page.gemini_status_label.text())

    def test_invalid_second_batch_keeps_first_batch_and_valid_clipboard_can_resume(self):
        self.many_lines(101)
        self.page.on_translate_with_gemini()
        first = json.dumps(response(self.page._gemini_handoff))
        self.page._gemini_candidate = first
        self.page._process_gemini_clipboard()
        handoff = self.page._gemini_handoff
        previous = [line.khmer_text for line in self.page.subtitle_lines]
        invalid = response(handoff)
        invalid["translations"][0]["start_ms"] += 1
        self.page._gemini_candidate = json.dumps(invalid)
        self.page._process_gemini_clipboard()
        self.assertEqual([line.khmer_text for line in self.page.subtitle_lines], previous)
        self.assertIs(self.page._gemini_handoff, handoff)
        self.page._gemini_candidate = first  # A late duplicate of the previous batch.
        self.page._process_gemini_clipboard()
        self.assertEqual(self.page.subtitle_lines[100].khmer_text, "មុន")
        QApplication.clipboard().setText(json.dumps(response(handoff)))
        self.wait_clipboard()
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual(self.page.subtitle_lines[100].khmer_text, "សួស្តី")

    def test_edit_outside_current_batch_stops_import_and_cancel_keeps_completed_rows(self):
        self.many_lines(101)
        self.page.on_translate_with_gemini()
        self.page.subtitle_lines[100].khmer_text = "កែដោយដៃ"
        self.page._gemini_candidate = json.dumps(response(self.page._gemini_handoff))
        self.page._process_gemini_clipboard()
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "មុន")
        self.assertEqual(self.page.subtitle_lines[100].khmer_text, "កែដោយដៃ")
        self.page.on_translate_with_gemini()
        self.page._gemini_candidate = json.dumps(response(self.page._gemini_handoff))
        self.page._process_gemini_clipboard()
        first = self.page.subtitle_lines[0].khmer_text
        self.page._cancel_gemini_handoff()
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, first)
        self.assertEqual(self.page.subtitle_lines[100].khmer_text, "កែដោយដៃ")

    def test_gemini_cancel_does_not_clear_video_overlays(self):
        self.page._promo_image_path = "product.png"
        self.page._preview_motion_active = True
        self.page.on_translate_with_gemini()
        self.page._cancel_gemini_handoff()
        self.assertEqual(self.page._promo_image_path, "product.png")
        self.assertTrue(self.page._preview_motion_active)

    def test_one_click_sends_all_rows_even_when_search_hides_a_row(self):
        self.page.subtitle_table.setRowHidden(1, True)
        self.page.btn_translate_gemini.click()
        handoff = self.page._gemini_handoff
        self.assertEqual(len(handoff.rows), 2)
        self.assertIn("再见", QApplication.clipboard().text())
        # Managed input does not merely open the default browser with a URL.
        self.mocks[4].assert_not_called()
        self.mocks[5].assert_called_once_with(handoff.request_id, handoff.prompt())
        self.assertFalse(self.page.subtitle_table.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable)

    def test_gemini_ready_status_asks_for_enter_after_every_row_is_filled(self):
        self.page.on_translate_with_gemini()
        self.mocks[5].return_value.state = ("inserted", "")
        self.page._check_gemini_bridge()
        self.assertIn("Enter", self.page.gemini_status_label.text())
        self.assertIn("គ្រប់ជួរ", self.page.gemini_status_label.text())

    def test_copy_imports_automatically_and_invalidates_audio_without_changing_timing(self):
        original = [(line.index, line.start, line.end, line.source_text) for line in self.page.subtitle_lines]
        self.page.on_translate_with_gemini()
        body = response(self.page._gemini_handoff)
        body["translations"].reverse()
        QApplication.clipboard().setText(json.dumps(body, ensure_ascii=False))
        self.wait_clipboard()
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual(self.page.subtitle_table.item(1, 3).text(), "លាហើយ\nមិត្តភក្ដិ")
        self.assertEqual([(line.index, line.start, line.end, line.source_text) for line in self.page.subtitle_lines], original)
        self.assertEqual(self.page._line_audio_paths, [None, None])
        self.assertIsNone(self.page._dubbed_audio_path)

    def test_incomplete_reply_changes_no_cells_and_later_valid_copy_succeeds(self):
        self.page.on_translate_with_gemini()
        body = response(self.page._gemini_handoff)
        bad = copy.deepcopy(body)
        bad["translations"].pop()
        QApplication.clipboard().setText(json.dumps(bad))
        self.wait_clipboard()
        self.assertEqual([line.khmer_text for line in self.page.subtitle_lines], ["មុន", "ចាស់"])
        self.assertIsNotNone(self.page._gemini_handoff)
        QApplication.clipboard().setText(json.dumps(body))
        self.wait_clipboard()
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "សួស្តី")

    def test_copy_imports_usable_rows_immediately_and_browser_correction_finishes_batch(self):
        original = [(line.index, line.start, line.end, line.source_text) for line in self.page.subtitle_lines]
        self.page.on_translate_with_gemini()
        handoff = self.page._gemini_handoff
        body = response(handoff)
        body["translations"][1]["khmer_text"] = ""
        QApplication.clipboard().setText(json.dumps(body, ensure_ascii=False))
        self.wait_clipboard()
        self.assertEqual([line.khmer_text for line in self.page.subtitle_lines], ["សួស្តី", "ចាស់"])
        self.assertEqual(self.page.subtitle_table.item(0, 3).text(), "សួស្តី")
        self.assertEqual(self.page._line_audio_paths, [None, "old-two.mp3"])
        self.assertEqual(self.page._gemini_pending_rows, {2})
        self.assertIs(self.page._gemini_handoff, handoff)
        self.assertTrue(self.page._gemini_expected.matches(self.page.subtitle_lines))
        self.assertIn("ជួរ 2", self.page.gemini_status_label.text())
        self.assertIn("1/2", self.page.gemini_status_label.text())
        # A later browser status must not hide the pending-row explanation.
        browser = self.mocks[5].return_value
        browser.state = ("inserted", "")
        self.page._check_gemini_bridge()
        self.assertIn("ជួរ 2", self.page.gemini_status_label.text())
        # The previously valid row survives even if it is invalid in the correction.
        corrected = response(handoff)
        corrected["translations"][0]["khmer_text"] = "你好"
        browser.response = json.dumps(corrected, ensure_ascii=False)
        self.page._check_gemini_bridge()
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual([line.khmer_text for line in self.page.subtitle_lines], ["សួស្តី", "លាហើយ\nមិត្តភក្ដិ"])
        self.assertEqual(self.page._line_audio_paths, [None, None])
        self.assertEqual([(line.index, line.start, line.end, line.source_text)
                          for line in self.page.subtitle_lines], original)

    def test_partial_browser_reply_imports_without_copy_and_waits_before_next_batch(self):
        self.many_lines(201)
        self.page.on_translate_with_gemini()
        browser = self.mocks[5].return_value
        browser.response = json.dumps(response(self.page._gemini_handoff))
        self.page._check_gemini_bridge()
        self.assertEqual(self.page._gemini_batch_index, 1)
        handoff = self.page._gemini_handoff
        body = response(handoff)
        body["translations"][1]["khmer_text"] = "再见"
        browser.response = json.dumps(body)
        self.page._check_gemini_bridge()
        self.assertEqual(self.page.subtitle_lines[100].khmer_text, "សួស្តី")
        self.assertEqual(self.page.subtitle_lines[101].khmer_text, "មុន")
        self.assertIn("ជួរ 102", self.page.gemini_status_label.text())
        self.assertIn("99/100", self.page.gemini_status_label.text())
        self.assertEqual(browser.start_batch.call_count, 1)
        browser.response = json.dumps(response(handoff))
        self.page._check_gemini_bridge()
        self.assertEqual(self.page._gemini_batch_index, 2)
        self.assertEqual(browser.start_batch.call_count, 2)

    def test_user_edit_after_partial_import_is_preserved(self):
        self.page.on_translate_with_gemini()
        body = response(self.page._gemini_handoff)
        body["translations"][1]["khmer_text"] = ""
        self.page._gemini_candidate = json.dumps(body)
        self.page._process_gemini_clipboard()
        self.page.subtitle_lines[0].khmer_text = "កែដោយដៃ"
        body["translations"][1]["khmer_text"] = "លាហើយ"
        self.page._gemini_candidate = json.dumps(body)
        self.page._process_gemini_clipboard()
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual([line.khmer_text for line in self.page.subtitle_lines], ["កែដោយដៃ", "ចាស់"])

    def test_cancel_and_manual_resume_keep_partial_import_progress(self):
        self.page.on_translate_with_gemini()
        handoff = self.page._gemini_handoff
        body = response(handoff)
        body["translations"][1]["khmer_text"] = ""
        self.page._gemini_candidate = json.dumps(body)
        self.page._process_gemini_clipboard()
        self.page._cancel_gemini_handoff()
        corrected = response(handoff)
        corrected["translations"][0]["khmer_text"] = ""
        with patch.object(QApplication.clipboard(), "text", return_value=json.dumps(corrected)):
            self.page._on_gemini_link("paste")
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual([line.khmer_text for line in self.page.subtitle_lines], ["សួស្តី", "លាហើយ\nមិត្តភក្ដិ"])

    def test_polling_old_clipboard_and_browser_replies_does_not_repeat_imports(self):
        self.page.on_translate_with_gemini()
        body = response(self.page._gemini_handoff)
        body["translations"][1]["khmer_text"] = ""
        older = json.dumps(body)
        body["translations"][0]["khmer_text"] = "ជម្រាបសួរ"
        browser = self.mocks[5].return_value
        browser.response = json.dumps(body)
        with patch.object(QApplication.clipboard(), "text", return_value=older):
            self.page._check_gemini_bridge()
            with patch.object(self.page, "_refresh_subtitle_table") as refresh:
                self.page._check_gemini_bridge()
                self.page._check_gemini_bridge()
                refresh.assert_not_called()

    def test_copy_after_user_edit_does_not_overwrite_the_edit(self):
        self.page.on_translate_with_gemini()
        body = response(self.page._gemini_handoff)
        self.page.subtitle_lines[0].khmer_text = "កែដោយដៃ"
        QApplication.clipboard().setText(json.dumps(body))
        self.wait_clipboard()
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "កែដោយដៃ")
        self.assertIsNone(self.page._gemini_handoff)

    def test_copy_during_background_work_is_saved_and_imported_after_it_finishes(self):
        self.page.on_translate_with_gemini()
        body = response(self.page._gemini_handoff)
        self.page._worker = Mock()
        QApplication.clipboard().setText(json.dumps(body))
        self.wait_clipboard()
        QApplication.clipboard().setText("unrelated later copy")
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "មុន")
        self.page._worker = None
        self.page._process_gemini_clipboard()
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "សួស្តី")

    def test_in_app_button_uses_existing_translation_engine_and_cancels_pending_reply(self):
        self.page.on_translate_with_gemini()
        self.page._run_task = Mock()
        self.page.btn_translate.click()
        self.assertIsNone(self.page._gemini_handoff)
        self.assertEqual(self.page._run_task.call_args.args[1], ["你好", "再见\n朋友"])

    def test_browser_launch_or_local_bridge_failure_keeps_clipboard_import_available(self):
        self.mocks[5].side_effect = OSError("socket unavailable")
        self.mocks[4].return_value = False
        self.page.on_translate_with_gemini()
        self.assertIsNotNone(self.page._gemini_handoff)
        body = response(self.page._gemini_handoff)
        QApplication.clipboard().setText(json.dumps(body))
        self.wait_clipboard()
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "សួស្តី")

    def test_clipboard_poll_and_manual_paste_link_import_even_after_cancel(self):
        self.mocks[5].side_effect = OSError("socket unavailable")
        self.page.on_translate_with_gemini()
        handoff = self.page._gemini_handoff
        self.assertTrue(self.page._gemini_bridge_timer.isActive())
        payload = json.dumps(response(handoff), ensure_ascii=False)
        with patch.object(QApplication.clipboard(), "text", return_value=payload):
            self.page._check_gemini_bridge()
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "សួស្តី")

        # Now test manual "paste" link recovery after cancel
        self.page.subtitle_lines[0].khmer_text = "មុន"
        self.page._refresh_subtitle_table()
        self.page.on_translate_with_gemini()
        handoff2 = self.page._gemini_handoff
        payload2 = json.dumps(response(handoff2), ensure_ascii=False)
        self.page._cancel_gemini_handoff()
        self.assertIsNone(self.page._gemini_handoff)
        self.assertIn("paste", self.page.gemini_status_label.text())
        with patch.object(QApplication.clipboard(), "text", return_value=payload2):
            self.page._on_gemini_link("paste")
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "សួស្តី")

    def test_pending_row_in_first_batch_still_allows_advancing_to_line_101(self):
        self.many_lines(115)
        self.page.on_translate_with_gemini()
        browser = self.mocks[5].return_value
        first = response(self.page._gemini_handoff)
        first["translations"][41]["khmer_text"] = ""
        browser.response = json.dumps(first, ensure_ascii=False)
        self.page._check_gemini_bridge()
        self.assertEqual(self.page._gemini_batch_index, 0)
        self.assertEqual(self.page.subtitle_lines[0].khmer_text, "សួស្តី")
        self.assertEqual(self.page.subtitle_lines[41].khmer_text, "មុន")
        self.assertIn("next_batch", self.page.gemini_status_label.text())
        self.assertIn("101–115", self.page.gemini_status_label.text())
        # Clicking next_batch sends rows 101-115 immediately into Gemini.
        self.page._on_gemini_link("next_batch")
        self.assertEqual(self.page._gemini_batch_index, 1)
        self.assertEqual(len(self.page._gemini_handoff.rows), 15)
        self.assertEqual(self.page._gemini_handoff.rows[0].index, 1100)
        self.assertEqual(browser.start_batch.call_count, 1)

    def test_dead_browser_bridge_is_recreated_for_next_batch(self):
        self.many_lines(105)
        self.page.on_translate_with_gemini()
        first_browser = self.mocks[5].return_value
        first_browser.is_alive.return_value = False
        first_browser.state = ("manual_copy", "")
        self.page._gemini_candidate = json.dumps(response(self.page._gemini_handoff))
        self.page._process_gemini_clipboard()
        self.assertEqual(self.page._gemini_batch_index, 1)
        self.assertEqual(len(self.page._gemini_handoff.rows), 5)
        first_browser.close.assert_called_once()
        self.assertEqual(self.mocks[5].call_count, 2)


if __name__ == "__main__":
    unittest.main()
