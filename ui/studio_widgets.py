"""Small painted controls used by the video studio reference layout."""

from PyQt6.QtCore import Qt, QRectF, QTimer, pyqtSlot, QEvent
from PyQt6.QtGui import QColor, QPainter, QPen, QPainterPath
from PyQt6.QtWidgets import QPushButton, QTableWidget, QWidget, QStatusBar, QScrollBar, QLabel
from modules.caption_layout import CaptionAnchor
from ui.subtitle_delegate import SubtitleCellDelegate


class ExportButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.drawLine(self.width() - 39, 1, self.width() - 39, self.height() - 2)
        painter.setPen(QPen(QColor("#dcecff"), 1.8))
        x, y = self.width() - 20, self.height() / 2
        path = QPainterPath()
        path.moveTo(x - 3, y - 6)
        path.lineTo(x + 3, y)
        path.lineTo(x - 3, y + 6)
        painter.drawPath(path)


class SubtitleTable(QTableWidget):
    """Continue column rules through the empty editor, as in the reference."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setItemDelegate(SubtitleCellDelegate(self))
        self.row_resize_timer = QTimer(self)
        self.row_resize_timer.setSingleShot(True)
        self.row_resize_timer.setInterval(80)
        self.row_resize_timer.timeout.connect(self.resizeRowsToContents)
        self.horizontalHeader().sectionResized.connect(self.schedule_row_resize)

    @pyqtSlot(int, int, int)
    def schedule_row_resize(self, *_):
        self.row_resize_timer.start()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.rowCount():
            return
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(self.property("emptyGridColor") or "#303c50"), 1))
        header = self.horizontalHeader()
        for column in range(self.columnCount()):
            if not self.isColumnHidden(column):
                x = header.sectionViewportPosition(column) + header.sectionSize(column) - 1
                painter.drawLine(x, 0, x, self.viewport().height())


class VideoBadge(QLabel):
    def setText(self, text):
        super().setText(text)
        self._update_stage()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._update_stage()

    def _update_stage(self):
        parent = self.parentWidget()
        if isinstance(parent, PreviewStage):
            parent.update_badge()


class PreviewStage(QWidget):
    """Keep the loading badge across the bottom edge of the video canvas."""

    def __init__(self, video, captions, badge, parent=None):
        super().__init__(parent)
        self.video, self.captions, self.badge = video, captions, badge
        self.time_label = QLabel("00:00:00 / 00:00:00", self)
        self.time_label.setObjectName("previewClock")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.time_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.caption_anchor = CaptionAnchor()
        for child in (video, captions, badge):
            child.setParent(self)
        self.setMinimumHeight(200)
        self.captions.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.video.frameGeometryChanged.connect(self.update_captions)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.video.setGeometry(self.rect())
        self.update_captions()
        self.update_badge()

    def update_captions(self):
        frame = self.video.content_rect().translated(self.video.x(), self.video.y())
        self.captions.place(frame, self.caption_anchor)
        self.captions.raise_()

    def update_badge(self):
        self.badge.setVisible(not self.badge.text().startswith(("Playing:", "Paused:", "Stopped:", "Loading:")))
        badge_width = min(self.width(), self.badge.sizeHint().width())
        self.badge.setGeometry(max(0, self.width() - badge_width - 6), self.height() - 25, badge_width, 22)
        self.badge.raise_()
        self.time_label.setGeometry(8, self.height() - 26, 180, 22)
        self.time_label.raise_()


class StudioStatusBar(QStatusBar):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().window())
        painter.setPen(QColor(self.property("ruleColor") or "#303c50"))
        painter.drawLine(0, 0, self.width(), 0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#36d481"))
        painter.drawEllipse(QRectF(10, self.height() / 2 - 4.5, 9, 9))
        painter.setPen(self.palette().windowText().color())
        painter.drawText(QRectF(28, 1, self.width() - 36, self.height() - 1),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         self.currentMessage())


class ConsoleScrollBar(QScrollBar):
    """An empty console shows unobtrusive arrow ends instead of a full thumb."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Vertical, parent)

    def paintEvent(self, event):
        if self.maximum() > self.minimum():
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().window())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#69758a"))
        x = self.width() / 2
        for y, direction in ((6, -1), (self.height() - 6, 1)):
            path = QPainterPath()
            path.moveTo(x - 3, y - direction * 2)
            path.lineTo(x + 3, y - direction * 2)
            path.lineTo(x, y + direction * 2)
            path.closeSubpath()
            painter.drawPath(path)
