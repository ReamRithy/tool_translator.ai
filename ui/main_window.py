import os
from PyQt6.QtCore import Qt, QDir, QEvent
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QStackedWidget,
    QButtonGroup, QToolButton, QMenu, QApplication,
)
from ui.widgets import ScrollablePage
from ui.dashboard import DashboardPage
from ui.translator_page import TranslatorPage
from ui.voice_page import VoicePage
from ui.subtitle_page import SubtitlePage
from ui.settings_page import SettingsPage
from ui.studio_widgets import StudioStatusBar
from ui.studio_shell import StudioTitleBar, StudioNavigationButton

STYLES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "styles")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Khmer AI Voice Studio")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.resize(1280, 720)
        self.setMinimumSize(900, 560)
        central = QWidget()
        central.setObjectName("centralArea")
        self.setCentralWidget(central)
        shell = QVBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.title_bar = StudioTitleBar(self)
        shell.addWidget(self.title_bar)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        shell.addLayout(body, 1)
        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(86)
        navigation = QVBoxLayout(self.sidebar)
        navigation.setContentsMargins(6, 76, 6, 8)
        navigation.setSpacing(6)
        body.addWidget(self.sidebar)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        # Stable page indices are used by shortcuts and integrations.
        entries = (("Media", "image"), ("Translator", "captions"),
                   ("AI Voice", "mic"), ("Subtitles", "captions"), ("Settings", "settings"))
        self.nav_buttons = []
        for index, (label, icon) in enumerate(entries):
            button = StudioNavigationButton(label, icon, self.sidebar)
            self.nav_group.addButton(button, index)
            self.nav_buttons.append(button)
        for index in (0, 3, 2):
            navigation.addWidget(self.nav_buttons[index])
        self.nav_buttons[1].hide()
        self.audio_nav = StudioNavigationButton("Audio", "wave")
        self.mask_nav = StudioNavigationButton("Masks", "mask")
        self.nav_group.addButton(self.audio_nav, 5)
        self.nav_group.addButton(self.mask_nav, 6)
        navigation.addWidget(self.audio_nav)
        navigation.addWidget(self.mask_nav)
        navigation.addWidget(self.nav_buttons[4])
        navigation.addStretch()
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        body.addWidget(content, 1)
        self.stack = QStackedWidget()
        self.dashboard_page = DashboardPage()
        self.translator_page = TranslatorPage()
        self.voice_page = VoicePage()
        self.subtitle_page = SubtitlePage()
        self.settings_page = SettingsPage()
        for page in (self.dashboard_page, self.translator_page, self.voice_page, self.subtitle_page):
            self.stack.addWidget(ScrollablePage(page))
        self.stack.addWidget(self.settings_page)
        content_layout.addWidget(self.stack)
        self.sidebar_toggle = QToolButton(content)
        self.sidebar_toggle.setObjectName("sidebarToggle")
        self.sidebar_toggle.setFixedSize(30, 40)
        self.sidebar_toggle.move(4, 12)
        self.sidebar_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sidebar_toggle.setCheckable(True)
        self.sidebar_toggle.toggled.connect(self._set_sidebar_visible)
        self.sidebar_toggle.setChecked(False)
        self.sidebar.hide()
        self.sidebar_toggle.hide()
        self.sidebar_toggle.raise_()
        collapse = QToolButton()
        collapse.setObjectName("sidebarCollapse")
        collapse.setText("≪")
        collapse.setToolTip("Hide sidebar (Ctrl+B)")
        collapse.clicked.connect(self.sidebar_toggle.toggle)
        navigation.addWidget(collapse)
        self.nav_group.idClicked.connect(self._navigate)
        menu = self.title_bar.project_menu
        menu.addAction("Import Video…", self.subtitle_page.on_import_video)
        menu.addSeparator()
        for index, (label, _) in enumerate(entries):
            menu.addAction(label, lambda checked=False, i=index: self._navigate(i))
        menu.addSeparator()
        self.navigation_action = QAction("Show navigation", self)
        self.navigation_action.setCheckable(True)
        self.navigation_action.setShortcut("Ctrl+B")
        self.navigation_action.toggled.connect(self.sidebar_toggle.setChecked)
        self.addAction(self.navigation_action)
        menu.addAction(self.navigation_action)
        self.nav_buttons[3].setChecked(True)
        self.stack.setCurrentIndex(3)
        media_menu = QMenu(self.nav_buttons[0])
        media_menu.addAction("Text Translator", lambda: self._navigate(1))
        self.nav_buttons[0].setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.nav_buttons[0].customContextMenuRequested.connect(
            lambda point: media_menu.exec(self.nav_buttons[0].mapToGlobal(point)))
        self.settings_page.themeChanged.connect(self.apply_theme)
        self.setStatusBar(StudioStatusBar())
        self.statusBar().setFixedHeight(50)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage("Ready to edit")
        self.statusBar().hide()
        self.subtitle_page.player.sourceChanged.connect(self._update_project_title)
        self.subtitle_page.player.durationChanged.connect(self._update_project_title)
        self.apply_theme("dark")
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
                and isinstance(watched, QWidget) and watched.window() is self
                and not self.isMaximized() and not self.isFullScreen()):
            point = self.mapFromGlobal(event.globalPosition().toPoint())
            edges = Qt.Edge(0)
            if 0 <= point.x() < 6:
                edges |= Qt.Edge.LeftEdge
            elif self.width() - 6 <= point.x() < self.width():
                edges |= Qt.Edge.RightEdge
            if 0 <= point.y() < 6:
                edges |= Qt.Edge.TopEdge
            elif self.height() - 6 <= point.y() < self.height():
                edges |= Qt.Edge.BottomEdge
            if edges and self.windowHandle() and self.windowHandle().startSystemResize(edges):
                return True
        return super().eventFilter(watched, event)

    def _navigate(self, index):
        self.stack.setCurrentIndex(index if index < 5 else 3)
        self.nav_buttons[index if index < 5 else 3].setChecked(True)
        if index == 5:
            self.subtitle_page.inspector_tabs.setCurrentIndex(1)
            self.subtitle_page.chk_preserve_background.setFocus()
        elif index == 6:
            self.subtitle_page.inspector_tabs.setCurrentIndex(2)
            self.subtitle_page.chk_video_masks.setFocus()

    def _update_project_title(self, *_):
        path = self.subtitle_page.video_path
        name = os.path.splitext(os.path.basename(path))[0] if path else "Untitled project"
        self.title_bar.project_name.setText(name)
        self.statusBar().project_name = name
        self.statusBar().duration_ms = self.subtitle_page.player.duration()
        self.statusBar().update()

    def _set_sidebar_visible(self, visible):
        self.sidebar.setVisible(visible)
        self.sidebar_toggle.setVisible(visible)
        if hasattr(self, "navigation_action"):
            self.navigation_action.setChecked(visible)
        self.sidebar_toggle.setArrowType(Qt.ArrowType.LeftArrow if visible else Qt.ArrowType.RightArrow)
        label = "Hide sidebar" if visible else "Show sidebar"
        self.sidebar_toggle.setAccessibleName(label)
        self.sidebar_toggle.setToolTip(label + " (Ctrl+B)")

    def closeEvent(self, event):
        self.subtitle_page.timeline.shutdown()
        super().closeEvent(event)

    def apply_theme(self, mode):
        QDir.setSearchPaths("studioicons", [os.path.join(os.path.dirname(STYLES_DIR), "icons")])
        filename = "style.qss" if mode == "dark" else "style_light.qss"
        try:
            with open(os.path.join(STYLES_DIR, filename), encoding="utf-8") as source:
                stylesheet = source.read()
            with open(os.path.join(STYLES_DIR, "studio.qss"), encoding="utf-8") as source:
                stylesheet += "\n" + source.read()
            if mode == "light":
                with open(os.path.join(STYLES_DIR, "studio_light.qss"), encoding="utf-8") as source:
                    stylesheet += "\n" + source.read()
            self.setStyleSheet(stylesheet)
            self.subtitle_page.subtitle_table.setProperty("emptyGridColor", "#2b3040" if mode == "dark" else "#d8dfeb")
            self.subtitle_page.timeline.set_theme(mode)
            self.statusBar().setProperty("ruleColor", "#2b3040" if mode == "dark" else "#ccdaed")
        except FileNotFoundError:
            pass
