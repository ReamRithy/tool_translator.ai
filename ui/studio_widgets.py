"""Small painted controls used by the video studio reference layout."""

from PyQt6.QtCore import Qt, QRectF, QRect, QTimer, pyqtSlot, pyqtSignal, QEvent, QSize
from PyQt6.QtGui import QColor, QPainter, QPen, QPainterPath, QFont, QImage
from PyQt6.QtWidgets import QPushButton, QTableWidget, QWidget, QStatusBar, QScrollBar, QLabel, QToolButton, QCheckBox, QTabBar
from modules.caption_layout import CaptionAnchor
from modules.overlay_effects import (
    ProductPromoConfig,
    TextMotionConfig,
    render_motion_text_image,
    render_product_promo_image,
)
from ui.subtitle_delegate import SubtitleCellDelegate


class InspectorTabs(QTabBar):
    """Fit the existing inspectors and Promo without overflow arrows."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setIconSize(QSize(14, 14))
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)

    def tabSizeHint(self, index):
        return QSize((49, 49, 49, 84, 47, 52)[index], 28)


class PreviewToggleButton(QPushButton):
    """An accessible checkable preview action with a visible switch state."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = self.height() / 2
        painter.setPen(QPen(QColor("#c898ff"), 1))
        painter.setBrush(QColor("#ac60f8" if self.isChecked() else "#492280"))
        painter.drawRoundedRect(QRectF(self.width() - 60, y - 12, 46, 24), 12, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff" if self.isChecked() else "#c5b5df"))
        painter.drawEllipse(QRectF(self.width() - (36 if self.isChecked() else 57), y - 9, 18, 18))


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


class StudioSwitch(QCheckBox):
    """A normal accessible checkbox with the reference's right-aligned switch."""
    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 68, 23)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = self.height() / 2
        painter.setPen(QPen(QColor("#d4d5e1"), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(2, y - 6, 14, 13), 3, 3)
        if self.isChecked():
            path = QPainterPath()
            path.moveTo(5, y)
            path.lineTo(8, y + 3)
            path.lineTo(13, y - 3)
            painter.drawPath(path)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(QRectF(25, 0, self.width() - 68, self.height()),
                         Qt.AlignmentFlag.AlignVCenter, self.text())
        painter.setPen(QPen(QColor("#1dd5df" if self.isChecked() else "#555a70"), 1))
        painter.setBrush(QColor("#06bdce" if self.isChecked() else "#343847"))
        painter.drawRoundedRect(QRectF(self.width() - 36, y - 8, 34, 16), 8, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff" if self.isChecked() else "#aaaebf"))
        painter.drawEllipse(QRectF(self.width() - (16 if self.isChecked() else 33), y - 6, 12, 12))
        if self.hasFocus():
            painter.setPen(QPen(QColor("#aa64ed"), 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0, 0, -1, -1), 4, 4)


class SubtitleTable(QTableWidget):
    """Continue column rules through the empty editor, as in the reference."""

    linePreviewRequested = pyqtSignal(int)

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
        if self.rowCount() or self.property("stackedSubtitles"):
            return
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(self.property("emptyGridColor") or "#303c50"), 1))
        header = self.horizontalHeader()
        for column in range(self.columnCount()):
            if not self.isColumnHidden(column):
                x = header.sectionViewportPosition(column) + header.sectionSize(column) - 1
                painter.drawLine(x, 0, x, self.viewport().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.property("fitTextColumns"):
            fixed = sum(self.columnWidth(column) for column in range(self.columnCount())
                        if column not in (2, 3) and not self.isColumnHidden(column))
            space = max(130, self.viewport().width() - fixed)
            if self.property("stackedSubtitles"):
                self.setColumnWidth(3, space)
            else:
                self.setColumnWidth(2, round(space * .45))
                self.setColumnWidth(3, space - round(space * .45))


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


class MotionTextOverlay(QWidget):
    """Transparent live-animated Khmer text overlay inside PreviewStage."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._config = TextMotionConfig()
        self._position_sec = 0.0
        self._force_preview = False
        self._cache_key = None
        self._image = QImage()

    def set_state(self, config: TextMotionConfig, position_sec: float, force_preview: bool = False):
        self._config = config
        self._position_sec = position_sec
        self._force_preview = force_preview

    def place(self, frame: QRectF):
        if frame.isEmpty() or not self._config.enabled:
            self.hide()
            return
        visible = self._force_preview or (self._config.start <= self._position_sec <= self._config.end)
        if not visible:
            self.hide()
            return
        fw, fh = max(1, round(frame.width())), max(1, round(frame.height()))
        key = (self._config.text, self._config.opacity_pct, fw, fh)
        if key != self._cache_key:
            self._image = render_motion_text_image(self._config, fw, fh)
            self._cache_key = key
        iw, ih = max(1, self._image.width()), max(1, self._image.height())
        px, py = self._config.position_at(self._position_sec, fw, fh, iw, ih)
        self.setGeometry(QRect(round(frame.left() + px), round(frame.top() + py), iw, ih))
        self.show()
        self.update()

    def paintEvent(self, event):
        if not self._image.isNull():
            painter = QPainter(self)
            painter.drawImage(0, 0, self._image)


class ProductPromoOverlay(QWidget):
    """Transparent Product Promo corner card inside PreviewStage."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._config = ProductPromoConfig()
        self._position_sec = 0.0
        self._force_preview = False
        self._cache_key = None
        self._image = QImage()

    def set_state(self, config: ProductPromoConfig, position_sec: float, force_preview: bool = False):
        self._config = config
        self._position_sec = position_sec
        self._force_preview = force_preview

    def place(self, frame: QRectF):
        if frame.isEmpty() or not self._config.enabled:
            self.hide()
            return
        visible = self._force_preview or (self._config.start <= self._position_sec <= self._config.end)
        if not visible:
            self.hide()
            return
        fw, fh = max(1, round(frame.width())), max(1, round(frame.height()))
        key = (self._config.image_path, self._config.width_pct, self._config.opacity_pct, fw)
        if key != self._cache_key:
            self._image = render_product_promo_image(self._config, fw)
            self._cache_key = key
        if self._image.isNull():
            self.hide()
            return
        cw, ch = max(1, self._image.width()), max(1, self._image.height())
        cx, cy = self._config.corner_xy(fw, fh, cw, ch)
        self.setGeometry(QRect(round(frame.left() + cx), round(frame.top() + cy), cw, ch))
        self.show()
        self.update()

    def paintEvent(self, event):
        if not self._image.isNull():
            painter = QPainter(self)
            painter.drawImage(0, 0, self._image)


class PreviewStage(QWidget):
    """Keep the loading badge and overlays anchored to the displayed video."""

    def __init__(self, video, captions, badge, parent=None):
        super().__init__(parent)
        self.video, self.captions, self.badge = video, captions, badge
        self.motion_overlay = MotionTextOverlay(self)
        self.promo_overlay = ProductPromoOverlay(self)
        from ui.banner_studio import BannerOverlay
        self.banner_overlay = BannerOverlay(self)
        self.banner_overlays = [self.banner_overlay]
        self._wire_banner_overlay(self.banner_overlay, 0)
        self.time_label = QLabel("00:00:00 / 00:00:00", self)
        self.time_label.setObjectName("previewClock")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.time_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.caption_anchor = CaptionAnchor()
        self.caption_custom_pos = None
        self.caption_custom_ref_ratio = None
        self.preview_aspect = 0
        for child in (video, self.motion_overlay, self.promo_overlay, captions, badge):
            child.setParent(self)
        self.motion_overlay.hide()
        self.promo_overlay.hide()
        self.setMinimumHeight(180)
        self.video.frameGeometryChanged.connect(self.update_captions)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_video()
        self.update_captions()
        self.update_badge()

    def set_preview_aspect(self, index):
        self.preview_aspect = index
        self.video.set_fill(index == 2)
        self._place_video()
        self.update_captions()

    def _place_video(self):
        ratio = 9 / 16 if self.preview_aspect != 1 else 16 / 9
        width = min(self.width(), round(self.height() * ratio))
        height = min(self.height(), round(width / ratio))
        self.video.setGeometry((self.width() - width) // 2, (self.height() - height) // 2, width, height)

    def set_overlays(self, position_sec: float, motion_cfg: TextMotionConfig, promo_cfg: ProductPromoConfig,
                     force_motion: bool = False, force_promo: bool = False, banner_cfg=None, force_banner=False, baked_banner=False):
        self.motion_overlay.set_state(motion_cfg, position_sec, force_motion)
        self.promo_overlay.set_state(promo_cfg, position_sec, force_promo)
        if banner_cfg is not None:
            from modules.motion_banner import banner_instances
            from ui.banner_studio import BannerOverlay
            instances = banner_instances(banner_cfg)
            while len(self.banner_overlays) > len(instances):
                overlay = self.banner_overlays.pop()
                overlay.timer.stop()
                overlay.hide()
                overlay.deleteLater()
            while len(self.banner_overlays) < len(instances):
                overlay = BannerOverlay(self)
                self._wire_banner_overlay(overlay, len(self.banner_overlays))
                self.banner_overlays.append(overlay)
            for key, (overlay, config) in enumerate(zip(self.banner_overlays, instances)):
                overlay.suppress_paint = baked_banner
                overlay.set_state(config, position_sec, force_banner and key == 0)
        self.update_captions()

    def _wire_banner_overlay(self, overlay, key):
        overlay.dragStarted.connect(lambda: self.banner_page._begin_banner_drag(key))
        overlay.dragged.connect(lambda x, y, ratio: self.banner_page._move_banner_preview(key, x, y, ratio))
        overlay.dragFinished.connect(lambda: self.banner_page._finish_banner_drag())

    def update_captions(self):
        frame = self.video.content_rect().translated(self.video.x(), self.video.y())
        self.motion_overlay.place(frame)
        self.promo_overlay.place(frame)
        for overlay in self.banner_overlays:
            overlay.place(QRectF(self.video.geometry()) if overlay.config.position == "Custom (drag)" else frame)
        from modules.caption_layout import manual_caption_anchor, project_caption_position
        from modules.motion_banner import banner_caption_anchor, banner_geometry
        canvas = QRectF(self.video.geometry())
        if self.caption_custom_pos is not None and not canvas.isEmpty():
            # Respect the user's dragged position, projecting across aspect ratios if preview changed.
            src_size = self.video.display_frame_size()
            source_pair = (src_size.width(), src_size.height()) if not src_size.isEmpty() else None
            projected = project_caption_position(
                self.caption_custom_pos,
                source_size=source_pair,
                output_size=(canvas.width(), canvas.height()),
                video_fit="fill" if self.preview_aspect == 2 else "fit",
                ref_ratio=self.caption_custom_ref_ratio,
            ) or self.caption_custom_pos
            self.captions.place(canvas, manual_caption_anchor(*projected))
        else:
            anchor = self.caption_anchor
            if not frame.isEmpty():
                for overlay in self.banner_overlays:
                    if overlay.config.position == "Custom (drag)" and overlay.config.enabled and overlay.config.avoid_subtitles:
                        box = banner_geometry(overlay.config, canvas.width(), canvas.height()).translated(canvas.topLeft())
                        caption_y = frame.top() + anchor.y * frame.height()
                        if box.top() < caption_y + frame.height() * .05 and box.bottom() > caption_y - frame.height() * .05:
                            from dataclasses import replace
                            anchor = replace(anchor, y=max(.1, (box.top() - frame.top()) / frame.height() - .06))
                    else:
                        anchor = banner_caption_anchor(anchor, overlay.config, frame.width(), frame.height())
            self.captions.place(frame, anchor)
        self.motion_overlay.raise_()
        self.promo_overlay.raise_()
        for overlay in self.banner_overlays:
            overlay.raise_()
        self.captions.raise_()

    def update_badge(self):
        self.badge.setVisible(not self.badge.text().startswith(("Playing:", "Paused:", "Stopped:", "Loading:")))
        badge_width = min(self.width(), self.badge.sizeHint().width())
        self.badge.setGeometry(max(0, self.width() - badge_width - 6), self.height() - 25, badge_width, 22)
        self.badge.raise_()
        self.time_label.setGeometry(8, self.height() - 26, 180, 22)
        self.time_label.raise_()


class StudioStatusBar(QStatusBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.project_name = "Untitled project"
        self.duration_ms = 0
        self.activity = QToolButton(self)
        from ui.studio_timeline import timeline_icon
        self.activity.setText("Activity Log")
        self.activity.setIcon(timeline_icon("captions", "#dcd7e9"))
        self.activity.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.activity.setObjectName("activityLog")
        self.activity.setStyleSheet("QToolButton { color: #ddd9e7; background: #1a202e; border: 1px solid #363c50; border-radius: 5px; padding: 4px 10px; }")
        self.activity.clicked.connect(self._show_activity)
        self.messageChanged.connect(lambda _: self.update())

    def _show_activity(self):
        window = self.window()
        if hasattr(window, "subtitle_page"):
            window.stack.setCurrentIndex(3)
            window.subtitle_page.log_console.setFocus()
            window.stack.currentWidget().ensureWidgetVisible(window.subtitle_page.log_console)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.activity.setGeometry(max(300, self.width() - 540), 7, 145, 30)

    def paintEvent(self, event):
        from ui.studio_timeline import timeline_icon
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().window())
        painter.setPen(QColor(self.property("ruleColor") or "#303c50"))
        painter.drawLine(0, 0, self.width(), 0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(QFont("Segoe UI", 10))
        timeline_icon("folder", "#e6e3ee").paint(painter, 22, self.height() // 2 - 10, 20, 20)
        painter.setPen(self.palette().windowText().color())
        seconds = self.duration_ms // 1000
        duration = f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
        name = painter.fontMetrics().elidedText(self.project_name, Qt.TextElideMode.ElideRight, 220)
        label = name + "    │    Duration: " + duration
        window = self.window()
        if hasattr(window, "subtitle_page"):
            size = window.subtitle_page.video_widget.display_frame_size()
            if not size.isEmpty():
                label = name + f"    │    {size.width()} × {size.height()}    │    Duration: " + duration
        painter.drawText(QRectF(54, 0, max(250, self.activity.x() - 70), self.height()),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
        x = self.activity.geometry().right() + 24
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#00d0cb"))
        painter.drawEllipse(QRectF(x, self.height() / 2 - 8, 16, 16))
        painter.setPen(QColor("#dcd9e7"))
        message = painter.fontMetrics().elidedText(self.currentMessage(), Qt.TextElideMode.ElideRight, max(0, self.width() - x - 48))
        painter.drawText(QRectF(x + 28, 0, self.width() - x - 36, self.height()),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, message)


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
