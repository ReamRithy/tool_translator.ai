"""Window chrome and navigation for the desktop editing workspace."""
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtWidgets import QWidget, QLabel, QHBoxLayout, QToolButton, QMenu, QFrame
from ui.studio_timeline import timeline_icon


class StudioNavigationButton(QToolButton):
    def __init__(self, text, icon, parent=None):
        super().__init__(parent)
        self.setObjectName("studioNavigation")
        self.setText(text)
        self.setIcon(timeline_icon(icon, "#eef0f8"))
        self.setIconSize(QSize(27, 27))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setCheckable(True)
        self.setFixedSize(74, 71)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(text)


class StudioTitleBar(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("studioTitleBar")
        self.setFixedHeight(30)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 0, 0, 0)
        row.setSpacing(8)
        mark = QLabel()
        mark.setObjectName("studioBrandMark")
        mark.setFixedSize(23, 23)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(timeline_icon("wave", "#ffffff").pixmap(19, 19))
        row.addWidget(mark)
        brand = QLabel("Khmer AI <font color='#b882ff'>Voice Studio</font>")
        brand.setObjectName("studioBrand")
        row.addWidget(brand)
        divider = QFrame()
        divider.setObjectName("titleDivider")
        divider.setFixedSize(1, 24)
        row.addWidget(divider)
        folder = QLabel()
        folder.setPixmap(timeline_icon("folder", "#d2d4e0").pixmap(20, 20))
        row.addWidget(folder)
        self.project_name = QLabel("Untitled project")
        self.project_name.setObjectName("projectName")
        row.addWidget(self.project_name)
        self.project_menu = QMenu(self)
        self.project_menu_button = QToolButton()
        self.project_menu_button.setObjectName("projectMenuButton")
        self.project_menu_button.setIcon(timeline_icon("chevron", "#efedf7"))
        self.project_menu_button.setFixedSize(26, 30)
        self.project_menu_button.setAccessibleName("Project and workspace menu")
        self.project_menu_button.setToolTip("Project and workspace menu")
        self.project_menu_button.setMenu(self.project_menu)
        self.project_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        row.addWidget(self.project_menu_button)
        self.project_state = QLabel("")
        self.project_state.setObjectName("projectState")
        self.project_state.hide()
        row.addStretch()
        for icon, label, callback in (
            ("minimize", "Minimize", window.showMinimized),
            ("maximize", "Maximize / Restore", self.toggle_maximized),
            ("close", "Close", window.close),
        ):
            button = QToolButton()
            button.setObjectName("windowClose" if icon == "close" else "windowControl")
            button.setIcon(timeline_icon(icon, "#e6e7ed"))
            button.setIconSize(QSize(18, 18))
            button.setFixedSize(38, 28)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(callback)
            row.addWidget(button)

    def toggle_maximized(self):
        window = self.window()
        window.showNormal() if window.isMaximized() else window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_maximized()
