"""
translator_page.py
-------------------
Text Translation feature:
    - Manual or auto-detected source language
    - Original text / Khmer translation side by side
    - Copy / Edit / Save (saved to DB + searchable history below)
"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QComboBox, QPushButton,
    QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView, QApplication, QMessageBox
)

from modules.translator import Translator, TranslationError, SUPPORTED_LANGUAGES, GEMINI_MODEL, _HAS_OFFLINE_TRANSLATE
from modules.database_manager import db
from ui.widgets import ToastLabel
from ui.worker import Worker


class TranslatorPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.translator = None
        self._init_translator()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)

        title = QLabel("Text Translation")
        title.setProperty("class", "pageTitle")
        subtitle = QLabel("Translate English, Chinese, Japanese and more into Khmer")
        subtitle.setProperty("class", "pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Engine status indicator
        self.engine_label = QLabel(self._engine_status_text())
        self.engine_label.setProperty("class", "pageSubtitle")
        layout.addWidget(self.engine_label)

        self.toast = ToastLabel()
        layout.addWidget(self.toast)

        # ---- Controls row ----
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Source Language:"))
        self.lang_combo = QComboBox()
        self.lang_combo.addItems(list(SUPPORTED_LANGUAGES.keys()))
        controls.addWidget(self.lang_combo)
        controls.addStretch()
        self.btn_translate = QPushButton("Translate")
        self.btn_translate.clicked.connect(self.on_translate)
        controls.addWidget(self.btn_translate)
        layout.addLayout(controls)

        # ---- Side by side text areas ----
        text_row = QHBoxLayout()
        text_row.setSpacing(14)

        left_col = QVBoxLayout()
        left_col.addWidget(QLabel("Original Text"))
        self.input_text = QTextEdit()
        self.input_text.setPlaceholderText("Type or paste text to translate...")
        left_col.addWidget(self.input_text)

        right_col = QVBoxLayout()
        right_col.addWidget(QLabel("Khmer Translation"))
        self.output_text = QTextEdit()
        self.output_text.setPlaceholderText("Khmer translation will appear here...")
        right_col.addWidget(self.output_text)

        text_row.addLayout(left_col)
        text_row.addLayout(right_col)
        layout.addLayout(text_row, stretch=1)

        # ---- Action buttons ----
        actions = QHBoxLayout()
        self.btn_copy = QPushButton("Copy")
        self.btn_copy.setProperty("class", "secondaryBtn")
        self.btn_copy.clicked.connect(self.on_copy)

        self.btn_save = QPushButton("Save")
        self.btn_save.clicked.connect(self.on_save)

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setProperty("class", "secondaryBtn")
        self.btn_clear.clicked.connect(self.on_clear)

        actions.addWidget(self.btn_copy)
        actions.addWidget(self.btn_save)
        actions.addWidget(self.btn_clear)
        actions.addStretch()
        layout.addLayout(actions)

        # ---- History ----
        history_header = QHBoxLayout()
        history_label = QLabel("Translation History")
        history_label.setProperty("class", "cardTitle")
        history_header.addWidget(history_label)
        history_header.addStretch()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search history...")
        self.search_box.setFixedWidth(240)
        self.search_box.textChanged.connect(self.refresh_history)
        history_header.addWidget(self.search_box)
        layout.addLayout(history_header)

        self.history_table = QTableWidget(0, 4)
        self.history_table.setHorizontalHeaderLabels(["Lang", "Original", "Khmer", "Delete"])
        self.history_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.history_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_table.setMaximumHeight(220)
        layout.addWidget(self.history_table)

        self.refresh_history()
        self._worker = None

    # ------------------------------------------------------------------ #
    def _engine_status_text(self) -> str:
        from modules.database_manager import db as _db
        key = _db.get_setting("gemini_api_key", "")
        if key and self.translator and self.translator.gemini_ready:
            return f"🟢 Translation Engine: Gemini Flash ({GEMINI_MODEL})"
        if _HAS_OFFLINE_TRANSLATE:
            return "🟢 Translation Engine: Offline NLLB (no API key; non-commercial use; ~630 MB download once)"
        if key:
            return "🟡 Translation Engine: Google Translate — install requirements.txt and restart to enable Gemini and offline translation"
        return "🟡 Translation Engine: Google Translate (fallback — set Gemini key in Settings)"

    # ------------------------------------------------------------------ #
    def _init_translator(self):
        try:
            self.translator = Translator()
        except TranslationError as e:
            self.translator = None
            self._init_error = str(e)

    # ------------------------------------------------------------------ #
    def on_translate(self):
        text = self.input_text.toPlainText().strip()
        if not text:
            self.toast.show_message("Please enter some text to translate.", error=True)
            return
        if self.translator is None:
            self.toast.show_message(getattr(self, "_init_error", "Translator unavailable."), error=True)
            return

        source_lang = Translator.language_code(self.lang_combo.currentText())
        self.btn_translate.setEnabled(False)
        self.btn_translate.setText("Translating...")

        self._worker = Worker(self.translator.translate, text, source_lang)
        self._worker.finished_ok.connect(self._on_translate_done)
        self._worker.failed.connect(self._on_translate_failed)
        self._worker.progress.connect(self.engine_label.setText)
        self._worker.start()

    def _on_translate_done(self, result):
        detected_lang, khmer_text = result
        self.output_text.setPlainText(khmer_text)
        self.btn_translate.setEnabled(True)
        self.btn_translate.setText("Translate")
        engine = self.translator.last_engine
        warning = self.translator.last_warning
        self.engine_label.setText(f"Translation Engine: {engine}" + (f" — {warning}" if warning else ""))
        self.engine_label.setWordWrap(True)
        self.toast.show_message(f"Translated ({detected_lang}) — {engine}")

    def _on_translate_failed(self, error_msg):
        self.btn_translate.setEnabled(True)
        self.btn_translate.setText("Translate")
        self.engine_label.setText(self._engine_status_text())
        self.toast.show_message("Translation failed. See details below.", error=True)
        QMessageBox.critical(self, "Translation Error", error_msg[-1200:])

    # ------------------------------------------------------------------ #
    def refresh_gemini_key(self):
        """Called by SettingsPage when Gemini key is saved."""
        from modules.database_manager import db as _db
        key = _db.get_setting("gemini_api_key", "")
        if self.translator and hasattr(self.translator, "set_gemini_key"):
            self.translator.set_gemini_key(key)
        self.engine_label.setText(self._engine_status_text())
        if key:
            self.engine_label.setStyleSheet("color:#7ee787;")
        else:
            self.engine_label.setStyleSheet("color:#f0ad4e;")

    # ------------------------------------------------------------------ #
    def on_copy(self):
        khmer = self.output_text.toPlainText()
        if khmer:
            QApplication.clipboard().setText(khmer)
            self.toast.show_message("Copied to clipboard.")

    def on_save(self):
        original = self.input_text.toPlainText().strip()
        khmer = self.output_text.toPlainText().strip()
        if not original or not khmer:
            self.toast.show_message("Nothing to save yet - translate first.", error=True)
            return
        lang = Translator.language_code(self.lang_combo.currentText())
        db.save_translation(lang, original, khmer)
        self.toast.show_message("Saved to history.")
        self.refresh_history()
        QMessageBox.information(self, "បញ្ចប់ដោយជោគជ័យ ✅", "Saved to translation history successfully!")

    def on_clear(self):
        self.input_text.clear()
        self.output_text.clear()

    # ------------------------------------------------------------------ #
    def refresh_history(self):
        search = self.search_box.text().strip()
        rows = db.get_translations(search=search, limit=100)
        self.history_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self.history_table.setItem(i, 0, QTableWidgetItem(row["source_lang"] or ""))
            self.history_table.setItem(i, 1, QTableWidgetItem(row["source_text"] or ""))
            self.history_table.setItem(i, 2, QTableWidgetItem(row["khmer_text"] or ""))

            btn = QPushButton("Delete")
            btn.setProperty("class", "dangerBtn")
            btn.clicked.connect(lambda _, rid=row["id"]: self._delete_row(rid))
            self.history_table.setCellWidget(i, 3, btn)

    def _delete_row(self, translation_id: int):
        db.delete_translation(translation_id)
        self.refresh_history()
