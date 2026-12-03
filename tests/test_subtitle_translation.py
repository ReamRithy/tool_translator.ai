"""Translation completion must report failures and preserve existing edits."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ui.subtitle_page import SubtitlePage


class SubtitleTranslationTests(unittest.TestCase):
    def page(self, count):
        return SimpleNamespace(
            subtitle_lines=[SimpleNamespace(source_text="你好" + str(i), khmer_text="previous edit") for i in range(count)],
            translator=SimpleNamespace(last_engine="Translation unavailable", last_warning="HTTP 429. Configure Gemini Flash."),
            log=Mock(), _refresh_subtitle_table=Mock(),
        )

    def test_all_34_failures_show_warning_and_preserve_previous_translations(self):
        page = self.page(34)
        with patch("ui.subtitle_page.QMessageBox") as dialog:
            SubtitlePage._on_translate_all_done(page, [""] * 34)
        dialog.information.assert_not_called()
        dialog.warning.assert_called_once()
        self.assertEqual(dialog.warning.call_args.args[1], "Translation Failed")
        self.assertIn("HTTP 429", dialog.warning.call_args.args[2])
        self.assertTrue(all(line.khmer_text == "previous edit" for line in page.subtitle_lines))

    def test_partial_failure_is_not_reported_as_complete_success(self):
        page = self.page(2)
        with patch("ui.subtitle_page.QMessageBox") as dialog:
            SubtitlePage._on_translate_all_done(page, ["សួស្តី", ""])
        dialog.information.assert_not_called()
        self.assertEqual(dialog.warning.call_args.args[1], "Translation Partially Completed")
        self.assertEqual(page.subtitle_lines[0].khmer_text, "សួស្តី")
        self.assertEqual(page.subtitle_lines[1].khmer_text, "previous edit")

    def test_complete_success_shows_information(self):
        page = self.page(1)
        with patch("ui.subtitle_page.QMessageBox") as dialog:
            SubtitlePage._on_translate_all_done(page, ["សួស្តី"])
        dialog.information.assert_called_once()
        dialog.warning.assert_not_called()


if __name__ == "__main__":
    unittest.main()
