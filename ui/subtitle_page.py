"""
subtitle_page.py
-----------------
Video-dubbing workspace with a phone preview at left, stacked subtitle rows,
a multi-track timeline below the editor, and independent Logo/Promo inspectors.
The layout is built in studio_layout.py; media operations remain here.

Runs every heavy operation (whisper, translation, tts, ffmpeg) on a
background QThread (see ui/worker.py) so the UI never freezes.
"""

import os
import re
import html
import math
import uuid
import bisect
import hashlib
import json
from PyQt6.QtCore import Qt, QUrl, QTimer, QTime
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput, QMediaDevices
from PyQt6.QtWidgets import (
    QWidget, QPushButton, QTableWidgetItem, QFileDialog, QMessageBox, QApplication,
    QInputDialog, QDialog,
)

from modules.speech_to_text import SpeechToText, normalize_model_size, normalize_stt_device
from modules.translator import Translator, needs_english_translation
from modules.khmer_text_normalizer import apply_pronunciation_map, normalize_subtitle_text
from modules.subtitle_quality import (
    audit_subtitle_lines,
    auto_fit_subtitles,
    load_project_terminology,
    save_project_terminology,
)
from modules.text_to_speech import AUDIO_DIR, TextToSpeech
from modules.voice_batch import generate_voice_batch, generate_cached_voice, DEFAULT_WORKERS
from modules.subtitle_generator import SubtitleGenerator, SubtitleLine
from modules.video_processor import VideoProcessor, SUPPORTED_VIDEO_EXT
from modules.database_manager import db
from modules.gemini_handoff import GeminiHandoff, GeminiHandoffError
from modules.gemini_managed_browser import GeminiManagedBrowser
from modules.caption_layout import (
    DEFAULT_CAPTION_LANGUAGE,
    DEFAULT_CAPTION_STYLE,
    _needs_tight_join,
    active_caption_chunk,
    caption_anchor,
    normalize_caption_language,
    normalize_caption_position,
    normalize_caption_style,
)
from modules.overlay_effects import (
    ProductPromoConfig,
    TextMotionConfig,
    format_timecode_hms,
    parse_timecode_seconds,
)
from ui.worker import Worker, error_summary
from ui.video_mask_dialog import VideoMaskDialog


class SubtitlePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.video_path = None
        self.audio_path = None
        self.project_id = None
        self.subtitle_lines: list[SubtitleLine] = []
        self.detected_language: str | None = None
        self._worker = None
        self._task_progress_percent = 0
        self._task_duration_hint = 0.0
        self._voice_log_entries = []
        self._voice_log_error_count = 0
        self._preview_video_path = None
        self._pending_preview_path = None
        self._preview_files = set()
        self._line_audio_paths = []
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._ready_preview_signature = None
        self._show_dubbed_subtitles = False
        self._burned_caption_paths = set()
        self._baked_banner_paths = set()
        self._banner_copies = []
        self._caption_source_size = None
        self._subtitle_order = []
        self._subtitle_starts = []
        self._sync_row_map = []
        self._video_masks = []
        self._gemini_handoff = None
        self._gemini_expected = None
        self._gemini_batches = ()
        self._gemini_batch_index = 0
        self._gemini_bridge = None
        self._gemini_candidate = ""
        self._gemini_last_checked = None
        self._gemini_bridge_last_state = None
        self._gemini_pending_rows = set()
        self._gemini_import_message = ""
        self._gemini_checked_replies = set()
        self._promo_image_path = ""
        self._preview_motion_active = False
        self._preview_promo_active = False
        self._motion_dirty = False
        self._promo_dirty = False

        self._default_stt_model = normalize_model_size(db.get_setting("stt_model", ""))
        self._default_stt_language = db.get_setting("stt_language", "auto")
        self.stt_engine = SpeechToText(model_size=self._default_stt_model)
        self.translator = None
        try:
            self.translator = Translator()
        except Exception:
            pass
        mode = db.get_setting("voice_generation_mode", "online") or "online"
        if mode not in {"online", "auto"}:
            mode = "online"
        self.tts_engine = TextToSpeech(
            engine=mode,
            api_key=db.get_setting("kiri_api_key", ""),
            request_timeout=150,
        )
        self.subgen = SubtitleGenerator()
        self.video_proc = VideoProcessor()

        self.player = QMediaPlayer()
        self._media_devices = QMediaDevices(self)
        default_output = QMediaDevices.defaultAudioOutput()
        self.audio_output = QAudioOutput(default_output) if not default_output.isNull() else QAudioOutput()
        self.audio_output.setVolume(1.0)
        self.audio_output.setMuted(False)
        self.player.setAudioOutput(self.audio_output)
        self._media_devices.audioOutputsChanged.connect(self._sync_audio_output_device)

        self._build_ui()
        self.player.positionChanged.connect(self._update_subtitle_overlay)
        self.player.positionChanged.connect(self._refresh_overlays)
        self.player.positionChanged.connect(self._update_playback_time)
        self.player.durationChanged.connect(self._update_playback_time)
        self.player.durationChanged.connect(self._on_media_duration_changed)
        self.player.playbackStateChanged.connect(self._on_player_state_changed)
        self.player.errorOccurred.connect(self._on_player_error)
        self.player.sourceChanged.connect(lambda _: self.video_widget.clear())
        self.player.tracksChanged.connect(self._on_player_tracks_changed)
        self.video_widget.frameGeometryChanged.connect(self._on_caption_frame_changed)
        self.chk_burn_subtitles.toggled.connect(self._on_caption_settings_changed)
        saved_cap_lang = normalize_caption_language(db.get_setting("caption_language", DEFAULT_CAPTION_LANGUAGE))
        lang_idx = self.caption_language_combo.findData(saved_cap_lang)
        self.caption_language_combo.setCurrentIndex(max(0, lang_idx))
        saved_cap_style = normalize_caption_style(db.get_setting("caption_style", DEFAULT_CAPTION_STYLE))
        style_idx = self.caption_style_combo.findData(saved_cap_style)
        self.caption_style_combo.setCurrentIndex(max(0, style_idx))
        self.caption_language_combo.currentIndexChanged.connect(self._on_caption_settings_changed)
        self.caption_style_combo.currentIndexChanged.connect(self._on_caption_settings_changed)
        self._caption_custom_pos, self._caption_custom_ref_ratio = self._load_saved_caption_position()
        stage = self.subtitle_overlay.parentWidget()
        stage.caption_custom_pos = self._caption_custom_pos
        stage.caption_custom_ref_ratio = self._caption_custom_ref_ratio
        self._update_caption_position_label()
        self.subtitle_overlay.positionDragged.connect(self._on_caption_position_dragged)
        self.subtitle_overlay.positionCommitted.connect(self._on_caption_position_committed)
        self.caption_options_widget.setEnabled(self.chk_burn_subtitles.isChecked())
        self.chk_auto_detect_speaker.toggled.connect(self._on_auto_detect_speaker_toggled)
        self.chk_auto_detect_speaker.clicked.connect(self._on_auto_detect_speaker_clicked)
        self.voice_combo.currentTextChanged.connect(self._on_voice_settings_changed)
        self.speed_spin.valueChanged.connect(self._on_voice_settings_changed)
        self.pitch_spin.valueChanged.connect(self._on_voice_settings_changed)
        self.chk_preserve_background.toggled.connect(self._on_background_settings_changed)
        self.chk_preserve_original_gaps.toggled.connect(self._on_background_settings_changed)
        self.background_volume_spin.valueChanged.connect(self._on_background_settings_changed)
        self.chk_video_masks.toggled.connect(self._on_mask_settings_changed)
        self.chk_text_motion.toggled.connect(self._on_motion_changed)
        self.motion_text_edit.textChanged.connect(self._on_motion_changed)
        self.motion_dir_group.buttonClicked.connect(self._on_motion_changed)
        self.motion_speed_slider.valueChanged.connect(self._on_motion_speed_changed)
        self.motion_opacity_slider.valueChanged.connect(self._on_motion_opacity_changed)
        self.motion_start_edit.editingFinished.connect(self._on_motion_changed)
        self.motion_end_edit.editingFinished.connect(self._on_motion_changed)
        self.chk_product_promo.toggled.connect(self._on_promo_changed)
        self.promo_position_combo.currentIndexChanged.connect(self._on_promo_changed)
        self.promo_size_slider.valueChanged.connect(self._on_promo_slider_changed)
        self.promo_opacity_slider.valueChanged.connect(self._on_promo_slider_changed)
        self.promo_start_edit.editingFinished.connect(self._on_promo_changed)
        self.promo_end_edit.editingFinished.connect(self._on_promo_changed)
        self._gemini_clipboard_timer = QTimer(self)
        self._gemini_clipboard_timer.setSingleShot(True)
        self._gemini_clipboard_timer.timeout.connect(self._process_gemini_clipboard)
        self._gemini_bridge_timer = QTimer(self)
        self._gemini_bridge_timer.setInterval(1000)
        self._gemini_bridge_timer.timeout.connect(self._check_gemini_bridge)
        self._gemini_resume_state = None
        self._last_global_speed = float(self.speed_spin.value())
        QApplication.clipboard().dataChanged.connect(self._on_gemini_clipboard_changed)
        QApplication.instance().aboutToQuit.connect(self._close_gemini_bridge)

    # ================================================================== #
    # UI construction
    # ================================================================== #
    def _build_ui(self):
        from ui.studio_layout import build_studio_ui
        build_studio_ui(self)
        self.preview_stage.banner_page = self

    def closeEvent(self, event):
        self.timeline.shutdown()
        super().closeEvent(event)

    # ================================================================== #
    # Logging helper
    # ================================================================== #
    def _format_log_html(self, timestamp: str, message: str, level: str) -> str:
        if level == "error":
            color, mark = "#ff6f86", "✕"
        elif level == "warn":
            color, mark = "#ffd166", "!"
        elif level == "done":
            color, mark = "#00dfb2", "✓"
        else:
            color, mark = "#a777ff", "›"
        return (
            f'<p style="margin: 2px 0 4px 0"><span style="color:{color}">{mark}</span>'
            f' <span style="color:#8f9bb0">[{timestamp}]</span>'
            f' {html.escape(message)}</p>'
        )

    def _update_voice_log_badge(self):
        if not hasattr(self, "voice_log_error_badge"):
            return
        count = self._voice_log_error_count
        self.voice_log_error_badge.setText(f"{count} {'error' if count == 1 else 'errors'}")
        state = "error" if count > 0 else "clean"
        if self.voice_log_error_badge.property("logState") != state:
            self.voice_log_error_badge.setProperty("logState", state)
            self.voice_log_error_badge.style().unpolish(self.voice_log_error_badge)
            self.voice_log_error_badge.style().polish(self.voice_log_error_badge)

    def _refresh_voice_log_view(self, *_):
        if not hasattr(self, "voice_log_console"):
            return
        errors_only = hasattr(self, "btn_voice_log_errors") and self.btn_voice_log_errors.isChecked()
        self.voice_log_console.clear()
        for timestamp, message, level in self._voice_log_entries:
            if errors_only and level not in ("error", "warn"):
                continue
            self.voice_log_console.append(self._format_log_html(timestamp, message, level))
        sb = self.voice_log_console.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _copy_voice_log(self):
        if hasattr(self, "voice_log_console"):
            QApplication.clipboard().setText(self.voice_log_console.toPlainText())

    def _clear_voice_log(self):
        self._voice_log_entries = []
        self._voice_log_error_count = 0
        if hasattr(self, "voice_log_console"):
            self.voice_log_console.clear()
        self._update_voice_log_badge()

    def log(self, message: str):
        lowered = message.lower()
        failed = any(word in lowered for word in ("error", "failed", "failure", "exception"))
        warned = not failed and any(word in lowered for word in ("retry", "warning", "unavailable", "deferred", "recovering", "timed out"))
        completed = not failed and not warned and any(word in lowered for word in ("completed", "complete", "saved", "loaded", "ready"))
        level = "error" if failed else "warn" if warned else "done" if completed else "info"
        color = "#ff6f86" if failed else "#ffd166" if warned else "#00dfb2" if completed else "#a777ff"
        mark = "✕" if failed else "!" if warned else "✓" if completed else "›"
        timestamp = QTime.currentTime().toString("HH:mm:ss")
        self.log_console.append(
            f'<p style="margin: 6px 0 12px 0"><span style="color:{color}">{mark}</span>'
            f' &nbsp;<span style="color:#aeb7c4">[{timestamp}]</span>'
            f' &nbsp;{html.escape(message)}</p>'
        )
        self._voice_log_entries.append((timestamp, message, level))
        if len(self._voice_log_entries) > 1000:
            self._voice_log_entries = self._voice_log_entries[-1000:]
        if failed:
            self._voice_log_error_count += 1
            self._update_voice_log_badge()
        if hasattr(self, "voice_log_console"):
            errors_only = hasattr(self, "btn_voice_log_errors") and self.btn_voice_log_errors.isChecked()
            if not errors_only or level in ("error", "warn"):
                self.voice_log_console.append(self._format_log_html(timestamp, message, level))
                sb = self.voice_log_console.verticalScrollBar()
                sb.setValue(sb.maximum())
        self.status_label.setText(message[:120])
        if hasattr(self.window(), "statusBar"):
            self.window().statusBar().showMessage(message[:160])

    # ================================================================== #
    # 1. Import video
    # ================================================================== #
    def on_import_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select video", "", "Video Files (*.mp4 *.mkv *.avi *.mov)"
        )
        if not path:
            return
        self.timeline.reset()
        self._cancel_gemini_handoff()
        self.video_path = path
        self._caption_source_size = None
        self._video_masks = []
        self.chk_video_masks.setChecked(False)
        self.mask_summary.setText("No regions configured")
        self.subtitle_lines = []
        self._line_audio_paths = []
        self.detected_language = None
        self._ready_preview_signature = None
        self._refresh_subtitle_table()
        self.audio_path = None
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._preview_video_path = None
        if hasattr(self, "media_filename_label"):
            self.media_filename_label.setText(os.path.basename(path))
            self.media_thumb_label.setPixmap(QPixmap())
            self.media_thumb_label.setText("Loading…")
            self.media_duration_badge.setText("00:00")
            self._select_preview_source(0, load=False)
        self._load_player(path)
        self.project_id = db.create_project(os.path.basename(path), "video", path)
        self.log(f"Imported video: {path}")
        self._set_task_progress(100, f"Imported {os.path.basename(path)}", state="done")

    # ================================================================== #
    # 2. Extract audio
    # ================================================================== #
    def on_extract_audio(self):
        if not self.video_path:
            self._warn("Please import a video first.")
            return
        self._run_task(
            self.video_proc.extract_audio, self.video_path,
            on_done=self._on_extract_audio_done,
            busy_text="Extracting audio..."
        )

    def _on_extract_audio_done(self, audio_path):
        self.audio_path = audio_path
        self.log(f"Audio extracted: {audio_path}")
        QMessageBox.information(self, "បញ្ចប់ដោយជោគជ័យ ✅", "Audio extracted successfully!")

    # ================================================================== #
    # 3. Transcribe
    # ================================================================== #
    def on_transcribe(self):
        source = self.audio_path or self.video_path
        if not source:
            self._warn("Please import a video / extract audio first.")
            return
        self.stt_engine.model_size = self.model_combo.currentText()
        self.stt_engine.device = normalize_stt_device(db.get_setting("stt_device", "cpu"))
        language = self.source_language_combo.currentData()
        self.log(f"Transcribing with {self.stt_engine.model_size} on {self.stt_engine.device}; "
                 f"source language: {language or 'auto detect'}.")
        self._run_task(
            self.stt_engine.transcribe, source,
            on_done=self._on_transcribe_done,
            busy_text="Transcribing with Whisper...",
            extra_kwargs={"language": language},
        )

    def set_transcription_defaults(self, model, language):
        self.model_combo.setCurrentText(normalize_model_size(model))
        index = self.source_language_combo.findData(None if language == "auto" else language)
        self.source_language_combo.setCurrentIndex(max(0, index))

    def _save_transcription_defaults(self):
        db.save_setting("stt_model", self.model_combo.currentText())
        db.save_setting("stt_language", self.source_language_combo.currentData() or "auto")
        self.btn_transcribe.setToolTip(
            f"Model: {self.model_combo.currentText()} | Language: {self.source_language_combo.currentText()}\n"
            "Change these in Subtitle Editor → ••• → Transcription model / Source audio language."
        )

    def _on_transcribe_done(self, result):
        self.timeline.clear_subtitle_history()
        self._cancel_gemini_handoff()
        lines = self.subgen.from_segments(result.segments)
        self.subtitle_lines = lines
        self._line_audio_paths = []
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._preview_video_path = None
        self.detected_language = result.language
        if hasattr(self, "subtitle_lang_badge"):
            lang = (result.language or "Auto").capitalize()
            self.subtitle_lang_badge.setText(f"({lang} → Khmer)")
        self._show_dubbed_subtitles = False
        self._ready_preview_signature = None
        self._update_subtitle_overlay(0)
        self._refresh_subtitle_table()
        self.log(f"Transcription complete. Detected language: {result.language}. "
                  f"{len(lines)} lines generated.")
        uncertain = sum(bool(getattr(line, "review_status", "")) for line in lines)
        review_message = (f"\nNeeds review: {uncertain} line(s). Filter by Needs Review to check them."
                          if uncertain else "")
        QMessageBox.information(self, "បញ្ចប់ដោយជោគជ័យ ✅",
                                 f"Transcription completed successfully!\n\n"
                                 f"Language detected: {result.language}\n"
                                 f"Lines generated: {len(lines)}{review_message}")

    # ================================================================== #
    # 4. Translate all lines to Khmer
    # ================================================================== #
    def on_translate_all(self):
        if not self.subtitle_lines:
            self._warn("No subtitle lines to translate. Transcribe first.")
            return
        if self.translator is None:
            self._warn("Translator unavailable. Install google-genai or requests and restart.")
            return
        self._cancel_gemini_handoff()
        texts = ["" if getattr(l, "keep_original_audio", False) else l.source_text
                 for l in self.subtitle_lines]
        if not any(text.strip() for text in texts):
            self.log("All rows keep original audio; no translation needed.")
            return
        source_lang = Translator.normalize_source_lang(self.detected_language or "auto")
        term = load_project_terminology(getattr(self, "project_id", None))
        extra = {"source_lang": source_lang, "context_window": 3}
        if term.glossary:
            extra["glossary"] = term.glossary
        self.log(f"Translating with source language: {source_lang}"
                 + (f" (Whisper: {self.detected_language})" if self.detected_language else ""))
        self._run_task(
            self.translator.translate_batch, texts,
            on_done=self._on_translate_all_done,
            busy_text="Translating subtitles to Khmer...",
            extra_kwargs=extra,
        )

    def _on_translate_all_done(self, khmer_texts):
        success = 0
        failed = 0
        for line, khmer in zip(self.subtitle_lines, khmer_texts):
            if getattr(line, "keep_original_audio", False):
                continue
            if Translator.is_valid_khmer_translation(line.source_text, khmer):
                line.khmer_text = normalize_subtitle_text(khmer)
                if hasattr(line, "tts_text"):
                    line.tts_text = ""
                success += 1
            else:
                failed += 1
        term = load_project_terminology(getattr(self, "project_id", None))
        flagged = audit_subtitle_lines(self.subtitle_lines, glossary=term.glossary)
        if success:
            self._line_audio_paths = []
            self._dubbed_audio_path = None
            self._exported_video_path = None
            self._preview_video_path = None
            self._show_dubbed_subtitles = False
            self._ready_preview_signature = None
            if hasattr(self, "subtitle_overlay"):
                self._update_subtitle_overlay(0)
        self._refresh_subtitle_table()
        msg = f"Lines translated: {success}"
        if failed:
            msg += f"\nLines failed: {failed}"
        if flagged:
            msg += f"\nNeeds review: {len(flagged)} line(s)"
            self.log(f"Translation quality audit flagged {len(flagged)} row(s) for review.")
        self.log(f"Translated {success}/{len(khmer_texts)} lines to Khmer.")
        self.log(f"Translation engine: {self.translator.last_engine}")
        if self.translator.last_warning:
            self.log(self.translator.last_warning)
        if failed:
            self.log(f"{failed} line(s) could not be translated — try again or edit manually.")
        if failed and not success:
            detail = self.translator.last_warning or "No translation service returned Khmer. Check your connection or configure Gemini Flash in Settings."
            QMessageBox.warning(self, "Translation Failed", msg + "\n\n" + detail)
        elif failed:
            QMessageBox.warning(self, "Translation Partially Completed", msg)
        else:
            QMessageBox.information(self, "បញ្ចប់ដោយជោគជ័យ ✅", "Translation completed!\n\n" + msg)

    # ================================================================== #
    # Gemini web: bounded batches with automatic validated response import.
    # ================================================================== #
    def on_translate_with_gemini(self):
        if self._worker is not None and self._worker.isRunning():
            self._warn("Wait for the current operation to finish first.")
            return
        try:
            handoff = GeminiHandoff.from_lines(self.subtitle_lines)
        except GeminiHandoffError as exc:
            self._warn(str(exc))
            return
        self._cancel_gemini_handoff()
        self._gemini_expected = handoff
        self._gemini_batches = handoff.batches()
        self._start_gemini_batch()

    def _start_gemini_batch(self):
        handoff = self._gemini_batches[self._gemini_batch_index]
        self._gemini_handoff = handoff
        self._gemini_candidate = ""
        self._gemini_last_checked = None
        self._gemini_bridge_last_state = None
        self._gemini_pending_rows = {row.id for row in handoff.rows}
        self._gemini_import_message = ""
        self._gemini_checked_replies = set()
        term = load_project_terminology(getattr(self, "project_id", None))
        prompt = handoff.prompt(glossary=term.glossary) if term.glossary else handoff.prompt()
        QApplication.clipboard().setText(prompt)
        try:
            bridge_alive = (
                self._gemini_bridge is not None
                and self._gemini_bridge.state[0] != "error"
                and getattr(self._gemini_bridge, "is_alive", lambda: True)()
            )
            if self._gemini_bridge and not bridge_alive:
                self._close_gemini_bridge()
            if self._gemini_bridge:
                self._gemini_bridge.start_batch(handoff.request_id, prompt)
            else:
                self._gemini_bridge = GeminiManagedBrowser(handoff.request_id, prompt)
                bridge = self._gemini_bridge
                self.destroyed.connect(lambda _=None, connection=bridge: connection.close())
        except (OSError, RuntimeError):
            self._close_gemini_bridge()
            self.log("Could not start Gemini browser support. The complete prompt remains on the clipboard.")
        if self._gemini_handoff:
            self._gemini_bridge_timer.start()
        self._set_gemini_waiting_status(
            "កំពុងបញ្ចូលអត្ថបទទៅ Gemini។ ចូលគណនីបើចាំបាច់ រួចចុច Enter។ "
            "លទ្ធផលនឹងចូល Tool ដោយស្វ័យប្រវត្តិ។"
        )
        if not self._gemini_bridge:
            self._set_gemini_waiting_status("មិនអាចភ្ជាប់ browser បាន។ Paste អត្ថបទដែលបាន Copy ក្នុង Gemini ចុច Enter រួច Copy លទ្ធផល JSON។")
        self.log(f"Gemini: batch {self._gemini_batch_index + 1}/{len(self._gemini_batches)}, "
                 f"{len(handoff.rows)} rows prepared. Press Enter in Gemini; the result imports automatically.")

    def _set_gemini_waiting_status(self, message):
        self.gemini_status_label.show()
        next_link = ""
        if self._gemini_handoff:
            offset = sum(len(batch.rows) for batch in self._gemini_batches[:self._gemini_batch_index])
            end_row = offset + len(self._gemini_handoff.rows)
            total_rows = len(self._gemini_expected.rows)
            message = (f"កញ្ចប់ {self._gemini_batch_index + 1}/{len(self._gemini_batches)} "
                       f"· បន្ទាត់ {offset + 1}–{end_row}"
                       f"/{total_rows}៖ " + message)
            if self._gemini_batch_index + 1 < len(self._gemini_batches):
                next_batch = self._gemini_batches[self._gemini_batch_index + 1]
                next_start = end_row + 1
                next_end = end_row + len(next_batch.rows)
                next_link = f'<a href="next_batch">កញ្ចប់បន្ទាប់ ({next_start}–{next_end})</a>'
        self.gemini_status_label.setToolTip(message)
        links = []
        if next_link:
            links.append(next_link)
        links.extend((
            '<a href="paste">បញ្ចូលពី Clipboard</a>',
            '<a href="setup">ជំនួយ Gemini</a>',
            '<a href="manual">បើក Gemini ផ្ទាល់</a>',
            '<a href="cancel">បោះបង់</a>',
        ))
        self.gemini_status_label.setText(html.escape(message) + " " + " · ".join(links))
        self._update_editor_height()

    def _advance_gemini_batch(self):
        if not self._gemini_handoff or self._gemini_batch_index + 1 >= len(self._gemini_batches):
            return
        self._gemini_expected = GeminiHandoff.from_lines(self.subtitle_lines)
        self._gemini_batch_index += 1
        self._start_gemini_batch()

    def _on_gemini_link(self, link):
        if link == "next_batch":
            self._advance_gemini_batch()
        elif link == "cancel":
            self._cancel_gemini_handoff()
            self.gemini_status_label.setText(
                'បានបោះបង់ការរង់ចាំ។ <a href="paste">បញ្ចូលពី Clipboard</a> · <a href="setup">ជំនួយ Gemini</a>'
            )
        elif link == "paste":
            self._import_gemini_from_clipboard_now()
        elif link == "setup":
            self._show_gemini_browser_setup()
        elif link == "manual":
            QDesktopServices.openUrl(QUrl("https://gemini.google.com/app"))

    def _show_gemini_browser_setup(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Gemini — automatic subtitle input")
        dialog.setText(
            "1. Click បកប្រែជាមួយ Gemini. The studio opens its own Chrome/Edge window.\n"
            "2. Sign in to Gemini in that window if needed. Your sign-in is remembered there.\n"
            "3. Subtitles are split into batches of up to 100 lines; progress shows the current range.\n"
            "4. Press Enter in Gemini for each batch.\n"
            "5. Completed JSON replies are read, validated and imported automatically. "
            "Usable Khmer rows appear immediately. Empty or untranslated rows stay pending; "
            "ask Gemini to correct the complete JSON reply. The next batch is filled "
            "in the same chat once every row is ready.\n\n"
            "No browser extension or Gemini API key is required. Keep the studio running. "
            "The studio uses a separate browser profile and leaves your usual browser windows alone.\n\n"
            "If your browser cannot connect, the full prompt is also on the clipboard. "
            "Use Open Gemini manually, paste it with Ctrl+V, and press Enter. "
            "Copy its complete JSON reply; clipboard import remains available for every batch. "
            "Cancel stops future batches and keeps translations already imported."
        )
        dialog.addButton(QMessageBox.StandardButton.Close)
        dialog.exec()

    def _check_gemini_bridge(self):
        if not self._gemini_handoff:
            self._gemini_bridge_timer.stop()
            return
        request_id = self._gemini_handoff.request_id
        reply = self._gemini_bridge.response if self._gemini_bridge else None
        if isinstance(reply, str) and request_id in reply and reply != self._gemini_last_checked:
            self._gemini_candidate = reply
            self._process_gemini_clipboard()
            if not self._gemini_handoff or self._gemini_handoff.request_id != request_id:
                return
        # Fallback poll in case Windows misses QClipboard.dataChanged while browser is focused.
        clip = QApplication.clipboard().text()
        if isinstance(clip, str) and request_id in clip and clip != self._gemini_last_checked:
            self._gemini_candidate = clip
            self._process_gemini_clipboard()
            if not self._gemini_handoff or self._gemini_handoff.request_id != request_id:
                return
        if not self._gemini_bridge or self._gemini_import_message:
            return
        state, detail = self._gemini_bridge.state
        if state == self._gemini_bridge_last_state:
            return
        self._gemini_bridge_last_state = state
        messages = {
            "starting": "កំពុងបើក browser សម្រាប់ Gemini។",
            "waiting_login": "សូមចូលគណនី Gemini ក្នុង browser ដែលបើកមក។ កម្មវិធីនឹងបញ្ចូលកញ្ចប់នេះបន្ទាប់ពីចូលគណនី។",
            "waiting_editor": "កំពុងរង់ចាំប្រអប់អត្ថបទ Gemini។ សូមបញ្ចប់ការចូលគណនី ឬផ្ទាំងស្វាគមន៍ក្នុង Gemini ប្រសិនបើមាន។",
            "claimed": "Gemini បានភ្ជាប់។ កំពុងបញ្ចូលអត្ថបទកញ្ចប់នេះ។",
            "inserted": "អត្ថបទគ្រប់ជួរក្នុងកញ្ចប់នេះបានចូល Gemini។ ចុច Enter។ លទ្ធផលនឹងចូល Tool ដោយស្វ័យប្រវត្តិ។",
            "submitted": "កំពុងរង់ចាំលទ្ធផល Gemini ដើម្បីបញ្ចូលដោយស្វ័យប្រវត្តិ។",
            "manual_copy": "អានលទ្ធផលដោយស្វ័យប្រវត្តិមិនបាន។ ចុច Copy លទ្ធផល JSON ពេញលេញ ដើម្បីបញ្ចូលកញ្ចប់នេះ។",
            "error": detail or "បញ្ចូលអត្ថបទដោយស្វ័យប្រវត្តិមិនបាន។ Paste អត្ថបទដែលបាន Copy ក្នុង Gemini រួចចុច Enter។",
        }
        if state in messages:
            self._set_gemini_waiting_status(messages[state])

    def _on_gemini_clipboard_changed(self):
        if not self._gemini_handoff:
            return
        text = QApplication.clipboard().text()
        if text and self._gemini_handoff.request_id in text:
            self._gemini_candidate = text
            self._gemini_clipboard_timer.start(150)
        elif not text:
            # Windows clipboard lock contention can briefly return empty text during Copy.
            self._gemini_clipboard_timer.start(150)

    def _import_gemini_from_clipboard_now(self):
        text = QApplication.clipboard().text()
        if not text or not text.strip():
            self._warn("Clipboard មិនមានទិន្នន័យ JSON ពី Gemini ទេ។ សូមចុច Copy លើ JSON ក្នុង Gemini ជាមុនសិន។")
            return
        if not self._gemini_handoff and self._gemini_resume_state:
            handoff, expected, batches, batch_index, pending_rows = self._gemini_resume_state
            if expected.matches(self.subtitle_lines) and handoff.request_id in text:
                self._gemini_handoff = handoff
                self._gemini_expected = expected
                self._gemini_batches = batches
                self._gemini_batch_index = batch_index
                self._gemini_pending_rows = set(pending_rows)
                self._gemini_bridge_timer.start()
                self._gemini_last_checked = None
        if not self._gemini_handoff:
            self._warn("មិនអាចភ្ជាប់ JSON នេះទៅកញ្ចប់បច្ចុប្បន្នបានទេ។ សូមចុច បកប្រែដោយ Gemini ម្តងទៀត។")
            return
        self._gemini_candidate = text
        self._gemini_last_checked = None
        self._gemini_checked_replies.discard(hashlib.sha256(text.encode("utf-8")).digest())
        self._process_gemini_clipboard()

    def _process_gemini_clipboard(self):
        handoff = self._gemini_handoff
        if not handoff:
            return
        if self._worker is not None or not self.subtitle_table.isEnabled():
            self._gemini_clipboard_timer.start(500)
            return
        text = self._gemini_candidate or QApplication.clipboard().text()
        if not text or text == self._gemini_last_checked:
            return
        self._gemini_last_checked = text
        # A browser reply and an older clipboard reply may coexist. Import each
        # payload once so polling cannot repeatedly apply stale text or log it.
        reply_digest = hashlib.sha256(text.encode("utf-8")).digest()
        if reply_digest in self._gemini_checked_replies:
            return
        self._gemini_checked_replies.add(reply_digest)
        try:
            translations = handoff.translations_from_clipboard(text, allow_partial=True)
        except GeminiHandoffError as exc:
            self._gemini_import_message = str(exc)
            self._set_gemini_waiting_status(str(exc))
            self.log("Gemini import: " + str(exc))
            return
        if translations is None:
            return
        if not self._gemini_expected.matches(self.subtitle_lines):
            self._cancel_gemini_handoff()
            self.gemini_status_label.setText("តារាងបានផ្លាស់ប្ដូរតាំងពីផ្ញើទៅ Gemini។ ចុច បកប្រែជាមួយ Gemini ម្ដងទៀត។")
            self.log("Gemini reply was not imported because the source rows or translations have changed.")
            return
        # Validate the entire row mapping first. Only usable translation text is assigned;
        # original timestamps, ordering, source text and voice controls survive.
        offset = sum(len(batch.rows) for batch in self._gemini_batches[:self._gemini_batch_index])
        for row, translated in enumerate(translations, offset):
            if translated is None:
                continue
            self._gemini_pending_rows.discard(row - offset + 1)
            line = self.subtitle_lines[row]
            if line.keep_original_audio:
                continue
            clean_translated = normalize_subtitle_text(translated)
            if line.khmer_text != clean_translated:
                line.khmer_text = clean_translated
                if hasattr(line, "tts_text"):
                    line.tts_text = ""
                self._invalidate_line_audio(row)
        term = load_project_terminology(getattr(self, "project_id", None))
        audit_subtitle_lines(self.subtitle_lines, glossary=term.glossary)
        self._refresh_subtitle_table()
        total = len(self._gemini_expected.rows)
        if self._gemini_pending_rows:
            # Keep our own imports in the edit guard so a corrected response can
            # finish this batch, while subsequent user edits still stop import.
            self._gemini_expected = GeminiHandoff.from_lines(self.subtitle_lines)
            pending = ", ".join(str(offset + row_id) for row_id in sorted(self._gemini_pending_rows))
            completed = len(handoff.rows) - len(self._gemini_pending_rows)
            self._gemini_import_message = (
                f"បានបញ្ចូល {completed}/{len(handoff.rows)} ជួរ។ ជួរ {pending} នៅទទេ ឬមិនទាន់ជាភាសាខ្មែរ។ "
                "សូមឱ្យ Gemini កែ JSON ពេញលេញ។ លទ្ធផលនឹងចូលស្វ័យប្រវត្តិ ឬចុច Copy ម្តងទៀត។"
            )
            self._set_gemini_waiting_status(self._gemini_import_message)
            self.log(f"Gemini: imported {completed}/{len(handoff.rows)} rows in batch "
                     f"{self._gemini_batch_index + 1}; pending subtitle rows: {pending}.")
            return
        self.log(f"Gemini: imported batch {self._gemini_batch_index + 1}/{len(self._gemini_batches)} "
                 f"({offset + len(translations)}/{total} rows completed).")
        if self._gemini_batch_index + 1 < len(self._gemini_batches):
            self._gemini_expected = GeminiHandoff.from_lines(self.subtitle_lines)
            self._gemini_batch_index += 1
            self._start_gemini_batch()
            return
        self._cancel_gemini_handoff()
        message = f"បានបញ្ចូលការបកប្រែពី Gemini ទាំង {total} ជួរ ដោយរក្សាពេលវេលាដើម។"
        self.gemini_status_label.setText(message + ' <a href="setup">ជំនួយ Gemini</a>')
        self.log(message)

    def _close_gemini_bridge(self):
        if self._gemini_bridge:
            self._gemini_bridge.close()
            self._gemini_bridge = None

    def _cancel_gemini_handoff(self):
        if self._gemini_handoff:
            if self._gemini_expected is not None and self._gemini_batches:
                self._gemini_resume_state = (
                    self._gemini_handoff,
                    self._gemini_expected,
                    self._gemini_batches,
                    self._gemini_batch_index,
                    frozenset(self._gemini_pending_rows),
                )
            self.gemini_status_label.setText(
                'បានបញ្ចប់ការរង់ចាំ Gemini។ <a href="paste">បញ្ចូលពី Clipboard</a> · <a href="setup">ជំនួយ Gemini</a>'
            )
        self._gemini_handoff = None
        self._gemini_expected = None
        self._gemini_batches = ()
        self._gemini_batch_index = 0
        self._gemini_candidate = ""
        self._gemini_last_checked = None
        self._gemini_bridge_last_state = None
        self._gemini_pending_rows = set()
        self._gemini_import_message = ""
        self._gemini_checked_replies = set()
        self._gemini_clipboard_timer.stop()
        self._gemini_bridge_timer.stop()
        self._close_gemini_bridge()

    # ================================================================== #
    # 5. Generate voice for every subtitle line
    # ================================================================== #
    def on_generate_all_voices(self):
        if not self.subtitle_lines:
            self._warn("No subtitle lines available.")
            return
        self.refresh_api_key()
        voice_label = self.voice_combo.currentText()
        speed = self.speed_spin.value()
        pitch = self.pitch_spin.value()

        term = load_project_terminology(getattr(self, "project_id", None))
        texts = []
        for line in self.subtitle_lines:
            if getattr(line, "keep_original_audio", False):
                texts.append("")
                continue
            raw_speech = (getattr(line, "tts_text", "") or "").strip() or line.khmer_text or line.source_text
            if term.pronunciation_map and (getattr(line, "tts_text", "") or line.khmer_text):
                raw_speech = apply_pronunciation_map(raw_speech, term.pronunciation_map)
            texts.append(raw_speech)
        self._voice_batch_settings = (voice_label, speed)
        try:
            generation_workers = int(db.get_setting("voice_generation_workers", str(DEFAULT_WORKERS)))
        except (TypeError, ValueError):
            generation_workers = DEFAULT_WORKERS
        fn = generate_voice_batch
        args = [texts, self.tts_engine, voice_label, speed, pitch]
        options = {"max_workers": generation_workers}
        if self.chk_auto_detect_speaker.isChecked() and any(text.strip() for text in texts):
            from modules.speaker_detection import generate_detected_voices
            source = self.audio_path or self.video_path
            if not source:
                self._warn("Import original video/audio to detect speakers, or turn off Auto Detect Speaker.")
                return
            fn = generate_detected_voices
            args += [source, [(line.start, line.end) for line in self.subtitle_lines]]
        else:
            from modules.voice_catalog import available_voices
            voices = available_voices()
            if any(line.voice in voices for line in self.subtitle_lines):
                options["voice_labels"] = [line.voice if line.voice in voices else voice_label for line in self.subtitle_lines]
        line_speeds = [
            float(line.speed) if (isinstance(getattr(line, "speed", None), (int, float)) and 0.5 <= line.speed <= 2.0) else speed
            for line in self.subtitle_lines
        ]
        if any(abs(s - speed) > 1e-4 for s in line_speeds):
            options["speeds"] = line_speeds
        self._run_task(fn, *args, on_done=self._on_generate_all_done,
                        extra_kwargs=options,
                        busy_text="Generating Khmer AI voices...")

    def _on_generate_all_done(self, result):
        voice_label, speed = self._voice_batch_settings
        for index, (line, path) in enumerate(zip(self.subtitle_lines, result.audio_paths)):
            if getattr(line, "keep_original_audio", False):
                line.status = "Original audio — no translation / AI voice"
            elif path:
                line.voice = result.voices[index] if getattr(result, "voices", []) else voice_label
                line.speed = result.speeds[index] if getattr(result, "speeds", []) else speed
                line.status = "Generated"
            elif index in result.errors:
                line.status = ("Waiting — service unavailable" if index in result.deferred
                               else "Failed — " + result.errors[index].splitlines()[0][:100])
            else:
                line.status = "Empty"
            if getattr(result, "speakers", []):
                line.speaker_id = result.speakers[index]
        self._line_audio_paths = result.audio_paths
        term = load_project_terminology(getattr(self, "project_id", None))
        fast_or_flagged = audit_subtitle_lines(
            self.subtitle_lines,
            glossary=term.glossary,
            audio_paths=self._line_audio_paths,
            max_tempo=term.safe_max_tempo,
        )
        if fast_or_flagged:
            too_fast = sum(1 for r in fast_or_flagged if self.subtitle_lines[r].review_status == "too_fast")
            if too_fast:
                self.log(f"Timing check: {too_fast} line(s) exceed {term.safe_max_tempo:.2f}× scene duration; use Auto-Fit or shorten text.")
        signature = self._current_dub_signature()
        if (not result.errors and signature and signature == self._ready_preview_signature
                and self._preview_video_path and os.path.isfile(self._preview_video_path)):
            self._refresh_subtitle_table()
            self.log(f"All {len(result.audio_paths)} voices and synchronized preview are already ready — reusing them.")
            self._load_player(self._preview_video_path)
            return
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._preview_video_path = None
        self._refresh_subtitle_table()
        count = sum(1 for path in result.audio_paths if path)
        message = f"សំឡេងរួចរាល់៖ {count} បន្ទាត់ (ប្រើឡើងវិញ៖ {result.reused})។"
        if result.recovered:
            message += f" សង្គ្រោះស្វ័យប្រវត្តិ៖ {result.recovered} បន្ទាត់។"
        self.log(message)
        if result.errors:
            failed_rows = sorted(result.errors)
            def row_id(index):
                return getattr(self.subtitle_lines[index], "index", index + 1)
            failed = ", ".join(str(row_id(index)) for index in failed_rows[:12])
            if len(failed_rows) > 12:
                failed += f" … (+{len(failed_rows) - 12})"
            waiting = len(result.deferred)
            actual_failures = [i for i in failed_rows if i not in result.deferred]
            first = actual_failures[0] if actual_failures else failed_rows[0]
            reason = result.errors[first]
            message += (f"\n\nបន្ទាត់ដែលមិនទាន់រួច៖ {len(failed_rows)} (កំពុងរង់ចាំ៖ {waiting})\n"
                        f"ID: {failed}\n\nមូលហេតុ៖ {reason[:350]}\n\n"
                        "ចុច Generate Voice ម្ដងទៀត ដើម្បីបន្តតែបន្ទាត់ដែលខ្វះ។\n"
                        "សំឡេងដែលបានជោគជ័យត្រូវបានរក្សាទុករួច។")
            for index, error in sorted(result.errors.items()):
                item = self.subtitle_table.item(index, 8) if hasattr(self, "subtitle_table") else None
                if item:
                    item.setToolTip(error)
            details = "\n\n".join(f"ID {row_id(index)}: {error}" for index, error in sorted(result.errors.items()))
            if result.report_path:
                self.log("Voice batch report: " + result.report_path)
                details += "\n\nReport: " + result.report_path
            dialog = QMessageBox(self)
            dialog.setObjectName("voiceBatchDialog")
            dialog.setWindowTitle("Voice Generation Incomplete")
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setText(message)
            dialog.setDetailedText(details)
            dialog.exec()
        elif count and self._auto_merge_if_ready():
            return
        else:
            QMessageBox.information(self, "បញ្ចប់ដោយជោគជ័យ ✅", message)

    def _auto_merge_if_ready(self):
        """Continue only when every nonempty line has its current audio."""
        if not self.video_path:
            self.log("Voices ready. Import a video to merge and preview them.")
            return False
        paths = getattr(self, "_line_audio_paths", [])
        required = [index for index, line in enumerate(self.subtitle_lines)
                    if not getattr(line, "keep_original_audio", False)
                    and (line.khmer_text or line.source_text).strip()]
        if (not required and not self.subtitle_lines) or any(index >= len(paths) or not paths[index]
                               or not os.path.isfile(paths[index]) for index in required):
            return False
        self.log("Voice generation ready — merging audio and preparing video preview automatically…")
        self.on_merge_audio()
        return True

    # ================================================================== #
    # 6. Merge audio (build dubbed track + mux into video)
    # ================================================================== #
    def on_merge_audio(self):
        if not getattr(self, "_line_audio_paths", None):
            self._warn("Generate voice for subtitle lines first.")
            return
        missing = [str(index + 1) for index, line in enumerate(self.subtitle_lines)
                   if not getattr(line, "keep_original_audio", False) and (line.khmer_text or line.source_text).strip()
                   and (index >= len(self._line_audio_paths) or not self._line_audio_paths[index]
                        or not os.path.isfile(self._line_audio_paths[index]))]
        if missing:
            self._warn("សំឡេងមិនទាន់រួចនៅបន្ទាត់៖ " + ", ".join(missing)
                       + "\nចុច Generate Voice ដើម្បីបន្ត មុនពេល Merge Audio។")
            return
        if not self.video_path:
            self._warn("No video imported.")
            return

        segments = [
            (line.start, line.end, path)
            for line, path in zip(self.subtitle_lines, self._line_audio_paths)
            if path and not line.keep_original_audio
        ]
        self._sync_row_map = [row for row, path in enumerate(self._line_audio_paths) if path]
        self._run_task(
            self._build_track_for_video, segments, self.video_path,
            on_done=self._on_merge_audio_done,
            busy_text="Merging dubbed audio clips..."
        )

    def _build_track_for_video(self, segments, video_path, progress_cb=None):
        total_duration = self.video_proc.get_duration(video_path)
        raw_cap = db.get_setting("max_sync_tempo", "")
        kwargs = {"progress_cb": progress_cb}
        if isinstance(raw_cap, str) and raw_cap.strip():
            try:
                cap = float(raw_cap.strip())
                if cap >= 1.0:
                    kwargs["max_tempo"] = cap
            except ValueError:
                pass
        return self.video_proc.build_dubbed_track(segments, total_duration, **kwargs)

    def _on_merge_audio_done(self, dubbed_audio_path):
        self._dubbed_audio_path = dubbed_audio_path
        self._exported_video_path = None
        self._preview_video_path = None
        for line, path in zip(self.subtitle_lines, self._line_audio_paths):
            if path:
                line.status = "Synchronized"
        self._refresh_subtitle_table()
        self.log(f"Dubbed audio track ready: {dubbed_audio_path}")
        self._start_video_preview()

    def _start_video_preview(self):
        """Create a playable video with the new audio, without a save dialog."""
        audio_path = getattr(self, "_dubbed_audio_path", None)
        if not self.video_path or not audio_path or not os.path.isfile(audio_path):
            self._warn("Import a video and merge its generated voices before previewing.")
            return
        self.player.stop()
        directory = os.path.join(AUDIO_DIR, "previews")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"preview_{uuid.uuid4().hex}.mp4")
        srt_path = os.path.splitext(path)[0] + ".srt"
        try:
            self.subgen.export_srt(
                self.subtitle_lines, srt_path,
                use_khmer=(self.caption_language() == "km"),
                use_english=(self.caption_language() == "en"),
                limit_to_next_start=True,
            )
        except (OSError, ValueError) as exc:
            self._warn(f"Could not prepare synchronized preview subtitles: {exc}")
            return
        self._pending_preview_path = path
        self._preview_files.add(path)
        self._preview_files.add(srt_path)
        burn = self.chk_burn_subtitles.isChecked()
        if burn:
            self._burned_caption_paths.add(os.path.abspath(path))
        self._run_task(
            self.video_proc.merge_audio_into_video, self.video_path, audio_path, path,
            extra_kwargs={"burn_subtitles": burn, "srt_path": srt_path, "normalize_audio": False,
                          **self._background_mix_kwargs(), **self._video_mask_kwargs(),
                          **self._video_format_kwargs(), **self._timeline_mix_kwargs(),
                          **self._overlay_kwargs(), **self._caption_kwargs()},
            on_done=self._on_video_preview_done,
            busy_text="Preparing dubbed video preview…",
        )

    def _on_video_preview_done(self, path):
        self._pending_preview_path = None
        self._preview_video_path = path
        self._ready_preview_signature = self._current_dub_signature()
        if any(b.enabled for b in self.motion_banners()):
            self._baked_banner_paths.add(os.path.abspath(path))
        if self.timeline.sound_clips:
            self.timeline.audio_preview.mark_baked(path)
        self._load_player(path)
        self.log("Dubbed video ready — playing automatically.")
        # The player has switched sources. Remove superseded preview files;
        # files still held by Windows are retried on the next preview.
        self._cleanup_preview_files(keep=path)

    def _cleanup_preview_files(self, keep=None):
        for path in list(self._preview_files):
            if path == keep:
                continue
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError:
                continue
            self._preview_files.discard(path)
            self._burned_caption_paths.discard(os.path.abspath(path))
            self._baked_banner_paths.discard(os.path.abspath(path))

    # ================================================================== #
    # 7. Preview dubbed
    # ================================================================== #
    def on_preview_dubbed(self):
        if self.timeline.sound_clips and not self._dubbed_audio_path:
            self._start_sound_preview()
            return
        # Priority 1: preview the fully exported video (video + dubbed audio)
        if getattr(self, "_exported_video_path", None) and \
                os.path.exists(self._exported_video_path):
            self._load_player(self._exported_video_path)
            self.log("Previewing exported dubbed video.")
            return

        path = getattr(self, "_preview_video_path", None)
        if path and os.path.isfile(path):
            self._load_player(path)
            self.log("Previewing dubbed video.")
            return

        # A merged WAV alone has no video frames; mux a preview first.
        path = getattr(self, "_dubbed_audio_path", None)
        if path and os.path.exists(path):
            self._start_video_preview()
            return

        if self.video_path and (self.subtitle_lines or self._overlay_kwargs()):
            self._start_sound_preview()
            return
        self._warn(
            "Nothing to preview yet.\n\n"
            "• Click 'Merge Audio' to build the dubbed track first.\n"
            "• Or click 'Export Video' to create the full dubbed video."
        )

    def _sync_audio_output_device(self):
        """Follow Windows default audio output (speakers / headphones / Bluetooth)."""
        default_device = QMediaDevices.defaultAudioOutput()
        if not default_device.isNull() and self.audio_output.device() != default_device:
            self.audio_output.setDevice(default_device)
        if hasattr(self, "timeline") and hasattr(self.timeline, "audio_preview"):
            self.timeline.audio_preview.sync_device()

    def _ensure_active_audio_track(self):
        tracks = self.player.audioTracks()
        active = self.player.activeAudioTrack()
        if isinstance(tracks, (list, tuple)) and tracks and isinstance(active, int) and active < 0:
            self.player.setActiveAudioTrack(0)

    def _on_player_tracks_changed(self):
        self.player.setActiveSubtitleTrack(-1)
        self._ensure_active_audio_track()

    def _toggle_preview_playback(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self._sync_audio_output_device()
            self._ensure_active_audio_track()
            self.player.play()

    def _load_player(self, path: str):
        """Load a media file into the player and start playback."""
        self._sync_audio_output_device()
        url = QUrl.fromLocalFile(os.path.abspath(path))
        self.no_video_label.setText(f"Loading: {os.path.basename(path)}")
        self.no_video_label.setStyleSheet("color:#8ea0bb; font-size:11px;")
        self.player.setSource(url)
        self._ensure_active_audio_track()
        self._show_dubbed_subtitles = (
            bool(self.subtitle_lines) and os.path.abspath(path) not in self._burned_caption_paths
        )
        self._update_subtitle_overlay(0)
        self.player.play()

    def _on_player_state_changed(self, state):
        if self.player.error() != QMediaPlayer.Error.NoError:
            return
        name = self.player.source().fileName()
        if not name:
            return
        if state == QMediaPlayer.PlaybackState.PlayingState:
            label, color = "Playing", "#7ee787"
        elif state == QMediaPlayer.PlaybackState.PausedState:
            label, color = "Paused", "#8ea0bb"
        else:
            label, color = "Stopped", "#8ea0bb"
        self.no_video_label.setText(f"{label}: {name}")
        self.no_video_label.setStyleSheet(f"color:{color}; font-size:11px;")

    def _on_player_error(self, error, message):
        if error == QMediaPlayer.Error.NoError:
            return
        message = message or self.player.errorString() or "The video could not be played."
        self.no_video_label.setText("Preview failed: " + message)
        self.no_video_label.setStyleSheet("color:#e35d6a; font-size:11px;")
        self.log("Video preview error: " + message)

    def _update_playback_time(self, *_):
        def timestamp(milliseconds):
            seconds = max(0, milliseconds // 1000)
            return f"{seconds // 60:02d}:{seconds % 60:02d}"
        self.timeline_time_label.setText(
            f"{timestamp(self.player.position())} / {timestamp(self.player.duration())}"
        )
        def clock(milliseconds):
            seconds = max(0, milliseconds // 1000)
            return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}.{milliseconds % 1000:03d}"
        self.preview_time_label.setText(
            f"{clock(self.player.position())} / {clock(self.player.duration())}"
        )
        if hasattr(self, "media_duration_badge") and self.player.duration() > 0:
            self.media_duration_badge.setText(timestamp(self.player.duration()))
            self.media_duration_badge.adjustSize()

    def _on_media_duration_changed(self, duration_ms):
        if duration_ms <= 0:
            return
        dur_sec = duration_ms / 1000.0
        if not self._motion_dirty and hasattr(self, "motion_end_edit"):
            self.motion_end_edit.blockSignals(True)
            self.motion_end_edit.setText(format_timecode_hms(min(dur_sec, max(10.0, dur_sec * 0.4))))
            self.motion_end_edit.blockSignals(False)
        if not self._promo_dirty and hasattr(self, "promo_end_edit"):
            self.promo_end_edit.blockSignals(True)
            self.promo_end_edit.setText(format_timecode_hms(min(dur_sec, max(10.0, dur_sec * 0.4))))
            self.promo_end_edit.blockSignals(False)
        self.timeline.canvas.update()
        self._update_media_thumbnail()

    def _update_media_thumbnail(self):
        if not hasattr(self, "media_thumb_label") or not self.video_path:
            return
        frame = getattr(self.video_widget, "_frame", None)
        if frame is not None and frame.isValid():
            img = frame.toImage()
            if not img.isNull():
                pix = QPixmap.fromImage(img).scaled(
                    self.media_thumb_label.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.media_thumb_label.setPixmap(pix)
                return
        if not self.timeline.filmstrip.isNull():
            cell_w = max(1, self.timeline.filmstrip.width() // 16)
            pix = self.timeline.filmstrip.copy(0, 0, cell_w, self.timeline.filmstrip.height()).scaled(
                self.media_thumb_label.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.media_thumb_label.setPixmap(pix)

    def _select_preview_source(self, index: int, *, load: bool = True):
        if hasattr(self, "preview_source"):
            self.preview_source.blockSignals(True)
            self.preview_source.setCurrentIndex(1 if index else 0)
            self.preview_source.blockSignals(False)
        if hasattr(self, "btn_source_original") and hasattr(self, "btn_source_dubbed"):
            self.btn_source_original.blockSignals(True)
            self.btn_source_dubbed.blockSignals(True)
            self.btn_source_original.setChecked(index == 0)
            self.btn_source_dubbed.setChecked(index == 1)
            self.btn_source_original.blockSignals(False)
            self.btn_source_dubbed.blockSignals(False)
        if not load:
            return
        if index:
            self.on_preview_dubbed()
        elif self.video_path:
            self._load_player(self.video_path)

    def caption_language(self) -> str:
        if hasattr(self, "caption_language_combo"):
            return normalize_caption_language(self.caption_language_combo.currentData())
        return DEFAULT_CAPTION_LANGUAGE

    def caption_style(self) -> str:
        if hasattr(self, "caption_style_combo"):
            return normalize_caption_style(self.caption_style_combo.currentData())
        return DEFAULT_CAPTION_STYLE

    def _caption_kwargs(self) -> dict:
        options = {
            "caption_style": self.caption_style(),
            "caption_language": self.caption_language(),
        }
        if getattr(self, "_caption_custom_pos", None) is not None:
            options["caption_position"] = self._caption_custom_pos
            if getattr(self, "_caption_custom_ref_ratio", None):
                options["caption_ref_ratio"] = self._caption_custom_ref_ratio
        return options

    def _current_preview_canvas_ratio(self) -> float | None:
        rect = self.video_widget.geometry() if hasattr(self, "video_widget") else None
        if rect is not None and rect.width() > 0 and rect.height() > 0:
            return round(rect.width() / rect.height(), 6)
        return None

    def _load_saved_caption_position(self):
        raw_x = db.get_setting("caption_custom_x", "")
        raw_y = db.get_setting("caption_custom_y", "")
        if not raw_x or not raw_y:
            return None, None
        pos = normalize_caption_position((raw_x, raw_y))
        if pos is None:
            return None, None
        raw_ref = db.get_setting("caption_custom_ref_ratio", "")
        ref_ratio = None
        if raw_ref:
            try:
                val = float(raw_ref)
                if math.isfinite(val) and 0.2 <= val <= 5.0:
                    ref_ratio = val
            except ValueError:
                pass
        return pos, ref_ratio

    def _update_caption_position_label(self):
        if not hasattr(self, "caption_position_label"):
            return
        pos = getattr(self, "_caption_custom_pos", None)
        if pos is None:
            self.caption_position_label.setText("Auto (drag)")
            if hasattr(self, "btn_reset_caption_pos"):
                self.btn_reset_caption_pos.setEnabled(False)
        else:
            self.caption_position_label.setText(f"X {round(pos[0] * 100)}%, Y {round(pos[1] * 100)}%")
            if hasattr(self, "btn_reset_caption_pos"):
                self.btn_reset_caption_pos.setEnabled(True)

    def _on_caption_position_dragged(self, x: float, y: float):
        pos = normalize_caption_position((x, y))
        if pos is None:
            return
        ref_ratio = self._current_preview_canvas_ratio()
        self._caption_custom_pos = pos
        self._caption_custom_ref_ratio = ref_ratio
        stage = self.subtitle_overlay.parentWidget()
        stage.caption_custom_pos = pos
        stage.caption_custom_ref_ratio = ref_ratio
        self._update_caption_position_label()
        stage.update_captions()

    def _on_caption_position_committed(self, x: float, y: float):
        pos = normalize_caption_position((x, y))
        if pos is None:
            return
        ref_ratio = self._current_preview_canvas_ratio()
        self._caption_custom_pos = pos
        self._caption_custom_ref_ratio = ref_ratio
        stage = self.subtitle_overlay.parentWidget()
        stage.caption_custom_pos = pos
        stage.caption_custom_ref_ratio = ref_ratio
        db.save_setting("caption_custom_x", f"{pos[0]:.4f}")
        db.save_setting("caption_custom_y", f"{pos[1]:.4f}")
        db.save_setting("caption_custom_ref_ratio", f"{ref_ratio:.6f}" if ref_ratio else "")
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        self._update_caption_position_label()
        stage.update_captions()
        self.log(f"Subtitle position updated: X {round(pos[0] * 100)}%, Y {round(pos[1] * 100)}%.")

    def _reset_caption_position(self):
        self._caption_custom_pos = None
        self._caption_custom_ref_ratio = None
        stage = self.subtitle_overlay.parentWidget()
        stage.caption_custom_pos = None
        stage.caption_custom_ref_ratio = None
        db.save_setting("caption_custom_x", "")
        db.save_setting("caption_custom_y", "")
        db.save_setting("caption_custom_ref_ratio", "")
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        self._update_caption_position_label()
        stage.update_captions()
        self.log("Subtitle position reset to Auto.")

    def _caption_text_for_line(self, line) -> str:
        if getattr(line, "keep_original_audio", False):
            return line.source_text
        if self.caption_language() == "en":
            return getattr(line, "english_text", "") or line.source_text or line.khmer_text
        return line.khmer_text or line.source_text

    def _english_rows_needing_translation(self) -> list[int]:
        if not self.subtitle_lines or self.translator is None:
            return []
        rows = []
        for idx, line in enumerate(self.subtitle_lines):
            if getattr(line, "keep_original_audio", False):
                continue
            if getattr(line, "english_text", ""):
                continue
            candidate = (line.source_text or line.khmer_text or "").strip()
            if candidate and needs_english_translation(candidate):
                rows.append(idx)
        return rows

    def _ensure_english_subtitles(self, on_ready=None) -> bool:
        """Translate non-English subtitle lines to English when 'Subtitle English' is selected.

        Returns True if ready immediately, False if a background translation job was started.
        """
        if self.caption_language() != "en":
            return True
        pending_rows = self._english_rows_needing_translation()
        if not pending_rows:
            return True
        if self._worker is not None:
            return False
        texts = [(self.subtitle_lines[i].source_text or self.subtitle_lines[i].khmer_text or "").strip()
                 for i in pending_rows]
        source_lang = Translator.normalize_source_lang(self.detected_language or "auto")

        def _apply_english(translated):
            updated = 0
            for row_idx, en_text in zip(pending_rows, translated):
                if row_idx < len(self.subtitle_lines) and en_text and not needs_english_translation(en_text):
                    self.subtitle_lines[row_idx].english_text = en_text
                    updated += 1
            self._ready_preview_signature = None
            self._preview_video_path = None
            if hasattr(self, "player"):
                self._update_subtitle_overlay(self.player.position())
            self.log(f"Translated {updated}/{len(pending_rows)} subtitle line(s) to English.")
            if on_ready is not None:
                on_ready()

        self._run_task(
            self.translator.translate_to_english_batch, texts,
            on_done=_apply_english,
            busy_text="Translating subtitles to English…",
            extra_kwargs={"source_lang": source_lang},
        )
        return False

    def _update_subtitle_overlay(self, position_ms):
        text = ""
        chunk = None
        word_idx = -1
        position = position_ms / 1000.0
        if self._show_dubbed_subtitles and self._subtitle_starts:
            index = bisect.bisect_right(self._subtitle_starts, position) - 1
            if index >= 0:
                line = self._subtitle_order[index]
                if line.start <= position < line.end:
                    full_text = self._caption_text_for_line(line)
                    chunk, word_idx = active_caption_chunk(full_text, line.start, line.end, position)
                    if chunk is not None:
                        text = chunk.text
                        tight = _needs_tight_join(full_text, chunk.words)
                        self.subtitle_overlay.set_caption_state(
                            text,
                            style_id=self.caption_style(),
                            anim_elapsed=max(0.0, position - chunk.start),
                            chunk_duration=max(0.05, chunk.end - chunk.start),
                            words=chunk.words,
                            active_word_index=word_idx,
                            tight_join=tight,
                        )
        if not text and self.subtitle_overlay.text():
            self.subtitle_overlay.setText("")
        self.subtitle_overlay.setVisible(bool(text))

    def _on_caption_frame_changed(self):
        size = self.video_widget.display_frame_size()
        if size.isEmpty():
            return
        source = self.player.source().toLocalFile()
        if self.video_path and source and os.path.abspath(source) == os.path.abspath(self.video_path):
            self._caption_source_size = (size.width(), size.height())
        masks = self._video_mask_kwargs().get("video_masks", ())
        output_size = (size.width(), size.height())
        source_size = self._caption_source_size or output_size
        anchor = caption_anchor(masks, source_size, output_size, self.video_fit_combo.currentData())
        stage = self.subtitle_overlay.parentWidget()
        stage.caption_anchor = anchor
        self._refresh_overlays()
        self._update_media_thumbnail()

    def _on_caption_settings_changed(self, *_):
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        enabled = self.chk_burn_subtitles.isChecked()
        if hasattr(self, "caption_options_widget"):
            self.caption_options_widget.setEnabled(enabled)
        lang = self.caption_language()
        style = self.caption_style()
        db.save_setting("caption_language", lang)
        db.save_setting("caption_style", style)
        if hasattr(self, "player"):
            self._update_subtitle_overlay(self.player.position())
        lang_label = "English" if lang == "en" else "Khmer"
        self.log(f"Subtitle setting updated ({lang_label}, style: {style}).")
        if enabled and lang == "en":
            self._ensure_english_subtitles()

    def _current_dub_signature(self):
        try:
            paths = self._line_audio_paths
            if not self.video_path or len(paths) != len(self.subtitle_lines):
                return None
            def file_signature(path):
                if not path:
                    return None
                info = os.stat(path)
                return [os.path.abspath(path), info.st_size, info.st_mtime_ns]
            payload = [file_signature(self.video_path),
                       [[line.start, line.end, line.source_text, line.khmer_text, getattr(line, "english_text", ""),
                         line.keep_original_audio, file_signature(path)]
                        for line, path in zip(self.subtitle_lines, paths)],
                       self._background_mix_kwargs(), self._video_mask_kwargs(),
                       self._video_format_kwargs(), self.chk_burn_subtitles.isChecked(),
                       self._caption_kwargs(),
                       self._timeline_mix_kwargs(),
                       self._overlay_kwargs(),
                       [file_signature(clip.source) for clip in self.timeline.sound_clips]]
            return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
        except OSError:
            return None

    def _background_mix_kwargs(self):
        options = {}
        originals = [(line.start, line.end) for line in self.subtitle_lines
                     if line.keep_original_audio and line.end != line.start]
        if originals:
            options["original_audio_ranges"] = originals
        if self.chk_preserve_background.isChecked():
            options.update(preserve_background=True,
                           background_volume=self.background_volume_spin.value() / 100.0)
            from modules.voice_catalog import PROFILE_PREFIX
            if self.voice_combo.currentText().startswith(PROFILE_PREFIX) or any(
                    line.voice.startswith(PROFILE_PREFIX) for line in self.subtitle_lines):
                options["duck_background"] = True
            if self.chk_preserve_original_gaps.isChecked():
                options["dialogue_intervals"] = [(line.start, line.end) for line in self.subtitle_lines
                                                  if not line.keep_original_audio
                                                  and line.end != line.start
                                                  and (line.khmer_text or line.source_text).strip()]
        return options

    def _timeline_mix_kwargs(self):
        from dataclasses import asdict
        clips = self.timeline.sound_clips
        return {"sound_effects": [asdict(clip) for clip in clips]} if clips else {}

    def _on_timeline_edited(self, subtitles_changed=False):
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        if subtitles_changed:
            self._dubbed_audio_path = None
            self._refresh_subtitle_table()
        source = self.player.source().toLocalFile()
        if source and os.path.abspath(source) in self.timeline.audio_preview.baked_sources and self.video_path:
            position = self.player.position()
            playing = self.player.isPlaying()
            self._load_player(self.video_path)
            self.player.setPosition(position)
            if not playing:
                self.player.pause()
        self.timeline.audio_preview.sync()

    def _start_sound_preview(self):
        if not self.video_path:
            self._warn("Import a video before previewing the sound timeline.")
            return
        directory = os.path.join(AUDIO_DIR, "previews")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "sounds_" + uuid.uuid4().hex + ".mp4")
        self._pending_preview_path = path
        self._preview_files.add(path)
        self.player.pause()
        captions = {}
        if self.subtitle_lines:
            srt_path = os.path.splitext(path)[0] + ".srt"
            try:
                self.subgen.export_srt(
                    self.subtitle_lines, srt_path,
                    use_khmer=(self.caption_language() == "km"),
                    use_english=(self.caption_language() == "en"),
                    limit_to_next_start=True,
                )
            except (OSError, ValueError) as exc:
                self._warn(f"Could not prepare subtitles: {exc}")
                return
            self._preview_files.add(srt_path)
            burn = self.chk_burn_subtitles.isChecked()
            captions = {"srt_path": srt_path, "burn_subtitles": burn, **self._caption_kwargs()}
            if burn:
                self._burned_caption_paths.add(os.path.abspath(path))
        self._run_task(
            self.video_proc.export_timeline_video, self.video_path, path,
            extra_kwargs={**self._timeline_mix_kwargs(), **self._video_mask_kwargs(),
                          **self._video_format_kwargs(), **self._overlay_kwargs(), **captions},
            on_done=self._on_video_preview_done, busy_text="Preparing sound timeline preview…",
        )

    def current_text_motion(self) -> TextMotionConfig:
        if not hasattr(self, "chk_text_motion"):
            return TextMotionConfig()
        direction = next((k for k, b in self.motion_dir_buttons.items() if b.isChecked()), "right")
        start = parse_timecode_seconds(self.motion_start_edit.text(), 0.0)
        end = parse_timecode_seconds(self.motion_end_edit.text(), start + 10.0)
        return TextMotionConfig(
            enabled=self.chk_text_motion.isChecked(),
            text=self.motion_text_edit.text(),
            direction=direction,
            speed=self.motion_speed_slider.value(),
            opacity_pct=self.motion_opacity_slider.value(),
            start=start,
            end=end,
        ).validated()

    def current_product_promo(self) -> ProductPromoConfig:
        if not hasattr(self, "chk_product_promo"):
            return ProductPromoConfig()
        start = parse_timecode_seconds(self.promo_start_edit.text(), 0.0)
        end = parse_timecode_seconds(self.promo_end_edit.text(), start + 10.0)
        return ProductPromoConfig(
            enabled=self.chk_product_promo.isChecked(),
            image_path=self._promo_image_path,
            title="",
            position=self.promo_position_combo.currentText(),
            width_pct=self.promo_size_slider.value(),
            opacity_pct=self.promo_opacity_slider.value(),
            start=start,
            end=end,
        ).validated()

    def update_motion_window(self, start: float, end: float):
        if not hasattr(self, "motion_start_edit"):
            return
        self._motion_dirty = True
        self.motion_start_edit.blockSignals(True)
        self.motion_end_edit.blockSignals(True)
        self.motion_start_edit.setText(format_timecode_hms(start))
        self.motion_end_edit.setText(format_timecode_hms(max(start + 0.5, end)))
        self.motion_start_edit.blockSignals(False)
        self.motion_end_edit.blockSignals(False)
        self._refresh_overlays()

    def update_promo_window(self, start: float, end: float):
        if not hasattr(self, "promo_start_edit"):
            return
        self._promo_dirty = True
        self.promo_start_edit.blockSignals(True)
        self.promo_end_edit.blockSignals(True)
        self.promo_start_edit.setText(format_timecode_hms(start))
        self.promo_end_edit.setText(format_timecode_hms(max(start + 0.5, end)))
        self.promo_start_edit.blockSignals(False)
        self.promo_end_edit.blockSignals(False)
        self._refresh_overlays()

    def _overlay_kwargs(self) -> dict:
        kwargs = {}
        motion = self.current_text_motion()
        if motion.enabled:
            kwargs["text_motion"] = motion.to_dict()
        promo = self.current_product_promo()
        if promo.enabled:
            kwargs["product_promo"] = promo.to_dict()
        banner = self.current_motion_banner()
        if any(b.enabled for b in self.motion_banners()):
            kwargs["motion_banner"] = banner.to_dict()
        return kwargs

    def current_motion_banner(self):
        from dataclasses import replace
        return replace(self.banner_panel.config(), copies=tuple(self._banner_copies))

    def motion_banners(self):
        from modules.motion_banner import banner_instances
        return banner_instances(self.current_motion_banner())

    def duplicate_banner(self, key):
        config = self.motion_banners()[key]
        self._banner_copies.append(config.to_dict())
        return len(self._banner_copies)

    def _begin_banner_drag(self, key):
        self._banner_drag_before = self.timeline.snapshot()
        self._banner_drag_playing = self.player.isPlaying()
        self.player.pause()
        self.timeline.selection = ("banner", key)

    def _move_banner_preview(self, key, x, y, ratio):
        if key == 0:
            panel = self.banner_panel
            panel.custom_position = (x, y, ratio)
            panel.position.blockSignals(True)
            panel.position.setCurrentText("Custom (drag)")
            panel.position.blockSignals(False)
        else:
            self._banner_copies[key - 1] = dict(self._banner_copies[key - 1], position="Custom (drag)", x_ratio=x, y_ratio=y, canvas_ratio=ratio)
        self._on_banner_changed()

    def _finish_banner_drag(self):
        before = getattr(self, "_banner_drag_before", None)
        if before is not None:
            self.timeline.commit(before)
            self._banner_drag_before = None
        if getattr(self, "_banner_drag_playing", False):
            self.player.play()

    def set_banner_window(self, key, start, end):
        if key == 0:
            self.update_banner_window(start, end)
        else:
            self._banner_copies[key - 1] = dict(self._banner_copies[key - 1], start=start, end=end)
            self._on_banner_changed()

    def on_preview_subtitle_line(self, row):
        if 0 <= row < len(self.subtitle_lines):
            self.player.setPosition(round(self.subtitle_lines[row].start * 1000))
            self.player.play()

    def _on_banner_changed(self, *_):
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        source = self.player.source().toLocalFile()
        if source and os.path.abspath(source) in self._baked_banner_paths and self.video_path:
            position, playing = self.player.position(), self.player.isPlaying()
            self._load_player(self.video_path)
            self.player.setPosition(position)
            if not playing:
                self.player.pause()
        if hasattr(self, "timeline"):
            self._refresh_overlays()
            self.timeline.canvas.update()

    def update_banner_window(self, start, end):
        self.banner_panel.update_window(start, end)

    def on_preview_banner(self):
        if self.banner_panel.preview.isChecked():
            self.banner_panel.enabled.setChecked(True)
        self._on_banner_changed()

    def on_upload_banner_images(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Select product images", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if paths:
            pix = QPixmap(paths[0])
            if pix.isNull():
                self._warn("This image could not be opened.")
                return
            self.banner_panel.set_finished_banner("")
            self.banner_panel.image_paths = tuple(paths)
            self.banner_panel.thumbnail.setPixmap(pix.scaled(self.banner_panel.thumbnail.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            self.banner_panel.enabled.setChecked(True)
            self._on_banner_changed()

    def on_upload_finished_banner(self):
        from modules.motion_banner import (
            detect_background_color, is_video_path, key_background_qimage,
            load_banner_video_frame, probe_video_info,
        )
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Upload banner image or video",
            "",
            "Banners (Images & Videos) (*.png *.jpg *.jpeg *.webp *.bmp *.mp4 *.mov *.mkv *.avi *.webm *.m4v);;"
            "Images (*.png *.jpg *.jpeg *.webp *.bmp);;"
            "Videos (*.mp4 *.mov *.mkv *.avi *.webm *.m4v)",
        )
        if not path:
            return
        panel = self.banner_panel
        if is_video_path(path):
            vw, vh, duration = probe_video_info(path)
            frame = load_banner_video_frame(path, 0.0) if (vw > 0 and vh > 0) else QPixmap().toImage()
            if vw <= 0 or vh <= 0 or frame.isNull():
                self._warn("This banner video could not be opened. Choose a valid MP4, MOV, MKV, AVI, or WebM video.")
                return
            color_hex, uniformity = detect_background_color(frame)
            auto_remove = uniformity >= 0.45 and bool(color_hex)
            panel.set_finished_banner_video(path, bg_color=color_hex, auto_remove=auto_remove)
            if duration >= 0.5:
                start_sec = parse_timecode_seconds(panel.start.text(), 0.0)
                panel.end.blockSignals(True)
                panel.end.setText(format_timecode_hms(start_sec + duration))
                panel.end.blockSignals(False)
            preview = key_background_qimage(frame, color_hex) if auto_remove else frame
            panel.thumbnail.setPixmap(QPixmap.fromImage(preview).scaled(
                panel.thumbnail.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            ))
            panel.thumbnail.setToolTip(path)
            panel.enabled.setChecked(True)
            self._on_banner_changed()
            if auto_remove:
                self.log(f"Uploaded banner video: {os.path.basename(path)} (auto-removed BG {color_hex})")
            else:
                self.log(f"Uploaded banner video: {os.path.basename(path)}")
            return
        pix = QPixmap(path)
        if pix.isNull():
            self._warn("This banner image could not be opened. Choose a PNG, JPG, WebP, BMP image or MP4/MOV/WebM video.")
            return
        color_hex, _ = detect_background_color(pix.toImage())
        panel.set_finished_banner(path, bg_color=color_hex, auto_remove=False)
        panel.thumbnail.setPixmap(pix.scaled(panel.thumbnail.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        panel.thumbnail.setToolTip(path)
        panel.enabled.setChecked(True)
        self._on_banner_changed()
        self.log("Uploaded finished banner: " + os.path.basename(path))

    def on_upload_banner_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select banner logo", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if path and not QPixmap(path).isNull():
            self.banner_panel.logo_path = path
            self._on_banner_changed()

    def _refresh_overlays(self, position_ms=None):
        if not hasattr(self, "preview_stage"):
            return
        pos_sec = (self.player.position() if position_ms is None else position_ms) / 1000.0
        banner = self.current_motion_banner()
        source = self.player.source().toLocalFile()
        baked_banner = bool(source and os.path.abspath(source) in self._baked_banner_paths)
        self.preview_stage.set_overlays(
            pos_sec,
            self.current_text_motion(),
            self.current_product_promo(),
            force_motion=self._preview_motion_active,
            force_promo=self._preview_promo_active,
            banner_cfg=banner,
            force_banner=self.banner_panel.preview.isChecked() and not baked_banner,
            baked_banner=baked_banner,
        )

    def _on_motion_speed_changed(self, value: int):
        self.motion_speed_badge.setText(f"{value} px/s")
        self._on_motion_changed()

    def _on_motion_opacity_changed(self, value: int):
        self.motion_opacity_badge.setText(f"{value}%")
        self._on_motion_changed()

    def _on_motion_changed(self, *_):
        self._motion_dirty = True
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        self._refresh_overlays()
        self.timeline.canvas.update()

    def _on_promo_slider_changed(self, *_):
        self.promo_size_badge.setText(f"{self.promo_size_slider.value()}% width")
        self.promo_opacity_badge.setText(f"{self.promo_opacity_slider.value()}%")
        self._on_promo_changed()

    def _on_promo_changed(self, *_):
        self._promo_dirty = True
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        self._refresh_overlays()
        self.timeline.canvas.update()

    def on_upload_promo_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select logo image", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if not path:
            return
        self._promo_image_path = path
        pix = QPixmap(path)
        if not pix.isNull():
            self.promo_thumb_label.setPixmap(
                pix.scaled(
                    self.promo_thumb_label.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.promo_thumb_label.setText("")
        if not self.chk_product_promo.isChecked():
            self.chk_product_promo.setChecked(True)
        else:
            self._on_promo_changed()
        self.log(f"Logo image loaded: {os.path.basename(path)}")

    def on_preview_motion(self):
        checked = self.btn_preview_motion.isChecked()
        self._preview_motion_active = checked
        if checked and not self.chk_text_motion.isChecked():
            self.chk_text_motion.setChecked(True)
        self._refresh_overlays()
        if checked and self.video_path:
            cfg = self.current_text_motion()
            self.player.setPosition(round(cfg.start * 1000))
            self.player.play()
        elif not checked and self.player.isPlaying():
            self.player.pause()

    def on_preview_promo(self):
        checked = self.btn_preview_promo.isChecked()
        self._preview_promo_active = checked
        if checked and not self.chk_product_promo.isChecked():
            self.chk_product_promo.setChecked(True)
        self._refresh_overlays()
        if checked and self.video_path:
            cfg = self.current_product_promo()
            self.player.setPosition(round(cfg.start * 1000))
            self.player.play()
        elif not checked and self.player.isPlaying():
            self.player.pause()

    def _video_mask_kwargs(self):
        if not self.chk_video_masks.isChecked() or not self._video_masks:
            return {}
        return {"video_masks": [mask.to_dict() for mask in self._video_masks]}

    def _video_format_kwargs(self):
        size = self.video_format_picker.video_size
        if size is None:
            custom = next((cfg for cfg in self.motion_banners() if cfg.enabled and cfg.position == "Custom (drag)" and cfg.canvas_ratio > 0), None)
            if custom:
                source = self.video_widget.display_frame_size()
                width = max(16, min(1080, source.width() or 1080)) // 2 * 2
                size = (width, max(16, round(width / custom.canvas_ratio / 2) * 2))
                return {"video_size": size, "video_fit": "fit"}
            return {}
        return {"video_size": size, "video_fit": self.video_fit_combo.currentData()}

    def _on_video_format_changed(self, *_):
        size = self.video_format_picker.video_size
        self.video_fit_combo.setEnabled(size is not None)
        self.video_format_summary.setText(
            f"{size[0]} × {size[1]} px" if size else "Original video size"
        )
        self._on_background_settings_changed()
        if self.video_path:
            self._load_player(self.video_path)
            self.player.pause()
        self.log("Video size updated. Click Preview Size to view the result.")

    def on_preview_video_format(self):
        if self.timeline.sound_clips:
            self.on_preview_dubbed()
            return
        if not self.video_path:
            self._warn("Import a video before previewing its size.")
            return
        if self._dubbed_audio_path and os.path.isfile(self._dubbed_audio_path):
            self._start_video_preview()
            return
        self.player.stop()
        directory = os.path.join(AUDIO_DIR, "previews")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"format_{uuid.uuid4().hex}.mp4")
        self._pending_preview_path = path
        self._preview_files.add(path)
        self._run_task(
            self.video_proc.export_formatted_video, self.video_path, path,
            extra_kwargs={**self._video_format_kwargs(), **self._video_mask_kwargs()},
            on_done=self._on_format_preview_done, busy_text="Preparing video size preview…",
        )

    def _on_format_preview_done(self, path):
        self._pending_preview_path = None
        self._load_player(path)
        self._cleanup_preview_files(keep=path)
        self.log("Video size preview ready — playing with original audio.")

    def on_export_video_format(self):
        if self.timeline.sound_clips:
            self.on_export_video()
            return
        if not self.video_path:
            self._warn("Import a video before exporting.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export resized video (original audio)", "resized_output.mp4", "MP4 Video (*.mp4)"
        )
        if not path:
            return
        self._run_task(
            self.video_proc.export_formatted_video, self.video_path, path,
            extra_kwargs={**self._video_format_kwargs(), **self._video_mask_kwargs()},
            on_done=self._on_masked_export_done, busy_text="Exporting resized video…",
        )

    def _on_mask_settings_changed(self, *_):
        self.mask_summary.setText(
            f"{len(self._video_masks)} region(s) • "
            + ("enabled" if self.chk_video_masks.isChecked() else "disabled")
        )
        self._on_background_settings_changed()
        # Show the source rather than leaving an outdated processed frame visible.
        if self.video_path:
            self._load_player(self.video_path)
            self.player.pause()

    def on_edit_video_masks(self):
        if not self.video_path:
            self._warn("Import a video before configuring subtitle or logo covers.")
            return
        self.player.pause()
        dialog = VideoMaskDialog(self.video_proc, self.video_path, self._video_masks,
                                 self.player.position() / 1000.0, self)
        if dialog.exec() == VideoMaskDialog.DialogCode.Accepted:
            self._video_masks = list(dialog.masks)
            self.chk_video_masks.blockSignals(True)
            self.chk_video_masks.setChecked(bool(self._video_masks))
            self.chk_video_masks.blockSignals(False)
            self._on_mask_settings_changed()
            self.log(f"Updated {len(self._video_masks)} subtitle/logo cover region(s).")
        dialog.deleteLater()

    def on_export_masked_video(self):
        if not self.video_path or not self._video_mask_kwargs():
            self._warn("Import a video, add cover regions with Edit Masks, and enable them first.")
            return
        if self.timeline.sound_clips:
            self.on_export_video()
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Export masked video (original audio)", "masked_output.mp4", "MP4 Video (*.mp4)"
        )
        if not out_path:
            return
        self._run_task(self.video_proc.export_masked_video, self.video_path, out_path,
                       extra_kwargs={**self._video_mask_kwargs(), **self._video_format_kwargs()},
                       on_done=self._on_masked_export_done,
                       busy_text="Exporting video with subtitle/logo covers…")

    def _on_masked_export_done(self, path):
        db.save_export_record("mp4", path, self.project_id)
        self._load_player(path)
        self.log(f"Video exported with original audio: {path}")
        QMessageBox.information(self, "Export complete", f"Video saved:\n{path}")

    def _on_background_settings_changed(self, *_):
        self.background_volume_spin.setEnabled(self.chk_preserve_background.isChecked())
        self.chk_preserve_original_gaps.setEnabled(self.chk_preserve_background.isChecked())
        self._ready_preview_signature = None
        self._preview_video_path = None
        self._exported_video_path = None
        if self._show_dubbed_subtitles:
            self.player.stop()
        self._show_dubbed_subtitles = False
        self._update_subtitle_overlay(0)

    def _on_auto_detect_speaker_toggled(self, checked: bool):
        self._on_voice_settings_changed()
        if checked:
            source = self.audio_path or self.video_path
            if source:
                self.log("Auto Detect Speaker enabled — grouping original speakers automatically.")
            else:
                self.log("Auto Detect Speaker enabled — import a video/audio file to detect speakers.")
        else:
            self.log("Auto Detect Speaker disabled — using the selected default voice.")

    def _on_auto_detect_speaker_clicked(self, checked: bool):
        if not checked or self._worker is not None:
            return
        source = self.audio_path or self.video_path
        if not source or not os.path.isfile(source):
            self.log("Auto Detect Speaker: import a video or audio file first to analyze speakers.")
            return
        term = load_project_terminology(getattr(self, "project_id", None))
        texts = []
        for line in self.subtitle_lines:
            if getattr(line, "keep_original_audio", False):
                texts.append("")
                continue
            raw_speech = (getattr(line, "tts_text", "") or "").strip() or line.khmer_text or line.source_text
            if term.pronunciation_map and (getattr(line, "tts_text", "") or line.khmer_text):
                raw_speech = apply_pronunciation_map(raw_speech, term.pronunciation_map)
            texts.append(raw_speech)
        if not any(text.strip() for text in texts):
            self.log("Auto Detect Speaker ready — load or transcribe subtitles to group speakers.")
            return
        self.on_detect_speakers()

    def on_detect_speakers(self):
        source = self.audio_path or self.video_path
        if not source or not os.path.isfile(source):
            self._warn("Import original video/audio to detect speakers, or turn off Auto Detect Speaker.")
            return
        term = load_project_terminology(getattr(self, "project_id", None))
        texts = []
        for line in self.subtitle_lines:
            if getattr(line, "keep_original_audio", False):
                texts.append("")
                continue
            raw_speech = (getattr(line, "tts_text", "") or "").strip() or line.khmer_text or line.source_text
            if term.pronunciation_map and (getattr(line, "tts_text", "") or line.khmer_text):
                raw_speech = apply_pronunciation_map(raw_speech, term.pronunciation_map)
            texts.append(raw_speech)
        if not any(text.strip() for text in texts):
            self._warn("Load or transcribe subtitles before detecting speakers.")
            return
        from modules.speaker_detection import detect_speaker_assignments
        voice_label = self.voice_combo.currentText()
        timings = [(line.start, line.end) for line in self.subtitle_lines]
        self._run_task(
            detect_speaker_assignments, texts, voice_label, source, timings,
            on_done=self._on_detect_speakers_done,
            busy_text="Auto Detect Speaker: analyzing original audio…",
        )

    def _on_detect_speakers_done(self, assignments):
        speakers, voices = assignments
        summary = {}
        for line, speaker, assigned_voice in zip(self.subtitle_lines, speakers, voices):
            if getattr(line, "keep_original_audio", False):
                line.speaker_id = ""
                line.status = "Original audio — no translation / AI voice"
                continue
            line.speaker_id = speaker
            if speaker:
                line.voice = assigned_voice
                summary.setdefault(speaker, assigned_voice)
                line.status = f"{speaker} — ready"
            else:
                line.status = "Pending — ready"
        self._refresh_subtitle_table()
        if summary:
            mapping = ", ".join(f"{spk} -> {voice}" for spk, voice in summary.items())
            self.log(f"Auto Detect Speaker finished: {len(summary)} speaker(s) ({mapping}).")
        else:
            self.log("Auto Detect Speaker finished.")

    def _on_voice_settings_changed(self, *_):
        sender = self.sender()
        new_speed = float(self.speed_spin.value())
        old_speed = getattr(self, "_last_global_speed", 1.0)
        if sender is self.speed_spin or abs(new_speed - old_speed) > 1e-4:
            for line in self.subtitle_lines:
                if abs(float(getattr(line, "speed", old_speed)) - old_speed) <= 1e-4:
                    line.speed = new_speed
            self._last_global_speed = new_speed
        if not self.subtitle_lines:
            return
        self._line_audio_paths = []
        self._ready_preview_signature = None
        voice_changed = sender not in (self.speed_spin, self.pitch_spin)
        for line in self.subtitle_lines:
            if voice_changed:
                line.voice = ""
                line.speaker_id = ""
            line.status = "Pending — voice settings changed"
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._preview_video_path = None
        self._show_dubbed_subtitles = False
        self._update_subtitle_overlay(0)
        self._refresh_subtitle_table()

    def refresh_api_key(self):
        if self._worker is None:
            from modules.text_to_speech import KIRI_API_KEY
            mode = db.get_setting("voice_generation_mode", "online") or "online"
            if mode not in {"online", "auto"}:
                mode = "online"
            if self.tts_engine.engine != mode:
                self.tts_engine.set_engine(mode)
            key = db.get_setting("kiri_api_key", "") or KIRI_API_KEY
            if self.tts_engine.api_key != key:
                self.tts_engine.set_api_key(key)

    def _refresh_my_voice_combo(self):
        if self._worker is not None:
            return
        from modules.voice_catalog import available_voices
        previous = self.voice_combo.currentText()
        labels = list(available_voices())
        if labels == [self.voice_combo.itemText(i) for i in range(self.voice_combo.count())]:
            return
        self.voice_combo.blockSignals(True)
        self.voice_combo.clear()
        self.voice_combo.addItems(labels)
        self.voice_combo.setCurrentIndex(max(0, self.voice_combo.findText(previous)))
        self.voice_combo.blockSignals(False)
        if previous != self.voice_combo.currentText():
            self._on_voice_settings_changed()

    def showEvent(self, event):
        self._refresh_my_voice_combo()
        super().showEvent(event)

    # ================================================================== #
    # 8. Export video
    # ================================================================== #
    def on_export_video(self):
        dubbed_audio = getattr(self, "_dubbed_audio_path", None)
        if not self.video_path or not (dubbed_audio or self.timeline.sound_clips or self.subtitle_lines or self._overlay_kwargs()):
            self._warn("Import a video and add subtitles or audio before exporting.")
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Export dubbed video", "dubbed_output.mp4", "MP4 Video (*.mp4)"
        )
        if not out_path:
            return

        # Auto-export SRT alongside the video for subtitle burning
        if self.chk_burn_subtitles.isChecked() and self.caption_language() == "en" and self._english_rows_needing_translation():
            self._ensure_english_subtitles(on_ready=lambda: self._start_export_video(out_path))
            return
        self._start_export_video(out_path)

    def _start_export_video(self, out_path: str):
        dubbed_audio = getattr(self, "_dubbed_audio_path", None)
        srt_path = None
        if self.subtitle_lines:
            srt_path = os.path.splitext(out_path)[0] + "_subtitles.srt"
            try:
                self.subgen.export_srt(
                    self.subtitle_lines, srt_path,
                    use_khmer=(self.caption_language() == "km"),
                    use_english=(self.caption_language() == "en"),
                    limit_to_next_start=True,
                )
                self.log(f"SRT exported for burn-in: {srt_path}")
            except Exception as exc:
                self._warn(f"Could not write synchronized subtitles: {exc}")
                return

        burn = self.chk_burn_subtitles.isChecked() and bool(srt_path)
        self._pending_export_has_captions = burn

        import functools
        backend = self.video_proc.merge_audio_into_video if dubbed_audio else self.video_proc.export_timeline_video
        fn = functools.partial(
            backend,
            srt_path=srt_path,
            burn_subtitles=burn,
            **(self._background_mix_kwargs() if dubbed_audio else {}),
            **self._video_mask_kwargs(),
            **self._video_format_kwargs(),
            **self._timeline_mix_kwargs(),
            **self._overlay_kwargs(),
            **self._caption_kwargs(),
        )
        self._run_task(
            fn, *([self.video_path, dubbed_audio, out_path] if dubbed_audio else [self.video_path, out_path]),
            on_done=self._on_export_video_done,
            busy_text="Exporting final dubbed video" + (" with subtitles…" if burn else "…"),
        )

    def _on_export_video_done(self, final_path):
        if any(b.enabled for b in self.motion_banners()):
            self._baked_banner_paths.add(os.path.abspath(final_path))
        else:
            self._baked_banner_paths.discard(os.path.abspath(final_path))
        if self.timeline.sound_clips:
            self.timeline.audio_preview.mark_baked(final_path)
        if getattr(self, "_pending_export_has_captions", False):
            self._burned_caption_paths.add(os.path.abspath(final_path))
        else:
            self._burned_caption_paths.discard(os.path.abspath(final_path))
        self._exported_video_path = final_path   # used by Preview Dubbed
        db.save_export_record("mp4", final_path, self.project_id)
        if self.project_id:
            db.update_project_status(self.project_id, "done")
        self.log(f"Video export complete: {final_path}")
        # Auto-load exported video into preview player
        self._load_player(final_path)
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Export Complete")
        dialog.setIcon(QMessageBox.Icon.NoIcon)
        dialog.setTextFormat(Qt.TextFormat.RichText)
        safe_path = html.escape(final_path)
        dialog.setText(
            "<div style='font-size:19px; font-weight:700; color:#f4f7ff;'>"
            "Your dubbed video is ready</div>"
            "<div style='margin-top:6px; color:#aab6cc;'>"
            "The export finished successfully. You can preview it now or open its folder.</div>"
            "<div style='margin-top:18px; padding:12px; background:#111827; "
            "border:1px solid #303c50; border-radius:8px;'>"
            "<span style='font-size:10px; font-weight:700; color:#8ea0bb;'>SAVED VIDEO</span><br>"
            f"<span style='color:#dce7f8; font-family:Consolas, monospace;'>{safe_path}</span>"
            "</div>"
            "<div style='margin-top:14px; color:#aab6cc;'>"
            "Use <b style='color:#dce7f8;'>Preview Dubbed</b> or <b style='color:#dce7f8;'>▶ Play</b> to watch.</div>"
        )
        dialog.setStyleSheet(
            "QMessageBox { background:#1b2230; color:#e8edf7; }"
            "QMessageBox QLabel#qt_msgbox_label { min-width:500px; padding:8px 4px; }"
            "QMessageBox QPushButton { background:#367bf5; color:white; border:0; "
            "border-radius:7px; padding:8px 20px; min-width:76px; font-weight:600; }"
            "QMessageBox QPushButton:hover { background:#4c8cff; }"
        )
        open_folder = dialog.addButton("Open folder", QMessageBox.ButtonRole.ActionRole)
        dialog.addButton("Done", QMessageBox.ButtonRole.AcceptRole)
        dialog.exec()
        if dialog.clickedButton() is open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(final_path)))

    # ================================================================== #
    # 9. Upload SRT
    # ================================================================== #
    def on_upload_srt(self):
        path, _ = QFileDialog.getOpenFileName(self, "Upload SRT", "", "Subtitle Files (*.srt)")
        if not path:
            return
        try:
            lines = self.subgen.parse_srt(path)
            self.timeline.clear_subtitle_history()
            self._cancel_gemini_handoff()
            self.subtitle_lines = lines
            self._line_audio_paths = []
            self._dubbed_audio_path = None
            self._exported_video_path = None
            self._preview_video_path = None
            self._show_dubbed_subtitles = False
            self._ready_preview_signature = None
            self._update_subtitle_overlay(0)
            self._refresh_subtitle_table()
            self.log(f"Loaded {len(self.subtitle_lines)} subtitle lines from {path}")
            self._set_task_progress(100, f"Loaded {len(self.subtitle_lines)} subtitles", state="done")
        except Exception as exc:
            QMessageBox.critical(self, "SRT Parse Error", str(exc))

    # ================================================================== #
    # Export SRT / TXT from current table
    # ================================================================== #
    def export_current_srt(self, use_khmer: bool = True):
        if not self.subtitle_lines:
            self._warn("No subtitles to export.")
            return
        out_path, _ = QFileDialog.getSaveFileName(self, "Export SRT", "subtitles.srt", "SRT (*.srt)")
        if out_path:
            self.subgen.export_srt(self.subtitle_lines, out_path, use_khmer=use_khmer)
            db.save_export_record("srt", out_path, self.project_id)
            self.log(f"SRT exported: {out_path}")

    # ================================================================== #
    # Search / Replace
    # ================================================================== #
    def on_search_subtitles(self):
        query = self.search_box.text().strip().lower()
        for row in range(self.subtitle_table.rowCount()):
            texts = [self.subtitle_table.item(row, column) for column in (2, 3)]
            match = not query or any(query in item.text().lower() for item in texts if item)
            status_filter = self.status_filter.currentText()
            ready = self._subtitle_is_ready(row)
            needs_review = row < len(self.subtitle_lines) and bool(getattr(self.subtitle_lines[row], "review_status", ""))
            if status_filter == "All Status":
                status_match = True
            elif status_filter == "Needs Review":
                status_match = needs_review
            else:
                status_match = ready if status_filter == "Ready" else not ready
            self.subtitle_table.setRowHidden(row, not (match and status_match))

    def _subtitle_is_ready(self, row):
        if row >= len(self.subtitle_lines):
            return False
        return self.subtitle_lines[row].keep_original_audio or self.subtitle_lines[row].status in {
            "Generated", "Synchronized", "Ready"
        }

    def _update_subtitle_summary(self):
        ready = sum(self._subtitle_is_ready(row) for row in range(len(self.subtitle_lines)))
        count = len(self.subtitle_lines)
        self.subtitle_summary.setText(f"{count} subtitles  |  {ready} Ready  ·  {count - ready} Pending")
        if hasattr(self, "line_count_button"):
            self.line_count_button.setText(f"☷  All lines · {count}")

    def on_replace_subtitles(self):
        find = self.search_box.text()
        replace = self.replace_box.text()
        if not find:
            return
        for row, line in enumerate(self.subtitle_lines):
            updated = line.khmer_text.replace(find, replace)
            if updated != line.khmer_text:
                line.khmer_text = updated
                self._invalidate_line_audio(row)
        self._refresh_subtitle_table()
        self.log(f"Replaced '{find}' -> '{replace}' in Khmer subtitles.")

    # ================================================================== #
    # Save dubbed audio to file
    # ================================================================== #
    def on_save_dubbed_audio(self):
        path = getattr(self, "_dubbed_audio_path", None)
        if not path and not self.timeline.sound_clips:
            self._warn("No dubbed audio track yet. Merge audio first.")
            return
        out_path, _ = QFileDialog.getSaveFileName(self, "Save Audio", "dubbed_audio.wav", "WAV (*.wav)")
        if out_path:
            if self.timeline.sound_clips:
                from dataclasses import asdict
                clips = [asdict(clip) for clip in self.timeline.sound_clips]
                self._run_task(self._build_timeline_audio, clips, path, self.video_path, out_path,
                               on_done=self._on_timeline_audio_saved, busy_text="Exporting timeline audio…")
                return
            import shutil
            shutil.copy2(path, out_path)
            db.save_export_record("wav", out_path, self.project_id)
            self.log(f"Dubbed audio saved: {out_path}")

    def _build_timeline_audio(self, clips, voice, video, output, progress_cb=None):
        from modules.timeline_audio import render_sound_mix, validated_clips, media_has_audio
        sounds = validated_clips(clips)
        duration = max(self.video_proc.get_duration(video) if video else 0,
                       self.video_proc.get_duration(voice) if voice else 0,
                       max((clip.end for clip in sounds), default=0))
        base = voice or (video if video and media_has_audio(self.video_proc.ffmpeg, video) else None)
        return render_sound_mix(self.video_proc.ffmpeg, sounds, duration, output,
                                base_audio=base, progress_cb=progress_cb)

    def _on_timeline_audio_saved(self, output):
        db.save_export_record("wav", output, self.project_id)
        self.log("Timeline audio saved: " + output)

    # ================================================================== #
    # Table refresh
    # ================================================================== #
    def _refresh_subtitle_table(self):
        self._subtitle_order = sorted(self.subtitle_lines, key=lambda line: line.start)
        self._subtitle_starts = [line.start for line in self._subtitle_order]
        self.subtitle_table.blockSignals(True)
        self.subtitle_table.setRowCount(len(self.subtitle_lines))
        for row, line in enumerate(self.subtitle_lines):
            number_item = QTableWidgetItem(str(line.index))
            number_item.setFlags(number_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            number_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            number_item.setToolTip(f"Subtitle ID: {line.index}")
            self.subtitle_table.setItem(row, 0, number_item)
            def timecode(seconds):
                milliseconds = round(seconds * 1000)
                return f"{milliseconds // 3600000:02d}:{milliseconds // 60000 % 60:02d}:{milliseconds // 1000 % 60:02d}.{milliseconds % 1000:03d}"
            timeline = f"{timecode(line.start)} – {timecode(line.end)}"
            timeline_item = QTableWidgetItem(timeline)
            timeline_item.setFlags(timeline_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.subtitle_table.setItem(row, 1, timeline_item)
            source_item = QTableWidgetItem(line.source_text)
            source_item.setFlags(source_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            source_item.setCheckState(Qt.CheckState.Checked if line.keep_original_audio else Qt.CheckState.Unchecked)
            source_item.setToolTip(
                "ធីកដើម្បីរក្សាសំឡេងដើម មិនបកប្រែ និងមិនបង្កើតសំឡេង AI។\n"
                "Checked: keep original sound (skip translation and AI voice).\n" + line.source_text
            )
            self.subtitle_table.setItem(row, 2, source_item)
            khmer_item = QTableWidgetItem(line.khmer_text)
            tts_override = getattr(line, "tts_text", "")
            khmer_item.setToolTip(
                (f"{line.khmer_text}\n[TTS override]: {tts_override}" if tts_override else line.khmer_text)
            )
            self.subtitle_table.setItem(row, 3, khmer_item)
            voice_item = QTableWidgetItem(line.voice)
            voice_item.setToolTip((f"{line.speaker_id}\n" if line.speaker_id else "")
                                  + "Double-click to choose this line's voice, or Default AI Voice.")
            self.subtitle_table.setItem(row, 4, voice_item)
            self.subtitle_table.setItem(row, 5, QTableWidgetItem(line.emotion))
            self.subtitle_table.setItem(row, 6, QTableWidgetItem(f"{line.speed:.2f}x"))

            btn_gen = QPushButton("Generate")
            btn_gen.setEnabled(not line.keep_original_audio)
            btn_gen.setProperty("class", "subtitleGenerateBtn")
            btn_gen.setAccessibleName(f"Generate voice for subtitle {line.index}")
            btn_gen.setToolTip(f"Generate voice for subtitle {line.index}")
            btn_gen.ensurePolished()
            btn_gen.setMinimumSize(btn_gen.sizeHint())
            btn_gen.setMinimumWidth(btn_gen.sizeHint().width() + 12)
            btn_gen.clicked.connect(lambda _, r=row: self._generate_single_line(r))
            self.subtitle_table.setCellWidget(row, 7, btn_gen)

            if line.keep_original_audio:
                status = "Original audio — no translation / AI voice"
                status_tip = status
            elif getattr(line, "review_status", "") == "too_fast":
                status = f"⚠️ Fast ({line.status})"
                status_tip = getattr(line, "review_note", "") or status
            elif getattr(line, "review_status", ""):
                status = f"⚠️ Review ({line.status})"
                status_tip = getattr(line, "review_note", "") or status
            else:
                status = line.status
                status_tip = status
            status_item = QTableWidgetItem(status)
            status_item.setToolTip(status_tip)
            self.subtitle_table.setItem(row, 8, status_item)
            selection_item = QTableWidgetItem()
            selection_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            selection_item.setCheckState(Qt.CheckState.Unchecked)
            selection_item.setToolTip("Select subtitle")
            self.subtitle_table.setItem(row, 9, selection_item)

        self.subtitle_table.blockSignals(False)
        self.subtitle_table.resizeColumnToContents(7)
        self.subtitle_table.setColumnWidth(7, max(76, self.subtitle_table.columnWidth(7)))
        self.subtitle_table.resizeRowsToContents()
        self.timeline.set_subtitles(self.subtitle_lines)
        self._update_subtitle_summary()
        self.on_search_subtitles()
        source = self.player.source().toLocalFile()
        if isinstance(source, str) and source:
            self._show_dubbed_subtitles = os.path.abspath(source) not in self._burned_caption_paths
            position = self.player.position()
            if isinstance(position, (int, float)):
                self._update_subtitle_overlay(position)

    def _on_cell_edited(self, row, col):
        if row >= len(self.subtitle_lines):
            return
        if col == 9:
            return
        self._subtitle_row_resize_timer.start()
        item = self.subtitle_table.item(row, col)
        text = item.text() if item else ""
        if col == 3:
            self.subtitle_lines[row].khmer_text = text
        elif col == 2:
            keep_original = item.checkState() == Qt.CheckState.Checked
            if self.subtitle_lines[row].keep_original_audio != keep_original:
                self.subtitle_lines[row].keep_original_audio = keep_original
                self._cancel_gemini_handoff()
                self._invalidate_line_audio(row)
                self._refresh_subtitle_table()
                return
            self.subtitle_lines[row].source_text = text
        elif col == 4:
            from modules.voice_catalog import available_voices
            if text and text not in available_voices():
                self._warn("Enter an exact voice name from the AI Voice menu, or leave empty for the default.")
                self._refresh_subtitle_table()
                return
            self.subtitle_lines[row].voice = text
            self._invalidate_line_audio(row)
        elif col == 6:
            raw = text.strip().rstrip("x×").strip()
            try:
                val = float(raw)
            except ValueError:
                self._warn("Voice speed must be a number between 0.50× and 2.00×.")
                self._refresh_subtitle_table()
                return
            if not 0.5 <= val <= 2.0:
                self._warn("Voice speed must be between 0.50× and 2.00×.")
                self._refresh_subtitle_table()
                return
            val = round(val, 2)
            self.subtitle_lines[row].speed = val
            self._invalidate_line_audio(row)
            self.subtitle_table.blockSignals(True)
            item.setText(f"{val:.2f}x")
            self.subtitle_table.blockSignals(False)
        if col in (2, 3):
            self._invalidate_line_audio(row)
            self.timeline.canvas.update()
        if col in (2, 3, 4, 6):
            status_item = self.subtitle_table.item(row, 8)
            if status_item:
                status_item.setText("Original audio — no translation / AI voice" if self.subtitle_lines[row].keep_original_audio else "Pending")
            self._update_subtitle_summary()
            self.on_search_subtitles()

    def _invalidate_line_audio(self, row):
        paths = getattr(self, "_line_audio_paths", [])
        if row < len(paths):
            paths[row] = None
        self.subtitle_lines[row].status = "Pending"
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._preview_video_path = None
        self._ready_preview_signature = None
        self._show_dubbed_subtitles = False
        if hasattr(self, "subtitle_overlay"):
            self._update_subtitle_overlay(0)

    def _generate_single_line(self, row: int):
        if row >= len(self.subtitle_lines):
            return
        line = self.subtitle_lines[row]
        if line.keep_original_audio:
            self.log(f"Subtitle {line.index}: keeping original audio; no AI voice needed.")
            return
        term = load_project_terminology(getattr(self, "project_id", None))
        raw_speech = (getattr(line, "tts_text", "") or "").strip() or line.khmer_text or line.source_text
        if term.pronunciation_map and (getattr(line, "tts_text", "") or line.khmer_text):
            text = apply_pronunciation_map(raw_speech, term.pronunciation_map)
        else:
            text = raw_speech
        from modules.voice_catalog import available_voices
        voice_label = line.voice if line.voice in available_voices() else self.voice_combo.currentText()
        global_speed = self.speed_spin.value()
        speed = (float(line.speed) if (isinstance(getattr(line, "speed", None), (int, float)) and 0.5 <= line.speed <= 2.0)
                 else global_speed)
        pitch = self.pitch_spin.value()

        if self.chk_auto_detect_speaker.isChecked() and not line.speaker_id:
            from modules.speaker_detection import generate_detected_single
            source = self.audio_path or self.video_path
            if not source:
                self._warn("Import original video/audio before detecting speakers.")
                return
            self._run_task(
                generate_detected_single, ["" if item.keep_original_audio else (item.khmer_text or item.source_text)
                                           for item in self.subtitle_lines],
                row, self.tts_engine, self.voice_combo.currentText(), speed, pitch, source,
                [(item.start, item.end) for item in self.subtitle_lines],
                on_done=lambda res, r=row: self._on_single_line_done(r, res),
                busy_text="Detecting speakers and generating the selected line…")
            return
        self._run_task(
            generate_cached_voice, text, self.tts_engine, voice_label, speed, pitch,
            on_done=lambda res, r=row: self._on_single_line_done(r, res),
            busy_text=f"Generating voice for line {row + 1}...",
            # No target_duration_sec — natural speed gives consistent pacing
        )

    def _on_single_line_done(self, row, result):
        if not hasattr(self, "_line_audio_paths"):
            self._line_audio_paths = [None] * len(self.subtitle_lines)
        while len(self._line_audio_paths) < len(self.subtitle_lines):
            self._line_audio_paths.append(None)
        self._line_audio_paths[row] = result.file_path
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._preview_video_path = None
        self.subtitle_lines[row].status = "Generated"
        self.subtitle_lines[row].voice = result.voice
        if isinstance(getattr(result, "speed", None), (int, float)) and 0.5 <= result.speed <= 2.0:
            self.subtitle_lines[row].speed = round(float(result.speed), 2)
        if result.speaker_id:
            self.subtitle_lines[row].speaker_id = result.speaker_id
        term = load_project_terminology(getattr(self, "project_id", None))
        audit_subtitle_lines(
            self.subtitle_lines,
            glossary=term.glossary,
            audio_paths=self._line_audio_paths,
            max_tempo=term.safe_max_tempo,
        )
        self._refresh_subtitle_table()
        self.log(f"Line {row + 1} voice generated: {result.file_path}")
        self._auto_merge_if_ready()

    def on_edit_terminology(self):
        from ui.terminology_dialog import TerminologyDialog

        term = load_project_terminology(getattr(self, "project_id", None))

        def _extract():
            if not self.subtitle_lines or self.translator is None:
                return {}
            src_lang = Translator.normalize_source_lang(self.detected_language or "auto")
            return self.translator.extract_glossary(
                [l.source_text for l in self.subtitle_lines if not getattr(l, "keep_original_audio", False)],
                source_lang,
            )

        dlg = TerminologyDialog(term, extract_fn=_extract, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            updated = dlg.result_terminology()
            save_project_terminology(getattr(self, "project_id", None), updated)
            audit_subtitle_lines(
                self.subtitle_lines,
                glossary=updated.glossary,
                audio_paths=getattr(self, "_line_audio_paths", None),
                max_tempo=updated.safe_max_tempo,
            )
            self._refresh_subtitle_table()
            self.log(
                f"Saved project terminology ({len(updated.glossary)} glossary, "
                f"{len(updated.pronunciation_map)} TTS pronunciation rules, max tempo {updated.safe_max_tempo:.2f}×)."
            )

    def on_edit_line_tts_text(self):
        row = self.subtitle_table.currentRow()
        if row < 0 or row >= len(self.subtitle_lines):
            self._warn("Select a subtitle row first.")
            return
        line = self.subtitle_lines[row]
        current = getattr(line, "tts_text", "") or line.khmer_text or line.source_text
        text, ok = QInputDialog.getText(
            self,
            f"TTS Pronunciation Override (Row {line.index})",
            f"Subtitle displayed:\n{line.khmer_text}\n\nSpoken TTS text (leave blank to use subtitle):",
            text=getattr(line, "tts_text", "") or current,
        )
        if not ok:
            return
        cleaned = text.strip()
        line.tts_text = "" if cleaned == line.khmer_text.strip() else cleaned
        self._invalidate_line_audio(row)
        self._refresh_subtitle_table()
        self.log(f"Updated TTS pronunciation text for row {line.index}.")

    def on_auto_fit_subtitles(self):
        if not self.subtitle_lines or not getattr(self, "_line_audio_paths", None):
            self._warn("Generate voices first before auto-fitting fast lines.")
            return
        term = load_project_terminology(getattr(self, "project_id", None))
        voice_label = self.voice_combo.currentText()
        speed = self.speed_spin.value()
        pitch = self.pitch_spin.value()
        from modules.voice_catalog import available_voices
        voices = available_voices()
        voice_labels = [l.voice if l.voice in voices else voice_label for l in self.subtitle_lines]
        self._run_task(
            auto_fit_subtitles,
            self.subtitle_lines,
            self._line_audio_paths,
            self.translator,
            self.tts_engine,
            voice_label,
            speed,
            pitch,
            glossary=term.glossary,
            pronunciation_map=term.pronunciation_map,
            max_tempo=term.safe_max_tempo,
            voice_labels=voice_labels,
            on_done=self._on_auto_fit_done,
            busy_text=f"Auto-fitting fast subtitles (≤ {term.safe_max_tempo:.2f}×)…",
        )

    def _on_auto_fit_done(self, result):
        shortened, remaining = result
        self._dubbed_audio_path = None
        self._exported_video_path = None
        self._preview_video_path = None
        self._refresh_subtitle_table()
        msg = f"Auto-fit complete: shortened {len(shortened)} line(s)."
        if remaining:
            msg += f" {len(remaining)} line(s) still need human review."
        self.log(msg)
        QMessageBox.information(self, "Auto-Fit Subtitles", msg)

    def _set_sync_tempo_limit(self, value: str):
        db.set_setting("max_sync_tempo", value)
        label = f"{value}× (strict)" if value else "Auto (fit automatically)"
        self.log(f"Subtitle sync tempo limit set to: {label}")

    # ================================================================== #
    # Toolbar 0–100% progress gauge & worker helpers
    # ================================================================== #
    def _estimate_media_duration(self) -> float:
        duration_ms = self.player.duration() if hasattr(self, "player") else 0
        if isinstance(duration_ms, (int, float)) and duration_ms > 0:
            return float(duration_ms) / 1000.0
        if self.subtitle_lines:
            max_end = max(
                (float(line.end) for line in self.subtitle_lines if isinstance(getattr(line, "end", None), (int, float))),
                default=0.0,
            )
            if max_end > 0:
                return max_end
        if self.video_path and os.path.isfile(self.video_path):
            try:
                dur = self.video_proc.get_duration(self.video_path)
                if isinstance(dur, (int, float)) and dur > 0:
                    return float(dur)
            except Exception:
                pass
        return 0.0

    def _set_task_progress(self, percent: int, status: str = "", state: str = "active"):
        pct = max(0, min(100, int(percent)))
        self._task_progress_percent = pct
        if hasattr(self, "task_progress_bar"):
            self.task_progress_bar.setValue(pct)
            if self.task_progress_bar.property("progressState") != state:
                self.task_progress_bar.setProperty("progressState", state)
                self.task_progress_bar.style().unpolish(self.task_progress_bar)
                self.task_progress_bar.style().polish(self.task_progress_bar)
        if hasattr(self, "task_progress_label"):
            self.task_progress_label.setText(f"{pct}%")
        if status and hasattr(self, "task_progress_status"):
            clean = status.strip().splitlines()[0]
            self.task_progress_status.setText(clean[:72])
            self.task_progress_status.setToolTip(clean)

    def _parse_progress_percent(self, message: str) -> int | None:
        if not message:
            return None
        lowered = message.lower()

        pct_match = re.search(r"(\d{1,3})\s*%", message)
        if pct_match:
            return max(0, min(99, int(pct_match.group(1))))

        if "retry" not in lowered and "attempt" not in lowered:
            ratios = []
            for match in re.finditer(r"(?:\(|^|\s)(\d+)\s*/\s*(\d+)(?:\)|\s|$|:)", message):
                done = int(match.group(1))
                total = int(match.group(2))
                if total > 1 and 0 <= done <= total:
                    ratios.append(done / total)
            if ratios:
                return max(1, min(98, int(round(ratios[-1] * 96))))

        ts_match = re.match(r"^\[\s*\d+(?:\.\d+)?\s*-\s*(\d+(?:\.\d+)?)s?\]", message.strip())
        if ts_match and self._task_duration_hint > 0:
            ratio = min(1.0, float(ts_match.group(1)) / self._task_duration_hint)
            return max(15, min(96, 15 + int(round(ratio * 80))))

        ffmpeg_match = re.search(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", message)
        if ffmpeg_match and self._task_duration_hint > 0:
            elapsed = (
                int(ffmpeg_match.group(1)) * 3600
                + int(ffmpeg_match.group(2)) * 60
                + float(ffmpeg_match.group(3))
            )
            ratio = min(1.0, elapsed / self._task_duration_hint)
            return max(10, min(97, 10 + int(round(ratio * 86))))

        if "loading" in lowered:
            return 10
        if any(word in lowered for word in ("extracting", "separating", "transcribing", "translating", "generating", "detecting")):
            return 15
        if any(word in lowered for word in ("synchronizing", "merging", "burning", "encoding", "rendering", "exporting", "joining")):
            return 55
        return None

    def _on_worker_progress(self, message: str):
        self.log(message)
        parsed = self._parse_progress_percent(message)
        next_pct = max(self._task_progress_percent, parsed) if parsed is not None else self._task_progress_percent
        self._set_task_progress(next_pct, message, state="active")

    # ================================================================== #
    # Generic background task runner
    # ================================================================== #
    def _run_task(self, fn, *args, on_done, busy_text="Working...", extra_kwargs=None):
        self.video_proc.last_sync_issues = {}
        self._set_toolbar_enabled(False)
        self._task_duration_hint = self._estimate_media_duration()
        self._set_task_progress(5, busy_text, state="active")
        self.log(busy_text)
        if extra_kwargs:
            import functools
            fn = functools.partial(fn, **extra_kwargs)
        worker = Worker(fn, *args)
        self._worker = worker
        outcome = {}
        worker.progress.connect(self._on_worker_progress)
        worker.finished_ok.connect(lambda result: outcome.update(result=result))
        worker.failed.connect(lambda error: outcome.update(error=error))
        # Start the next pipeline stage only after this QThread has stopped.
        # Replacing its last reference from finished_ok can destroy a running
        # QThread when Generate -> Merge -> Preview completes quickly.
        worker.finished.connect(lambda: self._worker_completed(worker, outcome, on_done))
        worker.start()

    def _worker_completed(self, worker, outcome, on_done):
        if self._worker is worker:
            self._worker = None
        worker.deleteLater()
        if "error" in outcome:
            self._task_failed(outcome["error"])
        else:
            self._task_finished(on_done, outcome["result"])

    def _task_finished(self, on_done, result):
        self._set_toolbar_enabled(True)
        self._set_task_progress(100, "Completed", state="done")
        on_done(result)

    def _task_failed(self, error_msg):
        self._set_toolbar_enabled(True)
        self._set_task_progress(self._task_progress_percent, "Failed", state="error")
        issues = getattr(self.video_proc, "last_sync_issues", {})
        if isinstance(issues, dict) and issues:
            for row, message in issues.items():
                actual_row = self._sync_row_map[row] if row < len(self._sync_row_map) else row
                if actual_row < len(self.subtitle_lines):
                    self.subtitle_lines[actual_row].status = "Sync: " + message
            self._refresh_subtitle_table()
        if self._pending_preview_path:
            try:
                os.remove(self._pending_preview_path)
            except OSError:
                pass
            self._preview_files.discard(self._pending_preview_path)
            self._burned_caption_paths.discard(os.path.abspath(self._pending_preview_path))
            self._pending_preview_path = None
        summary = error_summary(error_msg)
        self.log("ERROR: " + summary)
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Operation Failed")
        dialog.setIcon(QMessageBox.Icon.Critical)
        dialog.setText(summary)
        dialog.setDetailedText(error_msg)
        dialog.exec()

    def _set_toolbar_enabled(self, enabled: bool):
        self.btn_generate_all.setEnabled(enabled)
        self.btn_editor_translate.setEnabled(enabled)
        self.editor_menu.setEnabled(enabled)
        self.voice_settings_panel.setEnabled(enabled)
        self.background_settings_panel.setEnabled(enabled)
        self.timeline.toolbar.setEnabled(enabled)
        self.timeline.canvas.setEnabled(enabled)
        self.btn_export_masked_copy.setEnabled(enabled)
        self.subtitle_table.setEnabled(enabled)
        self.btn_replace.setEnabled(enabled)
        for control in (self.voice_combo, self.speed_spin, self.pitch_spin):
            control.setEnabled(enabled)
        self.chk_preserve_background.setEnabled(enabled)
        self.chk_preserve_original_gaps.setEnabled(enabled and self.chk_preserve_background.isChecked())
        self.chk_burn_subtitles.setEnabled(enabled)
        if hasattr(self, "caption_options_widget"):
            self.caption_options_widget.setEnabled(enabled and self.chk_burn_subtitles.isChecked())
        self.chk_auto_detect_speaker.setEnabled(enabled)
        self.background_volume_spin.setEnabled(enabled and self.chk_preserve_background.isChecked())
        for control in (self.chk_video_masks, self.btn_video_masks, self.btn_export_masked):
            control.setEnabled(enabled)
        for control in (self.video_format_picker, self.btn_preview_format, self.btn_export_format):
            control.setEnabled(enabled)
        self.video_fit_combo.setEnabled(enabled and self.video_format_picker.video_size is not None)
        for attr in ("text_motion_panel", "product_promo_panel", "banner_panel", "btn_add_subtitle", "btn_media_add",
                     "btn_source_original", "btn_source_dubbed"):
            if hasattr(self, attr):
                getattr(self, attr).setEnabled(enabled)
        for b in (self.btn_import, self.btn_extract_audio, self.btn_transcribe, self.btn_translate,
                  self.btn_translate_gemini,
                  self.btn_generate_voice, self.btn_merge_audio, self.btn_preview_dub,
                  self.btn_export_video, self.btn_upload_srt):
            b.setEnabled(enabled)

    def _warn(self, message: str):
        QMessageBox.warning(self, "Khmer AI Voice Studio", message)
