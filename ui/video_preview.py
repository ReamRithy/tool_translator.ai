"""Video frames painted as a normal widget, including inside scroll areas.

QVideoWidget embeds a native window on Windows. Its stacking/clipping can fail
when its ancestors scroll or the transparent caption layer is raised. Painting
QVideoSink frames avoids that separate native window and keeps captions composited.
"""

from PyQt6.QtCore import Qt, QRectF, QSize, QSizeF, pyqtSlot, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPainterPath
from PyQt6.QtMultimedia import QVideoFrame, QVideoSink
from PyQt6.QtWidgets import QWidget


class VideoPreview(QWidget):
    frameGeometryChanged = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._frame = QVideoFrame()
        self._sink = QVideoSink(self)
        self._sink.videoFrameChanged.connect(self._receive_frame)
        self._paint_options = QVideoFrame.PaintOptions()
        self._paint_options.aspectRatioMode = Qt.AspectRatioMode.KeepAspectRatio
        self._paint_options.backgroundColor = QColor("black")

    def videoSink(self):
        return self._sink

    def set_fill(self, enabled):
        self._paint_options.aspectRatioMode = (
            Qt.AspectRatioMode.KeepAspectRatioByExpanding if enabled
            else Qt.AspectRatioMode.KeepAspectRatio
        )
        self.frameGeometryChanged.emit()
        self.update()

    def sizeHint(self):
        return QSize(480, 270)

    @pyqtSlot(QVideoFrame)
    def _receive_frame(self, frame):
        if frame.isValid():
            # Keep only the latest frame; update() coalesces pending repaints.
            old_size = self.display_frame_size()
            self._frame = QVideoFrame(frame)
            if old_size != self.display_frame_size():
                self.frameGeometryChanged.emit()
            self.update()

    def display_frame_size(self):
        size = self._frame.size()
        if self._frame.rotation().value in (90, 270):
            size.transpose()
        return size

    def content_rect(self):
        size = self.display_frame_size()
        if size.isEmpty():
            return QRectF(self.rect())
        scaled = QSizeF(size)
        scaled.scale(QSizeF(self.size()), self._paint_options.aspectRatioMode)
        return QRectF((self.width() - scaled.width()) / 2,
                      (self.height() - scaled.height()) / 2,
                      scaled.width(), scaled.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.frameGeometryChanged.emit()

    def clear(self):
        self._frame = QVideoFrame()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()), 6, 6)
        painter.setClipPath(outline)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self._frame.isValid():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            # Qt handles frame rotation, mirroring and aspect ratio here.
            self._frame.paint(painter, QRectF(self.rect()), self._paint_options)
        else:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            x, y = self.width() / 2, self.height() / 2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#11191f"))
            painter.drawEllipse(QRectF(x - 25, y - 25, 50, 50))
            painter.setBrush(QColor("#2a333c"))
            triangle = QPainterPath()
            triangle.moveTo(x - 6, y - 11)
            triangle.lineTo(x + 12, y)
            triangle.lineTo(x - 6, y + 11)
            triangle.closeSubpath()
            painter.drawPath(triangle)
