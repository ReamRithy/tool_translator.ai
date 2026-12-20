"""Paint and edit timeline clips without modifying their source media."""

from dataclasses import asdict
import math
import os

from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QColor, QPainter, QPen, QFont, QPolygonF
from PyQt6.QtWidgets import QWidget


class TimelineCanvas(QWidget):
    TRACK_LEFT = 138
    VIDEO_TOP = 24
    ORIGINAL_TOP = 50
    SUBTITLE_TOP = 74
    VOICE_TOP = 98
    MOTION_TOP = 122
    BANNER_TOP = 146
    PROMO_TOP = 170
    SOUND_TOP = 196

    def __init__(self, timeline):
        super().__init__(timeline)
        self.timeline = timeline
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Timeline: drag clips to move; drag their edges to trim; drop audio to add sound effects")
        self.setToolTip("Alt + drag a Motion Banner to copy it. Drag its edges to trim. Ctrl+Z / Ctrl+Y to undo / redo.")
        self.drag = None
        self.seek_drag = False
        self.update_height()

    def update_height(self):
        tracks = max((clip.track + 1 for clip in self.timeline.sound_clips), default=0)
        self.setFixedHeight(self.SOUND_TOP + tracks * 44 if tracks else self.SOUND_TOP)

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
        return QRectF(self.x_at(line.start * 1000), self.SUBTITLE_TOP,
                      max(3, (line.end - line.start) * self.scale()), 22)

    def motion_rect(self, cfg):
        return QRectF(self.x_at(cfg.start * 1000), self.MOTION_TOP, max(6, (cfg.end - cfg.start) * self.scale()), 22)

    def promo_rect(self, cfg):
        return QRectF(self.x_at(cfg.start * 1000), self.PROMO_TOP, max(6, (cfg.end - cfg.start) * self.scale()), 22)

    def banner_rect(self, cfg):
        return QRectF(self.x_at(cfg.start * 1000), self.BANNER_TOP, max(6, (cfg.end - cfg.start) * self.scale()), 22)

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
        bg = "#0d1116" if t.dark else "#f5f8fd"
        lane = "#11171c" if t.dark else "#e7eef8"
        text = "#efeff4" if t.dark else "#536780"
        p.fillRect(self.rect(), QColor(bg))
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        p.setFont(font)
        rows = [(self.VIDEO_TOP, 24, "Video", "video", "#eeebff"),
                (self.ORIGINAL_TOP, 22, "Original Audio", "wave", "#00dcc4"),
                (self.SUBTITLE_TOP, 22, "Khmer Subtitles", "text", "#f5d52e"),
                (self.VOICE_TOP, 22, "AI Dubbed Voice", "mic", "#c194ff"),
                (self.MOTION_TOP, 22, "Moving Text", "motion", "#8b6fff"),
                (self.BANNER_TOP, 22, "Motion Banner", "motion", "#ac4fff"),
                (self.PROMO_TOP, 22, "Logo", "image", "#d89228")]
        tracks = max((clip.track + 1 for clip in t.sound_clips), default=0)
        for track in range(tracks):
            rows.append((self.SOUND_TOP + track * 44, 36, f"Sound Effects {track + 1}", "music", "#4dd8c4"))
        for y, height, label, icon, accent in rows:
            p.setPen(QPen(QColor("#292e3d" if t.dark else "#d8e0ec"), 1))
            p.drawLine(5, y - 3, self.width() - 5, y - 3)
            p.fillRect(QRectF(self.TRACK_LEFT, y, self.width() - self.TRACK_LEFT - 4, height), QColor(lane))
            timeline_icon(icon, accent).paint(p, 8, y + height // 2 - 8, 16, 16)
            timeline_icon("eye", "#e9e8f1").paint(p, self.TRACK_LEFT - 23, y + height // 2 - 7, 16, 14)
            p.setPen(QColor(text))
            p.drawText(QRectF(30, y, self.TRACK_LEFT - 55, height), Qt.AlignmentFlag.AlignVCenter, label)
        p.save()
        p.setClipRect(QRectF(self.TRACK_LEFT, 0, self.width(), self.height()))
        pixels = self.scale()
        raw_step = 55 / pixels
        magnitude = 10 ** math.floor(math.log10(max(.001, raw_step)))
        step = next(n * magnitude for n in (1, 2, 5, 10) if n * magnitude >= raw_step)
        start = max(0, int(t.scroll.value() / pixels / step))
        end = int((t.scroll.value() + self.width()) / pixels / step) + 1
        p.setPen(QColor("#7a8297" if t.dark else "#7185a0"))
        font.setPixelSize(10)
        p.setFont(font)
        for tick in range(start * 5, end * 5):
            seconds = tick * step / 5
            x = self.x_at(seconds * 1000)
            p.drawLine(int(x), 19, int(x), 24 if tick % 5 == 0 else 22)
            if tick % 5 == 0:
                label = f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"
                p.drawText(QRectF(x - 15, 1, 60, 18), label)
        duration = t.media_duration()
        if duration:
            left, right = self.x_at(0), self.x_at(duration)
            clip = QRectF(left, self.VIDEO_TOP, max(2, right - left), 24)
            self._clip(p, clip, "#25e0d1")
            p.save()
            p.setClipRect(clip.adjusted(3, 3, -3, -3), Qt.ClipOperation.IntersectClip)
            if not t.filmstrip.isNull() and t.show_video.isChecked():
                p.drawPixmap(QRectF(left + 1, self.VIDEO_TOP + 1, max(1, clip.width() - 2), 22),
                             t.filmstrip, QRectF(t.filmstrip.rect()))
            p.restore()
            if not t.waveform.isNull() and t.show_wave.isChecked():
                p.drawPixmap(QRectF(left + 1, self.ORIGINAL_TOP, max(1, clip.width() - 2), 22),
                             t.waveform, QRectF(t.waveform.rect()))
        for row, line in enumerate(t.subtitles):
            selected = t.selection == ("subtitle", row)
            self._clip(p, self.subtitle_rect(line), "#dfb94f", title=line.khmer_text or line.source_text, selected=selected)
            paths = getattr(t.page, "_line_audio_paths", [])
            if row < len(paths) and paths[row]:
                rect = self.subtitle_rect(line)
                rect.moveTop(self.VOICE_TOP)
                self._clip(p, rect, "#b35cdd", waveform=t.sound_waves.get(paths[row]) if t.show_wave.isChecked() else None,
                           selected=t.selection == ("voice", row))
        motion_cfg = t.page.current_text_motion() if hasattr(t.page, "current_text_motion") else None
        if motion_cfg and (motion_cfg.enabled or motion_cfg.text):
            self._clip(
                p,
                self.motion_rect(motion_cfg),
                "#7b5cff" if motion_cfg.enabled else "#4e4675",
                title=f"T→  {motion_cfg.text or 'សូមស្វាគមន៍'}",
                selected=t.selection == ("motion", 0),
            )
        for key, cfg in enumerate(t.page.motion_banners()):
            if cfg.enabled:
                self._clip(p, self.banner_rect(cfg), "#a03dff", title="◆  " + cfg.title,
                           selected=t.selection == ("banner", key))
        promo_cfg = t.page.current_product_promo() if hasattr(t.page, "current_product_promo") else None
        if promo_cfg and (promo_cfg.enabled or promo_cfg.image_path):
            logo_label = os.path.basename(promo_cfg.image_path) if promo_cfg.image_path else "Logo"
            self._clip(
                p,
                self.promo_rect(promo_cfg),
                "#d89228" if promo_cfg.enabled else "#695432",
                title=logo_label,
                selected=t.selection == ("promo", 0),
            )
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
        p.setPen(QPen(QColor("#ab55ff"), 1.3))
        p.drawLine(int(x), 30, int(x), self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ab55ff"))
        p.drawPolygon(QPolygonF([QPointF(x - 7, 26), QPointF(x + 7, 26), QPointF(x, 38)]))
        p.setBrush(QColor("#7911df"))
        badge = QRectF(x - 38, 1, 76, 20)
        p.drawRoundedRect(badge, 5, 5)
        p.setPen(QColor("#ffffff"))
        font.setPixelSize(11)
        p.setFont(font)
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, t.clock.text())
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
            if self.VOICE_TOP <= point.y() <= self.VOICE_TOP + 22:
                rect.moveTop(self.VOICE_TOP)
                kind = "voice"
            if rect.contains(point):
                edge = "left" if point.x() - rect.left() < 7 else "right" if rect.right() - point.x() < 7 else "move"
                return kind, row, edge
        motion_cfg = self.timeline.page.current_text_motion() if hasattr(self.timeline.page, "current_text_motion") else None
        if motion_cfg and (motion_cfg.enabled or motion_cfg.text):
            rect = self.motion_rect(motion_cfg)
            if rect.contains(point):
                edge = "left" if point.x() - rect.left() < 7 else "right" if rect.right() - point.x() < 7 else "move"
                return "motion", 0, edge
        for key, cfg in reversed(list(enumerate(self.timeline.page.motion_banners()))):
            if cfg.enabled:
                rect = self.banner_rect(cfg)
                if rect.contains(point):
                    edge = "left" if point.x() - rect.left() < 7 else "right" if rect.right() - point.x() < 7 else "move"
                    return "banner", key, edge
        promo_cfg = self.timeline.page.current_product_promo() if hasattr(self.timeline.page, "current_product_promo") else None
        if promo_cfg and (promo_cfg.enabled or promo_cfg.image_path):
            rect = self.promo_rect(promo_cfg)
            if rect.contains(point):
                edge = "left" if point.x() - rect.left() < 7 else "right" if rect.right() - point.x() < 7 else "move"
                return "promo", 0, edge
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
                self.drag = {"hit": hit, "x": event.position().x(), "before": self.timeline.snapshot(),
                             "copy_pending": kind == "banner" and edge == "move" and bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)}
                self.update()
            elif event.position().x() >= self.TRACK_LEFT:
                self.timeline.selection = None
                self.seek_drag = True
                self.seek(event.position())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag and event.buttons() & Qt.MouseButton.LeftButton:
            if self.drag.get("copy_pending"):
                if abs(event.position().x() - self.drag["x"]) < 4:
                    return
                key = self.drag["hit"][1]
                self.drag["banner_original"] = self.timeline.page.motion_banners()[key].to_dict()
                copied = self.timeline.page.duplicate_banner(key)
                self.drag["hit"] = ("banner", copied, "move")
                self.timeline.selection = ("banner", copied)
                self.drag["copy_pending"] = False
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
