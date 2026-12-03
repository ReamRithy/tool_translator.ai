"""Paint and edit timeline clips without modifying their source media."""

from dataclasses import asdict
import math
import os

from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QColor, QPainter, QPen, QFont, QPolygonF
from PyQt6.QtWidgets import QWidget


class TimelineCanvas(QWidget):
    TRACK_LEFT = 202
    SOUND_TOP = 190

    def __init__(self, timeline):
        super().__init__(timeline)
        self.timeline = timeline
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Timeline: drag clips to move; drag their edges to trim; drop audio to add sound effects")
        self.drag = None
        self.seek_drag = False
        self.update_height()

    def update_height(self):
        tracks = max((clip.track + 1 for clip in self.timeline.sound_clips), default=0)
        self.setFixedHeight(self.SOUND_TOP + tracks * 44 if tracks else 188)

    def scale(self):
        available = max(1, self.width() - self.TRACK_LEFT - 8)
        seconds = (self.timeline._view_duration or self.timeline.duration()) / 1000
        base = available / (seconds * 1.05) if seconds else 1.8
        return base * self.timeline.zoom.value() / 40

    def x_at(self, milliseconds):
        return self.TRACK_LEFT + milliseconds / 1000 * self.scale() - self.timeline.scroll.value()

    def time_at(self, x):
        return max(0, (x - self.TRACK_LEFT + self.timeline.scroll.value()) / self.scale())

    def sound_rect(self, clip):
        return QRectF(self.x_at(clip.start * 1000), self.SOUND_TOP + clip.track * 44,
                      max(3, clip.duration * self.scale()), 36)

    def subtitle_rect(self, line):
        return QRectF(self.x_at(line.start * 1000), 103, max(3, (line.end - line.start) * self.scale()), 36)

    def _clip(self, p, rect, color, title="", waveform=None, source_in=0, source_out=1, selected=False):
        p.save()
        p.setPen(QPen(QColor("#f0e8ff" if selected else color), 1.6 if selected else 1))
        fill = QColor(color)
        fill.setAlpha(65 if self.timeline.dark else 45)
        p.setBrush(fill)
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 4, 4)
        p.setClipRect(rect.adjusted(3, 2, -3, -2), Qt.ClipOperation.IntersectClip)
        if waveform is not None and not waveform.isNull():
            source = QRectF(waveform.width() * source_in, 0,
                            max(1, waveform.width() * (source_out - source_in)), waveform.height())
            p.drawPixmap(rect.adjusted(3, 10, -3, -3), waveform, source)
        p.setPen(QColor("#e5d5ef" if self.timeline.dark else "#344663"))
        p.drawText(rect.adjusted(7, 1, -5, -2), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, title)
        p.restore()
        if selected:
            p.save()
            p.setClipRect(rect, Qt.ClipOperation.IntersectClip)
            p.setPen(QPen(QColor("#fff4ff"), 2))
            for x in (rect.left() + 5, rect.right() - 5):
                p.drawLine(QPointF(x, rect.top() + 12), QPointF(x, rect.bottom() - 12))
            p.restore()

    def paintEvent(self, event):
        from ui.studio_timeline import timeline_icon
        t = self.timeline
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = "#0d1422" if t.dark else "#f5f8fd"
        lane = "#141d2e" if t.dark else "#e7eef8"
        text = "#c4c6d4" if t.dark else "#536780"
        p.fillRect(self.rect(), QColor(bg))
        font = QFont("Arial")
        font.setStyleName("Narrow")
        font.setPixelSize(14)
        p.setFont(font)
        rows = [(33, 64, "", "video", "#a9b3c7"),
                (103, 36, "Khmer Subtitles", "captions", "#d6b653"),
                (146, 36, "AI Dubbed Voice", "mic", "#b372e9")]
        tracks = max((clip.track + 1 for clip in t.sound_clips), default=0)
        for track in range(tracks):
            rows.append((self.SOUND_TOP + track * 44, 36, f"Sound Effects {track + 1}", "music", "#4dd8c4"))
        for y, height, label, icon, accent in rows:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(lane))
            p.drawRoundedRect(QRectF(5, y, 190, height), 5, 5)
            p.drawRoundedRect(QRectF(self.TRACK_LEFT, y, self.width() - self.TRACK_LEFT - 4, height), 5, 5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#7d869a"))
            for dx in (0, 4):
                for dy in (-4, 0, 4):
                    p.drawEllipse(QRectF(16 + dx, y + height / 2 + dy, 1.6, 1.6))
            timeline_icon(icon, accent).paint(p, 40, y + height // 2 - 8, 16, 16)
            if label:
                timeline_icon("speaker", accent).paint(p, 65, y + height // 2 - 7, 14, 14)
                p.setPen(QColor(text))
                p.drawText(QRectF(92, y, 100, height), Qt.AlignmentFlag.AlignVCenter, label)
        cover = QRectF(91, 36, 98, 55)
        p.setBrush(QColor("#29384b" if t.dark else "#d6e4f2"))
        p.setPen(QPen(QColor("#4e6576"), 1))
        p.drawRoundedRect(cover, 6, 6)
        if not t.filmstrip.isNull():
            p.save()
            p.setClipRect(cover.adjusted(2, 2, -2, -2), Qt.ClipOperation.IntersectClip)
            p.drawPixmap(cover, t.filmstrip, QRectF(0, 0, t.filmstrip.width() / 16, t.filmstrip.height()))
            p.fillRect(cover, QColor(0, 0, 0, 70))
            p.restore()
        timeline_icon("eraser", "#e5eced").paint(p, 133, 43, 16, 16)
        p.setPen(QColor("#e9ebef"))
        p.drawText(QRectF(91, 66, 98, 22), Qt.AlignmentFlag.AlignCenter, "Cover")

        p.save()
        p.setClipRect(QRectF(self.TRACK_LEFT, 0, self.width(), self.height()))
        pixels = self.scale()
        raw_step = 180 / pixels
        magnitude = 10 ** math.floor(math.log10(max(.001, raw_step)))
        step = next(n * magnitude for n in (1, 2, 5, 10) if n * magnitude >= raw_step)
        start = max(0, int(t.scroll.value() / pixels / step))
        end = int((t.scroll.value() + self.width()) / pixels / step) + 1
        p.setPen(QColor("#7a8297" if t.dark else "#7185a0"))
        font.setPixelSize(12)
        p.setFont(font)
        for tick in range(start * 5, end * 5):
            seconds = tick * step / 5
            x = self.x_at(seconds * 1000)
            p.drawLine(int(x), 26, int(x), 33 if tick % 5 == 0 else 30)
            if tick % 5 == 0:
                label = f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"
                p.drawText(QRectF(x + 2, 0, 75, 23), label)
        duration = t.media_duration()
        if duration:
            left, right = self.x_at(0), self.x_at(duration)
            clip = QRectF(left, 33, max(2, right - left), 64)
            self._clip(p, clip, "#25e0d1")
            p.save()
            p.setClipRect(clip.adjusted(3, 3, -3, -3), Qt.ClipOperation.IntersectClip)
            if not t.filmstrip.isNull() and t.show_video.isChecked():
                p.drawPixmap(QRectF(left + 3, 38, max(1, clip.width() - 6), 33),
                             t.filmstrip, QRectF(t.filmstrip.rect()))
            if not t.waveform.isNull() and t.show_wave.isChecked():
                p.drawPixmap(QRectF(left + 3, 75, max(1, clip.width() - 6), 18),
                             t.waveform, QRectF(t.waveform.rect()))
            p.fillRect(QRectF(left + 3, 35, min(190, clip.width()), 18), QColor(12, 58, 70, 190))
            p.setPen(QColor("#defafa"))
            p.drawText(QRectF(left + 8, 35, max(0, clip.width() - 10), 18),
                       os.path.basename(t.page.video_path or t.player.source().fileName()))
            p.restore()
        for row, line in enumerate(t.subtitles):
            selected = t.selection == ("subtitle", row)
            self._clip(p, self.subtitle_rect(line), "#dfb94f", selected=selected)
            paths = getattr(t.page, "_line_audio_paths", [])
            if row < len(paths) and paths[row]:
                rect = self.subtitle_rect(line)
                rect.moveTop(146)
                self._clip(p, rect, "#b35cdd", waveform=t.sound_waves.get(paths[row]) if t.show_wave.isChecked() else None,
                           selected=t.selection == ("voice", row))
        for clip in t.sound_clips:
            title = os.path.basename(clip.source)
            if clip.muted:
                title = "Muted · " + title
            self._clip(p, self.sound_rect(clip), "#58d6bd" if not clip.muted else "#68758c", title,
                       t.sound_waves.get(clip.source) if t.show_wave.isChecked() else None, clip.source_in / clip.source_duration,
                       clip.source_out / clip.source_duration, t.selection == ("sound", clip.id))
            rect = self.sound_rect(clip)
            p.setPen(QPen(QColor("#c1fff1"), 1))
            for fade, leading in ((clip.fade_in, True), (clip.fade_out, False)):
                if fade:
                    edge = rect.left() if leading else rect.right()
                    inner = edge + fade * pixels * (1 if leading else -1)
                    p.drawLine(QPointF(edge, rect.bottom() - 3), QPointF(inner, rect.top() + 4))
        x = self.x_at(t.player.position())
        p.setPen(QPen(QColor("#f0f8ff"), 1.3))
        p.drawLine(int(x), 17, int(x), self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#f0f8ff"))
        p.drawPolygon(QPolygonF([QPointF(x - 5, 1), QPointF(x + 5, 1), QPointF(x + 5, 17),
                                QPointF(x, 25), QPointF(x - 5, 17)]))
        p.restore()

    def hit(self, point):
        if point.x() < self.TRACK_LEFT or point.x() >= self.width():
            return None
        for clip in reversed(self.timeline.sound_clips):
            rect = self.sound_rect(clip)
            if rect.contains(point):
                edge = "left" if point.x() - rect.left() < 7 else "right" if rect.right() - point.x() < 7 else "move"
                return "sound", clip.id, edge
        for row, line in enumerate(self.timeline.subtitles):
            rect = self.subtitle_rect(line)
            kind = "subtitle"
            if 146 <= point.y() <= 182:
                rect.moveTop(146)
                kind = "voice"
            if rect.contains(point):
                edge = "left" if point.x() - rect.left() < 7 else "right" if rect.right() - point.x() < 7 else "move"
                return kind, row, edge
        return None

    def seek(self, point):
        self.timeline.player.setPosition(min(self.timeline.player.duration(), round(self.time_at(point.x()) * 1000)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            hit = self.hit(event.position()) if event.position().x() >= self.TRACK_LEFT else None
            if hit:
                kind, key, edge = hit
                self.timeline.selection = (kind, key)
                self.drag = {"hit": hit, "x": event.position().x(), "before": self.timeline.snapshot()}
                self.update()
            elif event.position().x() >= self.TRACK_LEFT:
                self.timeline.selection = None
                self.seek_drag = True
                self.seek(event.position())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag and event.buttons() & Qt.MouseButton.LeftButton:
            delta = (event.position().x() - self.drag["x"]) / self.scale()
            track = max(0, min(15, int((event.position().y() - self.SOUND_TOP) // 44)))
            self.timeline.drag_edit(self.drag, delta, track, bool(event.modifiers() & Qt.KeyboardModifier.AltModifier))
        elif self.seek_drag:
            self.seek(event.position())
        else:
            hit = self.hit(event.position())
            self.setCursor(Qt.CursorShape.SizeHorCursor if hit and hit[2] != "move" else
                           Qt.CursorShape.OpenHandCursor if hit else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if self.drag:
            self.timeline.commit(self.drag["before"])
        self.drag = None
        self.seek_drag = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        hit = self.hit(event.position())
        if hit:
            self.timeline.selection = hit[:2]
            self.timeline.edit_properties()

    def contextMenuEvent(self, event):
        hit = self.hit(QPointF(event.pos()))
        if hit:
            self.timeline.selection = hit[:2]
        self.timeline.show_menu(event.globalPos(), self.time_at(event.pos().x()))

    def keyPressEvent(self, event):
        key = event.key()
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if ctrl and key == Qt.Key.Key_Z:
            self.timeline.undo()
        elif ctrl and key == Qt.Key.Key_Y:
            self.timeline.redo()
        elif ctrl and key == Qt.Key.Key_D:
            self.timeline.duplicate_selected()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.timeline.delete_selected()
        elif key == Qt.Key.Key_S and not ctrl:
            self.timeline.split_selected()
        elif key == Qt.Key.Key_Space:
            self.timeline.player.pause() if self.timeline.player.isPlaying() else self.timeline.player.play()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            offset = -1000 if key == Qt.Key.Key_Left else 1000
            self.timeline.player.setPosition(max(0, min(self.timeline.player.duration(), self.timeline.player.position() + offset)))
        else:
            super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(self.timeline.is_audio(url.toLocalFile()) for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if self.timeline.is_audio(url.toLocalFile())]
        if paths:
            track = max(0, min(15, int((event.position().y() - self.SOUND_TOP) // 44)))
            self.timeline.import_files(paths, self.time_at(event.position().x()), track)
            event.acceptProposedAction()
