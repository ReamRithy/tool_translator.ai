"""Video timeline with asynchronous filmstrip previews and playback seeking."""

import os
import re
import uuid
from dataclasses import asdict, replace

from PyQt6.QtCore import Qt, QSize, QTimer, pyqtSlot
from PyQt6.QtGui import QColor, QPainter, QPixmap, QIcon
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QToolButton, QSlider,
    QScrollBar, QApplication,
    QScrollArea, QFileDialog, QMenu, QDialog, QFormLayout, QDoubleSpinBox,
    QSpinBox, QCheckBox, QDialogButtonBox, QLabel, QMessageBox,
)
from modules.timeline_audio import SoundClip, TimelineAudioError, validated_clips, save_timeline, load_timeline
from modules.subtitle_generator import SubtitleLine
from ui.timeline_audio_player import TimelineAudioPlayer
from ui.timeline_canvas import TimelineCanvas
from ui.media_job import MediaJob


_PATHS = {
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "console": '<rect x="2" y="4" width="20" height="16" rx="3"/><path d="m6 8 4 4-4 4M13 16h5"/>',
    "folder": '<path d="M3 6h7l2 3h9v11H3z"/>',
    "settings": '<path d="m9 3-1 3-3 1-2 4 2 2v4l4 2 3-1 3 1 4-2v-4l2-2-2-4-3-1-1-3z"/><circle cx="12" cy="12" r="3"/>',
    "mask": '<rect x="3" y="3" width="18" height="18" rx="2" stroke-dasharray="2 3"/>',
    "minimize": '<path d="M4 12h16"/>',
    "maximize": '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    "close": '<path d="m5 5 14 14M19 5 5 19"/>',
    "expand": '<path d="M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6"/>',
    "back": '<path d="m15 5-8 7 8 7M4 5v14"/>',
    "next": '<path d="m9 5 8 7-8 7M20 5v14"/>',
    "pause": '<path d="M8 4v16M16 4v16"/>',
    "stop": '<rect x="5" y="5" width="14" height="14"/>',
    "export": '<path d="M12 16V2m-5 5 5-5 5 5M4 13v8h16v-8"/>',
    "translate": '<path d="M3 5h12M9 2v3M5 5c1 6 4 8 9 11M13 5c-1 6-4 9-10 12M14 21l4-10 4 10M16 17h4"/>',
    "text": '<path d="M4 5h16M12 5v16M8 21h8"/>',
    "pen": '<path d="m4 16 12-12 4 4L8 20H4zM14 6l4 4"/>',
    "hand": '<path d="M8 13V6a2 2 0 0 1 3 0v6-8a2 2 0 0 1 3 0v8-6a2 2 0 0 1 3 0v7-4a2 2 0 0 1 3 0v7c0 8-10 8-13 3l-4-6a2 2 0 0 1 3-2z"/>',
    "camera": '<path d="m7 6 2-3h6l2 3h4v15H3V6z"/><circle cx="12" cy="13" r="4"/>',
    "add": '<path d="M12 4v16M4 12h16"/>',
    "pointer": '<path d="m6 3 13 9-7 1-3 7zM12 13l4 7"/>',
    "undo": '<path d="m8 4-5 5 5 4M3 9h11a6 6 0 0 1 0 12H9"/>',
    "redo": '<path d="m16 4 5 5-5 4M21 9H10a6 6 0 0 0 0 12h5"/>',
    "in": '<path d="M5 5h4v14H5M13 5v14M17 5h2v14h-2"/>',
    "out": '<path d="M19 5h-4v14h4M11 5v14M5 5h2v14H5"/>',
    "split": '<path d="M12 3v18M4 6h4v12H4M20 6h-4v12h4"/>',
    "trash": '<path d="M4 6h16M9 3h6M6 6l1 15h10l1-15"/>',
    "crop": '<path d="M6 2v16h16M2 6h16v16M10 10h4v4"/>',
    "rotate": '<path d="M5 8a8 8 0 1 1-1 8M5 3v5h5M10 8l-2 9h9l-3-9"/>',
    "captions": '<rect x="3" y="4" width="18" height="14" rx="2"/><path d="M6 9h5M6 13h8M15 9h3M17 13h1M8 21h8"/>',
    "music": '<path d="M10 18V4l10-2v14M10 8l10-2"/><ellipse cx="6" cy="18" rx="4" ry="3"/><ellipse cx="16" cy="16" rx="4" ry="3"/>',
    "eraser": '<path d="m4 12 9-9 8 8-10 10H7zM9 7l8 8M11 21h10"/>',
    "wand": '<path d="m3 21 12-12 3 3L6 24zM16 2v4M14 4h4M4 5v4M2 7h4M21 7v4M19 9h4"/>',
    "effects": '<path d="m12 3 2 5 6 1-4 4 1 6-5-3-5 3 1-6-4-4 6-1z"/>',
    "hd": '<rect x="2" y="4" width="20" height="16" rx="3"/><path d="M6 8v8M11 8v8M6 12h5M15 8v8h2c4 0 4-8 0-8z"/>',
    "link": '<path d="m10 7 3-3a5 5 0 0 1 7 7l-4 4M14 17l-3 3a5 5 0 0 1-7-7l4-4M8 16l8-8"/>',
    "mic": '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11v2a7 7 0 0 0 14 0v-2M12 20v3"/>',
    "video": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4M3 16h4M17 8h4M17 16h4"/>',
    "wave": '<path d="M3 9v6M6 5v14M9 8v8M12 3v18M15 6v12M18 8v8M21 4v16"/>',
    "speaker": '<path d="M3 9h4l6-5v16l-6-5H3zM17 8a6 6 0 0 1 0 8M20 5a10 10 0 0 1 0 14"/>',
    "speaker_muted": '<path d="M3 9h4l6-5v16l-6-5H3zM16 9l5 6M21 9l-5 6"/>',
    "image": '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m3 17 6-6 4 4 4-3 5 5"/><circle cx="16" cy="9" r="2"/>',
    "minus": '<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6M6 10h8"/>',
    "plus": '<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6M6 10h8M10 6v8"/>',
    "lock": '<rect x="7" y="10" width="10" height="11" rx="2"/><path d="M9 10V6a3 3 0 0 1 6 0v4"/>',
    "eye": '<path d="M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "scissors": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="m8 8 13 13M8 16 21 3"/>',
    "headphones": '<path d="M4 16v-5a8 8 0 0 1 16 0v5"/><rect x="3" y="12" width="5" height="9" rx="2"/><rect x="16" y="12" width="5" height="9" rx="2"/>',
    "upload": '<path d="M12 16V3m-4 4 4-4 4 4M4 15v6h16v-6"/>',
    "import": '<rect x="2" y="4" width="20" height="16" rx="3"/><path d="m10 9 5 3-5 3z"/>',
    "play": '<path d="m6 3 15 9-15 9z"/>',
    "tag": '<path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><circle cx="7" cy="7" r="1.5"/>',
    "motion": '<path d="M3 7h10M8 7v11M14 13h7m-3-3 3 3-3 3"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
}


def timeline_icon(name, color="#bac5d3"):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           f'fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round" '
           f'stroke-linejoin="round">{_PATHS[name]}</svg>')
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(pixmap)


class StudioTimeline(QFrame):
    def __init__(self, page):
        super().__init__(page)
        self.page, self.player = page, page.player
        self.setObjectName("studioTimeline")
        self.setFixedHeight(240)
        self.dark = True
        self.subtitles = []
        self.sound_clips = []
        self.sound_waves = {}
        self._requested_waves = set()
        self._wave_jobs = []
        self._wave_queue = []
        self._stopping_waves = False
        self.selection = None
        self._undo, self._redo = [], []
        self._imports = []
        self._original_duration = 0
        self._view_duration = 0
        self.filmstrip, self.waveform = QPixmap(), QPixmap()
        self._jobs = []
        self._preview_source = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        tools = self.toolbar = QWidget()
        tools.setObjectName("timelineToolbar")
        tools.setFixedHeight(32)
        row = QHBoxLayout(tools)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(3)

        def button(icon, tip, callback=None, checked=None, accent=False, text=""):
            control = QToolButton()
            control.setObjectName("timelineTool")
            control.setProperty("timelineIcon", icon)
            control.setProperty("timelineAccent", accent)
            control.setIcon(timeline_icon(icon, "#ffffff" if accent else "#d6d6e2"))
            control.setIconSize(QSize(15, 15))
            if text:
                control.setText(text)
                control.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                control.setFixedHeight(26)
                control.setProperty("timelinePill", True)
            else:
                control.setFixedSize(28, 26)
            control.setToolTip(tip)
            control.setAccessibleName(tip)
            control.setCursor(Qt.CursorShape.PointingHandCursor)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if checked is not None:
                control.setCheckable(True)
                control.setChecked(checked)
                control.toggled.connect(lambda _, c=control: self._color_icon(c))
            if callback:
                control.clicked.connect(callback)
            row.addWidget(control)
            return control

        def separator():
            rule = QFrame()
            rule.setObjectName("timelineSeparator")
            rule.setFixedSize(1, 18)
            row.addWidget(rule)

        title_icon = QLabel()
        title_icon.setPixmap(timeline_icon("captions", "#d9d8ea").pixmap(22, 22))
        row.addWidget(title_icon)
        title_lbl = QLabel("Timeline")
        title_lbl.setProperty("studioHeading", True)
        row.addWidget(title_lbl)
        row.addSpacing(4)
        button("scissors", "Split selected sound at playhead (S)", self.split_selected, text="Split (S)")
        button("minus", "Zoom out", lambda: self.zoom.setValue(self.zoom.value() - 10), text="Zoom −")
        button("plus", "Zoom in", lambda: self.zoom.setValue(self.zoom.value() + 10), text="Zoom +")
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setObjectName("timelineZoom")
        self.zoom.setRange(20, 200)
        self.zoom.setValue(40)
        self.zoom.setFixedWidth(65)
        self.zoom.setAccessibleName("Timeline zoom")
        row.addWidget(self.zoom)
        separator()
        self.undo_button = button("undo", "Undo timeline edit (Ctrl+Z)", self.undo)
        self.redo_button = button("redo", "Redo timeline edit (Ctrl+Y)", self.redo)
        button("trash", "Delete selected clip (Delete)", self.delete_selected)
        button("expand", "Fit timeline", self.fit_timeline)
        self.record_button = button("mic", "Record microphone to sound track", self.toggle_recording, checked=False)
        self.mute = button("headphones", "Mute preview audio", checked=False)
        self.mute.toggled.connect(page.audio_output.setMuted)
        page.audio_output.mutedChanged.connect(self.mute.setChecked)
        self.snapping = button("link", "Snap clips to edges (hold Alt to bypass)", checked=True)
        self.add_sound_button = button("add", "Add sound effect / import media", self.add_menu)
        self.show_video = button("video", "Show video thumbnails", checked=True)
        self.show_wave = button("wave", "Show audio waveform", checked=True)
        for control in (self.undo_button, self.redo_button, self.record_button, self.mute,
                        self.add_sound_button, self.show_video, self.show_wave, self.snapping):
            control.hide()
        # Less frequent actions remain available from the timeline context menu
        # and the existing keyboard shortcuts.
        for control in tools.findChildren(QToolButton):
            if control.property("timelineIcon") in ("trash", "expand"):
                control.hide()
        row.addStretch()
        self.clock = QLabel("00:00:00.000")
        self.clock.setObjectName("timelineClock")
        self.clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.clock.setFixedSize(92, 24)
        row.addWidget(self.clock)
        tools.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        def toolbar_menu(point):
            menu = QMenu(tools)
            menu.addAction("Undo", self.undo)
            menu.addAction("Redo", self.redo)
            menu.addAction("Delete selected clip", self.delete_selected)
            menu.addAction("Fit timeline", self.fit_timeline)
            menu.addAction("Record microphone", self.record_button.click)
            menu.addAction("Import audio / sound effect?", self.add_sound_dialog)
            for control in (self.show_video, self.show_wave, self.snapping, self.mute):
                action = menu.addAction(control.toolTip())
                action.setCheckable(True)
                action.setChecked(control.isChecked())
                action.toggled.connect(control.setChecked)
            menu.exec(tools.mapToGlobal(point))
        tools.customContextMenuRequested.connect(toolbar_menu)
        layout.addWidget(tools)
        self.canvas = TimelineCanvas(self)
        self.track_scroll = QScrollArea()
        self.track_scroll.setObjectName("timelineTracks")
        self.track_scroll.setWidgetResizable(True)
        self.track_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.track_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.track_scroll.setWidget(self.canvas)
        layout.addWidget(self.track_scroll, 1)
        self.scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.scroll.setObjectName("timelineScroll")
        self.scroll.setFixedHeight(9)
        layout.addWidget(self.scroll)
        self.zoom.valueChanged.connect(self._update_range)
        self.scroll.valueChanged.connect(self.canvas.update)
        self.show_video.toggled.connect(self.canvas.update)
        self.show_wave.toggled.connect(self.canvas.update)
        self.player.positionChanged.connect(lambda _: self.canvas.update())
        self.player.positionChanged.connect(self._update_clock)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.sourceChanged.connect(self._source_changed)
        self.audio_preview = TimelineAudioPlayer(self)
        QApplication.instance().aboutToQuit.connect(self._stop_jobs)
        QApplication.instance().aboutToQuit.connect(self.stop_background_work)
        QApplication.instance().aboutToQuit.connect(self.audio_preview.stop)

    def _update_clock(self, position):
        seconds = position // 1000
        self.clock.setText(f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}.{position % 1000:03d}")

    def media_duration(self):
        return self._original_duration or self.player.duration()

    def duration(self):
        return max(self.media_duration(), round(max((c.end for c in self.sound_clips), default=0) * 1000))

    def fit_timeline(self):
        self._view_duration = self.duration()
        self.zoom.setValue(40)
        self.scroll.setValue(0)
        self._update_range()

    def _seek_selected(self):
        row = self.page.subtitle_table.currentRow()
        if 0 <= row < len(self.subtitles):
            self.player.setPosition(int(self.subtitles[row].start * 1000))

    def set_subtitles(self, lines):
        self.subtitles = list(lines)
        for path in getattr(self.page, "_line_audio_paths", []):
            if path:
                self.request_waveform(path)
        self.canvas.update()

    def set_theme(self, mode):
        self.dark = mode == "dark"
        for control in self.toolbar.findChildren(QToolButton):
            self._color_icon(control)
        self.canvas.update()

    def _color_icon(self, control):
        color = "#bac5d3" if self.dark else "#596e88"
        if control.property("timelineAccent"):
            color = "#ffffff" if control.isChecked() else "#c093ee"
        control.setIcon(timeline_icon(control.property("timelineIcon"), color))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_range()

    def _update_range(self, *_):
        if not hasattr(self, "scroll"):
            return
        width = max(1, self.canvas.width() - self.canvas.TRACK_LEFT)
        length = self.duration() / 1000 * self.canvas.scale()
        self.scroll.setRange(0, max(0, int(length - width + 30)))
        self.scroll.setPageStep(width)
        self.canvas.update()

    def _stop_jobs(self, *_):
        for job in list(self._jobs):
            job.cancel()
            job.deleteLater()
        self._jobs.clear()

    def _source_changed(self, *_):
        self._stop_jobs()
        self._preview_source = ""
        self.filmstrip, self.waveform = QPixmap(), QPixmap()
        for clip in self.sound_clips:
            self.request_waveform(clip.source)
        self.canvas.update()

    def _duration_changed(self, duration):
        if self.page.video_path and os.path.abspath(self.player.source().toLocalFile()) == os.path.abspath(self.page.video_path):
            self._original_duration = duration
        if not self._view_duration:
            self._view_duration = self.duration()
        self._update_range()
        source = self.player.source().toLocalFile()
        ffmpeg = getattr(self.page.video_proc, "ffmpeg", None)
        if not duration or not source or source == self._preview_source:
            return
        # Optional media tooling can be absent; seeking still works in that case.
        if not isinstance(ffmpeg, str) or not os.path.isfile(source):
            return
        self._preview_source = source
        interval = max(.001, duration / 1000 / 16)
        self._render_strip(ffmpeg, source, "filmstrip", [
            "-an", "-vf", f"fps=1/{interval},scale=100:40:force_original_aspect_ratio=decrease,"
            "pad=100:40:(ow-iw)/2:(oh-ih)/2,tile=16x1", "-frames:v", "1",
        ])
        self._render_strip(ffmpeg, source, "waveform", [
            "-filter_complex", "[0:a:0]showwavespic=s=1600x32:colors=0x57d6ca:split_channels=0[out]",
            "-map", "[out]", "-frames:v", "1",
        ])

    def _render_strip(self, ffmpeg, source, attribute, arguments):
        job = MediaJob(self, "image", source, attribute=attribute)
        self._jobs.append(job)
        job.completed.connect(self._job_completed)
        job.start(ffmpeg, ["-hide_banner", "-loglevel", "error", "-i", source,
                          *arguments, "-f", "image2pipe", "-vcodec", "png", "pipe:1"])

    @pyqtSlot(object)
    def _job_completed(self, result):
        job = self.sender()
        data, errors, code = result
        source = job.source
        if job.kind == "image":
            if source == self._preview_source:
                pixmap = QPixmap()
                if pixmap.loadFromData(data):
                    setattr(self, job.metadata["attribute"], pixmap)
            if job in self._jobs:
                self._jobs.remove(job)
        elif job.kind == "wave":
            self._requested_waves.discard(source)
            pixmap = QPixmap()
            if pixmap.loadFromData(data):
                self.sound_waves[source] = pixmap
            if job in self._wave_jobs:
                self._wave_jobs.remove(job)
            self._pump_waveforms()
        elif job.kind == "import":
            details = errors.decode(errors="replace")
            match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", details)
            next_start = job.metadata["start"]
            if match and "Audio:" in details:
                h, m, s = map(float, match.groups())
                duration = h * 3600 + m * 60 + s
                if duration > 0:
                    clip = self.add_clip(SoundClip(source, duration, start=next_start, track=job.metadata["track"]))
                    next_start = clip.end
                    self.page.log("Added sound effect: " + os.path.basename(source))
            else:
                self.page.log("No readable audio in: " + os.path.basename(source))
            if job in self._imports:
                self._imports.remove(job)
            if job.metadata["paths"]:
                self.import_files(job.metadata["paths"], next_start, job.metadata["track"])
        self.canvas.update()
        job.deleteLater()

    def snapshot(self):
        return {
            "clips": [asdict(clip) for clip in self.sound_clips],
            "subtitles": [asdict(line) for line in self.page.subtitle_lines],
            "audio_paths": list(getattr(self.page, "_line_audio_paths", [])),
            "motion": self.page.current_text_motion().to_dict() if hasattr(self.page, "current_text_motion") else None,
            "banner": self.page.current_motion_banner().to_dict() if hasattr(self.page, "current_motion_banner") else None,
            "promo": self.page.current_product_promo().to_dict() if hasattr(self.page, "current_product_promo") else None,
        }

    def commit(self, before):
        after = self.snapshot()
        if before == after:
            return
        before["restore_subtitles"] = before["subtitles"] != after["subtitles"]
        before["restore_clips"] = before["clips"] != after["clips"]
        self._undo.append(before)
        self._undo = self._undo[-100:]
        self._redo.clear()
        self._notify(before["restore_subtitles"])

    def _notify(self, subtitles_changed=False):
        self.canvas.update_height()
        self._update_range()
        self.audio_preview.rebuild()
        for clip in self.sound_clips:
            self.request_waveform(clip.source)
        self.page._on_timeline_edited(subtitles_changed)
        self.canvas.update()

    def _restore(self, snapshot):
        if snapshot.get("restore_clips", True):
            self.sound_clips = validated_clips(snapshot["clips"])
        subtitles_changed = snapshot.get("restore_subtitles", True)
        if subtitles_changed:
            # Keep text edits and newly generated voices made after a timing edit.
            paths = self.page._line_audio_paths
            current = {line.index: (line, paths[row] if row < len(paths) else None)
                       for row, line in enumerate(self.page.subtitle_lines)}
            lines, restored_paths = [], []
            for row, data in enumerate(snapshot["subtitles"]):
                if data["index"] in current:
                    line, path = current[data["index"]]
                    lines.append(replace(line, start=data["start"], end=data["end"]))
                    restored_paths.append(path)
                else:
                    lines.append(SubtitleLine(**data))
                    restored_paths.append(snapshot["audio_paths"][row] if row < len(snapshot["audio_paths"]) else None)
            self.page.subtitle_lines = lines
            self.page._line_audio_paths = restored_paths
            self.page._refresh_subtitle_table()
        if snapshot.get("motion") and hasattr(self.page, "update_motion_window"):
            self.page.update_motion_window(snapshot["motion"]["start"], snapshot["motion"]["end"])
        if snapshot.get("promo") and hasattr(self.page, "update_promo_window"):
            self.page.update_promo_window(snapshot["promo"]["start"], snapshot["promo"]["end"])
        if snapshot.get("banner"):
            self.page._banner_copies = list(snapshot["banner"].get("copies", ()))
            config = snapshot["banner"]
            self.page.banner_panel.custom_position = (config.get("x_ratio"), config.get("y_ratio"), config.get("canvas_ratio", 0.))
            self.page.banner_panel.position.setCurrentText(config["position"])
            self.page.banner_panel.enabled.setChecked(snapshot["banner"]["enabled"])
            self.page.update_banner_window(snapshot["banner"]["start"], snapshot["banner"]["end"])
        self.selection = None
        self._notify(subtitles_changed)

    def undo(self):
        if self._undo:
            target = self._undo.pop()
            inverse = self.snapshot()
            for key in ("restore_clips", "restore_subtitles"):
                inverse[key] = target[key]
            self._redo.append(inverse)
            self._restore(target)

    def redo(self):
        if self._redo:
            target = self._redo.pop()
            inverse = self.snapshot()
            for key in ("restore_clips", "restore_subtitles"):
                inverse[key] = target[key]
            self._undo.append(inverse)
            self._restore(target)

    def clear_subtitle_history(self):
        self._undo = [entry for entry in self._undo if not entry["restore_subtitles"]]
        self._redo = [entry for entry in self._redo if not entry["restore_subtitles"]]

    def reset(self):
        self.stop_background_work()
        self.sound_clips.clear()
        self._undo.clear()
        self._redo.clear()
        self.selection = None
        self._original_duration = 0
        self._view_duration = 0
        self.sound_waves.clear()
        self.audio_preview.baked_sources.clear()
        self.audio_preview.rebuild()
        self.canvas.update_height()
        self.canvas.update()

    def selected_sound(self):
        if self.selection and self.selection[0] == "sound":
            return next((c for c in self.sound_clips if c.id == self.selection[1]), None)
        return None

    def add_clip(self, clip):
        before = self.snapshot()
        clip = replace(clip).validate()
        if any(c.id == clip.id for c in self.sound_clips):
            clip.id = uuid.uuid4().hex
        self.sound_clips.append(clip)
        self._view_duration = max(self._view_duration, self.duration())
        self.selection = ("sound", clip.id)
        self.commit(before)
        self.track_scroll.ensureVisible(0, self.canvas.SOUND_TOP + clip.track * 44 + 36)
        return clip

    def split_selected(self):
        clip = self.selected_sound()
        if not clip:
            self.page.log("Select a sound clip, then move the playhead inside it to split (S).")
            return
        try:
            left, right = clip.split(self.player.position() / 1000)
        except TimelineAudioError as exc:
            self.page.log(str(exc))
            return
        before = self.snapshot()
        index = self.sound_clips.index(clip)
        self.sound_clips[index:index + 1] = [left, right]
        self.selection = ("sound", right.id)
        self.commit(before)

    def duplicate_selected(self):
        if self.selection and self.selection[0] == "banner":
            before = self.snapshot()
            source = self.page.motion_banners()[self.selection[1]]
            key = self.page.duplicate_banner(self.selection[1])
            self.page.set_banner_window(key, source.end, source.end + source.end - source.start)
            self.selection = ("banner", key)
            self.commit(before)
            return
        clip = self.selected_sound()
        if clip:
            self.add_clip(replace(clip, id=uuid.uuid4().hex, start=clip.end))

    def delete_selected(self):
        if not self.selection:
            return
        before = self.snapshot()
        kind, key = self.selection
        if kind == "sound":
            self.sound_clips = [c for c in self.sound_clips if c.id != key]
        elif kind == "banner":
            if key == 0:
                self.page.banner_panel.enabled.setChecked(False)
            else:
                del self.page._banner_copies[key - 1]
                self.page._on_banner_changed()
        elif kind in ("subtitle", "voice") and 0 <= key < len(self.page.subtitle_lines):
            del self.page.subtitle_lines[key]
            if key < len(self.page._line_audio_paths):
                del self.page._line_audio_paths[key]
            self.page._refresh_subtitle_table()
        self.selection = None
        self.commit(before)

    def snap(self, time, duration=0, ignore=None):
        if not self.snapping.isChecked():
            return time
        edges = [0, self.player.position() / 1000, self.media_duration() / 1000]
        for line in self.subtitles:
            if line is not ignore:
                edges.extend((line.start, line.end))
        for clip in self.sound_clips:
            if clip.id != ignore:
                edges.extend((clip.start, clip.end))
        if ignore != "banner" and hasattr(self.page, "current_motion_banner"):
            for banner in self.page.motion_banners():
                if banner.enabled:
                    edges.extend((banner.start, banner.end))
        candidates = [edge - offset for edge in edges for offset in (0, duration)]
        closest = min(candidates, key=lambda value: abs(value - time))
        return closest if abs(closest - time) * self.canvas.scale() < 8 else time

    def drag_edit(self, drag, delta, track, bypass_snap=False):
        kind, key, edge = drag["hit"]
        if kind == "sound":
            clip = next((c for c in self.sound_clips if c.id == key), None)
            original = next((d for d in drag["before"]["clips"] if d["id"] == key), None)
            if not clip or not original:
                return
            old = SoundClip(**original)
            if edge == "move":
                start = old.start + delta
                clip.start = max(0, start if bypass_snap else self.snap(start, old.duration, key))
                clip.track = track
            elif edge == "left":
                target = old.start + delta
                target = target if bypass_snap else self.snap(target, ignore=key)
                offset = max(-old.source_in / old.speed, -old.start,
                             min(target - old.start, old.duration - .03))
                clip.start = old.start + offset
                clip.source_in = old.source_in + offset * old.speed
            elif edge == "right":
                target = old.end + delta
                target = target if bypass_snap else self.snap(target, ignore=key)
                clip.source_out = max(old.source_in + .03 * old.speed,
                                      min(old.source_duration, old.source_in + (target - old.start) * old.speed))
            clip.fade_in = min(old.fade_in, clip.duration)
            clip.fade_out = min(old.fade_out, clip.duration)
        elif kind == "banner":
            root = drag["before"].get("banner") or {}
            old = drag.get("banner_original") or (root if key == 0 else root["copies"][key - 1])
            start, end = old.get("start", 0), old.get("end", 20)
            if edge == "move":
                new_start = max(0, start + delta if bypass_snap else self.snap(start + delta, end - start, "banner"))
                start, end = new_start, new_start + end - start
            elif edge == "left":
                start = max(0, min(end - .5, start + delta))
            else:
                end = max(start + .5, end + delta)
            self.page.set_banner_window(key, start, end)
        elif kind == "motion" and hasattr(self.page, "update_motion_window"):
            old_m = drag["before"].get("motion") or {}
            start0, end0 = old_m.get("start", 0.0), old_m.get("end", 10.0)
            dur = max(0.5, end0 - start0)
            if edge == "move":
                ns = max(0.0, start0 + delta if bypass_snap else self.snap(start0 + delta, dur, "motion"))
                ne = ns + dur
            elif edge == "left":
                target = start0 + delta if bypass_snap else self.snap(start0 + delta, ignore="motion")
                ns, ne = max(0.0, min(end0 - 0.5, target)), end0
            else:
                target = end0 + delta if bypass_snap else self.snap(end0 + delta, ignore="motion")
                ns, ne = start0, max(start0 + 0.5, target)
            self.page.update_motion_window(ns, ne)
        elif kind == "promo" and hasattr(self.page, "update_promo_window"):
            old_p = drag["before"].get("promo") or {}
            start0, end0 = old_p.get("start", 0.0), old_p.get("end", 10.0)
            dur = max(0.5, end0 - start0)
            if edge == "move":
                ns = max(0.0, start0 + delta if bypass_snap else self.snap(start0 + delta, dur, "promo"))
                ne = ns + dur
            elif edge == "left":
                target = start0 + delta if bypass_snap else self.snap(start0 + delta, ignore="promo")
                ns, ne = max(0.0, min(end0 - 0.5, target)), end0
            else:
                target = end0 + delta if bypass_snap else self.snap(end0 + delta, ignore="promo")
                ns, ne = start0, max(start0 + 0.5, target)
            self.page.update_promo_window(ns, ne)
        elif 0 <= key < len(self.page.subtitle_lines):
            line = self.page.subtitle_lines[key]
            old = drag["before"]["subtitles"][key]
            if edge == "move":
                duration = old["end"] - old["start"]
                start = old["start"] + delta
                line.start = max(0, start if bypass_snap else self.snap(start, duration, line))
                line.end = line.start + duration
            elif edge == "left":
                target = old["start"] + delta
                line.start = max(0, min(line.end - .03, target if bypass_snap else self.snap(target, ignore=line)))
            else:
                target = old["end"] + delta
                line.end = max(line.start + .03, target if bypass_snap else self.snap(target, ignore=line))
        self.canvas.update()

    @staticmethod
    def is_audio(path):
        return os.path.splitext(path)[1].lower() in (".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".wma", ".opus")

    def add_sound_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add sound effects", "",
                                               "Audio (*.wav *.mp3 *.m4a *.aac *.ogg *.flac *.wma *.opus)")
        if paths:
            track = self.selected_sound().track if self.selected_sound() else 0
            self.import_files(paths, self.player.position() / 1000, track)

    def import_files(self, paths, start=0, track=0):
        """Probe audio asynchronously, then append files in the order selected."""
        paths = list(paths)
        if not paths:
            return
        source = os.path.abspath(paths.pop(0))
        ffmpeg = getattr(self.page.video_proc, "ffmpeg", None)
        if not os.path.isfile(source) or not isinstance(ffmpeg, str):
            self.page.log("Could not import audio: " + source)
            return
        job = MediaJob(self, "import", source, paths=paths, start=max(0, start), track=track)
        self._imports.append(job)
        job.completed.connect(self._job_completed)
        job.start(ffmpeg, ["-hide_banner", "-i", source])

    def request_waveform(self, source):
        ffmpeg = getattr(self.page.video_proc, "ffmpeg", None)
        if (source in self.sound_waves or source in self._requested_waves or
                not os.path.isfile(source) or not isinstance(ffmpeg, str)):
            return
        self._requested_waves.add(source)
        self._wave_queue.append(source)
        self._pump_waveforms()

    def _pump_waveforms(self):
        if self._stopping_waves:
            return
        while self._wave_queue and len(self._wave_jobs) < 2:
            self._start_waveform(self._wave_queue.pop(0))

    def _start_waveform(self, source):
        ffmpeg = self.page.video_proc.ffmpeg
        job = MediaJob(self, "wave", source)
        self._wave_jobs.append(job)
        job.completed.connect(self._job_completed)
        job.start(ffmpeg, ["-hide_banner", "-loglevel", "error", "-i", source,
                          "-filter_complex", "[0:a:0]showwavespic=s=1600x48:colors=0xc471e8[out]",
                          "-map", "[out]", "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"])

    def stop_background_work(self):
        self._stopping_waves = True
        if hasattr(self, "_recorder"):
            self._recorder.stop()
        self._wave_queue.clear()
        for job in list(self._wave_jobs) + list(self._imports):
            job.cancel()
            job.deleteLater()
        self._wave_jobs.clear()
        self._imports.clear()
        self._requested_waves.clear()
        self._stopping_waves = False

    def shutdown(self):
        self.audio_preview.stop()
        self._stop_jobs()
        self.stop_background_work()

    def edit_properties(self):
        if self.selection and self.selection[0] == "banner":
            key = self.selection[1]
            if key:
                config = self.page.motion_banners()[key]
                dialog = QDialog(self)
                dialog.setObjectName("soundClipDialog")
                dialog.setWindowTitle("Motion Banner timing")
                layout = QFormLayout(dialog)
                start, end = QDoubleSpinBox(), QDoubleSpinBox()
                for name, spin, value in (("Start", start, config.start), ("End", end, config.end)):
                    spin.setRange(0, 86400); spin.setDecimals(3); spin.setSuffix(" s"); spin.setValue(value)
                    layout.addRow(name, spin)
                buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                layout.addRow(buttons)
                buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject)
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    before = self.snapshot()
                    self.page.set_banner_window(key, start.value(), max(start.value() + .5, end.value()))
                    self.commit(before)
                return
            self.page.inspector_tabs.setCurrentIndex(5)
            self.page.banner_panel.start.setFocus()
            return
        clip = self.selected_sound()
        if not clip and not self.selection:
            self.page.log("Select a sound or subtitle clip to edit its properties.")
            return
        dialog = QDialog(self)
        dialog.setObjectName("soundClipDialog")
        dialog.setWindowTitle("Sound clip · Volume, timing & fades" if clip else "Subtitle timing")
        dialog.setMinimumWidth(390)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)
        fields = {}
        def number(name, value, minimum, maximum, suffix=" s"):
            spin = QDoubleSpinBox()
            spin.setObjectName("clip_" + name.lower().replace(" ", "_"))
            spin.setRange(minimum, maximum)
            spin.setDecimals(3 if suffix == " s" else 2)
            spin.setValue(value)
            spin.setSuffix(suffix)
            form.addRow(name, spin)
            fields[name] = spin
        if clip:
            label = QLabel(os.path.basename(clip.source))
            label.setWordWrap(True)
            form.addRow("Audio", label)
            number("Start", clip.start, 0, 86400)
            number("Trim in", clip.source_in, 0, clip.source_duration)
            number("Trim out", clip.source_out, .001, clip.source_duration)
            number("Volume", clip.volume * 100, 0, 100, " %")
            number("Speed", clip.speed, .25, 4, " ×")
            number("Fade in", clip.fade_in, 0, 86400)
            number("Fade out", clip.fade_out, 0, 86400)
            track = QSpinBox()
            track.setObjectName("clip_track")
            track.setRange(1, 16)
            track.setValue(clip.track + 1)
            form.addRow("Sound track", track)
            muted = QCheckBox("Mute this clip")
            muted.setObjectName("clip_muted")
            muted.setChecked(clip.muted)
            form.addRow(muted)
        else:
            kind, row = self.selection
            if kind not in ("subtitle", "voice") or row >= len(self.page.subtitle_lines):
                return
            line = self.page.subtitle_lines[row]
            number("Start", line.start, 0, 86400)
            number("End", line.end, .03, 86400)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(dialog.reject)
        def accept():
            before = self.snapshot()
            try:
                if clip:
                    updated = replace(clip, start=fields["Start"].value(), source_in=fields["Trim in"].value(),
                                      source_out=fields["Trim out"].value(), volume=fields["Volume"].value() / 100,
                                      speed=fields["Speed"].value(), fade_in=fields["Fade in"].value(),
                                      fade_out=fields["Fade out"].value(), track=track.value() - 1, muted=muted.isChecked())
                    self.sound_clips[self.sound_clips.index(clip)] = updated
                else:
                    start, end = fields["Start"].value(), fields["End"].value()
                    if end <= start:
                        raise TimelineAudioError("End must be later than start.")
                    line.start, line.end = start, end
                self.commit(before)
                dialog.accept()
            except TimelineAudioError as exc:
                QMessageBox.warning(dialog, "Clip properties", str(exc))
        buttons.accepted.connect(accept)
        layout.addWidget(buttons)
        dialog.exec()

    def add_menu(self):
        self.show_menu(self.add_sound_button.mapToGlobal(self.add_sound_button.rect().bottomLeft()))

    def show_menu(self, point, time=None):
        menu = QMenu(self)
        menu.addAction("Add sound effect…", self.add_sound_dialog)
        menu.addAction("Import video…", self.page.btn_import.click)
        if self.selection:
            menu.addSeparator()
            menu.addAction("Clip properties…", self.edit_properties)
            if self.selected_sound():
                menu.addAction("Split at playhead  ·  S", self.split_selected)
                menu.addAction("Duplicate  ·  Ctrl+D", self.duplicate_selected)
                def mute_selected():
                    clip = self.selected_sound()
                    before = self.snapshot()
                    clip.muted = not clip.muted
                    self.commit(before)
                menu.addAction("Unmute clip" if self.selected_sound().muted else "Mute clip", mute_selected)
            menu.addAction("Delete  ·  Delete", self.delete_selected)
        menu.addSeparator()
        menu.addAction("Save sound timeline…", self.save_sound_project)
        menu.addAction("Open sound timeline…", self.open_sound_project)
        menu.addAction("Export timeline audio…", self.page.on_save_dubbed_audio)
        menu.exec(point)

    def save_sound_project(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save sound timeline", "sound_timeline.json", "Sound timeline (*.json)")
        if path:
            try:
                save_timeline(path, self.sound_clips)
                self.page.log("Sound timeline saved: " + path)
            except (OSError, TimelineAudioError) as exc:
                self.page._warn(str(exc))

    def open_sound_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open sound timeline", "", "Sound timeline (*.json)")
        if path:
            try:
                clips = load_timeline(path)
                before = self.snapshot()
                self.sound_clips = clips
                self.selection = None
                self.commit(before)
                missing = [os.path.basename(c.source) for c in clips if not os.path.isfile(c.source)]
                self.page.log("Sound timeline opened." + (" Missing files: " + ", ".join(missing) if missing else ""))
            except TimelineAudioError as exc:
                self.page._warn(str(exc))

    def toggle_recording(self):
        from PyQt6.QtMultimedia import QMediaCaptureSession, QAudioInput, QMediaRecorder, QMediaFormat, QMediaDevices
        from PyQt6.QtCore import QUrl
        from modules.text_to_speech import AUDIO_DIR
        if hasattr(self, "_recorder") and self._recorder.recorderState() == QMediaRecorder.RecorderState.RecordingState:
            self._recorder.stop()
            return
        if not self.record_button.isChecked():
            return
        if QMediaDevices.defaultAudioInput().isNull():
            self.record_button.setChecked(False)
            self.page._warn("No microphone is available. Connect a microphone and try again.")
            return
        directory = os.path.join(AUDIO_DIR, "recordings")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "recording_" + uuid.uuid4().hex + ".m4a")
        self._record_start = self.player.position() / 1000
        self._capture = QMediaCaptureSession(self)
        self._microphone = QAudioInput(self)
        self._recorder = QMediaRecorder(self)
        self._capture.setAudioInput(self._microphone)
        self._capture.setRecorder(self._recorder)
        format = QMediaFormat(QMediaFormat.FileFormat.MPEG4)
        format.setAudioCodec(QMediaFormat.AudioCodec.AAC)
        self._recorder.setMediaFormat(format)
        self._recorder.setOutputLocation(QUrl.fromLocalFile(path))
        def stopped(state):
            if state == QMediaRecorder.RecorderState.StoppedState:
                self.record_button.setChecked(False)
                actual = self._recorder.actualLocation().toLocalFile()
                if actual and os.path.isfile(actual):
                    self.import_files([actual], self._record_start, 0)
                self._capture.deleteLater()
                self._microphone.deleteLater()
                self._recorder.deleteLater()
                del self._recorder
        def failed(error, message):
            self.page.log("Microphone recording failed: " + message)
            self.record_button.setChecked(False)
        self._recorder.recorderStateChanged.connect(stopped)
        self._recorder.errorOccurred.connect(failed)
        self._recorder.record()
