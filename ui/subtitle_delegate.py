"""Wrap shaped subtitle text within its own cell, including unspaced Khmer."""

import math

from PyQt6.QtCore import Qt, QPointF, QSize, QRectF, QEvent
from PyQt6.QtGui import QPalette, QTextLayout, QTextOption, QColor, QPen
from PyQt6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem, QStyle, QApplication, QLineEdit, QComboBox


class SubtitleCellDelegate(QStyledItemDelegate):
    PADDING_X = 6
    PADDING_Y = 3

    def editorEvent(self, event, model, option, index):
        table = self.parent()
        if (table.property("stackedSubtitles") and index.column() == 3
                and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and option.rect.right() - event.position().x() < 58):
            if option.rect.right() - event.position().x() < 29:
                table.linePreviewRequested.emit(index.row())
            else:
                table.edit(index)
            return True
        return super().editorEvent(event, model, option, index)

    def _stacked_layout(self, opt, index, width):
        source = QStyleOptionViewItem(opt)
        source.text = index.siblingAtColumn(2).data() or ""
        source.font.setFamily("Microsoft YaHei UI")
        source.font.setPixelSize(12)
        original, h1 = self._layout(source, width)
        khmer = QStyleOptionViewItem(opt)
        khmer.font.setPixelSize(15)
        translated, h2 = self._layout(khmer, width)
        return original, h1, translated, h2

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
        stacked = self.parent().property("stackedSubtitles")
        if stacked:
            painter.setPen(QColor("#253039"))
            painter.drawLine(opt.rect.bottomLeft(), opt.rect.bottomRight())
            if index.column() == 9 and opt.state & QStyle.StateFlag.State_Selected:
                painter.fillRect(opt.rect.left(), opt.rect.top(), 3, opt.rect.height(), QColor("#a42fff"))
        if stacked and index.column() == 3:
            selected = bool(opt.state & QStyle.StateFlag.State_Selected)
            tools = 60 if selected else 0
            rect = opt.rect.adjusted(7, 4, -7 - tools, -4)
            original, h1, translated, h2 = self._stacked_layout(opt, index, rect.width())
            y = rect.top() + max(0, (rect.height() - h1 - h2 - 2) / 2)
            painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
            painter.setPen(QColor("#e9e9ee")); original.draw(painter, QPointF(rect.left(), y))
            painter.setPen(QColor("#ffffff")); translated.draw(painter, QPointF(rect.left(), y + h1 + 2))
            painter.setClipping(False)
            painter.setClipRect(opt.rect)
            if selected:
                from ui.studio_timeline import timeline_icon
                for offset, icon in ((56, "pen"), (28, "play")):
                    box = QRectF(opt.rect.right() - offset, opt.rect.center().y() - 12, 24, 24)
                    painter.setBrush(QColor("#382051")); painter.setPen(QColor("#704291")); painter.drawRoundedRect(box, 5, 5)
                    timeline_icon(icon, "#eee6ff").paint(painter, box.adjusted(5, 5, -5, -5).toRect())
            painter.restore()
            return
        if stacked and index.column() == 1:
            opt.text = opt.text.replace(" – ", "\n")
            opt.font.setPixelSize(11)
        if index.column() == 8:
            status = index.data() or "Pending"
            ready = status in {"Generated", "Synchronized", "Ready"} or status.startswith("Original audio")
            rect = QRectF(opt.rect).adjusted(8, 0, -7, 0)
            rect.setTop(opt.rect.center().y() - 12)
            rect.setHeight(25)
            painter.setRenderHint(painter.RenderHint.Antialiasing)
            color = QColor("#00dfb2" if ready else "#e1ba67")
            painter.setPen(color)
            font = opt.font
            font.setPixelSize(12 if stacked else 15)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "✓  Ready" if ready else "◷  Pending")
            painter.restore()
            return
        if index.column() == 4:
            from ui.studio_timeline import timeline_icon
            rect = QRectF(opt.rect).adjusted(4, 0, -4, 0)
            rect.setTop(opt.rect.center().y() - 14)
            rect.setHeight(28)
            painter.setPen(QPen(QColor("#37354c"), 1))
            painter.setBrush(QColor("#1b1d2b"))
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor("#dfd4f2"))
            label = index.data() or self.parent().property("defaultVoice") or "Default Voice"
            label = label.split(" (")[0]
            timeline_icon("mic", "#d7c1f1").paint(painter, int(rect.left()) + 4, int(rect.top()) + 6, 16, 16)
            timeline_icon("chevron", "#e5dff1").paint(painter, int(rect.right()) - 22, int(rect.top()) + 7, 14, 14)
            text_rect = rect.adjusted(24, 0, -26, 0)
            font = opt.font
            font.setPixelSize(12 if stacked else 14)
            painter.setFont(font)
            label = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(text_rect.width()))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, label)
            painter.restore()
            return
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
        if table.property("stackedSubtitles"):
            if index.column() == 3:
                _, h1, _, h2 = self._stacked_layout(opt, index, max(30, width - 74))
                return QSize(width, max(56, math.ceil(h1 + h2) + 12))
            if index.column() == 1:
                return QSize(width, 56)
        if index.column() in (4, 8, 9):
            return QSize(width, 32)
        check_width = 24 if opt.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator else 0
        _, height = self._layout(opt, width - self.PADDING_X * 2 - 1 - check_width)
        return QSize(width, max(32, math.ceil(height) + self.PADDING_Y * 2 + 1))

    def updateEditorGeometry(self, editor, option, index):
        if not isinstance(editor, QLineEdit):
            return super().updateEditorGeometry(editor, option, index)
        # Qt's expanding line editor must also stay inside the cell while typing.
        rect = option.rect.adjusted(1, 1, -1, -1)
        editor.setMinimumSize(0, 0)
        editor.setMaximumSize(rect.size())
        editor.setGeometry(rect)
