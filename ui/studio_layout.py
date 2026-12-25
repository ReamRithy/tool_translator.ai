"""Phone preview, bilingual subtitle rows, timeline, and Logo/Promo inspectors."""

from PyQt6.QtCore import Qt, QSize, QItemSelectionModel
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from modules.overlay_effects import PROMO_POSITIONS
from modules.caption_layout import CAPTION_LANGUAGES, CAPTION_STYLES
from modules.speech_to_text import MODEL_SIZES, SOURCE_LANGUAGES
from modules.voice_catalog import available_voices
from ui.caption_overlay import CaptionOverlay
from ui.studio_timeline import StudioTimeline, timeline_icon
from ui.studio_widgets import (
    ConsoleScrollBar, InspectorTabs, PreviewStage, PreviewToggleButton,
    StudioSwitch, SubtitleTable, VideoBadge,
)
from ui.video_format_picker import VideoFormatPicker
from ui.video_preview import VideoPreview


def _panel(name, title=None, spacing=8):
    panel = QFrame()
    panel.setObjectName(name)
    panel.setProperty("studioPanel", True)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(10, 9, 10, 9)
    layout.setSpacing(spacing)
    if title:
        icon, text = title if isinstance(title, tuple) else (None, title)
        heading = QLabel(text)
        heading.setProperty("studioHeading", True)
        if icon:
            row = _row(8)
            mark = QLabel()
            mark.setPixmap(timeline_icon(icon, "#ece9f6").pixmap(18, 18))
            row.addWidget(mark)
            row.addWidget(heading, 1)
            layout.addLayout(row)
        else:
            layout.addWidget(heading)
    return panel, layout


def _button(text, callback, name=None, height=32, icon=None):
    button = PreviewToggleButton(text) if name in ("previewMotionBtn", "previewPromoBtn") else QPushButton(text)
    if name:
        button.setObjectName(name)
    button.setFixedHeight(height)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon:
        button.setIcon(timeline_icon(icon, "#f0edf9"))
        button.setIconSize(QSize(20 if height > 36 else 16, 20 if height > 36 else 16))
    button.clicked.connect(callback)
    return button


def _row(spacing=8):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(0, 0, 0, 0)
    return layout


def _tool(icon, tip, callback):
    button = QToolButton()
    button.setObjectName("studioIconButton")
    button.setIcon(timeline_icon(icon, "#e6e5f0"))
    button.setIconSize(QSize(19, 19))
    button.setFixedSize(28, 28)
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(callback)
    return button


def _slider(spin, scale=100):
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(round(spin.minimum() * scale), round(spin.maximum() * scale))
    slider.setValue(round(spin.value() * scale))
    slider.setAccessibleName(spin.accessibleName())
    slider.valueChanged.connect(lambda value: spin.setValue(value / scale))
    spin.valueChanged.connect(lambda value: slider.setValue(round(value * scale)))
    return slider


def build_studio_ui(page):
    page.setObjectName("subtitleStudio")
    root = QVBoxLayout(page)
    root.setContentsMargins(6, 0, 6, 6)
    root.setSpacing(4)

    # ── Top 8-button Toolbar (Import Video -> Export Video) ──────────────
    toolbar = QWidget()
    toolbar.setObjectName("studioToolbar")
    toolbar.setFixedHeight(44)
    toolbar_row = QHBoxLayout(toolbar)
    toolbar_row.setContentsMargins(14, 4, 6, 4)
    toolbar_row.setSpacing(10)
    controls = (
        ("btn_import", "Import Video", page.on_import_video, "folder"),
        ("btn_upload_srt", "Upload SRT", page.on_upload_srt, "upload"),
        ("btn_extract_audio", "Extract Audio", page.on_extract_audio, "wave"),
        ("btn_transcribe", "Transcribe SRT", page.on_transcribe, "captions"),
        ("btn_generate_voice", "Generate Voice", page.on_generate_all_voices, "mic"),
        ("btn_merge_audio", "Merge Audio", page.on_merge_audio, "music"),
        ("btn_preview_dub", "Preview Dubbed", page.on_preview_dubbed, "play"),
        ("btn_export_video", "Export Video", page.on_export_video, "export"),
    )
    for attr, text, callback, icon in controls:
        if attr == "btn_export_video":
            rule = QFrame()
            rule.setObjectName("toolbarSeparator")
            rule.setFixedSize(1, 30)
            toolbar_row.addWidget(rule)
        button = _button(text, callback, attr, 32, icon)
        button.setMinimumWidth(112)
        setattr(page, attr, button)
        toolbar_row.addWidget(button, 1)
    root.addWidget(toolbar)
    page.btn_transcribe.setToolTip("Transcribe spoken phrases with word-level timing")
    page.btn_generate_voice.setToolTip("Generate missing voices, merge and preview dubbed video")

    # ── Toolbar 0–100% Progress Gauge ───────────────────────────────────
    progress_wrap = QWidget()
    progress_wrap.setObjectName("toolbarProgressWrap")
    progress_wrap.setFixedHeight(18)
    progress_row = QHBoxLayout(progress_wrap)
    progress_row.setContentsMargins(14, 0, 6, 0)
    progress_row.setSpacing(8)
    page.task_progress_bar = QProgressBar(progress_wrap)
    page.task_progress_bar.setObjectName("taskProgressBar")
    page.task_progress_bar.setRange(0, 100)
    page.task_progress_bar.setValue(0)
    page.task_progress_bar.setTextVisible(False)
    page.task_progress_bar.setFixedHeight(8)
    page.task_progress_bar.setToolTip("0% - 100% task progress")
    page.task_progress_label = QLabel("0%", progress_wrap)
    page.task_progress_label.setObjectName("taskProgressLabel")
    page.task_progress_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    page.task_progress_label.setFixedWidth(40)
    page.task_progress_status = QLabel("Ready", progress_wrap)
    page.task_progress_status.setObjectName("taskProgressStatus")
    page.task_progress_status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    page.task_progress_status.setMaximumWidth(280)
    progress_row.addWidget(page.task_progress_bar, 1)
    progress_row.addWidget(page.task_progress_label)
    progress_row.addWidget(page.task_progress_status)
    root.addWidget(progress_wrap)

    # Phone preview at left; subtitle editor and timeline share the center column.
    workspace = QGridLayout()
    workspace.setContentsMargins(0, 0, 0, 0)
    workspace.setHorizontalSpacing(8)
    workspace.setVerticalSpacing(6)
    for column, stretch in enumerate((23, 48, 28)):
        workspace.setColumnStretch(column, stretch)
    workspace.setRowStretch(0, 1)
    page.workspace_splitter = QWidget()
    page.workspace_splitter.setObjectName("studioWorkspace")
    page.workspace_splitter.setLayout(workspace)
    root.addWidget(page.workspace_splitter, 1)

    # Loading code retains its metadata; no Project Media card is displayed.
    page.media_thumb_label = QLabel(page)
    page.media_duration_badge = QLabel(page)
    page.media_filename_label = QLabel(page)
    page.btn_media_add = _tool("add", "Import Video", page.on_import_video)
    page.btn_source_original = _button("Original (Source)", lambda: page._select_preview_source(0))
    page.btn_source_dubbed = _button("Dubbed (Khmer AI)", lambda: page._select_preview_source(1))
    for control in (page.media_thumb_label, page.media_duration_badge, page.media_filename_label,
                    page.btn_media_add, page.btn_source_original, page.btn_source_dubbed):
        control.setParent(page)
        control.hide()
    page.btn_source_original.setCheckable(True)
    page.btn_source_original.setChecked(True)
    page.btn_source_dubbed.setCheckable(True)

    # ── Large Center Video Preview Card ───────────────────────────────────
    video_panel, video_layout = _panel("studioVideoPanel", spacing=6)
    video_layout.setContentsMargins(0, 0, 0, 5)
    video_layout.setSpacing(0)
    video_panel.setMinimumWidth(252)
    page.video_widget = VideoPreview()
    page.video_widget.setObjectName("videoPreview")
    page.video_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
    page.player.setVideoSink(page.video_widget.videoSink())
    page.subtitle_overlay = CaptionOverlay()
    page.subtitle_overlay.setObjectName("subtitleOverlay")
    page.subtitle_overlay.setTextFormat(Qt.TextFormat.PlainText)
    page.subtitle_overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
    page.subtitle_overlay.setWordWrap(True)
    page.subtitle_overlay.hide()
    page.no_video_label = VideoBadge("Import a video to start editing")
    page.no_video_label.setObjectName("videoBadge")
    stage = page.preview_stage = PreviewStage(page.video_widget, page.subtitle_overlay, page.no_video_label)
    stage.time_label.hide()
    video_layout.addWidget(stage, 1)

    page.preview_seek = QSlider(Qt.Orientation.Horizontal)
    page.preview_seek.setObjectName("previewSeek")
    page.preview_seek.setAccessibleName("Video playback position")
    page.preview_seek.setRange(0, 0)
    page.preview_seek.sliderMoved.connect(page.player.setPosition)
    page.player.durationChanged.connect(lambda duration: page.preview_seek.setRange(0, duration))
    page.player.positionChanged.connect(
        lambda position: page.preview_seek.setValue(position) if not page.preview_seek.isSliderDown() else None
    )
    video_layout.addWidget(page.preview_seek)

    page.playback_controls = QWidget()
    transport = QHBoxLayout(page.playback_controls)
    transport.setContentsMargins(6, 0, 6, 0)
    transport.setSpacing(4)
    page.playback_controls.setFixedHeight(32)
    page.btn_play = _button("", page._toggle_preview_playback, "transportPlay", 32, "play")
    page.btn_play.setFixedWidth(32)
    page.btn_play.setToolTip("Play / Pause")
    page.btn_play.setAccessibleName("Play / Pause")
    page.btn_play.setIcon(timeline_icon("play", "#a875ff"))
    transport.addWidget(page.btn_play)
    page.player.playbackStateChanged.connect(
        lambda state: page.btn_play.setIcon(timeline_icon("pause" if page.player.isPlaying() else "play", "#ffffff"))
    )
    page.btn_pause = _tool("back", "Pause playback", page.player.pause)
    transport.addWidget(page.btn_pause)
    page.btn_stop = _tool("next", "Stop playback", page.player.stop)
    page.btn_stop.hide()
    mute = _tool("speaker", "Mute / Unmute", lambda: page.audio_output.setMuted(not page.audio_output.isMuted()))
    mute.setCheckable(True)
    transport.addWidget(mute)
    volume = QSlider(Qt.Orientation.Horizontal)
    volume.setFixedWidth(58)
    volume.setRange(0, 100)
    volume.setValue(round(page.audio_output.volume() * 100))
    volume.setAccessibleName("Preview volume")
    def _on_volume_changed(value):
        page.audio_output.setVolume(value / 100)
        if value > 0 and page.audio_output.isMuted():
            page.audio_output.setMuted(False)
    def _sync_mute_ui(muted=None):
        is_muted = page.audio_output.isMuted() if muted is None else bool(muted)
        mute.blockSignals(True)
        mute.setChecked(is_muted)
        mute.blockSignals(False)
        mute.setIcon(timeline_icon("speaker_muted" if is_muted else "speaker", "#f06a78" if is_muted else "#bac5d3"))
        mute.setToolTip("Unmute preview audio (currently muted)" if is_muted else "Mute / Unmute preview audio")
    def _sync_volume_ui(level):
        target = round(level * 100)
        if volume.value() != target:
            volume.blockSignals(True)
            volume.setValue(target)
            volume.blockSignals(False)
    volume.valueChanged.connect(_on_volume_changed)
    page.audio_output.mutedChanged.connect(_sync_mute_ui)
    page.audio_output.volumeChanged.connect(_sync_volume_ui)
    _sync_mute_ui(page.audio_output.isMuted())
    page.btn_mute = mute
    page.volume_slider = volume
    transport.addWidget(volume)
    transport.addStretch()
    page.preview_time_label = QLabel("00:00:00.000 / 00:00:00.000")
    page.preview_time_label.setObjectName("previewClock")
    page.preview_time_label.hide()
    transport.addStretch()

    page.btn_preview_cc = _tool("captions", "Toggle burned subtitles", lambda: page.chk_burn_subtitles.toggle())
    page.btn_preview_cc.hide()
    page.preview_source = QComboBox()
    page.preview_source.addItems(["Original", "Dubbed"])
    page.preview_source.setFixedWidth(84)
    page.preview_source.setAccessibleName("Preview source")
    page.preview_source.activated.connect(lambda index: page._select_preview_source(index))
    # Source selection is provided by the two Project Media buttons.
    page.preview_source.setParent(page)
    page.preview_source.hide()
    fit = QComboBox()
    fit.addItems(["9:16", "16:9", "Fill"])
    fit.setFixedWidth(62)
    fit.setAccessibleName("Preview scale")
    fit.currentIndexChanged.connect(lambda index: stage.set_preview_aspect(index))
    transport.addWidget(fit)
    transport.addWidget(_tool("expand", "Toggle full screen", lambda: (
        page.window().showNormal() if page.window().isFullScreen() else page.window().showFullScreen())))
    video_layout.addWidget(page.playback_controls)
    preview_menu = QMenu(video_panel)
    preview_menu.addAction("Original (Source)", lambda: page._select_preview_source(0))
    preview_menu.addAction("Dubbed (Khmer AI)", lambda: page._select_preview_source(1))
    preview_menu.addAction("Toggle subtitles", lambda: page.chk_burn_subtitles.toggle())
    preview_menu.addAction("Import Video…", page.on_import_video)
    video_panel.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    video_panel.customContextMenuRequested.connect(lambda point: preview_menu.exec(video_panel.mapToGlobal(point)))
    workspace.addWidget(video_panel, 0, 0, 2, 1)

    # ── Middle Row: Subtitle Editor (directly under Video Preview) ────────
    editor, editor_layout = _panel("studioEditorPanel", spacing=6)
    editor.setMinimumSize(480, 330)
    header_row = _row(8)
    ed_icon = QLabel()
    ed_icon.setPixmap(timeline_icon("captions", "#ece9f6").pixmap(18, 18))
    header_row.addWidget(ed_icon)
    title = QLabel("Subtitle Editor")
    title.setProperty("studioHeading", True)
    header_row.addWidget(title)
    page.subtitle_lang_badge = QLabel("(Auto → Khmer)")
    page.subtitle_lang_badge.setObjectName("subtitleLangBadge")
    header_row.addWidget(page.subtitle_lang_badge, 1)

    page.search_box = QLineEdit()
    page.search_box.setObjectName("subtitleSearch")
    page.search_box.setPlaceholderText("⌕  Search subtitles...")
    page.search_box.setClearButtonEnabled(True)
    page.search_box.setFixedSize(160, 26)
    page.search_box.textChanged.connect(page.on_search_subtitles)
    header_row.addWidget(page.search_box)

    def add_subtitle():
        from modules.subtitle_generator import SubtitleLine
        before = page.timeline.snapshot()
        start = page.player.position() / 1000
        next_id = max((line.index for line in page.subtitle_lines), default=0) + 1
        page.subtitle_lines.append(SubtitleLine(next_id, start, start + 2.5, "", ""))
        while len(page._line_audio_paths) < len(page.subtitle_lines):
            page._line_audio_paths.append(None)
        page._refresh_subtitle_table()
        table.selectRow(len(page.subtitle_lines) - 1)
        table.editItem(table.item(len(page.subtitle_lines) - 1, 3))
        page.timeline.commit(before)

    page.btn_add_subtitle = _button("+", add_subtitle, "addSubtitle", 26)
    page.btn_add_subtitle.setFixedWidth(28)
    page.btn_add_subtitle.setToolTip("Add subtitle at playhead")
    header_row.addWidget(page.btn_add_subtitle)
    editor_layout.addLayout(header_row)

    page.editor_menu = QMenu(page)
    filter_row = _row(6)
    more = _button("☷  All lines · 0", lambda: None, "editorMore", 28)
    page.line_count_button = more
    more.setMenu(page.editor_menu)
    filter_row.addWidget(more)
    filter_row.addStretch()
    page.btn_translate = _button("Translate to Khmer", page.on_translate_all, "translateLocal", 28, "translate")
    page.btn_translate.setParent(page)
    page.btn_translate.hide()
    page.editor_menu.addAction("Translate to Khmer", page.on_translate_all)
    page.btn_translate_gemini = _button("Translate with Gemini", page.on_translate_with_gemini, "translateGemini", 28, "wand")
    filter_row.addWidget(page.btn_translate_gemini)
    editor_layout.addLayout(filter_row)

    search_tools = QWidget()
    search_row = _row(8)
    search_tools.setLayout(search_row)
    page.status_filter = QComboBox()
    page.status_filter.addItems(["All Status", "Ready", "Pending", "Needs Review"])
    page.status_filter.setFixedSize(116, 28)
    page.status_filter.currentIndexChanged.connect(page.on_search_subtitles)
    search_row.addWidget(page.status_filter)
    page.replace_box = QLineEdit(page)
    page.replace_box.hide()

    def replace_dialog():
        text, accepted = QInputDialog.getText(page, "Replace Khmer text", "Replace search text with:")
        if accepted:
            page.replace_box.setText(text)
            page.on_replace_subtitles()

    page.btn_replace = _button("Replace...", replace_dialog, height=28, icon="captions")
    search_row.addWidget(page.btn_replace)
    page.btn_generate_all = _button("Generate All Voices", page.on_generate_all_voices, "generateAllVoices", 28, "mic")
    search_row.addWidget(page.btn_generate_all)
    page.btn_editor_translate = _button("Translate", page.on_translate_all, "editorTranslate", 28, "translate")
    page.btn_editor_translate.hide()
    page.btn_search = _tool("captions", "Search subtitles", page.on_search_subtitles)
    page.btn_search.hide()
    editor_layout.addWidget(search_tools)
    search_tools.hide()

    table = page.subtitle_table = SubtitleTable(0, 10)
    table.setObjectName("subtitleTable")
    table.setMinimumHeight(200)
    table.setProperty("stackedSubtitles", True)
    table.setShowGrid(False)
    table.horizontalHeader().hide()
    table.setHorizontalHeaderLabels(
        ["#", "Timecode", "Original (Source)", "Khmer", "Voice", "Emotion", "Speed", "Generate", "Status", "☐"]
    )
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    header = table.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setMinimumSectionSize(28)
    header.moveSection(9, 0)
    for column, width in enumerate((28, 90, 200, 240, 136, 70, 65, 90, 72, 24)):
        table.setColumnWidth(column, width)
    for column in (2, 5, 6, 7):
        table.setColumnHidden(column, True)
    table.setProperty("fitTextColumns", True)
    table.verticalHeader().hide()
    table.verticalHeader().setMinimumSectionSize(56)
    table.setWordWrap(True)
    table.setTextElideMode(Qt.TextElideMode.ElideNone)
    page._subtitle_row_resize_timer = table.row_resize_timer
    table.cellChanged.connect(page._on_cell_edited)
    table.linePreviewRequested.connect(page.on_preview_subtitle_line)

    def select_checkbox(row, column):
        if column == 9:
            item = table.item(row, column)
            flag = (
                QItemSelectionModel.SelectionFlag.Select
                if item.checkState() == Qt.CheckState.Checked
                else QItemSelectionModel.SelectionFlag.Deselect
            )
            table.selectionModel().select(
                table.model().index(row, 0), flag | QItemSelectionModel.SelectionFlag.Rows
            )

    table.cellChanged.connect(select_checkbox)

    def column_menu(point):
        menu = QMenu(header)
        for column in range(9):
            action = menu.addAction(table.horizontalHeaderItem(column).text())
            action.setCheckable(True)
            action.setChecked(not table.isColumnHidden(column))
            action.toggled.connect(lambda visible, c=column: table.setColumnHidden(c, not visible))
        menu.exec(header.mapToGlobal(point))

    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    header.customContextMenuRequested.connect(column_menu)
    page.editor_menu.addAction("Show / hide columns", lambda: column_menu(header.rect().bottomLeft()))
    editor_layout.addWidget(table, 1)

    page.gemini_status_label = QLabel()
    page.gemini_status_label.setObjectName("geminiStatus")
    page.gemini_status_label.setStyleSheet("font-size: 13px;")
    page.gemini_status_label.setMinimumHeight(44)
    page.gemini_status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    page.gemini_status_label.setWordWrap(True)
    page.gemini_status_label.linkActivated.connect(page._on_gemini_link)
    page.gemini_status_label.hide()
    editor_layout.addWidget(page.gemini_status_label)

    footer = _row(8)
    page.subtitle_summary = QLabel("0 subtitles  |  0 Ready  ·  0 Pending")
    page.subtitle_summary.setObjectName("subtitleSummary")
    footer.addWidget(page.subtitle_summary, 1)
    page.selection_summary = QLabel("Selected: 0")
    footer.addWidget(page.selection_summary)

    def selected_rows():
        return sorted({index.row() for index in table.selectionModel().selectedRows()})

    def delete_rows():
        rows = selected_rows()
        if not rows:
            return
        before = page.timeline.snapshot()
        for row in reversed(rows):
            del page.subtitle_lines[row]
            if row < len(page._line_audio_paths):
                del page._line_audio_paths[row]
        page._refresh_subtitle_table()
        page.timeline.commit(before)

    def duplicate_rows():
        from dataclasses import replace

        rows = selected_rows()
        if not rows:
            return
        before = page.timeline.snapshot()
        next_id = max((line.index for line in page.subtitle_lines), default=0) + 1
        while len(page._line_audio_paths) < len(page.subtitle_lines):
            page._line_audio_paths.append(None)
        for row in rows:
            page.subtitle_lines.append(replace(page.subtitle_lines[row], index=next_id))
            page._line_audio_paths.append(page._line_audio_paths[row])
            next_id += 1
        page._refresh_subtitle_table()
        page.timeline.commit(before)

    def update_selection():
        rows = set(selected_rows())
        page.selection_summary.setText(f"Selected: {len(rows)}")
        table.blockSignals(True)
        for row in range(table.rowCount()):
            item = table.item(row, 9)
            if item:
                item.setCheckState(Qt.CheckState.Checked if row in rows else Qt.CheckState.Unchecked)
        table.blockSignals(False)

    def subtitle_menu(point):
        index = table.indexAt(point)
        if not index.isValid():
            return
        row = index.row()
        table.selectRow(row)
        menu = QMenu(table)
        def edit_source():
            item = table.item(row, 2)
            text, accepted = QInputDialog.getMultiLineText(page, "Edit source subtitle", "Original text:", item.text())
            if accepted:
                item.setText(text)
        menu.addAction("Edit source text…", edit_source)
        menu.addAction("Edit Khmer text", lambda: table.editItem(table.item(row, 3)))
        menu.addAction("Choose voice", lambda: table.editItem(table.item(row, 4)))
        keep = menu.addAction("Keep original audio")
        keep.setCheckable(True)
        keep.setChecked(page.subtitle_lines[row].keep_original_audio)
        keep.toggled.connect(lambda checked: table.item(row, 2).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked))
        menu.addAction("Generate voice", lambda: page._generate_single_line(row))
        menu.addAction("Preview line", lambda: page.on_preview_subtitle_line(row))
        menu.addSeparator()
        menu.addAction("Duplicate subtitle", duplicate_rows)
        menu.addAction("Delete subtitle", delete_rows)
        menu.exec(table.viewport().mapToGlobal(point))

    table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    table.customContextMenuRequested.connect(subtitle_menu)

    table.itemSelectionChanged.connect(update_selection)
    footer.addWidget(_tool("link", "Duplicate selected subtitles", duplicate_rows))
    footer.addWidget(_tool("trash", "Delete selected subtitles", delete_rows))
    footer_tools = QWidget()
    footer_tools.setLayout(footer)
    editor_layout.addWidget(footer_tools)
    footer_tools.hide()
    tools_action = page.editor_menu.addAction("Search and subtitle tools")
    tools_action.setCheckable(True)

    def update_editor_height():
        editor.updateGeometry()

    page._update_editor_height = update_editor_height

    def show_editor_tools(visible):
        search_tools.setVisible(visible)
        footer_tools.setVisible(visible)
        update_editor_height()

    tools_action.toggled.connect(show_editor_tools)
    page.editor_menu.addAction("Duplicate selected subtitles", duplicate_rows)
    page.editor_menu.addAction("Delete selected subtitles", delete_rows)
    workspace.addWidget(editor, 0, 1)

    # ── Bottom Row: Multi-track Timeline ─────────────────────────────────
    page.timeline = StudioTimeline(page)
    workspace.addWidget(page.timeline, 1, 1)

    # ── Right Rail: 5 Inspector Tabs + Stacked Panel + Console ────────────
    rail, rail_layout = _panel("studioSettingsRail", spacing=8)
    rail.setMinimumWidth(350)
    rail.setMaximumWidth(450)
    rail.setMinimumHeight(550)
    rail_layout.setContentsMargins(8, 8, 8, 8)
    workspace.addWidget(rail, 0, 2, 2, 1)

    page.inspector_tabs = InspectorTabs()
    page.inspector_tabs.setObjectName("inspectorTabs")
    page.inspector_tabs.setExpanding(True)
    for label, icon in (
        ("Voice", "mic"),
        ("Audio", "wave"),
        ("Video", "video"),
        ("Text Motion", "motion"),
        ("Logo", "image"),
        ("Promo", "tag"),
    ):
        page.inspector_tabs.addTab(timeline_icon(icon, "#f0edf9"), label)
    rail_layout.addWidget(page.inspector_tabs)

    inspector_stack = page.inspector_stack = QStackedWidget()
    inspector_stack.setObjectName("inspectorStack")
    rail_layout.addWidget(inspector_stack, 1)

    # Tab 0: Voice
    voice, voice_layout = _panel("studioVoicePanel", "AI Voice", 10)
    page.voice_settings_panel = voice
    page.model_combo = QComboBox(page)
    page.model_combo.addItems(MODEL_SIZES)
    page.model_combo.setCurrentText(page._default_stt_model)
    page.model_combo.hide()
    stt_menu = page.editor_menu.addMenu("Transcription model")
    model_group = QActionGroup(stt_menu)
    for model in MODEL_SIZES:
        action = stt_menu.addAction(model)
        action.setCheckable(True)
        action.setChecked(model == page.model_combo.currentText())
        model_group.addAction(action)
        action.triggered.connect(lambda checked, m=model: page.model_combo.setCurrentText(m))
        page.model_combo.currentTextChanged.connect(lambda text, a=action, m=model: a.setChecked(text == m))
    page.source_language_combo = QComboBox(page)
    for label, code in SOURCE_LANGUAGES.items():
        page.source_language_combo.addItem(label, code)
    saved_language = page._default_stt_language
    page.source_language_combo.setCurrentIndex(max(0, page.source_language_combo.findData(
        None if saved_language == "auto" else saved_language)))
    page.source_language_combo.hide()
    language_menu = page.editor_menu.addMenu("Source audio language")
    language_group = QActionGroup(language_menu)
    for label, code in SOURCE_LANGUAGES.items():
        action = language_menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(code == page.source_language_combo.currentData())
        language_group.addAction(action)
        index = page.source_language_combo.findData(code)
        action.triggered.connect(lambda checked, i=index: page.source_language_combo.setCurrentIndex(i))
        page.source_language_combo.currentIndexChanged.connect(lambda i, a=action, expected=index: a.setChecked(i == expected))
    page.model_combo.currentTextChanged.connect(page._save_transcription_defaults)
    page.source_language_combo.currentIndexChanged.connect(page._save_transcription_defaults)
    page.btn_transcribe.setToolTip(
        f"Model: {page.model_combo.currentText()} | Language: {page.source_language_combo.currentText()}\n"
        "Change these in Subtitle Editor → ••• → Transcription model / Source audio language."
    )
    page.voice_combo = QComboBox()
    page.voice_combo.addItems(list(available_voices()))
    page.voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    page.voice_combo.setMinimumContentsLength(8)
    page.voice_combo.setMaxVisibleItems(10)
    table.setProperty("defaultVoice", page.voice_combo.currentText())
    page.voice_combo.currentTextChanged.connect(
        lambda text: (table.setProperty("defaultVoice", text), table.viewport().update())
    )
    row = _row()
    label = QLabel("Voice")
    label.setFixedWidth(74)
    row.addWidget(label)
    row.addWidget(page.voice_combo, 1)
    voice_layout.addLayout(row)

    page.speed_spin, page.pitch_spin = QDoubleSpinBox(), QDoubleSpinBox()
    page.speed_spin.setRange(0.5, 2.0)
    page.speed_spin.setSingleStep(0.05)
    page.speed_spin.setValue(1.0)
    page.speed_spin.setSuffix("×")
    page.pitch_spin.setRange(-12, 12)
    page.pitch_spin.setSuffix(" st")
    for label_text, spin in (("Speed", page.speed_spin), ("Pitch", page.pitch_spin)):
        row = _row()
        lbl = QLabel(label_text)
        lbl.setFixedWidth(74)
        row.addWidget(lbl)
        spin.setAccessibleName(label_text)
        spin.setKeyboardTracking(False)
        spin.setFixedSize(72, 28)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        row.addWidget(spin)
        row.addWidget(_slider(spin), 1)
        voice_layout.addLayout(row)
    page.chk_auto_detect_speaker = StudioSwitch("Auto Detect Speaker")
    page.chk_auto_detect_speaker.setProperty("switch", True)
    page.chk_auto_detect_speaker.setToolTip("Group original speakers locally and assign a consistent voice")
    page.chk_burn_subtitles = StudioSwitch("Burn Subtitles into Video")
    page.chk_burn_subtitles.setChecked(True)
    page.chk_burn_subtitles.setProperty("switch", True)
    voice_layout.addWidget(page.chk_auto_detect_speaker)
    voice_layout.addWidget(page.chk_burn_subtitles)
    caption_opts = QWidget()
    caption_opts.setObjectName("captionBurnOptions")
    caption_grid = QGridLayout(caption_opts)
    caption_grid.setContentsMargins(20, 2, 0, 0)
    caption_grid.setHorizontalSpacing(8)
    caption_grid.setVerticalSpacing(6)
    lbl_lang = QLabel("Language")
    lbl_lang.setFixedWidth(68)
    page.caption_language_combo = QComboBox()
    page.caption_language_combo.setObjectName("captionLanguageCombo")
    page.caption_language_combo.setAccessibleName("Burn subtitle language")
    for label_text, code in CAPTION_LANGUAGES:
        page.caption_language_combo.addItem(label_text, code)
    caption_grid.addWidget(lbl_lang, 0, 0)
    caption_grid.addWidget(page.caption_language_combo, 0, 1)
    lbl_style = QLabel("Style")
    lbl_style.setFixedWidth(68)
    page.caption_style_combo = QComboBox()
    page.caption_style_combo.setObjectName("captionStyleCombo")
    page.caption_style_combo.setAccessibleName("Subtitle animation style")
    for style_id, label_text in CAPTION_STYLES:
        page.caption_style_combo.addItem(label_text, style_id)
    caption_grid.addWidget(lbl_style, 1, 0)
    caption_grid.addWidget(page.caption_style_combo, 1, 1)
    lbl_pos = QLabel("Position")
    lbl_pos.setFixedWidth(68)
    pos_row_widget = QWidget()
    pos_row = QHBoxLayout(pos_row_widget)
    pos_row.setContentsMargins(0, 0, 0, 0)
    pos_row.setSpacing(6)
    page.caption_position_label = QLabel("Auto (drag)")
    page.caption_position_label.setObjectName("captionPositionLabel")
    page.caption_position_label.setToolTip("Drag the subtitle directly on the video preview to move it anywhere")
    pos_row.addWidget(page.caption_position_label, 1)
    page.btn_reset_caption_pos = QToolButton()
    page.btn_reset_caption_pos.setObjectName("captionResetPosBtn")
    page.btn_reset_caption_pos.setText("↺ Auto")
    page.btn_reset_caption_pos.setToolTip("Reset subtitle back to automatic position")
    page.btn_reset_caption_pos.setAccessibleName("Reset subtitle position")
    page.btn_reset_caption_pos.clicked.connect(page._reset_caption_position)
    pos_row.addWidget(page.btn_reset_caption_pos)
    caption_grid.addWidget(lbl_pos, 2, 0)
    caption_grid.addWidget(pos_row_widget, 2, 1)
    page.caption_options_widget = caption_opts
    voice_layout.addWidget(caption_opts)

    # Console log inside Voice tab only (for viewing generation errors & retries).
    voice_console_box = QFrame()
    voice_console_box.setObjectName("voiceConsoleBox")
    vc_layout = QVBoxLayout(voice_console_box)
    vc_layout.setContentsMargins(0, 8, 0, 0)
    vc_layout.setSpacing(5)
    vc_hdr = _row(6)
    vc_icon = QLabel()
    vc_icon.setPixmap(timeline_icon("console", "#a777ff").pixmap(15, 15))
    vc_hdr.addWidget(vc_icon)
    vc_title = QLabel("Console Log")
    vc_title.setObjectName("voiceConsoleTitle")
    vc_hdr.addWidget(vc_title)
    page.voice_log_error_badge = QLabel("0 errors")
    page.voice_log_error_badge.setObjectName("voiceLogErrorBadge")
    vc_hdr.addWidget(page.voice_log_error_badge)
    vc_hdr.addStretch(1)
    page.btn_voice_log_errors = QToolButton()
    page.btn_voice_log_errors.setObjectName("voiceLogFilterBtn")
    page.btn_voice_log_errors.setText("Errors")
    page.btn_voice_log_errors.setCheckable(True)
    page.btn_voice_log_errors.setToolTip("Show only errors, warnings, and retries")
    page.btn_voice_log_errors.toggled.connect(page._refresh_voice_log_view)
    vc_hdr.addWidget(page.btn_voice_log_errors)
    page.btn_voice_log_copy = _tool("copy", "Copy Voice console log", page._copy_voice_log)
    vc_hdr.addWidget(page.btn_voice_log_copy)
    page.btn_voice_log_clear = _tool("trash", "Clear Voice console log", page._clear_voice_log)
    vc_hdr.addWidget(page.btn_voice_log_clear)
    vc_layout.addLayout(vc_hdr)

    page.voice_log_console = QTextEdit()
    page.voice_log_console.setObjectName("voiceLogConsole")
    page.voice_log_console.setReadOnly(True)
    page.voice_log_console.setMinimumHeight(80)
    page.voice_log_console.document().setDocumentMargin(4)
    page.voice_log_console.document().setMaximumBlockCount(1000)
    page.voice_log_console.setPlaceholderText("Ready. Errors and voice generation logs appear here.")
    page.voice_log_console.setVerticalScrollBar(ConsoleScrollBar(page.voice_log_console))
    vc_layout.addWidget(page.voice_log_console, 1)
    page.voice_console_box = voice_console_box
    voice_layout.addWidget(voice_console_box, 1)
    inspector_stack.addWidget(voice)

    # Tab 1: Audio
    background, background_layout = _panel("studioBackgroundPanel", ("speaker", "Background Audio"), 10)
    page.background_settings_panel = background
    page.chk_preserve_background = QCheckBox("Keep Background Music")
    page.chk_preserve_background.setChecked(True)
    page.chk_preserve_background.setToolTip("Reduce original dialogue with AI while keeping music and effects")
    page.chk_preserve_original_gaps = QCheckBox("Keep Fight / Reaction Sounds")
    page.chk_preserve_original_gaps.setChecked(True)
    background_layout.addWidget(page.chk_preserve_background)
    background_layout.addWidget(page.chk_preserve_original_gaps)
    row = _row(10)
    row.addWidget(QLabel("Volume"))
    page.background_volume_spin = QDoubleSpinBox()
    page.background_volume_spin.setAccessibleName("Background volume")
    page.background_volume_spin.setRange(0, 100)
    page.background_volume_spin.setDecimals(0)
    page.background_volume_spin.setSuffix("%")
    page.background_volume_spin.setValue(70)
    page.background_volume_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    page.background_volume_spin.setFixedSize(62, 27)
    row.addWidget(page.background_volume_spin)
    row.addWidget(_slider(page.background_volume_spin, 1), 1)
    background_layout.addLayout(row)
    background_layout.addStretch()
    inspector_stack.addWidget(background)

    # Tab 2: Video (Masks + Video Output)
    video_tab, video_tab_layout = _panel("studioOutputPanel", ("video", "Video & Mask Settings"), 10)
    page.video_settings_panel = video_tab
    page.chk_video_masks = QCheckBox("Subtitle / Logo (Blur)")
    video_tab_layout.addWidget(page.chk_video_masks)
    row = _row(6)
    page.mask_summary = QLabel("0 regions · Disabled")
    page.mask_summary.setObjectName("maskSummary")
    row.addWidget(page.mask_summary, 1)
    page.btn_video_masks = _button("Edit Masks", page.on_edit_video_masks, "editMasksButton", 28, "pen")
    row.addWidget(page.btn_video_masks)
    video_tab_layout.addLayout(row)
    row = _row(7)
    row.addWidget(QLabel("Video Size"))
    page.video_format_picker = VideoFormatPicker(page)
    page.video_format_picker.setObjectName("videoFormatPicker")
    page.video_format_picker.setFixedSize(94, 28)
    row.addWidget(page.video_format_picker)
    row.addWidget(QLabel("Fit"))
    page.video_fit_combo = QComboBox()
    page.video_fit_combo.addItem("Black bars", "fit")
    page.video_fit_combo.addItem("Center crop", "fill")
    page.video_fit_combo.setFixedHeight(28)
    page.video_fit_combo.setEnabled(False)
    row.addWidget(page.video_fit_combo, 1)
    video_tab_layout.addLayout(row)
    video_tab_layout.addStretch()
    inspector_stack.addWidget(video_tab)

    # Tab 3: Text Motion
    motion_panel, motion_layout = _panel("studioMotionPanel", spacing=8)
    page.text_motion_panel = motion_panel
    motion_hdr = _row(8)
    m_lbl = QLabel("Text Motion")
    m_lbl.setProperty("studioHeading", True)
    motion_hdr.addWidget(m_lbl, 1)
    page.chk_text_motion = QCheckBox("Enabled")
    page.chk_text_motion.setProperty("switchRight", True)
    page.chk_text_motion.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    motion_hdr.addWidget(page.chk_text_motion)
    motion_layout.addLayout(motion_hdr)

    page.motion_text_edit = QLineEdit()
    page.motion_text_edit.setPlaceholderText("សូមស្វាគមន៍")
    page.motion_text_edit.setText("សូមស្វាគមន៍")
    motion_layout.addWidget(page.motion_text_edit)

    dir_lbl = QLabel("Direction")
    dir_lbl.setObjectName("fieldCaption")
    motion_layout.addWidget(dir_lbl)
    dir_row = _row(6)
    page.motion_dir_group = QButtonGroup(page)
    page.motion_dir_group.setExclusive(True)
    page.motion_dir_buttons = {}
    for key, text in (("up", "↑ ឡើង"), ("down", "↓ ចុះ"), ("left", "← ឆ្វេង"), ("right", "→ ស្តាំ")):
        btn = QPushButton(text)
        btn.setObjectName("motionDirButton")
        btn.setCheckable(True)
        btn.setFixedHeight(30)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        page.motion_dir_group.addButton(btn)
        page.motion_dir_buttons[key] = btn
        dir_row.addWidget(btn, 1)
    page.motion_dir_buttons["right"].setChecked(True)
    motion_layout.addLayout(dir_row)

    spd_row = _row(8)
    spd_row.addWidget(QLabel("Speed"))
    page.motion_speed_slider = QSlider(Qt.Orientation.Horizontal)
    page.motion_speed_slider.setRange(20, 400)
    page.motion_speed_slider.setValue(120)
    spd_row.addWidget(page.motion_speed_slider, 1)
    page.motion_speed_badge = QLabel("120 px/s")
    page.motion_speed_badge.setObjectName("valueBadge")
    page.motion_speed_badge.setFixedWidth(74)
    page.motion_speed_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    spd_row.addWidget(page.motion_speed_badge)
    motion_layout.addLayout(spd_row)

    opacity_row = _row(8)
    opacity_row.addWidget(QLabel("Opacity"))
    page.motion_opacity_slider = QSlider(Qt.Orientation.Horizontal)
    page.motion_opacity_slider.setRange(0, 100)
    page.motion_opacity_slider.setValue(100)
    page.motion_opacity_slider.setAccessibleName("Moving text opacity")
    opacity_row.addWidget(page.motion_opacity_slider, 1)
    page.motion_opacity_badge = QLabel("100%")
    page.motion_opacity_badge.setObjectName("valueBadge")
    page.motion_opacity_badge.setFixedWidth(74)
    page.motion_opacity_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    opacity_row.addWidget(page.motion_opacity_badge)
    motion_layout.addLayout(opacity_row)

    m_time_row = _row(8)
    m_time_row.addWidget(QLabel("Start"))
    page.motion_start_edit = QLineEdit("00:00:00")
    page.motion_start_edit.setFixedWidth(116)
    page.motion_start_edit.setAccessibleName("Moving text start time")
    m_time_row.addWidget(page.motion_start_edit)
    m_time_row.addWidget(QLabel("End"))
    page.motion_end_edit = QLineEdit("00:00:10")
    page.motion_end_edit.setFixedWidth(116)
    page.motion_end_edit.setAccessibleName("Moving text end time")
    m_time_row.addWidget(page.motion_end_edit)
    m_time_row.addStretch()
    motion_layout.addLayout(m_time_row)

    motion_layout.addStretch()
    page.btn_preview_motion = _button("Preview Motion", page.on_preview_motion, "previewMotionBtn", 44, "play")
    page.btn_preview_motion.setCheckable(True)
    motion_layout.addWidget(page.btn_preview_motion)
    inspector_stack.addWidget(motion_panel)

    # Tab 4: Logo
    promo_panel, promo_layout = _panel("studioPromoPanel", spacing=7)
    page.product_promo_panel = promo_panel
    promo_hdr = _row(8)
    p_lbl = QLabel("Logo")
    p_lbl.setProperty("studioHeading", True)
    promo_hdr.addWidget(p_lbl, 1)
    page.chk_product_promo = QCheckBox("Enabled")
    page.chk_product_promo.setProperty("switchRight", True)
    page.chk_product_promo.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    promo_hdr.addWidget(page.chk_product_promo)
    promo_layout.addLayout(promo_hdr)

    img_row = _row(10)
    page.promo_thumb_label = QLabel("No\nLogo")
    page.promo_thumb_label.setObjectName("promoThumbLabel")
    page.promo_thumb_label.setFixedSize(100, 80)
    page.promo_thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    img_row.addWidget(page.promo_thumb_label)
    page.btn_upload_promo = _button("Upload logo", page.on_upload_promo_image, "uploadPromoBtn", 36, "upload")
    img_row.addWidget(page.btn_upload_promo)
    img_row.addStretch()
    promo_layout.addLayout(img_row)

    pos_row = _row(8)
    lbl = QLabel("Position")
    lbl.setFixedWidth(98)
    pos_row.addWidget(lbl)
    page.promo_position_combo = QComboBox()
    page.promo_position_combo.addItems(list(PROMO_POSITIONS))
    pos_row.addWidget(page.promo_position_combo, 1)
    promo_layout.addLayout(pos_row)

    size_row = _row(8)
    lbl = QLabel("Size")
    lbl.setFixedWidth(76)
    size_row.addWidget(lbl)
    page.promo_size_slider = QSlider(Qt.Orientation.Horizontal)
    page.promo_size_slider.setRange(8, 40)
    page.promo_size_slider.setValue(18)
    size_row.addWidget(page.promo_size_slider, 1)
    page.promo_size_badge = QLabel("18% width")
    page.promo_size_badge.setObjectName("valueBadge")
    page.promo_size_badge.setFixedWidth(78)
    page.promo_size_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    size_row.addWidget(page.promo_size_badge)
    promo_layout.addLayout(size_row)

    op_row = _row(8)
    lbl = QLabel("Opacity")
    lbl.setFixedWidth(76)
    op_row.addWidget(lbl)
    page.promo_opacity_slider = QSlider(Qt.Orientation.Horizontal)
    page.promo_opacity_slider.setRange(10, 100)
    page.promo_opacity_slider.setValue(90)
    op_row.addWidget(page.promo_opacity_slider, 1)
    page.promo_opacity_badge = QLabel("90%")
    page.promo_opacity_badge.setObjectName("valueBadge")
    page.promo_opacity_badge.setFixedWidth(78)
    page.promo_opacity_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    op_row.addWidget(page.promo_opacity_badge)
    promo_layout.addLayout(op_row)

    p_time_row = _row(8)
    p_time_row.addWidget(QLabel("Start"))
    page.promo_start_edit = QLineEdit("00:00:00")
    page.promo_start_edit.setFixedWidth(116)
    page.promo_start_edit.setAccessibleName("Logo start time")
    p_time_row.addWidget(page.promo_start_edit)
    p_time_row.addWidget(QLabel("End"))
    page.promo_end_edit = QLineEdit("00:00:10")
    page.promo_end_edit.setFixedWidth(116)
    page.promo_end_edit.setAccessibleName("Logo end time")
    p_time_row.addWidget(page.promo_end_edit)
    p_time_row.addStretch()
    promo_layout.addLayout(p_time_row)
    promo_layout.addSpacing(8)

    page.btn_preview_promo = _button("Preview Logo", page.on_preview_promo, "previewPromoBtn", 44, "play")
    page.btn_preview_promo.setCheckable(True)
    promo_layout.addWidget(page.btn_preview_promo)
    promo_layout.addStretch()
    inspector_stack.addWidget(promo_panel)

    from ui.banner_studio import BannerStudioPanel
    page.banner_panel = BannerStudioPanel(page)
    inspector_stack.addWidget(page.banner_panel)
    page.inspector_tabs.currentChanged.connect(inspector_stack.setCurrentIndex)
    page.inspector_tabs.setCurrentIndex(5)

    # Secondary export buttons kept for menu & test compatibility
    for attr, text, callback in (
        ("btn_export_masked", "Export Masked Video", page.on_export_masked_video),
        ("btn_preview_format", "Preview Size", page.on_preview_video_format),
        ("btn_export_format", "Export Resized Video", page.on_export_video_format),
    ):
        button = _button(text, callback)
        button.setParent(page)
        button.hide()
        setattr(page, attr, button)
        page.editor_menu.addAction(text, callback)
    page.btn_export_masked_copy = page.btn_export_masked
    page.video_format_summary = QLabel("Original video size", page)
    page.video_format_summary.hide()
    page.video_format_picker.formatChanged.connect(page._on_video_format_changed)
    page.video_fit_combo.currentIndexChanged.connect(page._on_video_format_changed)

    # ── Bottom Right: Console ─────────────────────────────────────────────
    log_panel, log_layout = _panel("studioLogPanel", spacing=5)
    log_panel.setMinimumHeight(140)
    row = _row(6)
    console_icon = QLabel()
    console_icon.setPixmap(timeline_icon("console", "#ece9f6").pixmap(24, 24))
    row.addWidget(console_icon)
    title = QLabel("Console")
    title.setProperty("studioHeading", True)
    row.addWidget(title, 1)
    page.log_console = QTextEdit()
    page.log_console.setObjectName("logConsole")
    page.log_console.setReadOnly(True)
    page.log_console.document().setDocumentMargin(4)
    page.log_console.document().setMaximumBlockCount(1000)
    page.log_console.setPlaceholderText("Ready. Import a video to begin.")
    page.log_console.setVerticalScrollBar(ConsoleScrollBar(page.log_console))
    row.addWidget(_tool("trash", "Clear console", page.log_console.clear))
    log_layout.addLayout(row)
    log_layout.addWidget(page.log_console, 1)
    log_panel.setParent(page)
    log_panel.hide()
    console_action = page.editor_menu.addAction("Show console")
    console_action.setCheckable(True)
    console_action.toggled.connect(log_panel.setVisible)
    root.addWidget(log_panel)

    page.btn_timeline_play = page.btn_play
    page.btn_timeline_pause = page.btn_pause
    page.timeline_time_label = QLabel("00:00 / 00:00", page)
    page.timeline_time_label.hide()
    page.status_label = QLabel("Ready.", page)
    page.status_label.hide()

    save_audio = QAction("Save dubbed audio…", page)
    save_audio.triggered.connect(page.on_save_dubbed_audio)
    page.btn_merge_audio.addAction(save_audio)
    page.btn_merge_audio.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
    page.editor_menu.addAction("Save dubbed audio…", page.on_save_dubbed_audio)
    page.editor_menu.addAction("Gemini help", page._show_gemini_browser_setup)
    page.editor_menu.addSeparator()
    page.editor_menu.addAction("Glossary & TTS Pronunciation…", page.on_edit_terminology)
    page.editor_menu.addAction("Edit Selected Line TTS Text…", page.on_edit_line_tts_text)
    page.editor_menu.addAction("Auto-Fit Fast Lines (≤ 1.15×)", page.on_auto_fit_subtitles)
    tempo_menu = page.editor_menu.addMenu("Sync Tempo Limit")
    for label, value in (
        ("Auto (Fit automatically)", ""),
        ("1.15× (Natural pacing, strict)", "1.15"),
        ("1.25× (Moderate speedup, strict)", "1.25"),
    ):
        tempo_menu.addAction(label, lambda v=value: page._set_sync_tempo_limit(v))
