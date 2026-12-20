"""The Promo inspector and its independently animated preview layer."""
from PyQt6.QtCore import Qt, QSize, QTimer, QElapsedTimer, QRectF, QPointF, pyqtSignal
from PyQt6.QtGui import QPixmap, QPainter, QColor, QPen, QFont, QImage, QLinearGradient
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
                            QLineEdit, QComboBox, QSlider, QCheckBox, QButtonGroup, QDoubleSpinBox, QWidget,
                            QColorDialog)
from modules.motion_banner import (MotionBannerConfig, TEMPLATES, ANIMATIONS, POSITIONS, PALETTES,
                                   render_banner_frame, banner_geometry, draw_product)
from modules.overlay_effects import parse_timecode_seconds, format_timecode_hms
from ui.studio_timeline import timeline_icon


class TemplateButton(QPushButton):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name = name
        self.setObjectName("bannerTemplate")
        self.setCheckable(True)
        self.setMinimumSize(92, 82)
        self.setAccessibleName(name + " banner template")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview = QImage(300, 180, QImage.Format.Format_ARGB32_Premultiplied)
        self.preview.fill(QColor(PALETTES[name][1]))
        painter = QPainter(self.preview)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gradient = QLinearGradient(0, 0, 300, 180)
        gradient.setColorAt(0, QColor(PALETTES[name][0])); gradient.setColorAt(1, QColor(PALETTES[name][1]))
        painter.fillRect(self.preview.rect(), gradient)
        painter.setPen(QPen(QColor(PALETTES[name][3]), 3))
        painter.drawRoundedRect(QRectF(6, 9, 288, 163), 14, 14)
        draw_product(painter, QRectF(12, 14, 105, 151))
        painter.setPen(QColor(PALETTES[name][2]))
        font = QFont("Segoe UI"); font.setPixelSize(30); font.setBold(True); painter.setFont(font)
        painter.drawText(QRectF(125, 44, 168, 44), Qt.AlignmentFlag.AlignCenter, "CLO-E")
        font.setPixelSize(16); font.setBold(False); painter.setFont(font)
        painter.drawText(QRectF(122, 84, 170, 30), Qt.AlignmentFlag.AlignCenter, "Coffee & Matcha")
        painter.setPen(QColor(PALETTES[name][3])); painter.drawLine(141, 128, 268, 128)
        painter.end()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#111a1f")); p.setPen(QPen(QColor("#aa39ff" if self.isChecked() else "#34414a"), 2 if self.isChecked() else 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 7, 7)
        top = QRectF(5, 5, self.width() - 10, self.height() - 26)
        p.fillRect(top, QColor(PALETTES[self.name][1]))
        p.drawImage(top.adjusted(2, 3, -2, -2), self.preview)
        p.setPen(QColor("#f1eff8")); f = QFont("Segoe UI"); f.setPixelSize(11); p.setFont(f)
        p.drawText(QRectF(1, self.height() - 22, self.width() - 2, 20), Qt.AlignmentFlag.AlignCenter, self.name)
        if self.isChecked():
            p.setBrush(QColor("#7935ff")); p.setPen(QColor("#caa4ff")); p.drawEllipse(QRectF(self.width() - 23, 7, 16, 16))
            p.setPen(Qt.GlobalColor.white); p.drawText(QRectF(self.width() - 23, 6, 16, 16), Qt.AlignmentFlag.AlignCenter, "✓")


class BannerSwitch(QCheckBox):
    def sizeHint(self):
        return QSize(180, 22)

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.rect().adjusted(0, 0, -40, 0), Qt.AlignmentFlag.AlignVCenter, self.text())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#00cfbf" if self.isChecked() else "#414758"))
        y = self.height() / 2
        painter.drawRoundedRect(QRectF(self.width() - 34, y - 8, 32, 16), 8, 8)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(self.width() - (17 if self.isChecked() else 32), y - 6, 12, 12))


class BannerStudioPanel(QFrame):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.image_paths = ()
        self.logo_path = ""
        self.banner_image_path = ""
        self.banner_video_path = ""
        self.bg_color = ""
        self.custom_position = (None, None, 0.)
        self.setObjectName("bannerStudioPanel")
        layout = QVBoxLayout(self); layout.setContentsMargins(4, 0, 4, 4); layout.setSpacing(6)
        head = QHBoxLayout(); head.setSpacing(5)
        mark = QLabel(); mark.setPixmap(timeline_icon("motion", "#d361f5").pixmap(20, 20)); head.addWidget(mark)
        title = QLabel("Motion Banner Studio"); title.setObjectName("bannerHeading"); head.addWidget(title, 1)
        self.enabled = QCheckBox("Enabled"); self.enabled.setProperty("switchRight", True)
        self.enabled.setLayoutDirection(Qt.LayoutDirection.RightToLeft); self.enabled.setObjectName("bannerEnabled"); head.addWidget(self.enabled)
        layout.addLayout(head)
        layout.addWidget(QLabel("Visual Templates (Motion Banners)"))
        grid = QGridLayout(); grid.setSpacing(6)
        self.templates = QButtonGroup(self)
        for index, name in enumerate(TEMPLATES):
            button = TemplateButton(name); self.templates.addButton(button, index)
            grid.addWidget(button, index // 3, index % 3)
        self.templates.button(0).setChecked(True)
        layout.addLayout(grid)
        rule = QFrame(); rule.setFrameShape(QFrame.Shape.HLine); rule.setObjectName("bannerRule"); layout.addWidget(rule)
        upload_row = QHBoxLayout()
        self.thumbnail = QLabel("+\nProduct"); self.thumbnail.setObjectName("bannerThumbnail"); self.thumbnail.setFixedSize(64, 55); self.thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        upload_row.addWidget(self.thumbnail)
        upload = self.replace_image_button = QPushButton("Replace Image"); upload.setIcon(timeline_icon("upload", "#eeeeff")); upload.clicked.connect(page.on_upload_banner_images)
        upload.setObjectName("replaceBannerImageButton")
        upload_row.addWidget(upload)
        self.upload_banner_button = QPushButton("Upload Banner")
        self.upload_banner_button.setObjectName("uploadBannerButton")
        self.upload_banner_button.setToolTip("Choose a finished banner image or video (PNG, JPG, WebP, BMP, MP4, MOV, MKV, AVI, WebM).")
        self.upload_banner_button.setIcon(timeline_icon("upload", "#eeeeff"))
        self.upload_banner_button.clicked.connect(page.on_upload_finished_banner)
        upload_row.addWidget(self.upload_banner_button)
        upload_row.setSpacing(5)
        upload_row.addStretch()
        info = QLabel("ⓘ"); info.setToolTip("Upload a product photo, finished banner image, or animated banner video (auto removes solid blue/green/colored background)."); upload_row.addWidget(info)
        layout.addLayout(upload_row)

        # Background removal controls (shown for uploaded banner images/videos)
        self.bg_section = QWidget()
        self.bg_section.setObjectName("bannerBgSection")
        bg_layout = QVBoxLayout(self.bg_section)
        bg_layout.setContentsMargins(0, 0, 0, 0)
        bg_layout.setSpacing(4)
        bg_top = QHBoxLayout(); bg_top.setSpacing(6)
        self.bg_remove = BannerSwitch("Remove BG")
        self.bg_remove.setObjectName("bannerBgRemove")
        self.bg_remove.setToolTip("Cut out a solid background color (blue/green/black/white/custom) cleanly in preview and export.")
        bg_top.addWidget(self.bg_remove, 1)
        self.bg_color_button = QPushButton("")
        self.bg_color_button.setObjectName("bannerBgColorBtn")
        self.bg_color_button.setFixedSize(26, 22)
        self.bg_color_button.setToolTip("Pick background color to remove")
        self.bg_color_button.clicked.connect(self._pick_bg_color)
        bg_top.addWidget(self.bg_color_button)
        self.bg_auto_button = QPushButton("Auto")
        self.bg_auto_button.setObjectName("bannerBgAutoBtn")
        self.bg_auto_button.setFixedHeight(22)
        self.bg_auto_button.setToolTip("Auto-detect dominant background color from edges")
        self.bg_auto_button.clicked.connect(self._auto_detect_bg_color)
        bg_top.addWidget(self.bg_auto_button)
        bg_layout.addLayout(bg_top)

        self.bg_tuning = QWidget()
        tune_layout = QGridLayout(self.bg_tuning)
        tune_layout.setContentsMargins(0, 0, 0, 0)
        tune_layout.setHorizontalSpacing(6); tune_layout.setVerticalSpacing(3)
        self.bg_similarity = QSlider(Qt.Orientation.Horizontal)
        self.bg_similarity.setRange(5, 60); self.bg_similarity.setValue(24)
        self.bg_similarity.setAccessibleName("Background removal strength")
        self.bg_similarity_badge = QLabel("24%"); self.bg_similarity_badge.setObjectName("bannerValue"); self.bg_similarity_badge.setFixedWidth(40); self.bg_similarity_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tune_layout.addWidget(QLabel("Key"), 0, 0)
        tune_layout.addWidget(self.bg_similarity, 0, 1)
        tune_layout.addWidget(self.bg_similarity_badge, 0, 2)
        self.bg_smoothness = QSlider(Qt.Orientation.Horizontal)
        self.bg_smoothness.setRange(1, 35); self.bg_smoothness.setValue(12)
        self.bg_smoothness.setAccessibleName("Background edge smoothness")
        self.bg_smoothness_badge = QLabel("12%"); self.bg_smoothness_badge.setObjectName("bannerValue"); self.bg_smoothness_badge.setFixedWidth(40); self.bg_smoothness_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tune_layout.addWidget(QLabel("Edge"), 1, 0)
        tune_layout.addWidget(self.bg_smoothness, 1, 1)
        tune_layout.addWidget(self.bg_smoothness_badge, 1, 2)
        self.bg_despill = QCheckBox("Clean edges (remove color fringe)")
        self.bg_despill.setChecked(True)
        tune_layout.addWidget(self.bg_despill, 2, 0, 1, 3)
        bg_layout.addWidget(self.bg_tuning)
        self.bg_tuning.hide()
        self.bg_section.hide()
        layout.addWidget(self.bg_section)
        self._refresh_bg_color_swatch()

        def row(label, widget):
            line = QHBoxLayout(); line.setSpacing(8)
            caption = QLabel(label); caption.setFixedWidth(70); line.addWidget(caption); line.addWidget(widget, 1); layout.addLayout(line)
        self.title = QLineEdit("Product name"); self.title.setAccessibleName("Banner product title"); row("Title", self.title)
        self.phone = QLineEdit(); self.phone.setPlaceholderText("Phone number"); self.phone.setAccessibleName("Banner phone"); row("Phone", self.phone)
        self.animation = QComboBox(); self.animation.addItems(ANIMATIONS); row("Animation", self.animation)
        self.animation.setItemData(2, "Stylized rotation of a flat product image; true 3D needs a 3D model.", Qt.ItemDataRole.ToolTipRole)
        self.speed = QSlider(Qt.Orientation.Horizontal); self.speed.setRange(25, 300); self.speed.setValue(100); self.speed.setAccessibleName("Banner animation speed")
        self.speed_badge = QLabel("1.0×"); self.speed_badge.setObjectName("bannerValue"); self.speed_badge.setFixedWidth(48); self.speed_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        speed = QWidget(); speed_l = QHBoxLayout(speed); speed_l.setContentsMargins(0, 0, 0, 0); speed_l.addWidget(self.speed, 1); speed_l.addWidget(self.speed_badge); row("Speed", speed)
        self.position = QComboBox(); self.position.addItems(POSITIONS); row("Position", self.position)
        self.size = QSlider(Qt.Orientation.Horizontal); self.size.setRange(25, 100); self.size.setValue(85); self.size.setAccessibleName("Banner width percentage")
        self.size_badge = QLabel("85%"); self.size_badge.setObjectName("bannerValue"); self.size_badge.setFixedWidth(48); self.size_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size = QWidget(); size_l = QHBoxLayout(size); size_l.setContentsMargins(0, 0, 0, 0); size_l.addWidget(self.size, 1); size_l.addWidget(self.size_badge); row("Size", size)
        times = QHBoxLayout(); times.setSpacing(6)
        self.start = QLineEdit("00:00:00"); self.start.setAccessibleName("Motion banner start time")
        self.end = QLineEdit("00:00:20"); self.end.setAccessibleName("Motion banner end time")
        for label, field in (("Start", self.start), ("End", self.end)):
            times.addWidget(QLabel(label)); field.setMinimumWidth(60); times.addWidget(field, 1)
        layout.addLayout(times)
        self.avoid = BannerSwitch("Avoid subtitles  ⓘ"); self.avoid.setChecked(True)
        self.avoid.setToolTip("Keep Khmer subtitles above the bottom banner in preview and export."); layout.addWidget(self.avoid)
        self.more = QPushButton("Page, logo & repeat  ›"); self.more.setObjectName("bannerMore"); self.more.setCheckable(True); layout.addWidget(self.more)
        self.details = QWidget(); details = QGridLayout(self.details); details.setContentsMargins(0, 0, 0, 0); details.setSpacing(5)
        self.social = QLineEdit(); self.social.setPlaceholderText("Facebook Page"); details.addWidget(self.social, 0, 0, 1, 2)
        self.benefits = QLineEdit(); self.benefits.setPlaceholderText("Product benefits / Khmer text"); details.addWidget(self.benefits, 1, 0, 1, 2)
        logo = self.banner_logo_button = QPushButton("Banner logo…"); logo.clicked.connect(page.on_upload_banner_logo); details.addWidget(logo, 2, 0)
        self.repeat = QDoubleSpinBox(); self.repeat.setRange(0, 1440); self.repeat.setSuffix(" min"); self.repeat.setSpecialValueText("No repeat"); self.repeat.setAccessibleName("Repeat banner every minutes"); details.addWidget(self.repeat, 2, 1)
        layout.addWidget(self.details); self.details.hide(); self.more.toggled.connect(self.details.setVisible)
        self.preview = QPushButton("Preview Banner"); self.preview.setObjectName("previewBannerBtn"); self.preview.setIcon(timeline_icon("play", "#ffffff")); self.preview.setCheckable(True); self.preview.setFixedHeight(36); self.preview.clicked.connect(page.on_preview_banner)
        layout.addWidget(self.preview); layout.addStretch()
        self.templates.buttonClicked.connect(self.use_template)
        for field in (self.title, self.phone, self.social, self.benefits):
            field.textChanged.connect(self.changed)
        for field in (self.start, self.end):
            field.editingFinished.connect(self.changed)
        for combo in (self.animation, self.position):
            combo.currentIndexChanged.connect(self.changed)
        for slider in (self.speed, self.size):
            slider.valueChanged.connect(self.changed)
        self.repeat.valueChanged.connect(self.changed)
        self.enabled.toggled.connect(self.changed); self.avoid.toggled.connect(self.changed)
        self.bg_remove.toggled.connect(self._on_bg_remove_toggled)
        self.bg_similarity.valueChanged.connect(self.changed)
        self.bg_smoothness.valueChanged.connect(self.changed)
        self.bg_despill.toggled.connect(self.changed)

    def config(self):
        return MotionBannerConfig(enabled=self.enabled.isChecked(), template=TEMPLATES[max(0, self.templates.checkedId())],
            image_paths=self.image_paths, title=self.title.text(), phone=self.phone.text(), page=self.social.text(),
            benefits=self.benefits.text(), logo_path=self.logo_path, animation=self.animation.currentText(),
            speed=self.speed.value() / 100, position=self.position.currentText(), width_pct=self.size.value(),
            start=parse_timecode_seconds(self.start.text()), end=parse_timecode_seconds(self.end.text(), 20),
            repeat_seconds=self.repeat.value() * 60, avoid_subtitles=self.avoid.isChecked(),
            x_ratio=self.custom_position[0], y_ratio=self.custom_position[1], canvas_ratio=self.custom_position[2],
            banner_image_path=self.banner_image_path, banner_video_path=self.banner_video_path,
            bg_remove=self.bg_remove.isChecked(), bg_color=self.bg_color,
            bg_similarity=self.bg_similarity.value() / 100, bg_smoothness=self.bg_smoothness.value() / 100,
            bg_despill=self.bg_despill.isChecked()).validated()

    def _refresh_bg_color_swatch(self):
        hex_color = self.bg_color if (self.bg_color and QColor(self.bg_color).isValid()) else "#0e36d6"
        self.bg_color_button.setStyleSheet(
            f"QPushButton#bannerBgColorBtn {{ background-color: {hex_color}; border: 1px solid #cbd5e1; border-radius: 4px; }}"
        )
        self.bg_color_button.setToolTip(f"Background color: {hex_color} (click to change)")

    def _pick_bg_color(self):
        initial = QColor(self.bg_color) if (self.bg_color and QColor(self.bg_color).isValid()) else QColor("#0e36d6")
        chosen = QColorDialog.getColor(initial, self, "Select background color to remove")
        if chosen.isValid():
            self.bg_color = chosen.name()
            self._refresh_bg_color_swatch()
            if not self.bg_remove.isChecked():
                self.bg_remove.setChecked(True)
            else:
                self.changed()

    def _auto_detect_bg_color(self):
        from modules.motion_banner import detect_background_color, load_banner_video_frame, load_image
        sample = load_banner_video_frame(self.banner_video_path, 0.0) if self.banner_video_path else load_image(self.banner_image_path)
        if sample.isNull():
            return
        color_hex, _ = detect_background_color(sample)
        if color_hex:
            self.bg_color = color_hex
            self._refresh_bg_color_swatch()
            self.bg_remove.setChecked(True)
            self.changed()

    def _on_bg_remove_toggled(self, checked):
        self.bg_tuning.setVisible(bool(checked))
        self.changed()

    def _set_template_fields_enabled(self, enabled, tip=""):
        for field in (self.title, self.phone, self.social, self.benefits, self.banner_logo_button):
            field.setEnabled(enabled)
            field.setToolTip(tip)

    def set_finished_banner(self, path, bg_color="", auto_remove=False):
        self.banner_image_path = path
        self.banner_video_path = ""
        self.bg_color = bg_color or ("" if not path else self.bg_color)
        self.bg_remove.blockSignals(True)
        self.bg_remove.setChecked(bool(path and auto_remove))
        self.bg_remove.blockSignals(False)
        self.bg_section.setVisible(bool(path))
        self.bg_tuning.setVisible(bool(path and auto_remove))
        self._refresh_bg_color_swatch()
        if not path:
            product = QPixmap(self.image_paths[0]) if self.image_paths else QPixmap()
            self.thumbnail.clear()
            if product.isNull():
                self.thumbnail.setText("+\nProduct")
            else:
                self.thumbnail.setPixmap(product.scaled(self.thumbnail.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            self.thumbnail.setToolTip("")
        tip = "Text and logo are part of the uploaded banner. Choose a template to edit these fields." if path else ""
        self._set_template_fields_enabled(not bool(path), tip)
        self.upload_banner_button.setToolTip(path or "Choose a finished banner image or video (PNG, JPG, WebP, BMP, MP4, MOV, MKV, AVI, WebM).")

    def set_finished_banner_video(self, path, bg_color="", auto_remove=False):
        self.banner_image_path = ""
        self.banner_video_path = path
        self.bg_color = bg_color
        self.bg_remove.blockSignals(True)
        self.bg_remove.setChecked(bool(path and auto_remove))
        self.bg_remove.blockSignals(False)
        self.bg_section.setVisible(bool(path))
        self.bg_tuning.setVisible(bool(path and auto_remove))
        self._refresh_bg_color_swatch()
        tip = "This content comes from the uploaded banner video. Choose a template to edit these fields." if path else ""
        self._set_template_fields_enabled(not bool(path), tip)
        self.upload_banner_button.setToolTip(path or "Choose a finished banner image or video (PNG, JPG, WebP, BMP, MP4, MOV, MKV, AVI, WebM).")

    def use_template(self, *_):
        self.set_finished_banner("")
        self.changed()

    def changed(self, *_):
        self.speed_badge.setText(f"{self.speed.value() / 100:.1f}×"); self.size_badge.setText(f"{self.size.value()}%")
        self.bg_similarity_badge.setText(f"{self.bg_similarity.value()}%")
        self.bg_smoothness_badge.setText(f"{self.bg_smoothness.value()}%")
        self.page._on_banner_changed()

    def update_window(self, start, end):
        self.start.setText(format_timecode_hms(start)); self.end.setText(format_timecode_hms(max(start + .5, end)))
        self.changed()


class BannerOverlay(QWidget):
    dragStarted = pyqtSignal()
    dragged = pyqtSignal(float, float, float)
    dragFinished = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Drag this banner anywhere on the preview. Ctrl+Z to undo.")
        self.drag_origin = None
        self.suppress_paint = False
        self.config = MotionBannerConfig(); self.image = QPixmap(); self.frame = QRectF(); self.position_sec = 0.
        self.force_preview = False
        self.elapsed = QElapsedTimer()
        self.timer = QTimer(self); self.timer.setInterval(33); self.timer.timeout.connect(self.tick)
        self.hide()

    def set_state(self, config, time, force=False):
        restart = force and not self.force_preview
        self.config, self.position_sec, self.force_preview = config, time, force
        if restart:
            self.elapsed.start()
        if force and config.enabled:
            self.timer.start()
        else:
            self.timer.stop()

    def place(self, frame):
        self.frame = frame
        self.tick()

    def tick(self):
        cfg = self.config
        local = (self.elapsed.elapsed() / 1000 % (cfg.end - cfg.start)) if self.force_preview and self.elapsed.isValid() else cfg.local_time(self.position_sec)
        if self.drag_origin is not None:
            local = min(2., (cfg.end - cfg.start) / 2)
        if not cfg.enabled or local is None or self.frame.isEmpty():
            self.hide(); return
        rect = banner_geometry(cfg, self.frame.width(), self.frame.height()).translated(self.frame.topLeft())
        self.setGeometry(rect.toRect())
        self.image = QPixmap.fromImage(render_banner_frame(cfg, round(self.frame.width()), round(self.frame.height()), local))
        self.show(); self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        if not self.suppress_paint:
            p.drawPixmap(0, 0, self.image)
        if self.drag_origin is not None:
            p.setPen(QPen(QColor("#be79ff"), 2, Qt.PenStyle.DashLine))
            p.drawRect(self.rect().adjusted(1, 1, -2, -2))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = (event.globalPosition(), QPointF(self.pos()))
            self.dragStarted.emit()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            point, origin = self.drag_origin
            # Use global pointer coordinates because the widget moves while dragging.
            canvas = QRectF(self.parentWidget().video.geometry())
            size = banner_geometry(self.config, canvas.width(), canvas.height()).size()
            target = origin + event.globalPosition() - point
            x = (target.x() - canvas.left()) / max(1, canvas.width() - size.width())
            y = (target.y() - canvas.top()) / max(1, canvas.height() - size.height())
            self.dragged.emit(max(0., min(1., x)), max(0., min(1., y)), canvas.width() / max(1, canvas.height()))
            event.accept()

    def mouseReleaseEvent(self, event):
        if self.drag_origin is not None and event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.dragFinished.emit()
            self.update()
            event.accept()
