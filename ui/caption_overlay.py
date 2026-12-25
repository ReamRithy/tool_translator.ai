"""Rounded translucent pill captions with live animation styles, anchored to the displayed video."""

import math
from PyQt6.QtCore import Qt, QPointF, QRect, QRectF, pyqtSignal
from PyQt6.QtGui import (
    QColor, QFont, QPainter, QPen, QTextDocument, QTextOption, QTextCursor,
    QTextCharFormat,
)
from PyQt6.QtWidgets import QLabel

from modules.caption_layout import (
    CAPTION_FONT,
    DEFAULT_CAPTION_STYLE,
    caption_font_size,
    normalize_caption_position,
    normalize_caption_style,
)


class CaptionOverlay(QLabel):
    positionDragged = pyqtSignal(float, float)
    positionCommitted = pyqtSignal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._document = None
        self._fill_document = None
        self._style_id = DEFAULT_CAPTION_STYLE
        self._anim_progress = 1.0  # 0..1 elapsed inside current 3-word chunk
        self._words = ()
        self._active_word_index = -1
        self._tight_join = False
        self._font_pixels = 18
        self._pill_rect = QRectF()
        self._base_frame = QRectF()
        self._base_anchor = None
        self._dragging = False
        self._hovered = False
        self._drag_origin_global = QPointF()
        self._drag_origin_center = QPointF()
        self._last_drag_pos = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Drag subtitle to place it anywhere on the video")

    def _canvas_rect(self) -> QRectF:
        parent = self.parentWidget()
        if parent is not None and hasattr(parent, "video"):
            return QRectF(parent.video.geometry())
        return self._base_frame

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        if not self._dragging:
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.text():
            canvas = self._canvas_rect()
            if not canvas.isEmpty():
                self._dragging = True
                self._drag_origin_global = event.globalPosition()
                pill_center_in_parent = QPointF(self.geometry().topLeft()) + self._pill_rect.center()
                self._drag_origin_center = pill_center_in_parent
                self._last_drag_pos = None
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            canvas = self._canvas_rect()
            if not canvas.isEmpty():
                delta = event.globalPosition() - self._drag_origin_global
                center = self._drag_origin_center + delta
                nx = (center.x() - canvas.left()) / canvas.width()
                ny = (center.y() - canvas.top()) / canvas.height()
                pos = normalize_caption_position((nx, ny))
                if pos is not None:
                    self._last_drag_pos = pos
                    self.positionDragged.emit(pos[0], pos[1])
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            pos = self._last_drag_pos
            self._last_drag_pos = None
            self.update()
            if pos is not None:
                self.positionCommitted.emit(pos[0], pos[1])
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def setText(self, text):
        super().setText(text)
        parent = self.parentWidget()
        if parent is not None and hasattr(parent, "update_captions"):
            parent.update_captions()

    def set_caption_state(self, text: str, style_id: str = DEFAULT_CAPTION_STYLE,
                          anim_elapsed: float = 0.25, chunk_duration: float = 1.0,
                          words: tuple[str, ...] = (), active_word_index: int = -1,
                          tight_join: bool = False):
        self._style_id = normalize_caption_style(style_id)
        duration = max(0.05, float(chunk_duration))
        self._anim_progress = max(0.0, min(1.0, float(anim_elapsed) / duration))
        self._anim_elapsed = max(0.0, float(anim_elapsed))
        self._chunk_duration = duration
        self._words = tuple(words)
        self._active_word_index = int(active_word_index)
        self._tight_join = bool(tight_join)
        if self.text() != text:
            super().setText(text)
        parent = self.parentWidget()
        if parent is not None and hasattr(parent, "update_captions"):
            parent.update_captions()
        else:
            self.update()

    def _build_documents(self, text: str, width: int, pixels: int):
        style_id = self._style_id
        font = QFont(CAPTION_FONT)
        font.setPixelSize(pixels)
        font.setBold(True)

        outline_color = QColor("#b55cff") if style_id == "neon_glow" else QColor(0, 0, 0, 235)
        outline_width = max(1.0, pixels * (0.18 if style_id == "neon_glow" else 0.12))

        def make_doc():
            doc = QTextDocument()
            doc.setDefaultFont(font)
            doc.setDocumentMargin(max(2.0, pixels * 0.08))
            option = QTextOption(Qt.AlignmentFlag.AlignHCenter)
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            doc.setDefaultTextOption(option)
            if style_id == "karaoke_gold" and self._words and len(self._words) > 1:
                sep = "" if self._tight_join else " "
                doc.setPlainText(sep.join(self._words))
            else:
                doc.setPlainText(text)
            doc.setTextWidth(width)
            return doc

        outline_doc = make_doc()
        cursor = QTextCursor(outline_doc)
        cursor.select(QTextCursor.SelectionType.Document)
        outline_fmt = QTextCharFormat()
        outline_fmt.setForeground(QColor("white"))
        pen = QPen(outline_color, outline_width)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        outline_fmt.setTextOutline(pen)
        cursor.mergeCharFormat(outline_fmt)

        fill_doc = make_doc()
        fcursor = QTextCursor(fill_doc)
        fcursor.select(QTextCursor.SelectionType.Document)
        fill_fmt = QTextCharFormat()
        fill_fmt.setForeground(QColor("white"))
        fill_fmt.setTextOutline(QPen(Qt.PenStyle.NoPen))
        fcursor.mergeCharFormat(fill_fmt)

        if style_id == "karaoke_gold" and self._words and 0 <= self._active_word_index < len(self._words):
            sep = "" if self._tight_join else " "
            offset = 0
            for idx, word in enumerate(self._words):
                if idx == self._active_word_index:
                    wc = QTextCursor(fill_doc)
                    wc.setPosition(offset)
                    wc.setPosition(offset + len(word), QTextCursor.MoveMode.KeepAnchor)
                    gold = QTextCharFormat()
                    gold.setForeground(QColor("#ffd84d"))
                    wc.mergeCharFormat(gold)
                    break
                offset += len(word) + len(sep)

        return outline_doc, fill_doc

    def place(self, frame, anchor):
        if frame.isEmpty():
            return
        self._base_frame = frame
        self._base_anchor = anchor
        text = self.text()
        max_width = max(1, round(frame.width() * anchor.width))
        pixels = round(caption_font_size(frame.width(), frame.height()))
        pad_x = max(10.0, pixels * 0.62)
        pad_y = max(4.0, pixels * 0.25)
        inner_max = max(1, round(max_width - pad_x * 2))

        while True:
            pad_x = max(10.0, pixels * 0.62)
            pad_y = max(4.0, pixels * 0.25)
            inner_max = max(1, round(max_width - pad_x * 2))
            outline_doc, fill_doc = self._build_documents(text, inner_max, pixels)
            text_w = min(inner_max, max(pixels * 1.4, outline_doc.idealWidth()))
            text_h = outline_doc.size().height()
            box_w = min(max_width, text_w + pad_x * 2)
            box_h = text_h + pad_y * 2
            if box_h <= frame.height() * 0.42 or pixels <= 8:
                break
            pixels -= 1

        self._font_pixels = pixels
        self._document = outline_doc
        self._fill_document = fill_doc
        self._text_offset_x = (box_w - inner_max) / 2.0
        self._text_offset_y = pad_y
        # Leave small padding around widget bounds so pop/bounce scale never clips.
        margin_x = math.ceil(box_w * 0.12) + 4
        margin_y = math.ceil(box_h * 0.25) + 8
        widget_w = round(box_w) + margin_x * 2
        widget_h = round(box_h) + margin_y * 2
        self._pill_rect = QRectF(margin_x, margin_y, box_w, box_h)

        cx = frame.left() + frame.width() * anchor.x
        cy = frame.top() + frame.height() * anchor.y
        top = max(frame.top() - margin_y, min(cy - widget_h / 2.0, frame.bottom() - box_h - margin_y))
        left = cx - widget_w / 2.0
        self.setGeometry(QRect(round(left), round(top), widget_w, widget_h))
        self.update()

    def _animation_transform(self) -> tuple[float, float, float]:
        """Return (opacity, scale, y_shift_px) for current animation style & elapsed time."""
        elapsed = getattr(self, "_anim_elapsed", 0.25)
        duration = getattr(self, "_chunk_duration", 1.0)
        fade_out = max(0.0, min(1.0, (duration - elapsed) / 0.08))
        style_id = self._style_id
        if style_id == "fade_smooth":
            fade_in = min(1.0, elapsed / 0.18)
            return min(fade_in, fade_out), 1.0, 0.0
        if style_id == "slide_up":
            t = min(1.0, elapsed / 0.18)
            ease = 1.0 - (1.0 - t) ** 3
            shift = (1.0 - ease) * max(8.0, self._font_pixels * 0.55)
            return min(min(1.0, elapsed / 0.09), fade_out), 1.0, shift
        if style_id == "bounce_in":
            fade_in = min(1.0, elapsed / 0.06)
            if elapsed < 0.11:
                scale = 0.74 + (1.09 - 0.74) * (elapsed / 0.11)
            elif elapsed < 0.18:
                scale = 1.09 + (0.97 - 1.09) * ((elapsed - 0.11) / 0.07)
            elif elapsed < 0.24:
                scale = 0.97 + (1.0 - 0.97) * ((elapsed - 0.18) / 0.06)
            else:
                scale = 1.0
            return min(fade_in, fade_out), scale, 0.0
        if style_id == "neon_glow":
            fade_in = min(1.0, elapsed / 0.07)
            if elapsed < 0.12:
                scale = 0.90 + (1.03 - 0.90) * (elapsed / 0.12)
            elif elapsed < 0.20:
                scale = 1.03 + (1.0 - 1.03) * ((elapsed - 0.12) / 0.08)
            else:
                scale = 1.0
            return min(fade_in, fade_out), scale, 0.0
        # Default: rounded_box_pop / karaoke_gold
        fade_in = min(1.0, elapsed / 0.065)
        if elapsed < 0.11:
            scale = 0.88 + (1.03 - 0.88) * (elapsed / 0.11)
        elif elapsed < 0.18:
            scale = 1.03 + (1.0 - 1.03) * ((elapsed - 0.11) / 0.07)
        else:
            scale = 1.0
        return min(fade_in, fade_out), scale, 0.0

    def paintEvent(self, event):
        if self._document is None or not self.text():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        opacity, scale, y_shift = self._animation_transform()
        painter.setOpacity(opacity)

        center = self._pill_rect.center()
        painter.translate(center.x(), center.y() + y_shift)
        painter.scale(scale, scale)
        painter.translate(-center.x(), -center.y())

        # Rounded translucent dark pill box matching the reference look.
        bg_color = QColor(24, 12, 31, 185) if self._style_id == "neon_glow" else QColor(14, 15, 18, 200)
        border_color = QColor(181, 92, 255, 150) if self._style_id == "neon_glow" else QColor(255, 255, 255, 26)
        radius = max(6.0, self._font_pixels * 0.36)
        painter.setBrush(bg_color)
        if self._dragging or self._hovered:
            border_pen = QPen(QColor("#a875ff"), 1.6, Qt.PenStyle.DashLine)
        else:
            border_pen = QPen(border_color, 1.0)
        painter.setPen(border_pen)
        painter.drawRoundedRect(self._pill_rect, radius, radius)

        painter.translate(self._pill_rect.left() + self._text_offset_x, self._pill_rect.top() + self._text_offset_y)
        self._document.drawContents(painter)
        self._fill_document.drawContents(painter)
