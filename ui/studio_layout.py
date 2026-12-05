"""Build the three-column video workspace without changing its media pipeline."""

from pathlib import Path
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QFont, QIcon, QColor
from PyQt6.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QComboBox, QDoubleSpinBox,
    QCheckBox, QLineEdit, QTextEdit, QVBoxLayout, QHBoxLayout, QSplitter,
    QHeaderView, QSizePolicy, QMenu, QGraphicsDropShadowEffect, QAbstractSpinBox,
)

from modules.speech_to_text import MODEL_SIZES
from modules.voice_catalog import available_voices
from ui.video_preview import VideoPreview
from ui.video_format_picker import VideoFormatPicker
from ui.studio_widgets import SubtitleTable, PreviewStage, ConsoleScrollBar, VideoBadge
from ui.caption_overlay import CaptionOverlay
from ui.studio_timeline import StudioTimeline, timeline_icon


def _panel(name, title=None, spacing=8):
    panel = QFrame()
    panel.setObjectName(name)
    panel.setProperty("studioPanel", True)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(11, 10, 11, 10)
    layout.setSpacing(spacing)
    if title:
        heading = QLabel(title)
        heading.setProperty("studioHeading", True)
        heading.setFixedHeight(25)
        layout.addWidget(heading)
    return panel, layout


def _button(text, callback, name=None, height=36):
    button = QPushButton(text)
    if name:
        button.setObjectName(name)
    button.setFixedHeight(height)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(callback)
    return button


def _row(spacing=8):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(0, 0, 0, 0)
    return layout


def build_studio_ui(page):
    page.setObjectName("subtitleStudio")
    studio_font = QFont("Arial")
    studio_font.setStyleName("Narrow")
    page.setFont(studio_font)
    root = QHBoxLayout(page)
    root.setContentsMargins(12, 8, 12, 7)
    root.setSpacing(12)
    main = QVBoxLayout()
    main.setSpacing(12)
    root.addLayout(main, 1)
    upper = QWidget()
    upper_layout = QVBoxLayout(upper)
    upper_layout.setContentsMargins(0, 0, 0, 0)
    upper_layout.setSpacing(12)
    main.addWidget(upper, 1)

    toolbar, _ = _panel("studioToolbar")
    toolbar.setFixedHeight(47)
    toolbar.setMinimumWidth(1112)
    toolbar.layout().setContentsMargins(47, 7, 11, 7)
    # Keep the toolbar at the reference's exact button positions.
    toolbar_row = _row(0)
    toolbar.layout().addLayout(toolbar_row)
    controls = [
        ("btn_import", "Import Video", page.on_import_video, 120),
        ("btn_upload_srt", "Upload SRT", page.on_upload_srt, 113),
        ("btn_extract_audio", "Extract Audio", page.on_extract_audio, 118),
        ("btn_transcribe", "Transcribe SRT", page.on_transcribe, 126),
        ("btn_generate_voice", "Generate Voice", page.on_generate_all_voices, 127),
        ("btn_merge_audio", "Merge Audio", page.on_merge_audio, 112),
        ("btn_preview_dub", "Preview Dubbed", page.on_preview_dubbed, 132),
    ]
    for index, (attr, text, callback, width) in enumerate(controls):
        button = _button(text, callback, attr, 30)
        icon = ("import", "upload", "speaker", "captions", "mic", "music", "play")[index]
        button.setIcon(timeline_icon(icon, "#4ddacc" if index < 2 or index == 6 else "#b090f3"))
        button.setFixedWidth(width)
        setattr(page, attr, button)
        toolbar_row.addWidget(button)
        if index in (1, 5):
            toolbar_row.addSpacing(9)
            line = QFrame()
            line.setProperty("studioSeparator", True)
            line.setFixedSize(1, 25)
            toolbar_row.addWidget(line)
            toolbar_row.addSpacing(10)
        else:
            toolbar_row.addSpacing(8)
    page.btn_export_video = QPushButton("Export Video")
    page.btn_export_video.setObjectName("btn_export_video")
    page.btn_export_video.setFixedSize(122, 30)
    page.btn_export_video.setIcon(timeline_icon("play", "#133d53"))
    page.btn_export_video.clicked.connect(page.on_export_video)
    toolbar_row.addWidget(page.btn_export_video)
    toolbar_row.addStretch()
    page.btn_transcribe.setToolTip("Transcribe each spoken phrase using word-level timing.")
    page.btn_generate_voice.setToolTip("Generate missing or changed voices, merge, and preview the dubbed video.")
    upper_layout.addWidget(toolbar)

    splitter = page.workspace_splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setHandleWidth(12)
    splitter.setChildrenCollapsible(False)
    splitter.setMinimumHeight(394)
    upper_layout.addWidget(splitter, 1)

    left = QWidget()
    left_layout = QVBoxLayout(left)
    left_layout.setContentsMargins(0, 0, 0, 0)
    left_layout.setSpacing(11)
    video_panel, video_layout = _panel("studioVideoPanel", "Video Preview", 6)
    video_layout.setContentsMargins(11, 8, 11, 11)
    video_layout.itemAt(0).widget().setFixedHeight(20)
    video_panel.setFixedHeight(301)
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
    page.no_video_label = VideoBadge("No video loaded")
    page.no_video_label.setObjectName("videoBadge")
    stage = PreviewStage(page.video_widget, page.subtitle_overlay, page.no_video_label)
    page.preview_time_label = stage.time_label
    video_layout.addWidget(stage, 1)
    video_layout.addSpacing(5)
    page.playback_controls = QWidget()
    transport = _row(8)
    page.playback_controls.setLayout(transport)
    page.btn_play = _button("Play", lambda: page.player.play(), "transportPlay", height=30)
    page.btn_pause = _button("Pause", lambda: page.player.pause(), height=30)
    page.btn_stop = _button("Stop", lambda: page.player.stop(), height=30)
    for button, icon in zip((page.btn_play, page.btn_pause, page.btn_stop), ("play", "pause", "stop")):
        icon_path = Path(__file__).resolve().parent.parent / "assets" / "icons" / (icon + ".svg")
        button.setIcon(QIcon(str(icon_path)))
        transport.addWidget(button, 1)
    page.btn_play.setIcon(timeline_icon("play", "#164e54"))
    video_layout.addWidget(page.playback_controls)
    left_layout.addWidget(video_panel)

    log_panel, log_layout = _panel("studioLogPanel", "Log Console", 4)
    log_layout.setContentsMargins(11, 5, 11, 6)
    log_layout.setSpacing(2)
    log_panel.setMinimumHeight(82)
    page.log_console = QTextEdit()
    page.log_console.setObjectName("logConsole")
    page.log_console.setReadOnly(True)
    page.log_console.document().setDocumentMargin(0)
    page.log_console.document().setMaximumBlockCount(1000)
    page.log_console.setPlaceholderText("› Ready...")
    page.log_console.setVerticalScrollBar(ConsoleScrollBar(page.log_console))
    page.log_console.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    page.log_console.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    def log_menu(point):
        menu = page.log_console.createStandardContextMenu()
        menu.addSeparator()
        menu.addAction("Clear Log", page.log_console.clear)
        menu.exec(page.log_console.mapToGlobal(point))
    page.log_console.customContextMenuRequested.connect(log_menu)
    log_layout.addWidget(page.log_console, 1)
    left_layout.addWidget(log_panel, 1)
    splitter.addWidget(left)

    editor, editor_layout = _panel("studioEditorPanel", "Subtitle Editor", 10)
    editor_layout.setContentsMargins(11, 7, 11, 10)
    editor_layout.itemAt(0).widget().setFixedHeight(28)
    accent = QFrame()
    accent.setObjectName("editorAccent")
    accent.setFixedHeight(2)
    editor_layout.addWidget(accent)
    editor_layout.setSpacing(6)
    search_row = _row(9)
    page.search_box = QLineEdit()
    page.search_box.setPlaceholderText("Search subtitle text...")
    page.search_box.setFixedHeight(30)
    page.btn_search = _button("Search", page.on_search_subtitles, "searchSubtitles", height=30)
    page.btn_search.setFixedWidth(70)
    page.search_box.returnPressed.connect(page.on_search_subtitles)
    search_row.addWidget(page.search_box, 10)
    search_row.addWidget(page.btn_search)
    page.replace_box = QLineEdit()
    page.replace_box.setPlaceholderText("Replace with...")
    page.replace_box.setFixedHeight(30)
    page.btn_replace = _button("Replace", page.on_replace_subtitles, height=30)
    page.btn_replace.setFixedWidth(76)
    page.replace_box.returnPressed.connect(page.on_replace_subtitles)
    search_row.addWidget(page.replace_box, 11)
    search_row.addWidget(page.btn_replace)
    editor_layout.addLayout(search_row)
    editor_layout.addSpacing(4)

    table = page.subtitle_table = SubtitleTable(0, 9)
    table.setObjectName("subtitleTable")
    table.setMinimumHeight(240)
    table.setHorizontalHeaderLabels(["ID", "Timeline", "Source Text", "Khmer Translation",
                                     "Voice", "Emotion", "Speed", "Generate", "Status"])
    table.horizontalHeaderItem(2).setToolTip("Tick a row's checkbox to keep original audio without translation or AI voice.")
    header = table.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setMinimumSectionSize(48)
    # Keep useful text widths; the table scrolls horizontally on small screens.
    for column, width in enumerate((48, 145, 147, 142, 70, 70, 65, 71, 71)):
        table.setColumnWidth(column, width)
    table.setColumnHidden(0, False)
    table.setColumnHidden(1, True)
    header.setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setMinimumSectionSize(44)
    table.setWordWrap(True)
    table.setTextElideMode(Qt.TextElideMode.ElideNone)
    page._subtitle_row_resize_timer = table.row_resize_timer
    table.cellChanged.connect(page._on_cell_edited)
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    def header_menu(point):
        menu = QMenu(header)
        identifiers = menu.addAction("Show subtitle IDs")
        identifiers.setCheckable(True)
        identifiers.setChecked(not table.isColumnHidden(0))
        identifiers.toggled.connect(lambda visible: table.setColumnHidden(0, not visible))
        timing = menu.addAction("Show timing")
        timing.setCheckable(True)
        timing.setChecked(not table.isColumnHidden(1))
        def toggle_timing(visible):
            table.setColumnHidden(1, not visible)
        timing.toggled.connect(toggle_timing)
        menu.exec(header.mapToGlobal(point))
    header.customContextMenuRequested.connect(header_menu)
    editor_layout.addWidget(table, 1)
    translation = _row(9)
    page.btn_translate = _button("១- បកប្រែក្នុងកម្មវិធី", page.on_translate_all, "translateLocal", 30)
    page.btn_translate_gemini = _button("២- បកប្រែជាមួយ Gemini 🪄", page.on_translate_with_gemini, "translateGemini", 30)
    translation.addWidget(page.btn_translate, 1)
    translation.addWidget(page.btn_translate_gemini, 1)
    editor_layout.addLayout(translation)
    page.gemini_status_label = QLabel()
    page.gemini_status_label.setWordWrap(True)
    page.gemini_status_label.linkActivated.connect(page._on_gemini_link)
    page.gemini_status_label.hide()
    editor_layout.addWidget(page.gemini_status_label)
    splitter.addWidget(editor)
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 2)
    splitter.setSizes([390, 710])
    page.timeline = StudioTimeline(page)
    main.addWidget(page.timeline)

    rail = QWidget()
    rail.setObjectName("studioSettingsRail")
    rail.setFixedWidth(228)
    rail_layout = QVBoxLayout(rail)
    rail_layout.setContentsMargins(0, 4, 0, 0)
    rail_layout.setSpacing(13)
    root.addWidget(rail)
    voice, voice_layout = _panel("studioVoicePanel", "🎙 Voice & STT Settings", 7)
    voice_layout.setContentsMargins(10, 8, 10, 10)
    voice.setFixedHeight(202)
    page.model_combo = QComboBox()
    page.model_combo.addItems(MODEL_SIZES)
    page.voice_combo = QComboBox()
    page.voice_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    page.voice_combo.setMinimumContentsLength(10)
    page.voice_combo.addItems(list(available_voices()))
    page.voice_combo.setMaxVisibleItems(8)
    for text, combo in (("STT Model:", page.model_combo), ("AI Voice:", page.voice_combo)):
        row = _row(6)
        label = QLabel(text)
        label.setFixedWidth(64)
        combo.setFixedHeight(26)
        row.addWidget(label)
        row.addWidget(combo, 1)
        voice_layout.addLayout(row)
    tuning = _row(4)
    page.speed_spin = QDoubleSpinBox()
    page.speed_spin.setRange(.5, 2)
    page.speed_spin.setSingleStep(.1)
    page.speed_spin.setValue(.95)
    page.pitch_spin = QDoubleSpinBox()
    page.pitch_spin.setRange(-12, 12)
    for text, spin, width in (("Speed:", page.speed_spin, 40), ("Pitch (st):", page.pitch_spin, 59)):
        label = QLabel(text)
        label.setFixedWidth(width)
        if text == "Pitch (st):":
            label.setContentsMargins(2, 0, 0, 0)
        tuning.addWidget(label)
        spin.setFixedSize(43, 26)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        tuning.addWidget(spin)
    voice_layout.addLayout(tuning)
    page.chk_auto_detect_speaker = QCheckBox("Auto Detect Speaker")
    page.chk_auto_detect_speaker.setToolTip(
        "Analyze original audio locally and assign a consistent voice to each speaker group.\n"
        "Requires video/audio and subtitle timings. Short or overlapping speech may be grouped incorrectly.\n"
        "This groups voices; it does not identify people or clone their voices."
    )
    page.chk_burn_subtitles = QCheckBox("Burn Subtitles into Video")
    page.chk_burn_subtitles.setChecked(True)
    page.chk_burn_subtitles.setToolTip(
        "បង្ហាញ Subtitle ខ្មែរមួយឃ្លាៗតាមពេលនិយាយ លើតំបន់ Blur។\n"
        "Enabled: burn the same outlined captions into Preview Dubbed and Export Video.\n"
        "Disabled: keep a selectable subtitle track instead."
    )
    voice_layout.addWidget(page.chk_auto_detect_speaker)
    voice_layout.addWidget(page.chk_burn_subtitles)
    rail_layout.addWidget(voice)

    background, background_layout = _panel("studioBackgroundPanel", "🔊 Background Audio (AI)", 3)
    background_layout.setContentsMargins(11, 6, 11, 10)
    background.setFixedHeight(144)
    page.chk_preserve_background = QCheckBox("Keep Background Music Sounds (AI)")
    page.chk_preserve_background.setChecked(True)
    page.chk_preserve_background.setToolTip("Use AI to reduce the original dialogue while keeping music and sound effects.")
    background_layout.addWidget(page.chk_preserve_background)
    page.chk_preserve_original_gaps = QCheckBox("Keep Fight / Reaction Sounds")
    page.chk_preserve_original_gaps.setChecked(True)
    page.chk_preserve_original_gaps.setToolTip(
        "រក្សាសំឡេងប្រយុទ្ធ ស្រែក សើច យំ នៅចន្លោះការសន្ទនា។\n"
        "Keep original audio outside dialogue timestamps. During dialogue, use AI background.\n"
        "For a specific row, tick its Source checkbox to skip translation and AI voice."
    )
    background_layout.addWidget(page.chk_preserve_original_gaps)
    volume_row = _row()
    volume_row.addWidget(QLabel("Background Volume:"), 1)
    page.background_volume_spin = QDoubleSpinBox()
    page.background_volume_spin.setRange(0, 100)
    page.background_volume_spin.setDecimals(0)
    page.background_volume_spin.setSingleStep(5)
    page.background_volume_spin.setSuffix("%")
    page.background_volume_spin.setValue(50)
    page.background_volume_spin.setFixedSize(78, 26)
    page.background_volume_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    volume_row.addWidget(page.background_volume_spin)
    background_layout.addLayout(volume_row)
    note = QLabel("Source checkbox: keep original sound.")
    note.setProperty("studioNote", True)
    background_layout.addWidget(note)
    rail_layout.addWidget(background)

    masking, mask_layout = _panel("studioMaskPanel", "🖼 Masking & Video Size", 6)
    mask_layout.setContentsMargins(11, 7, 11, 17)
    masking.setMinimumHeight(330)
    page.chk_video_masks = QCheckBox("បាំង Subtitle / Logo (Blur)")
    mask_layout.addWidget(page.chk_video_masks)
    page.mask_summary = QLabel("No regions configured")
    page.mask_summary.setObjectName("maskSummary")
    page.mask_summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
    mask_layout.addWidget(page.mask_summary)
    page.btn_video_masks = _button("កំណត់តំបន់បាំង / Edit Masks", page.on_edit_video_masks, "editMasksButton", 29)
    page.btn_export_masked = _button("Export Masked Video", page.on_export_masked_video, height=29)
    mask_layout.addWidget(page.btn_video_masks)
    mask_layout.addWidget(page.btn_export_masked)
    page.btn_export_masked_copy = page.btn_export_masked
    mask_layout.addSpacing(8)
    size_label_row = _row()
    size_label_row.addWidget(QLabel("Video Size / សមាមាត្រ:"))
    size_label_row.addStretch()
    line = QFrame()
    line.setFixedSize(55, 1)
    line.setProperty("studioSeparator", True)
    size_label_row.addWidget(line)
    mask_layout.addLayout(size_label_row)
    size_row = _row(7)
    page.video_format_picker = VideoFormatPicker(page)
    page.video_format_picker.setObjectName("videoFormatPicker")
    page.video_format_picker.setMinimumWidth(0)
    page.video_format_picker.setFixedSize(81, 26)
    page.video_fit_combo = QComboBox()
    page.video_fit_combo.addItem("Fit · Black bars", "fit")
    page.video_fit_combo.addItem("Fill · Center crop", "fill")
    page.video_fit_combo.setFixedHeight(26)
    page.video_fit_combo.setEnabled(False)
    size_row.addWidget(page.video_format_picker)
    size_row.addWidget(page.video_fit_combo, 1)
    mask_layout.addLayout(size_row)
    page.video_format_summary = QLabel("Original video size")
    page.video_format_summary.setProperty("studioNote", True)
    page.video_format_summary.hide()
    mask_layout.addStretch()
    size_actions = QVBoxLayout()
    size_actions.setSpacing(6)
    page.btn_preview_format = _button("Preview Size", page.on_preview_video_format, "previewSizeButton", 27)
    page.btn_export_format = _button("Export Resized Video", page.on_export_video_format, "exportResizedButton", 27)
    size_actions.addWidget(page.btn_preview_format)
    size_actions.addWidget(page.btn_export_format)
    mask_layout.addLayout(size_actions)
    rail_layout.addWidget(masking, 1)
    for panel, color in ((voice, "#58d6fd"), (background, "#63e9c9"), (masking, "#f3c773")):
        glow = QGraphicsDropShadowEffect(panel)
        glow.setOffset(0, 0)
        glow.setBlurRadius(12)
        tint = QColor(color)
        tint.setAlpha(110)
        glow.setColor(tint)
        panel.setGraphicsEffect(glow)
    for button in (page.btn_preview_dub, page.btn_play):
        glow = QGraphicsDropShadowEffect(button)
        glow.setOffset(0, 0)
        glow.setBlurRadius(12)
        glow.setColor(QColor(39, 238, 199, 120))
        button.setGraphicsEffect(glow)
    page.video_format_picker.formatChanged.connect(page._on_video_format_changed)
    page.video_fit_combo.currentIndexChanged.connect(page._on_video_format_changed)

    # Keep transport/time APIs used by playback and keyboard actions available.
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
    help_action = QAction("Gemini help", page)
    help_action.triggered.connect(page._show_gemini_browser_setup)
    page.btn_translate_gemini.addAction(help_action)
    page.btn_translate_gemini.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
