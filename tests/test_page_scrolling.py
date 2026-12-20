"""Window-level scrolling keeps controls reachable without stealing table scrolls."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QPoint, QPointF, pyqtSignal
from PyQt6.QtGui import QWheelEvent, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout, QLabel, QTableWidgetItem, QStyleOptionButton, QStyle

from ui.main_window import MainWindow
from ui.widgets import ScrollablePage
from modules.subtitle_generator import SubtitleLine


def simple_page():
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.addWidget(QLabel("Page content"))
    return page


class SettingsStub(QWidget):
    themeChanged = pyqtSignal(str)


class PageScrollingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Windows' offscreen platform does not discover installed fonts.
        if not QFontDatabase.families():
            for filename in ("segoeui.ttf", "arial.ttf", "KhmerUI.ttf", "leelawui.ttf", "seguiemj.ttf"):
                QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + filename)

    def setUp(self):
        database = Mock()
        database.get_setting.return_value = ""
        self.patches = [
            patch("ui.main_window.DashboardPage", side_effect=simple_page),
            patch("ui.main_window.TranslatorPage", side_effect=simple_page),
            patch("ui.main_window.VoicePage", side_effect=simple_page),
            patch("ui.main_window.SettingsPage", SettingsStub),
            patch("ui.subtitle_page.db", database),
            patch("ui.subtitle_page.SpeechToText"),
            patch("ui.subtitle_page.Translator"),
            patch("ui.subtitle_page.TextToSpeech"),
            patch("ui.subtitle_page.VideoProcessor"),
        ]
        for item in self.patches:
            item.start()
        self.window = MainWindow()
        self.window.resize(1100, 700)
        self.window.nav_buttons[3].click()
        self.window.show()
        self.app.processEvents()
        # Qt's offscreen platform can retain Ctrl after a shortcut closes a page.
        # Keep selection/edit tests independent of shortcuts in earlier fixtures.
        QTest.keyRelease(self.window, Qt.Key.Key_Control)
        self.scroll = self.window.stack.currentWidget()
        self.page = self.window.subtitle_page

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        for item in reversed(self.patches):
            item.stop()

    def wheel(self, target, delta):
        position = target.rect().center()
        event = QWheelEvent(QPointF(position), QPointF(target.mapToGlobal(position)),
                            QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(target, event)
        self.app.processEvents()

    def test_wheel_scrolls_page_in_both_directions_and_sidebar_stays_fixed(self):
        self.window.resize(1100, 600)
        self.app.processEvents()
        self.assertIsInstance(self.scroll, ScrollablePage)
        self.assertIs(self.scroll.widget(), self.page)
        bar = self.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        sidebar_position = self.window.nav_buttons[3].mapToGlobal(QPoint())
        top = self.page.mapToGlobal(QPoint()).y()
        self.wheel(self.page, -120)
        self.assertGreater(bar.value(), 0)
        self.assertLess(self.page.mapToGlobal(QPoint()).y(), top)
        self.wheel(self.page, 120)
        self.assertEqual(bar.value(), 0)
        self.assertEqual(self.window.nav_buttons[3].mapToGlobal(QPoint()), sidebar_position)

    def test_keyboard_and_dragging_bar_reach_bottom_controls(self):
        self.window.resize(1100, 600)
        self.app.processEvents()
        bar = self.scroll.verticalScrollBar()
        QTest.mouseClick(self.page, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
        self.assertTrue(self.scroll.hasFocus())
        QTest.keyClick(self.scroll, Qt.Key.Key_PageDown)
        self.assertGreater(bar.value(), 0)
        QTest.keyClick(self.scroll, Qt.Key.Key_PageUp)
        self.assertEqual(bar.value(), 0)
        bar.setValue(bar.maximum())
        self.app.processEvents()
        workspace = self.page.workspace_splitter
        bottom = workspace.mapTo(self.scroll.viewport(), workspace.rect().bottomLeft())
        self.assertTrue(self.scroll.viewport().rect().contains(bottom))
        self.assertLessEqual(self.page.playback_controls.geometry().bottom(), self.page.height())

    def test_subtitle_table_keeps_its_own_wheel_scrolling(self):
        table = self.page.subtitle_table
        table.blockSignals(True)
        table.setRowCount(100)
        for row in range(100):
            table.setItem(row, 0, QTableWidgetItem(str(row)))
        table.blockSignals(False)
        self.app.processEvents()
        self.scroll.ensureWidgetVisible(table)
        outer_value = self.scroll.verticalScrollBar().value()
        self.wheel(table.viewport(), -120)
        self.assertGreater(table.verticalScrollBar().value(), 0)
        self.assertEqual(self.scroll.verticalScrollBar().value(), outer_value)

    def test_each_page_keeps_scroll_position_and_fitting_content_needs_no_bar(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        previous = bar.value()
        self.window.nav_buttons[0].click()
        self.app.processEvents()
        dashboard_scroll = self.window.stack.currentWidget()
        self.assertIsInstance(dashboard_scroll, ScrollablePage)
        self.assertEqual(dashboard_scroll.verticalScrollBar().maximum(), 0)
        self.window.nav_buttons[3].click()
        self.app.processEvents()
        self.assertEqual(bar.value(), previous)
        self.window.nav_buttons[4].click()
        self.assertIs(self.window.stack.currentWidget(), self.window.settings_page)

    def test_short_window_and_both_themes_allow_access_to_right_and_bottom(self):
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                self.window.apply_theme(theme)
                self.window.resize(900, 560)
                self.app.processEvents()
                self.assertEqual(self.window.size().width(), 900)
                self.assertEqual(self.window.size().height(), 560)
                self.assertGreater(self.scroll.verticalScrollBar().maximum(), 0)
                self.assertGreater(self.scroll.horizontalScrollBar().maximum(), 0)
                self.scroll.ensureWidgetVisible(self.page.promo_end_edit)
                self.app.processEvents()
                point = self.page.promo_end_edit.mapTo(self.scroll.viewport(),
                                                      self.page.promo_end_edit.rect().center())
                self.assertTrue(self.scroll.viewport().rect().contains(point))

    def test_sidebar_can_hide_and_reopen_without_changing_the_current_workspace(self):
        # The reference starts without a rail; navigation remains available
        # from the project menu and its keyboard shortcut.
        self.assertFalse(self.window.sidebar.isVisible())
        self.window.navigation_action.trigger()
        self.app.processEvents()
        self.assertTrue(self.window.sidebar.isVisible())
        self.app.processEvents()
        initial_width = self.window.stack.width()
        sidebar_width = self.window.sidebar.width()
        player = self.page.player
        for theme in ("dark", "light"):
            with self.subTest(theme=theme):
                self.window.apply_theme(theme)
                self.window.sidebar_toggle.click()
                self.app.processEvents()
                self.assertFalse(self.window.sidebar.isVisible())
                self.assertFalse(self.window.sidebar_toggle.isVisible())
                self.assertEqual(self.window.sidebar_toggle.arrowType(), Qt.ArrowType.RightArrow)
                self.assertEqual(self.window.stack.width(), initial_width + sidebar_width)
                self.assertIs(self.window.stack.currentWidget(), self.scroll)
                self.assertIs(self.page.player, player)
                self.assertTrue(self.window.nav_buttons[3].isChecked())
                self.window.navigation_action.trigger()
                self.app.processEvents()
                self.assertTrue(self.window.sidebar.isVisible())
                self.assertEqual(self.window.sidebar_toggle.arrowType(), Qt.ArrowType.LeftArrow)
                self.assertEqual(self.window.stack.width(), initial_width)
                self.window.nav_buttons[0].click()
                self.assertEqual(self.window.stack.currentIndex(), 0)
                self.window.nav_buttons[3].click()

    def test_sidebar_keyboard_shortcut_restores_the_menu(self):
        self.window.activateWindow()
        self.app.processEvents()
        self.assertFalse(self.window.sidebar.isVisible())
        QTest.keyClick(self.window, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        QTest.qWait(150)  # QAbstractButton animates shortcut activation before clicking.
        self.assertTrue(self.window.sidebar.isVisible())
        QTest.keyClick(self.window, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        QTest.qWait(150)
        self.assertFalse(self.window.sidebar.isVisible())

    def test_subtitle_buttons_fit_and_generate_the_correct_row_after_filtering(self):
        self.page.subtitle_lines = [
            SubtitleLine(1, 0, 3, "First caption.", "សាកល្បង"),
            SubtitleLine(2, 3, 6, "Second caption with more text. " * 6),
        ]
        for theme in ("dark", "light"):
            with self.subTest(theme=theme):
                self.window.apply_theme(theme)
                self.page._refresh_subtitle_table()
                self.app.processEvents()
                table = self.page.subtitle_table
                button = table.cellWidget(1, 7)
                option = QStyleOptionButton()
                option.initFrom(button)
                content = button.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, button)
                self.assertGreaterEqual(content.height(), button.fontMetrics().height())
                self.assertGreaterEqual(content.width(), button.fontMetrics().horizontalAdvance(button.text()))
                self.assertGreater(table.rowHeight(1), table.rowHeight(0))
                self.assertIn(self.page.subtitle_lines[1].source_text, table.item(1, 2).toolTip())
                self.assertIn("keep original sound", table.item(1, 2).toolTip())
                self.page.search_box.setText("Second")
                self.page.on_search_subtitles()
                self.assertTrue(table.isRowHidden(0))
                with patch.object(self.page, "_generate_single_line") as generate:
                    button.click()
                generate.assert_called_once_with(1)
