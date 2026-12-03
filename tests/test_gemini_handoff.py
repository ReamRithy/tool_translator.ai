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


if __name__ == "__main__":
    unittest.main()
