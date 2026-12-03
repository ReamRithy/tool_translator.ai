"""Draw multiple subtitle/logo covers on a real FFmpeg frame preview."""

from dataclasses import replace

from PyQt6.QtCore import Qt, QRectF, QPointF, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QWidget, QLabel, QPushButton,
    QListWidget, QComboBox, QDoubleSpinBox, QSpinBox, QCheckBox,
    QDialogButtonBox, QFormLayout,
)

from modules.video_masks import VideoMask, validated_masks
from ui.worker import Worker, error_summary


class MaskCanvas(QWidget):
    region_drawn = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage()
        self.masks = []
        self.selected = -1
        self.anchor = None
        self.drag = None
        self.setMinimumSize(400, 240)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def image_rect(self):
        if self.image.isNull():
            return QRectF()
        scale = min(self.width() / self.image.width(), self.height() / self.image.height())
        w, h = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#10151e"))
        rect = self.image_rect()
        if rect.isEmpty():
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Loading video frame…")
            return
        painter.drawImage(rect, self.image)
        for index, mask in enumerate(self.masks):
            area = QRectF(rect.x() + mask.x * rect.width(), rect.y() + mask.y * rect.height(),
                          mask.width * rect.width(), mask.height * rect.height())
            painter.setPen(QPen(QColor("#4ade80" if index == self.selected else "#60a5fa"), 2))
            painter.drawRect(area)
            painter.drawText(area.adjusted(4, 3, -2, -2), Qt.AlignmentFlag.AlignTop, str(index + 1))
        if self.drag:
            painter.setPen(QPen(QColor("#facc15"), 2, Qt.PenStyle.DashLine))
            painter.drawRect(self.drag)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.image_rect().contains(event.position()):
            self.anchor = event.position()

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            rect = self.image_rect()
            point = QPointF(max(rect.left(), min(rect.right(), event.position().x())),
                            max(rect.top(), min(rect.bottom(), event.position().y())))
            self.drag = QRectF(self.anchor, point).normalized()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.anchor is None:
            return
        self.mouseMoveEvent(event)
        area, rect = self.drag, self.image_rect()
        self.anchor = self.drag = None
        self.update()
        if area and area.width() >= 4 and area.height() >= 4:
            self.region_drawn.emit(((area.x() - rect.x()) / rect.width(),
                                    (area.y() - rect.y()) / rect.height(),
                                    area.width() / rect.width(), area.height() / rect.height()))


class VideoMaskDialog(QDialog):
    def __init__(self, processor, video_path, masks=(), position=0, parent=None):
        super().__init__(parent)
        self.setObjectName("videoMaskDialog")
        self.setWindowTitle("បាំង Subtitle / Logo • Video Masks")
        self.resize(1080, 760)
        self.processor = processor
        self.video_path = video_path
        self.masks = list(validated_masks(masks))
        self._worker = None
        self._revision = 0
        self._closing_result = None
        self._loading = False
        self._duration = None
        root = QVBoxLayout(self)
        help_text = QLabel(
            "អូសលើរូបភាព ដើម្បីកំណត់តំបន់បាំង • Drag to replace the selected region. "
            "Add a region first to cover another subtitle or logo.\n"
            "Masks cover the entire video, before new Khmer subtitles. "
            "Use Solid black for complete coverage; blur can leave text recognizable."
        )
        help_text.setWordWrap(True)
        root.addWidget(help_text)
        body = QHBoxLayout()
        self.canvas = MaskCanvas()
        self.canvas.region_drawn.connect(self._drawn)
        body.addWidget(self.canvas, 4)
        sidebar = QVBoxLayout()
        self.region_list = QListWidget()
        self.region_list.setMaximumWidth(260)
        self.region_list.currentRowChanged.connect(self._select)
        sidebar.addWidget(self.region_list)
        for label, slot in (("+ Subtitle (bottom)", self._add_subtitle),
                            ("+ Logo (top right)", self._add_logo),
                            ("Remove selected", self._remove)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            sidebar.addWidget(button)
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem("Blur / ព្រិល", "blur")
        self.mode.addItem("Solid black / បាំងខ្មៅ", "solid")
        form.addRow("Cover:", self.mode)
        self.strength = QSpinBox()
        self.strength.setRange(1, 50)
        self.strength.setValue(20)
        form.addRow("Blur strength:", self.strength)
        self.coords = []
        for text in ("Left", "Top", "Width", "Height"):
            spin = QDoubleSpinBox()
            spin.setRange(0 if len(self.coords) < 2 else .1, 100)
            spin.setDecimals(1)
            spin.setSuffix("%")
            form.addRow(text + ":", spin)
            self.coords.append(spin)
            spin.valueChanged.connect(self._edited)
        self.mode.currentIndexChanged.connect(self._edited)
        self.strength.valueChanged.connect(self._edited)
        sidebar.addLayout(form)
        body.addLayout(sidebar, 1)
        root.addLayout(body, 1)
        time_row = QHBoxLayout()
        time_row.addWidget(QLabel("Preview time:"))
        self.position = QDoubleSpinBox()
        self.position.setRange(0, 864000)
        self.position.setDecimals(2)
        self.position.setSuffix(" s")
        self.position.setValue(max(0, position))
        self.position.valueChanged.connect(self._schedule)
        time_row.addWidget(self.position)
        self.original = QCheckBox("Compare original")
        self.original.toggled.connect(self._schedule)
        time_row.addWidget(self.original)
        time_row.addStretch()
        root.addLayout(time_row)
        self.status = QLabel("Preview uses the same filters as export.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText("Apply Masks / អនុវត្ត")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._render)
        self._refresh_list(0 if self.masks else -1)
        self._schedule()

    def _refresh_list(self, row):
        self.region_list.blockSignals(True)
        self.region_list.clear()
        for i, mask in enumerate(self.masks):
            self.region_list.addItem(f"{i + 1}. {'Blur' if mask.mode == 'blur' else 'Solid black'}")
        self.region_list.setCurrentRow(row)
        self.region_list.blockSignals(False)
        self._select(row)

    def _select(self, row):
        self._loading = True
        selected = 0 <= row < len(self.masks)
        for control in (*self.coords, self.mode, self.strength):
            control.setEnabled(selected)
        if selected:
            mask = self.masks[row]
            for spin, value in zip(self.coords, (mask.x, mask.y, mask.width, mask.height)):
                spin.setValue(value * 100)
            self.mode.setCurrentIndex(self.mode.findData(mask.mode))
            self.strength.setValue(mask.strength)
            self.strength.setEnabled(mask.mode == "blur")
        self._loading = False
        self.canvas.masks = self.masks
        self.canvas.selected = row
        self.canvas.update()

    def _add(self, mask):
        if len(self.masks) >= 12:
            self.status.setText("Maximum 12 regions. Remove a region before adding another.")
            return
        self.masks.append(mask)
        self._refresh_list(len(self.masks) - 1)
        self._schedule()

    def _add_subtitle(self):
        self._add(VideoMask())

    def _add_logo(self):
        self._add(VideoMask(.78, .03, .19, .14))

    def _remove(self):
        row = self.region_list.currentRow()
        if row >= 0:
            del self.masks[row]
            self._refresh_list(min(row, len(self.masks) - 1))
            self._schedule()

    def _drawn(self, region):
        row = self.region_list.currentRow()
        if row < 0:
            self._add(VideoMask(*region))
        else:
            self.masks[row] = replace(self.masks[row], **dict(zip(("x", "y", "width", "height"), region)))
            self._select(row)
            self._schedule()

    def _edited(self, *_):
        row = self.region_list.currentRow()
        if self._loading or row < 0:
            return
        x, y, w, h = [spin.value() / 100 for spin in self.coords]
        # Keep all coordinate controls valid when a region touches an edge.
        x, y = min(x, .999), min(y, .999)
        w, h = min(w, 1 - x), min(h, 1 - y)
        self.masks[row] = VideoMask(x, y, w, h, self.mode.currentData(), self.strength.value())
        self._refresh_list(row)
        self._schedule()

    def _schedule(self, *_):
        self._revision += 1
        self.timer.start()

    def _render(self):
        if self._worker is not None or self._closing_result is not None:
            return
        revision = self._revision
        position = self.position.value()
        masks = () if self.original.isChecked() else tuple(self.masks)
        outcome = {}

        def render():
            duration = self._duration
            if duration is None:
                duration = self.processor.get_duration(self.video_path)
            actual_position = min(position, max(0, duration - .1)) if duration > 0 else position
            return self.processor.preview_mask_frame(self.video_path, actual_position, masks), duration

        worker = Worker(render)
        self._worker = worker
        worker.finished_ok.connect(lambda result: outcome.update(result=result))
        worker.failed.connect(lambda error: outcome.update(error=error))
        worker.finished.connect(lambda: self._rendered(worker, outcome, revision))
        self.status.setText("Rendering preview…")
        worker.start()

    def _rendered(self, worker, outcome, revision):
        self._worker = None
        worker.deleteLater()
        if self._closing_result is not None:
            super().done(self._closing_result)
            return
        if revision != self._revision:
            self.timer.start()
            return
        if "error" in outcome:
            self.status.setText("Preview failed: " + error_summary(outcome["error"]))
            return
        data, duration = outcome["result"]
        image = QImage.fromData(data)
        if image.isNull():
            self.status.setText("Preview failed: could not decode frame.")
            return
        self._duration = duration
        if duration > 0:
            self.position.setMaximum(max(0, duration - .1))
        self.canvas.image = image
        self.canvas.update()
        self.status.setText("Original frame" if self.original.isChecked() else
                            "Export preview • Drag to adjust the selected region; choose another time to check coverage.")

    def done(self, result):
        self.timer.stop()
        if self._worker is not None:
            self._closing_result = result
            self.buttons.setEnabled(False)
            self.status.setText("Finishing current frame…")
            return
        super().done(result)

    def closeEvent(self, event):
        if self._worker is not None:
            event.ignore()
            self.done(QDialog.DialogCode.Rejected)
        else:
            self.timer.stop()
            super().closeEvent(event)
