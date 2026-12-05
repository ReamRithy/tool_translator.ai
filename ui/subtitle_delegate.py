"""Wrap shaped subtitle text within its own cell, including unspaced Khmer."""

import math

from PyQt6.QtCore import Qt, QPointF, QSize
from PyQt6.QtGui import QPalette, QTextLayout, QTextOption
from PyQt6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem, QStyle, QApplication, QLineEdit, QComboBox


class SubtitleCellDelegate(QStyledItemDelegate):
    PADDING_X = 6
    PADDING_Y = 6

    def createEditor(self, parent, option, index):
        if index.column() == 4:
            from modules.voice_catalog import available_voices
            editor = QComboBox(parent)
            editor.addItem("Default AI Voice", "")
            for label in available_voices():
                editor.addItem(label, label)
            editor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            return editor
        return super().createEditor(parent, option, index)

    def setEditorData(self, editor, index):
        if isinstance(editor, QComboBox):
            choice = editor.findData(index.data(Qt.ItemDataRole.EditRole) or "")
            editor.setCurrentIndex(max(0, choice))
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentData(), Qt.ItemDataRole.EditRole)
        else:
            super().setModelData(editor, model, index)

    def _layout(self, option, width):
        # QTextLayout shapes Khmer clusters and can wrap a phrase that has no
        # spaces; Qt's default item delegate may paint it outside the column.
        text = option.text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\u2028")
        layout = QTextLayout(text, option.font)
        settings = QTextOption()
        settings.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        settings.setTextDirection(option.direction)
        settings.setAlignment(option.displayAlignment & (
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignRight |
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignJustify
        ))
        layout.setTextOption(settings)
        height = 0.0
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1, width))
            line.setPosition(QPointF(0, height))
            height += line.height()
        layout.endLayout()
        return layout, height

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        painter.save()
        painter.setClipRect(opt.rect, Qt.ClipOperation.IntersectClip)
        style = opt.widget.style() if opt.widget else QApplication.style()
        background = QStyleOptionViewItem(opt)
        background.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, background, painter, opt.widget)
        rect = opt.rect.adjusted(self.PADDING_X, self.PADDING_Y, -self.PADDING_X, -self.PADDING_Y)
        if opt.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator:
            check = style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, opt.widget)
            rect.setLeft(max(rect.left(), check.right() + self.PADDING_X))
        if not rect.isEmpty():
            layout, height = self._layout(opt, rect.width())
            role = (QPalette.ColorRole.HighlightedText
                    if opt.state & QStyle.StateFlag.State_Selected else QPalette.ColorRole.Text)
            painter.setPen(opt.palette.color(role))
            painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
            top = rect.top() + max(0, (rect.height() - height) / 2)
            layout.draw(painter, QPointF(rect.left(), top))
        painter.restore()

    def sizeHint(self, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        table = self.parent()
        width = table.columnWidth(index.column())
        check_width = 24 if opt.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator else 0
        _, height = self._layout(opt, width - self.PADDING_X * 2 - 1 - check_width)
        return QSize(width, max(44, math.ceil(height) + self.PADDING_Y * 2 + 1))

    def updateEditorGeometry(self, editor, option, index):
        if not isinstance(editor, QLineEdit):
            return super().updateEditorGeometry(editor, option, index)
        # Qt's expanding line editor must also stay inside the cell while typing.
        rect = option.rect.adjusted(1, 1, -1, -1)
        editor.setMinimumSize(0, 0)
        editor.setMaximumSize(rect.size())
        editor.setGeometry(rect)
