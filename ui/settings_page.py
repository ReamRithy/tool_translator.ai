

import os
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton, QFrame,
    QMessageBox, QLineEdit, QScrollArea
)

from modules.database_manager import db
from modules.speech_to_text import MODEL_SIZES, SOURCE_LANGUAGES, normalize_model_size, normalize_stt_device
from modules.text_to_speech import VOICE_PRESETS
from modules.translator import GEMINI_MODEL, _HAS_GEMINI, _HAS_OFFLINE_TRANSLATE


class SettingsPage(QWidget):
    themeChanged = pyqtSignal(str)   # "dark" | "light"

    def __init__(self, parent=None):
        super().__init__(parent)
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer_layout.addWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("Settings")
        title.setProperty("class", "pageTitle")
        subtitle = QLabel("Customize appearance and default engines")
        subtitle.setProperty("class", "pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # ---- Appearance ----
        appearance_card = self._card("Appearance")
        row = QHBoxLayout()
        row.addWidget(QLabel("Theme:"))
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Dark Mode", "Light Mode"])
        self.theme_combo.currentTextChanged.connect(self._on_theme_changed)
        row.addWidget(self.theme_combo)
        row.addStretch()
        appearance_card.layout().addLayout(row)
        layout.addWidget(appearance_card)

        # ---- Gemini API Key (Translation) ----
        gemini_card = self._card(f"🤖 Gemini Flash — Chinese → Khmer ({GEMINI_MODEL})")
        gemini_card.layout().addWidget(QLabel(
            "បញ្ចូល Gemini API Key ដើម្បីប្រើ AI បកប្រែខ្មែរដែលមានភាពត្រឹមត្រូវខ្ពស់។\n"
            "ទទួល API Key: https://aistudio.google.com/app/apikey\n"
            "ប្រសិនគ្មាន Key នឹងប្រើការបកប្រែ Offline ដោយស្វ័យប្រវត្តិ។"
        ))
        fallback_note = QLabel(
            "Without a Gemini key, NLLB translates locally on your computer. "
            "First use downloads a ~630 MB model; later translations work offline. "
            "The local model is for personal/non-commercial use (CC BY-NC 4.0). "
            "Google Translate is used only if the other engines cannot translate."
        )
        fallback_note.setWordWrap(True)
        gemini_card.layout().addWidget(fallback_note)
        gemini_row = QHBoxLayout()
        gemini_row.addWidget(QLabel("API Key:"))
        self.gemini_api_input = QLineEdit()
        self.gemini_api_input.setPlaceholderText("AIzaSy-xxxxxxxxxxxxxxxxxxxxxxxx")
        self.gemini_api_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_api_input.setText(db.get_setting("gemini_api_key", ""))
        gemini_row.addWidget(self.gemini_api_input)

        btn_show_gemini = QPushButton("👁 Show")
        btn_show_gemini.setProperty("class", "secondaryBtn")
        btn_show_gemini.setFixedWidth(80)
        btn_show_gemini.setCheckable(True)
        btn_show_gemini.toggled.connect(
            lambda checked: self.gemini_api_input.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        gemini_row.addWidget(btn_show_gemini)

        btn_save_gemini = QPushButton("💾 Save Key")
        btn_save_gemini.clicked.connect(self._save_gemini_key)
        gemini_row.addWidget(btn_save_gemini)
        gemini_card.layout().addLayout(gemini_row)

        self.gemini_status_label = QLabel("")
        self.gemini_status_label.setProperty("class", "pageSubtitle")
        gemini_card.layout().addWidget(self.gemini_status_label)
        layout.addWidget(gemini_card)

        # Show current status on load
        if db.get_setting("gemini_api_key", "") and _HAS_GEMINI:
            self.gemini_status_label.setText("✅ Gemini Flash configured — fast Chinese → Khmer translation.")
            self.gemini_status_label.setStyleSheet("color:#7ee787;")
        elif db.get_setting("gemini_api_key", ""):
            self.gemini_status_label.setText("⚠️ Install google-genai and restart to enable Gemini Flash.")
            self.gemini_status_label.setStyleSheet("color:#f0ad4e;")
        elif _HAS_OFFLINE_TRANSLATE:
            self.gemini_status_label.setText("✅ No API key needed — offline NLLB for non-commercial use (model downloads once).")
            self.gemini_status_label.setStyleSheet("color:#7ee787;")
        else:
            self.gemini_status_label.setText("⚠️ Install requirements.txt and restart to enable offline translation, or save a Gemini key.")
            self.gemini_status_label.setStyleSheet("color:#f0ad4e;")

        # ---- Kiri TTS API Key ----
        kiri_card = self._card("🎙 Kiri TTS API Key  (api.kiritts.com)")
        kiri_card.layout().addWidget(QLabel(
            "បញ្ចូល API Key ពី kiritts.com ដើម្បីប្រើសំឡេង Khmer AI ពិតប្រាកដ (Kiri TTS 100%)។\n"
            "សំឡេង Microsoft Piseth និង Sreymom មិនត្រូវការ Kiri API Key ទេ។"
        ))
        api_row = QHBoxLayout()
        api_row.addWidget(QLabel("API Key:"))
        self.kiri_api_input = QLineEdit()
        self.kiri_api_input.setPlaceholderText("sk-xxxxxxxxxxxxxxxxxxxxxxxx")
        self.kiri_api_input.setEchoMode(QLineEdit.EchoMode.Password)
        # Load saved key
        saved_key = db.get_setting("kiri_api_key", "")
        self.kiri_api_input.setText(saved_key)
        api_row.addWidget(self.kiri_api_input)

        btn_show = QPushButton("👁 Show")
        btn_show.setProperty("class", "secondaryBtn")
        btn_show.setFixedWidth(80)
        btn_show.setCheckable(True)
        btn_show.toggled.connect(
            lambda checked: self.kiri_api_input.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        api_row.addWidget(btn_show)

        btn_save_key = QPushButton("💾 Save Key")
        btn_save_key.clicked.connect(self._save_kiri_key)
        api_row.addWidget(btn_save_key)
        kiri_card.layout().addLayout(api_row)

        self.kiri_status_label = QLabel("")
        self.kiri_status_label.setProperty("class", "pageSubtitle")
        self.kiri_status_label.setWordWrap(True)
        self.kiri_status_label.setText(
            "Kiri API key configured." if saved_key else "Save a Kiri API key to enable online voice cloning."
        )
        kiri_card.layout().addWidget(self.kiri_status_label)
        clone_note = QLabel(
            "Clone your own voice with Kiri: upload or record a clear 6–30 second sample, "
            "then select Use My Voice in Voice Generator. Your recording is uploaded to Kiri. "
            "API access and Kiri credits are required."
        )
        clone_note.setWordWrap(True)
        kiri_card.layout().addWidget(clone_note)
        btn_clone = QPushButton("Clone My Voice / Manage Profiles")
        btn_clone.clicked.connect(self._open_voice_profiles)
        kiri_card.layout().addWidget(btn_clone)
        layout.addWidget(kiri_card)

        # ---- Default engines ----
        engine_card = self._card("Default Engines")
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Default STT Model:"))
        self.stt_combo = QComboBox()
        self.stt_combo.addItems(MODEL_SIZES)
        self.stt_combo.setCurrentText(normalize_model_size(db.get_setting("stt_model", "")))
        self.stt_combo.setToolTip("medium: default. large-v3: larger model, more memory/time. tiny/base: faster, lower accuracy.")
        row2.addWidget(self.stt_combo)
        row2.addSpacing(20)
        row2.addWidget(QLabel("Default AI Voice:"))
        self.voice_combo = QComboBox()
        self.voice_combo.addItems(list(VOICE_PRESETS.keys()))
        self.voice_combo.setMaxVisibleItems(2)
        row2.addWidget(self.voice_combo)
        row2.addStretch()
        engine_card.layout().addLayout(row2)
        stt_row = QHBoxLayout()
        stt_row.addWidget(QLabel("Source audio language:"))
        self.stt_language_combo = QComboBox()
        for label, code in SOURCE_LANGUAGES.items():
            self.stt_language_combo.addItem(label, code)
        saved_language = db.get_setting("stt_language", "auto")
        self.stt_language_combo.setCurrentIndex(max(0, self.stt_language_combo.findData(
            None if saved_language == "auto" else saved_language)))
        stt_row.addWidget(self.stt_language_combo)
        stt_row.addStretch()
        engine_card.layout().addLayout(stt_row)
        stt_note = QLabel("For fast Chinese dialogue, choose Chinese and medium or large-v3. Models download on first use.")
        stt_note.setWordWrap(True)
        engine_card.layout().addWidget(stt_note)
        self.stt_combo.currentTextChanged.connect(self._save_transcription_defaults)
        self.stt_language_combo.currentIndexChanged.connect(self._save_transcription_defaults)
        device_row = QHBoxLayout()
        device_row.addWidget(QLabel("Speech recognition device:"))
        self.stt_device_combo = QComboBox()
        self.stt_device_combo.addItem("CPU (default)", "cpu")
        self.stt_device_combo.addItem("NVIDIA GPU (CUDA)", "cuda")
        self.stt_device_combo.setCurrentIndex(self.stt_device_combo.findData(
            normalize_stt_device(db.get_setting("stt_device", "cpu"))))
        self.stt_device_combo.setToolTip(
            "Applies to the next transcription. CUDA requires a compatible NVIDIA GPU and CUDA runtime."
        )
        self.stt_device_combo.currentIndexChanged.connect(
            lambda: db.save_setting("stt_device", self.stt_device_combo.currentData()))
        device_row.addWidget(self.stt_device_combo)
        device_row.addStretch()
        engine_card.layout().addLayout(device_row)
        generation_row = QHBoxLayout()
        generation_row.addWidget(QLabel("Generate Voice processing:"))
        self.generation_workers_combo = QComboBox()
        self.generation_workers_combo.addItem("Fast (up to 8 lines)", 8)
        self.generation_workers_combo.addItem("Fast (up to 6 lines)", 6)
        self.generation_workers_combo.addItem("Balanced (up to 4 lines)", 4)
        self.generation_workers_combo.addItem("Low load (up to 2 lines)", 2)
        saved_workers = db.get_setting("voice_generation_workers", "8")
        try:
            index = self.generation_workers_combo.findData(int(saved_workers))
        except (TypeError, ValueError):
            index = self.generation_workers_combo.findData(8)
        self.generation_workers_combo.setCurrentIndex(index if index >= 0 else self.generation_workers_combo.findData(8))
        self.generation_workers_combo.setToolTip(
            "Maximum parallel subtitle requests. Fast (8) is the default. "
            "Temporary online failures reduce the load automatically."
        )
        self.generation_workers_combo.currentIndexChanged.connect(self._save_generation_workers)
        generation_row.addWidget(self.generation_workers_combo)
        generation_row.addStretch()
        engine_card.layout().addLayout(generation_row)

        seed_row = QHBoxLayout()
        seed_row.addWidget(QLabel("Standard Seed-VC profiles:"))
        self.seed_speed_combo = QComboBox()
        for title, key in (("Fast — 8 steps", "fast"), ("Balanced — 15 steps", "balanced"),
                           ("Quality — 25 steps", "quality")):
            self.seed_speed_combo.addItem(title, key)
        saved_seed_mode = db.get_setting("seed_voice_mode", "fast")
        self.seed_speed_combo.setCurrentIndex(max(0, self.seed_speed_combo.findData(saved_seed_mode)))
        self.seed_speed_combo.setToolTip("Fast uses a shorter reference and fewer diffusion steps. Fine-tuned profiles always use Quality.")
        self.seed_speed_combo.currentIndexChanged.connect(
            lambda: db.save_setting("seed_voice_mode", self.seed_speed_combo.currentData()))
        seed_row.addWidget(self.seed_speed_combo)
        seed_row.addStretch()
        engine_card.layout().addLayout(seed_row)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Voice Generation Mode:"))
        self.voice_mode_combo = QComboBox()
        self.voice_mode_combo.addItem("Microsoft Neural / Internet", "online")
        saved_mode = db.get_setting("voice_generation_mode", "online") or "online"
        mode_index = self.voice_mode_combo.findData(saved_mode)
        self.voice_mode_combo.setCurrentIndex(mode_index if mode_index >= 0 else 0)
        self.voice_mode_combo.setToolTip(
            "Piseth and Sreymom use Microsoft Edge Neural speech. Internet is required."
        )
        self.voice_mode_combo.currentIndexChanged.connect(self._save_voice_mode)
        mode_row.addWidget(self.voice_mode_combo)
        mode_row.addStretch()
        engine_card.layout().addLayout(mode_row)
        layout.addWidget(engine_card)

        # ---- Data management ----
        data_card = self._card("Data Management")
        row3 = QHBoxLayout()
        btn_open_db = QPushButton("Open Database Folder")
        btn_open_db.setProperty("class", "secondaryBtn")
        btn_open_db.clicked.connect(self._open_database_folder)

        btn_open_exports = QPushButton("Open Exports Folder")
        btn_open_exports.setProperty("class", "secondaryBtn")
        btn_open_exports.clicked.connect(self._open_exports_folder)

        btn_clear_history = QPushButton("Clear All History")
        btn_clear_history.setProperty("class", "dangerBtn")
        btn_clear_history.clicked.connect(self._clear_history)

        row3.addWidget(btn_open_db)
        row3.addWidget(btn_open_exports)
        row3.addWidget(btn_clear_history)
        row3.addStretch()
        data_card.layout().addLayout(row3)
        layout.addWidget(data_card)

        # ---- About ----
        about_card = self._card("About")
        about_label = QLabel(
            "Khmer AI Voice Studio v1.0\n"
            "AI Translator & Voice Generator for Khmer\n"
            "Built with PyQt6, Faster-Whisper, Khmer VITS, Kiri TTS, Edge TTS, FFmpeg & SQLite.\n"
            "Khmer VITS: Lykheang Peng (MIT code); weights CC BY-SA 4.0.\n"
            "Training dataset: Khmer ASR Cultural Dataset by Digital Divide Data."
        )
        about_label.setProperty("class", "pageSubtitle")
        about_card.layout().addWidget(about_label)
        layout.addWidget(about_card)

        layout.addStretch()

    # ------------------------------------------------------------------ #
    def _save_transcription_defaults(self):
        model = self.stt_combo.currentText()
        language = self.stt_language_combo.currentData() or "auto"
        db.save_setting("stt_model", model)
        db.save_setting("stt_language", language)
        from PyQt6.QtWidgets import QApplication
        for widget in QApplication.instance().allWidgets():
            if hasattr(widget, "set_transcription_defaults"):
                widget.set_transcription_defaults(model, language)

    def showEvent(self, event):
        super().showEvent(event)
        # The editor menu also changes these defaults during the same session.
        self.stt_combo.blockSignals(True)
        self.stt_language_combo.blockSignals(True)
        self.stt_device_combo.blockSignals(True)
        self.stt_combo.setCurrentText(normalize_model_size(db.get_setting("stt_model", "")))
        language = db.get_setting("stt_language", "auto")
        self.stt_language_combo.setCurrentIndex(max(0, self.stt_language_combo.findData(
            None if language == "auto" else language)))
        self.stt_device_combo.setCurrentIndex(self.stt_device_combo.findData(
            normalize_stt_device(db.get_setting("stt_device", "cpu"))))
        self.stt_combo.blockSignals(False)
        self.stt_language_combo.blockSignals(False)
        self.stt_device_combo.blockSignals(False)

    def _save_generation_workers(self):
        db.save_setting("voice_generation_workers", str(self.generation_workers_combo.currentData()))

    def _save_voice_mode(self):
        mode = self.voice_mode_combo.currentData() or "online"
        db.save_setting("voice_generation_mode", mode)
        try:
            from PyQt6.QtWidgets import QApplication
            for widget in QApplication.instance().allWidgets():
                if hasattr(widget, "tts") and hasattr(widget.tts, "set_engine"):
                    widget.tts.set_engine(mode)
                if hasattr(widget, "tts_engine") and hasattr(widget.tts_engine, "set_engine"):
                    widget.tts_engine.set_engine(mode)
                if hasattr(widget, "refresh_api_key"):
                    widget.refresh_api_key()
        except Exception:
            pass

    def _save_gemini_key(self):
        key = self.gemini_api_input.text().strip()
        db.save_setting("gemini_api_key", key)

        # Push key to all live Translator instances
        try:
            from PyQt6.QtWidgets import QApplication
            for widget in QApplication.instance().allWidgets():
                if hasattr(widget, "translator") and hasattr(widget.translator, "set_gemini_key"):
                    widget.translator.set_gemini_key(key)
                if hasattr(widget, "refresh_gemini_key"):
                    widget.refresh_gemini_key()
        except Exception:
            pass

        if key and _HAS_GEMINI:
            self.gemini_status_label.setText("✅ Gemini Flash configured — fast Chinese → Khmer translation.")
            self.gemini_status_label.setStyleSheet("color:#7ee787;")
        elif key:
            self.gemini_status_label.setText("⚠️ Install google-genai and restart to enable Gemini Flash.")
            self.gemini_status_label.setStyleSheet("color:#f0ad4e;")
        elif _HAS_OFFLINE_TRANSLATE:
            self.gemini_status_label.setText("✅ No API key needed — offline NLLB for non-commercial use (model downloads once).")
            self.gemini_status_label.setStyleSheet("color:#7ee787;")
        else:
            self.gemini_status_label.setText("⚠️ Install requirements.txt and restart to enable offline translation, or save a Gemini key.")
            self.gemini_status_label.setStyleSheet("color:#f0ad4e;")

    # ------------------------------------------------------------------ #
    def _save_kiri_key(self):
        key = self.kiri_api_input.text().strip()
        db.save_setting("kiri_api_key", key)

        # 1. Update the module-level global so future TextToSpeech instances pick it up
        try:
            import modules.text_to_speech as _tts_mod
            _tts_mod.KIRI_API_KEY = key
        except Exception:
            pass

        # 2. Push key to every live TTS instance in the app (VoicePage, SubtitlePage, etc.)
        try:
            from PyQt6.QtWidgets import QApplication
            for widget in QApplication.instance().allWidgets():
                if hasattr(widget, "tts") and hasattr(widget.tts, "set_api_key"):
                    widget.tts.set_api_key(key)
                # VoicePage exposes refresh_api_key explicitly
                if hasattr(widget, "refresh_api_key"):
                    widget.refresh_api_key()
        except Exception:
            pass

        if key:
            self.kiri_status_label.setText("✅ API Key saved — Kiri TTS voices enabled.")
            self.kiri_status_label.setStyleSheet("color:#7ee787;")
        else:
            self.kiri_status_label.setText("⚠️ No API Key — will use Edge TTS fallback.")
            self.kiri_status_label.setStyleSheet("color:#f0ad4e;")

    def _open_voice_profiles(self):
        from ui.voice_profile_dialog import VoiceProfileDialog
        dialog = VoiceProfileDialog(self)
        from PyQt6.QtWidgets import QApplication
        for widget in QApplication.instance().allWidgets():
            if hasattr(widget, "_refresh_my_voice_combo"):
                dialog.profilesChanged.connect(widget._refresh_my_voice_combo)
        dialog.exec()

    # ------------------------------------------------------------------ #
    def _card(self, title_text: str) -> QFrame:
        card = QFrame()
        card.setProperty("class", "card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        title = QLabel(title_text)
        title.setProperty("class", "cardTitle")
        card_layout.addWidget(title)
        return card

    # ------------------------------------------------------------------ #
    def _on_theme_changed(self, text: str):
        self.themeChanged.emit("dark" if text == "Dark Mode" else "light")

    def _open_database_folder(self):
        self._open_folder(os.path.dirname(db.db_path))

    def _open_exports_folder(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self._open_folder(os.path.join(root, "exports"))

    @staticmethod
    def _open_folder(path: str):
        os.makedirs(path, exist_ok=True)
        try:
            import sys, subprocess
            if sys.platform.startswith("win"):
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.run(["open", path])
            else:
                subprocess.run(["xdg-open", path])
        except Exception:
            pass

    def _clear_history(self):
        confirm = QMessageBox.question(
            self, "Clear All History",
            "This will permanently delete all saved translations, audio history, "
            "and export records from the database. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            with db._lock, db.conn:
                db.conn.execute("DELETE FROM translations")
                db.conn.execute("DELETE FROM audio_history")
                db.conn.execute("DELETE FROM export_history")
                db.conn.execute("DELETE FROM subtitles")
                db.conn.execute("DELETE FROM projects")
            QMessageBox.information(self, "Done", "All history cleared.")
