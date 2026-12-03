

import os
from PyQt6.QtCore import Qt, QDir
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QLabel, QStackedWidget,
    QButtonGroup, QToolButton
)

from ui.widgets import SidebarButton, ScrollablePage
from ui.dashboard import DashboardPage
from ui.translator_page import TranslatorPage
from ui.voice_page import VoicePage
from ui.subtitle_page import SubtitlePage
from ui.settings_page import SettingsPage
from ui.studio_widgets import StudioStatusBar

STYLES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "styles")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Khmer AI Voice Studio")
        self.resize(1376, 742)
        self.setMinimumSize(900, 560)

        central = QWidget()
        central.setObjectName("centralArea")
        self.setCentralWidget(central)

        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ---------------- Sidebar ----------------
        sidebar = self.sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(230)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 12)
        sidebar_layout.setSpacing(2)

        logo = QLabel("Khmer AI Voice\nStudio")
        logo.setObjectName("sidebarLogo")
        sub = QLabel("Translate. Dub. Speak Khmer.")
        sub.setObjectName("sidebarSub")
        sidebar_layout.addWidget(logo)
        sidebar_layout.addWidget(sub)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        nav_items = [
            ("Dashboard", "🏠"),
            ("Text Translator", "🈺"),
            ("Voice Generator", "🎙"),
            ("Video & Subtitle Studio", "🎬"),
            ("Settings", "⚙"),
        ]
        self.nav_buttons = []
        for i, (label, icon) in enumerate(nav_items):
            btn = SidebarButton(label, icon)
            self.nav_group.addButton(btn, i)
            sidebar_layout.addWidget(btn)
            self.nav_buttons.append(btn)

        sidebar_layout.addStretch()
        root_layout.addWidget(sidebar)

        # Float the menu handle beside the upper workspace. The timeline can
        # then span the full left area, including the space under this handle.
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(content, 1)
        self.sidebar_toggle = QToolButton(content)
        self.sidebar_toggle.setObjectName("sidebarToggle")
        self.sidebar_toggle.setFixedSize(24, 33)
        self.sidebar_toggle.move(18, 14)
        self.sidebar_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sidebar_toggle.setCheckable(True)
        self.sidebar_toggle.setChecked(False)
        self.sidebar_toggle.setShortcut("Ctrl+B")
        self.sidebar_toggle.toggled.connect(self._set_sidebar_visible)
        self._set_sidebar_visible(False)

        # ---------------- Stacked pages ----------------
        self.stack = QStackedWidget()
        self.dashboard_page = DashboardPage()
        self.translator_page = TranslatorPage()
        self.voice_page = VoicePage()
        self.subtitle_page = SubtitlePage()
        self.settings_page = SettingsPage()

        for page in (self.dashboard_page, self.translator_page, self.voice_page,
                     self.subtitle_page):
            self.stack.addWidget(ScrollablePage(page))
        # Settings already contains its own scroll area.
        self.stack.addWidget(self.settings_page)

        content_layout.addWidget(self.stack, stretch=1)
        self.sidebar_toggle.raise_()

        self.nav_group.idClicked.connect(self.stack.setCurrentIndex)
        self.nav_buttons[3].setChecked(True)
        self.stack.setCurrentIndex(3)

        self.settings_page.themeChanged.connect(self.apply_theme)

        self.setStatusBar(StudioStatusBar())
        self.statusBar().setFixedHeight(21)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage("Ready")

        self.apply_theme("dark")

    # ------------------------------------------------------------------ #
    def _set_sidebar_visible(self, visible: bool):
        self.sidebar.setVisible(visible)
        self.sidebar_toggle.setArrowType(
            Qt.ArrowType.LeftArrow if visible else Qt.ArrowType.RightArrow
        )
        label = "Hide sidebar / លាក់ម៉ឺនុយ" if visible else "Show sidebar / បង្ហាញម៉ឺនុយ"
        self.sidebar_toggle.setAccessibleName(label)
        self.sidebar_toggle.setToolTip(label + " (Ctrl+B)")

    def closeEvent(self, event):
        self.subtitle_page.timeline.shutdown()
        super().closeEvent(event)

    def apply_theme(self, mode: str):
        QDir.setSearchPaths("studioicons", [os.path.join(os.path.dirname(STYLES_DIR), "icons")])
        filename = "style.qss" if mode == "dark" else "style_light.qss"
        path = os.path.join(STYLES_DIR, filename)
        try:
            with open(path, "r", encoding="utf-8") as f:
                stylesheet = f.read()
            with open(os.path.join(STYLES_DIR, "studio.qss"), "r", encoding="utf-8") as f:
                stylesheet += "\n" + f.read()
            if mode == "light":
                with open(os.path.join(STYLES_DIR, "studio_light.qss"), "r", encoding="utf-8") as f:
                    stylesheet += "\n" + f.read()
            self.setStyleSheet(stylesheet)
            self.subtitle_page.subtitle_table.setProperty(
                "emptyGridColor", "#303c50" if mode == "dark" else "#d8dfeb"
            )
            self.subtitle_page.timeline.set_theme(mode)
            self.statusBar().setProperty("ruleColor", "#303c50" if mode == "dark" else "#ccdaed")
        except FileNotFoundError:
            pass
