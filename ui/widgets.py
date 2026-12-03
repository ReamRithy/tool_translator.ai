"""
widgets.py
----------
Reusable custom PyQt6 widgets: sidebar nav button, drag & drop upload zone,
dashboard stat card, and a simple toast-style notification label.
"""

from PyQt6.QtCore import Qt, QEvent, pyqtSignal, QPropertyAnimation, QEasingCurve
from PyQt6.QtWidgets import (
    QPushButton, QFrame, QLabel, QVBoxLayout, QHBoxLayout, QGraphicsOpacityEffect,
    QScrollArea, QLayout,
)
from PyQt6.QtGui import QDragEnterEvent, QDropEvent


class ScrollablePage(QScrollArea):
    """Keep a page's controls reachable when the window is smaller than its layout."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.setObjectName("pageScrollArea")
        self.setAccessibleName("Page scrolling")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.verticalScrollBar().setSingleStep(40)
        self.horizontalScrollBar().setSingleStep(40)
        # Recompute the scrollable extent as labels, fonts or controls change.
        if page.layout() is not None:
            page.layout().setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.setWidget(page)
        page.installEventFilter(self)
        # The central window supplies the current theme's background.
        page.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)

    def eventFilter(self, watched, event):
        if watched is self.widget() and event.type() == QEvent.Type.Wheel:
            # Background wheel input belongs to the page's scroll area. Tables
            # and text editors handle their own events before they reach here.
            self.wheelEvent(event)
            return event.isAccepted()
        return super().eventFilter(watched, event)


class SidebarButton(QPushButton):
    """Checkable navigation button used in the sidebar."""

    def __init__(self, text: str, icon_char: str = "•", parent=None):
        super().__init__(f"  {icon_char}   {text}", parent)
        self.setCheckable(True)
        self.setProperty("class", "sidebarBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(42)


class StatCard(QFrame):
    """Small dashboard KPI card: title + big number."""

    def __init__(self, title: str, value: str = "0", parent=None):
        super().__init__(parent)
        self.setProperty("class", "card")
        self.setMinimumHeight(96)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)

        self.title_label = QLabel(title)
        self.title_label.setProperty("class", "cardTitle")

        self.value_label = QLabel(value)
        self.value_label.setProperty("class", "statValue")

        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        layout.addStretch()

    def set_value(self, value):
        self.value_label.setText(str(value))


class DropZone(QFrame):
    """Drag-and-drop file upload area. Emits `filesDropped(list[str])`."""

    filesDropped = pyqtSignal(list)

    def __init__(self, hint_text: str = "Drag & drop a file here, or click to browse",
                 allowed_ext=None, parent=None):
        super().__init__(parent)
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(140)
        self.allowed_ext = [e.lower() for e in (allowed_ext or [])]

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label = QLabel(hint_text)
        self.label.setObjectName("dropZoneLabel")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setWordWrap(True)
        layout.addWidget(self.label)

        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_hint(self, text: str):
        self.label.setText(text)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        paths = [u.toLocalFile() for u in event.mimeData().urls()]
        if self.allowed_ext:
            paths = [p for p in paths if any(p.lower().endswith(e) for e in self.allowed_ext)]
        if paths:
            self.filesDropped.emit(paths)

    def mousePressEvent(self, event):
        from PyQt6.QtWidgets import QFileDialog
        filter_str = "All Files (*)"
        if self.allowed_ext:
            filter_str = f"Supported Files (*{' *'.join(self.allowed_ext)})"
        path, _ = QFileDialog.getOpenFileName(self, "Select file", "", filter_str)
        if path:
            self.filesDropped.emit([path])


class ToastLabel(QLabel):
    """Small fading notification banner, shown at the top of a page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            "background-color:#173a24; color:#7ee787; border:1px solid #2f7d4f;"
            "border-radius:6px; padding:8px 12px; font-size:12px;"
        )
        self.setVisible(False)
        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)

    def show_message(self, text: str, error: bool = False):
        if error:
            self.setStyleSheet(
                "background-color:#3a1717; color:#ff8f8f; border:1px solid #7d2f2f;"
                "border-radius:6px; padding:8px 12px; font-size:12px;"
            )
        else:
            self.setStyleSheet(
                "background-color:#173a24; color:#7ee787; border:1px solid #2f7d4f;"
                "border-radius:6px; padding:8px 12px; font-size:12px;"
            )
        self.setText(text)
        self.setVisible(True)
        self._effect.setOpacity(1.0)

        anim = QPropertyAnimation(self._effect, b"opacity", self)
        anim.setDuration(2500)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.InCubic)
        anim.finished.connect(lambda: self.setVisible(False))
        anim.start()
        self._anim = anim  # keep reference alive
