"""Outlined, shaped Khmer text anchored to the displayed video, not its bars."""

from PyQt6.QtCore import Qt, QRect
from PyQt6.QtGui import (
    QColor, QFont, QPainter, QPen, QTextDocument, QTextOption, QTextCursor,
    QTextCharFormat,
)
from PyQt6.QtWidgets import QLabel

from modules.caption_layout import CAPTION_FONT, caption_font_size


class CaptionOverlay(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._document = None
        self._fill_document = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def setText(self, text):
        super().setText(text)
        parent = self.parentWidget()
        if parent is not None and hasattr(parent, "update_captions"):
            parent.update_captions()

    def place(self, frame, anchor):
        if frame.isEmpty():
            return
        width = max(1, round(frame.width() * anchor.width))
        pixels = round(caption_font_size(frame.width(), frame.height()))
        while True:
            font = QFont(CAPTION_FONT)
            font.setPixelSize(pixels)
            font.setBold(True)
            document = QTextDocument()
            document.setDefaultFont(font)
            document.setDocumentMargin(max(2, pixels * .1))
            option = QTextOption(Qt.AlignmentFlag.AlignHCenter)
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            document.setDefaultTextOption(option)
            document.setPlainText(self.text())
            document.setTextWidth(width)
            cursor = QTextCursor(document)
            cursor.select(QTextCursor.SelectionType.Document)
            style = QTextCharFormat()
            style.setForeground(QColor("white"))
            pen = QPen(QColor("black"), max(1, pixels * .15))
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            style.setTextOutline(pen)
            cursor.mergeCharFormat(style)
            height = round(document.size().height())
            if height <= frame.height() * .4 or pixels <= 8:
                break
            pixels -= 1
        self._document = document
        # Qt draws a text outline over thin Khmer strokes. Paint a second,
        # unstroked white pass so the fill remains readable at preview scale.
        self._fill_document = document.clone()
        cursor = QTextCursor(self._fill_document)
        cursor.select(QTextCursor.SelectionType.Document)
        fill = QTextCharFormat()
        fill.setForeground(QColor("white"))
        fill.setTextOutline(QPen(Qt.PenStyle.NoPen))
        cursor.mergeCharFormat(fill)
        x = frame.left() + frame.width() * anchor.x - width / 2
        y = frame.top() + frame.height() * anchor.y - height / 2
        y = max(frame.top(), min(y, frame.bottom() - height))
        self.setGeometry(QRect(round(x), round(y), width, height))
        self.update()

    def paintEvent(self, event):
        if self._document is not None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._document.drawContents(painter)
            self._fill_document.drawContents(painter)
