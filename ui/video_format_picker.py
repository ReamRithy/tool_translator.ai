"""Keyboard-accessible aspect ratio menu with canvas outlines and platform hints."""

from PyQt6.QtCore import Qt, QRectF, pyqtSignal
from PyQt6.QtGui import QAction, QPainter, QPen, QColor
from PyQt6.QtWidgets import (
    QPushButton, QMenu, QDialog, QVBoxLayout, QFormLayout, QSpinBox,
    QLabel, QDialogButtonBox, QStyleOptionButton, QStyle,
)

from modules.video_formats import VIDEO_FORMATS, validated_video_size


class AspectRatioMenu(QMenu):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for action in self.actions():
            rect = self.actionGeometry(action)
            if action.isChecked():
                painter.setPen(QColor("#2dd4bf"))
                painter.drawText(QRectF(rect.left() + 8, rect.top(), 18, rect.height()),
                                 Qt.AlignmentFlag.AlignCenter, "✓")
            size = action.data()
            if not isinstance(size, tuple):
                continue
            width, height = size
            scale = 21 / max(width, height)
            w, h = width * scale, height * scale
            painter.setPen(QPen(QColor("#2dd4bf" if action.isChecked() else "#c8ccd2"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(rect.right() - 28 - w / 2, rect.center().y() - h / 2, w, h))


class CustomVideoSizeDialog(QDialog):
    def __init__(self, size, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Custom Video Size / ទំហំវីដេអូ")
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.width_spin = QSpinBox()
        self.height_spin = QSpinBox()
        for spin, value in zip((self.width_spin, self.height_spin), size):
            spin.setRange(16, 4096)
            spin.setSingleStep(2)
            spin.setSuffix(" px")
            spin.setValue(value)
        form.addRow("Width / ទទឹង:", self.width_spin)
        form.addRow("Height / កម្ពស់:", self.height_spin)
        layout.addLayout(form)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.width_spin.valueChanged.connect(self._validate)
        self.height_spin.valueChanged.connect(self._validate)
        self._validate()

    @property
    def video_size(self):
        return self.width_spin.value(), self.height_spin.value()

    def _validate(self):
        try:
            validated_video_size(self.video_size)
            self.note.setText(f"{self.video_size[0]} × {self.video_size[1]} pixels")
            valid = True
        except ValueError as exc:
            self.note.setText(str(exc))
            valid = False
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)


class VideoFormatPicker(QPushButton):
    formatChanged = pyqtSignal()

    def paintEvent(self, event):
        # Paint the menu label explicitly so Qt's native split-button metrics
        # cannot consume its left padding in the compact settings card.
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.features &= ~QStyleOptionButton.ButtonFeature.HasMenu
        option.text = ""
        painter = QPainter(self)
        self.style().drawControl(QStyle.ControlElement.CE_PushButtonBevel, option, painter, self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().buttonText().color()
        painter.setPen(color)
        rect = self.rect().adjusted(11, 0, -25, 0)
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.setPen(QPen(color, 1))
        x, y = self.width() - 16, self.height() / 2
        painter.drawLine(int(x - 3), int(y - 2), int(x), int(y + 1))
        painter.drawLine(int(x), int(y + 1), int(x + 3), int(y - 2))

    def __init__(self, parent=None):
        super().__init__("Original", parent)
        self.video_size = None
        self.format_label = "Original"
        self.setAccessibleName("Video aspect ratio")
        self.setToolTip("ជ្រើសរើសសមាមាត្រវីដេអូតាម platform / Video aspect ratio")
        self.setMinimumWidth(125)
        menu = AspectRatioMenu(self)
        menu.setToolTipsVisible(True)
        menu.setStyleSheet("""
            QMenu { background:#2d2d2d; color:#edf0f6; border:1px solid #515151;
                    border-radius:8px; padding:6px; }
            QMenu::item { padding:9px 58px 9px 30px; border-radius:5px; }
            QMenu::item:selected { background:#454545; }
            QMenu::separator { height:1px; background:#464646; margin:5px 0; }
            QMenu::indicator { width:14px; height:14px; }
            QMenu::indicator:checked { background:transparent; image:none; }
        """)
        self.setMenu(menu)
        self.original_action = self._add_action("Original", None, "Keep the source video size.")
        self.custom_action = QAction("Custom…", menu)
        self.custom_action.setCheckable(True)
        self.custom_action.triggered.connect(self._choose_custom)
        menu.addAction(self.custom_action)
        menu.addSeparator()
        for preset in VIDEO_FORMATS:
            self._add_action(f"{preset.label}    {preset.usage}", preset.size,
                             f"{preset.width} × {preset.height} px · {preset.usage}", preset.label)
        self.original_action.setChecked(True)

    def _add_action(self, text, size, tooltip, label=None):
        action = self.menu().addAction(text)
        action.setData(size)
        action.setToolTip(tooltip)
        action.setCheckable(True)
        action.triggered.connect(lambda checked, a=action: self._select(a, size, label or text))
        return action

    def _select(self, action, size, label):
        size = validated_video_size(size)
        changed = size != self.video_size or label != self.format_label
        self.video_size, self.format_label = size, label
        for item in self.menu().actions():
            if item.isCheckable():
                item.setChecked(item is action)
        self.setText(label)
        if changed:
            self.formatChanged.emit()

    def _choose_custom(self):
        # QAction toggles before triggered; restore the selection if cancelled.
        previous = next((a for a in self.menu().actions()
                         if a.isCheckable() and a is not self.custom_action and a.isChecked()), None)
        dialog = CustomVideoSizeDialog(self.video_size or (1920, 1080), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._select(self.custom_action, dialog.video_size,
                         f"Custom {dialog.video_size[0]} × {dialog.video_size[1]}")
        else:
            self.custom_action.setChecked(previous is None)
        dialog.deleteLater()
