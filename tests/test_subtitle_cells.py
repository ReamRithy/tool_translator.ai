"""Subtitle cells must contain their text and keep stable visible IDs."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtCore import Qt, QRect, QElapsedTimer
from PyQt6.QtGui import QImage, QColor, QPainter, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QStyleOptionViewItem, QStyle, QLineEdit

from modules.subtitle_generator import SubtitleLine
import test_page_scrolling as scrolling


class SubtitleCellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scrolling.PageScrollingTests.setUpClass()
        # The Windows offscreen plugin does not discover installed fonts itself.
        if not QFontDatabase.families():
            for filename in ("segoeui.ttf", "ARIALN.TTF", "KhmerUI.ttf", "leelawui.ttf"):
                QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + filename)

    def setUp(self):
        self.fixture = scrolling.PageScrollingTests()
        self.fixture.setUp()
        self.page = self.fixture.page
        self.long_text = "សូមស្វាគមន៍មកកាន់កម្មវិធីបកប្រែភាសាខ្មែរ" * 12
        self.page.subtitle_lines = [
            SubtitleLine(7, 0, 2, "First caption", "សួស្តី", voice="ស្រី Bosba (បូស្បា)"),
            SubtitleLine(42, 2, 5, "Second caption", self.long_text, voice="ស្រី Bosba (បូស្បា)"),
        ]
        self.page._refresh_subtitle_table()
        self.fixture.app.processEvents()
        self.table = self.page.subtitle_table

    def tearDown(self):
        self.fixture.tearDown()

    def test_ids_are_visible_readonly_and_unchanged_by_filtering_or_editing(self):
        table = self.table
        self.assertFalse(table.isColumnHidden(0))
        self.assertEqual(table.horizontalHeaderItem(0).text(), "#")
        self.assertEqual([table.item(row, 0).text() for row in range(2)], ["7", "42"])
        self.assertFalse(table.item(1, 0).flags() & Qt.ItemFlag.ItemIsEditable)
        self.page.search_box.setText("Second")
        self.page.on_search_subtitles()
        self.assertTrue(table.isRowHidden(0))
        table.item(1, 3).setText("បានកែប្រែ")
        self.assertEqual(table.item(1, 0).text(), "42")

    def test_unspaced_khmer_wraps_and_row_height_tracks_width_and_edits(self):
        table = self.table
        self.assertGreater(table.rowHeight(1), table.rowHeight(0))
        original_height = table.rowHeight(1)
        table.setColumnWidth(3, 110)
        table.resizeRowsToContents()
        self.assertGreater(table.rowHeight(1), original_height)
        self.assertEqual(table.item(1, 3).text(), self.long_text)
        self.assertEqual(self.page.subtitle_lines[1].khmer_text, self.long_text)
        table.item(1, 3).setText("ថ្មី")
        QTest.qWait(150)
        self.assertLess(table.rowHeight(1), original_height)

    def test_painting_cannot_touch_an_adjacent_cell(self):
        image = QImage(280, 160, QImage.Format.Format_ARGB32)
        sentinel = QColor("#c55921")
        image.fill(sentinel)
        before = image.copy()
        option = QStyleOptionViewItem()
        option.initFrom(self.table)
        option.widget = self.table
        option.rect = QRect(30, 20, 120, 60)
        option.state |= QStyle.StateFlag.State_Enabled
        painter = QPainter(image)
        self.table.itemDelegate().paint(painter, option, self.table.model().index(1, 3))
        painter.end()
        for rect in (QRect(0, 0, 280, 20), QRect(0, 80, 280, 80),
                     QRect(0, 20, 30, 60), QRect(150, 20, 130, 60)):
            self.assertEqual(image.copy(rect), before.copy(rect))
        self.assertNotEqual(image.copy(option.rect), before.copy(option.rect))

    def test_typing_long_text_keeps_the_editor_inside_its_cell(self):
        index = self.table.model().index(0, 3)
        initial_height = self.table.rowHeight(0)
        self.table.scrollTo(index)
        self.table.edit(index)
        self.fixture.app.processEvents()
        editor = self.table.viewport().findChild(QLineEdit)
        self.assertIsNotNone(editor)
        editor.setText(self.long_text)
        self.fixture.app.processEvents()
        self.assertTrue(self.table.visualRect(index).contains(editor.geometry()))
        QTest.keyClick(editor, Qt.Key.Key_Return)
        # Shaping long Khmer text can delay the resize timer in a combined suite.
        elapsed = QElapsedTimer()
        elapsed.start()
        while self.table.rowHeight(0) <= initial_height and elapsed.elapsed() < 1500:
            QTest.qWait(20)
        self.assertEqual(self.table.item(0, 3).text(), self.long_text)
        self.assertGreater(self.table.rowHeight(0), initial_height)


if __name__ == "__main__":
    unittest.main()
