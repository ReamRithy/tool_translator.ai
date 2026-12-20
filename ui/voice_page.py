"""
voice_page.py
-------------
AI Voice Generation feature:
    - Microsoft Khmer text to speech (Piseth and Sreymom)
    - Custom voice profiles (OpenVoice V2 voice conversion)
    - Two original Microsoft neural voices
    - Story narration, Hook fast intro + Dramatic Pause
    - Adjustable speed & pitch
    - Play / Pause / Stop preview
    - Save to audio_history
"""

import os
import re
import shutil

from PyQt6.QtCore import Qt, QUrl, QTimer
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput, QMediaDevices
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QComboBox,
    QPushButton, QSlider, QMessageBox, QFileDialog, QSpinBox, QGroupBox,
)

from modules.text_to_speech import (
    TextToSpeech, TextToSpeechError, VOICE_PRESETS, voice_clone_engine,
)
from modules.database_manager import db
from ui.widgets import ToastLabel
from ui.worker import Worker


def _error_summary(message: str) -> str:
    """Show the final exception message; keep its traceback in dialog details."""
    message = message.strip()
    if "Traceback (most recent call last):" not in message:
        return message
    lines = message.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        match = re.match(r"^[\w.]+:\s*(.*)$", lines[index])
        if match:
            return "\n".join([match.group(1), *lines[index + 1:]]).strip()
    return "An unexpected error occurred. Open Show Details for more information."


class VoicePage(QWidget):

    def __init__(self, parent=None):
        super().__init__(parent)

        mode = db.get_setting("voice_generation_mode", "online") or "online"
        if mode not in {"online", "auto"}:
            mode = "online"
        self.tts = TextToSpeech(engine=mode)
        self._current_audio_path = None
        self._current_result = None
        self._worker = None
        self.player = None
        self.audio_output = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)

        title = QLabel("AI Voice Generation")
        title.setProperty("class", "pageTitle")
        subtitle = QLabel("Microsoft Khmer voices — Piseth (male) and Sreymom (female)")
        subtitle.setProperty("class", "pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.toast = ToastLabel()
        layout.addWidget(self.toast)

        # ── Text input ───────────────────────────────────────────────────
        self.text_input = QTextEdit()
        self.text_input.setPlaceholderText(
            "Enter Khmer text to generate voice...\n\n"
            "សាច់រឿង៖ ប្រើ ។ ? ! … សម្រាប់ចង្វាក់ និងការលើកដាក់សំឡេង។\n"
            "Pacing tips:\n"
            "  • Hook mode  → first 1–3 sentences read faster to grab attention\n"
            "  • Dramatic   → type ||| where you want a dramatic pause\n"
            "  • Combined   → Hook + Dramatic together"
        )
        self.text_input.setMinimumHeight(140)
        layout.addWidget(self.text_input)

        # ── Smart Pacing ─────────────────────────────────────────────────
        pacing_box = QGroupBox("🎙 Smart Pacing (ចង្វាក់និយាយ)")
        pacing_layout = QHBoxLayout(pacing_box)
        pacing_layout.setSpacing(12)

        pacing_layout.addWidget(QLabel("Mode:"))
        self.pacing_combo = QComboBox()
        for label, key in [
            ("📖 Story (អានតាមសាច់រឿង)", "story"),
            ("Normal", "normal"),
            ("🪝 Hook  (អានលឿននៅដើម)", "hook"),
            ("🎭 Dramatic Pause  (|||)", "dramatic"),
            ("🪝🎭 Hook + Dramatic", "hook+dramatic"),
        ]:
            self.pacing_combo.addItem(label, key)
        self.pacing_combo.setToolTip(
            "Story ប្រែកម្ពស់សំឡេង និងល្បឿនតាមសញ្ញាវណ្ណយុត្តិ។\n"
            "ប្រើ ||| ដើម្បីផ្អាកយូរ។ ពិនិត្យឈ្មោះ និងពាក្យកម្រមុនអាន។"
        )
        self.pacing_combo.currentIndexChanged.connect(self._on_pacing_mode_changed)
        pacing_layout.addWidget(self.pacing_combo)

        self.lbl_hook_count = QLabel("Hook sentences:")
        self.spin_hook_sentences = QSpinBox()
        self.spin_hook_sentences.setRange(1, 6)
        self.spin_hook_sentences.setValue(2)
        self.spin_hook_sentences.setFixedWidth(55)
        pacing_layout.addWidget(self.lbl_hook_count)
        pacing_layout.addWidget(self.spin_hook_sentences)

        self.lbl_hook_boost = QLabel("Hook speed boost:")
        self.hook_boost_slider = QSlider(Qt.Orientation.Horizontal)
        self.hook_boost_slider.setRange(5, 50)
        self.hook_boost_slider.setValue(20)
        self.hook_boost_slider.setFixedWidth(100)
        self.hook_boost_label = QLabel("+0.20x")
        self.hook_boost_slider.valueChanged.connect(
            lambda v: self.hook_boost_label.setText(f"+{v/100:.2f}x")
        )
        pacing_layout.addWidget(self.lbl_hook_boost)
        pacing_layout.addWidget(self.hook_boost_slider)
        pacing_layout.addWidget(self.hook_boost_label)

        self.lbl_pause_ms = QLabel("Pause (ms):")
        self.spin_pause_ms = QSpinBox()
        self.spin_pause_ms.setRange(200, 3000)
        self.spin_pause_ms.setSingleStep(100)
        self.spin_pause_ms.setValue(700)
        self.spin_pause_ms.setFixedWidth(70)
        pacing_layout.addWidget(self.lbl_pause_ms)
        pacing_layout.addWidget(self.spin_pause_ms)

        self.btn_insert_pause = QPushButton("Insert |||")
        self.btn_insert_pause.setProperty("class", "secondaryBtn")
        self.btn_insert_pause.clicked.connect(self._insert_pause_marker)
        pacing_layout.addWidget(self.btn_insert_pause)

        pacing_layout.addStretch()
        layout.addWidget(pacing_box)
        self._on_pacing_mode_changed(0)

        # ── My Voice (custom profiles) ───────────────────────────────────
        my_voices_box = QGroupBox("👤 My Voice  (Custom / Clone)")
        my_voices_lay = QHBoxLayout(my_voices_box)
        my_voices_lay.setSpacing(10)

        my_voices_lay.addWidget(QLabel("Profile:"))
        self.my_voice_combo = QComboBox()
        self.my_voice_combo.setMinimumWidth(200)
        self.my_voice_combo.currentIndexChanged.connect(self._update_my_voice_status)
        my_voices_lay.addWidget(self.my_voice_combo)

        self.btn_use_my_voice = QPushButton("✅ Use My Voice")
        self.btn_use_my_voice.setCheckable(True)
        self.btn_use_my_voice.toggled.connect(self._on_use_my_voice_toggled)
        my_voices_lay.addWidget(self.btn_use_my_voice)

        self.btn_manage_voices = QPushButton("⚙ Manage Profiles")
        self.btn_manage_voices.setProperty("class", "secondaryBtn")
        self.btn_manage_voices.clicked.connect(self._on_manage_voices)
        my_voices_lay.addWidget(self.btn_manage_voices)

        self.my_voice_status = QLabel("")
        self.my_voice_status.setProperty("class", "pageSubtitle")
        my_voices_lay.addWidget(self.my_voice_status)

        my_voices_lay.addStretch()
        layout.addWidget(my_voices_box)
        self._refresh_my_voice_combo()

        # ── AI Voice controls ────────────────────────────────────────────
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Voice:"))
        self.voice_combo = QComboBox()
        self.voice_combo.addItems(list(VOICE_PRESETS.keys()))
        self.voice_combo.setMaxVisibleItems(2)
        controls.addWidget(self.voice_combo)

        controls.addWidget(QLabel("Speed:"))
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(50, 200)
        self.speed_slider.setValue(100)
        self.speed_slider.setFixedWidth(140)
        self.speed_value_label = QLabel("1.0x")
        self.speed_slider.valueChanged.connect(
            lambda v: self.speed_value_label.setText(f"{v/100:.1f}x")
        )
        controls.addWidget(self.speed_slider)
        controls.addWidget(self.speed_value_label)

        controls.addWidget(QLabel("Pitch:"))
        self.pitch_slider = QSlider(Qt.Orientation.Horizontal)
        self.pitch_slider.setRange(-12, 12)
        self.pitch_slider.setValue(0)
        self.pitch_slider.setFixedWidth(140)
        self.pitch_value_label = QLabel("0 st")
        self.pitch_slider.valueChanged.connect(
            lambda v: self.pitch_value_label.setText(f"{v:+d} st")
        )
        controls.addWidget(self.pitch_slider)
        controls.addWidget(self.pitch_value_label)
        controls.addStretch()
        layout.addLayout(controls)

        # ── Buttons ──────────────────────────────────────────────────────
        actions = QHBoxLayout()
        self.btn_generate = QPushButton("Generate Voice")
        self.btn_generate.clicked.connect(self.on_generate)

        self.btn_play = QPushButton("▶ Play")
        self.btn_play.setProperty("class", "secondaryBtn")
        self.btn_play.clicked.connect(self.on_play)
        self.btn_play.setEnabled(False)

        self.btn_pause = QPushButton("⏸ Pause")
        self.btn_pause.setProperty("class", "secondaryBtn")
        self.btn_pause.clicked.connect(self.on_pause)
        self.btn_pause.setEnabled(False)

        self.btn_stop = QPushButton("⏹ Stop")
        self.btn_stop.setProperty("class", "secondaryBtn")
        self.btn_stop.clicked.connect(self.on_stop)
        self.btn_stop.setEnabled(False)

        self.btn_save_history = QPushButton("Save")
        self.btn_save_history.setProperty("class", "secondaryBtn")
        self.btn_save_history.clicked.connect(self.on_save)
        self.btn_save_history.setEnabled(False)

        self.btn_download = QPushButton("⬇ Download")
        self.btn_download.setProperty("class", "secondaryBtn")
        self.btn_download.clicked.connect(self.on_download)
        self.btn_download.setEnabled(False)

        for b in (self.btn_generate, self.btn_play, self.btn_pause,
                  self.btn_stop, self.btn_save_history, self.btn_download):
            actions.addWidget(b)
        actions.addStretch()
        layout.addLayout(actions)

        self.status_label = QLabel("Ready.")
        self.status_label.setProperty("class", "pageSubtitle")
        layout.addWidget(self.status_label)

        self.engine_label = QLabel(self._engine_status_text())
        self.engine_label.setProperty("class", "pageSubtitle")
        layout.addWidget(self.engine_label)

        layout.addStretch()

    # ================================================================== #
    # Player — rebuilt fresh on every play to avoid stale Qt state
    # ================================================================== #
    def _play_file(self, path: str):
        """
        Play an audio file reliably on Windows Qt6 (including Bluetooth).
        Destroys and recreates QMediaPlayer every call — no stale state,
        no double-play race. QTimer gives Bluetooth A2DP 500ms to open
        its stream before the first audio sample arrives.
        """
        if not path or not os.path.exists(path):
            self.toast.show_message(f"Audio file not found: {path}", error=True)
            return

        # Stop and destroy old player
        if self.player is not None:
            self.player.stop()
            self.player.setAudioOutput(None)
            self.player.deleteLater()
            self.player = None
            self.audio_output = None

        # Build a fresh player bound to the current default audio device
        self.audio_output = QAudioOutput(QMediaDevices.defaultAudioOutput())
        self.audio_output.setVolume(1.0)
        self.audio_output.setMuted(False)
        self.player = QMediaPlayer()
        self.player.setAudioOutput(self.audio_output)
        self.player.setSource(QUrl.fromLocalFile(os.path.abspath(path)))

        # 500 ms delay: lets Bluetooth A2DP open its stream.
        # On wired/speaker output this is a negligible wait.
        QTimer.singleShot(500, self._do_play)

    def _do_play(self):
        if self.player:
            self.player.play()
            self.btn_pause.setEnabled(True)
            self.btn_stop.setEnabled(True)

    # ================================================================== #
    # Pacing helpers
    # ================================================================== #
    def _pacing_mode_key(self) -> str:
        return self.pacing_combo.currentData() or "normal"

    def _on_pacing_mode_changed(self, idx: int):
        mode = self.pacing_combo.itemData(idx) or "normal"
        has_hook     = "hook"     in mode
        has_dramatic = "dramatic" in mode or mode == "story"
        for w in (self.lbl_hook_count, self.spin_hook_sentences,
                  self.lbl_hook_boost, self.hook_boost_slider,
                  self.hook_boost_label):
            w.setVisible(has_hook)
        for w in (self.lbl_pause_ms, self.spin_pause_ms, self.btn_insert_pause):
            w.setVisible(has_dramatic)

    def _insert_pause_marker(self):
        cursor = self.text_input.textCursor()
        cursor.insertText(" ||| ")
        self.text_input.setTextCursor(cursor)
        self.text_input.setFocus()

    # ================================================================== #
    # My Voice helpers
    # ================================================================== #
    def _refresh_my_voice_combo(self):
        self.my_voice_combo.blockSignals(True)
        prev = self.my_voice_combo.currentText()
        self.my_voice_combo.clear()
        profiles = db.get_voice_profiles()
        if profiles:
            for p in profiles:
                label = voice_clone_engine.label_from_profile_name(p["name"])
                self.my_voice_combo.addItem(label, userData=p["name"])
            idx = self.my_voice_combo.findText(prev)
            if idx >= 0:
                self.my_voice_combo.setCurrentIndex(idx)
            self._update_my_voice_status()
            self.btn_use_my_voice.setEnabled(True)
        else:
            self.my_voice_combo.addItem("— No profiles yet —")
            self.my_voice_status.setText("Create a profile in ⚙ Manage Profiles")
            self.my_voice_status.setStyleSheet("color:#f0ad4e;")
            self.btn_use_my_voice.setChecked(False)
            self.btn_use_my_voice.setEnabled(False)
        self.my_voice_combo.blockSignals(False)

    def _update_my_voice_status(self):
        profile_name = self.my_voice_combo.currentData()
        if not profile_name:
            return
        profile = db.get_voice_profile(profile_name)
        if not profile:
            return
        if profile.get("provider") == "kiri":
            ready = bool(self.tts.api_key and profile.get("kiri_voice_id"))
            self.my_voice_status.setText("🟢 Kiri cloned voice" if ready else "⚠️ Save a Kiri API key in Settings")
            self.my_voice_status.setToolTip("Uses your saved Kiri account voice; no local voice model is required.")
            self.my_voice_status.setStyleSheet("color:#7ee787;" if ready else "color:#f0ad4e;")
            return
        sample_ok = bool(
            profile.get("sample_path") and
            os.path.exists(profile.get("sample_path", ""))
        )
        if sample_ok:
            ready, message = voice_clone_engine.availability(profile)
            self.my_voice_status.setText(
                ("🟢 VoxPocket · Fine-tuned" if profile.get("provider") == "voxpocket" and profile.get("voxpocket_checkpoint")
                 else "🟢 VoxPocket installed (experimental)" if profile.get("provider") == "voxpocket"
                 else "🟢 Seed-VC · Fine-tuned" if profile.get("provider") == "seed-vc" and profile.get("seed_checkpoint")
                 else "🟢 Seed-VC installed" if profile.get("provider") == "seed-vc"
                 else "🟢 OpenVoice V2 installed") if ready else "🟡 Voice model setup required"
            )
            self.my_voice_status.setToolTip(message)
            self.my_voice_status.setStyleSheet("color:#7ee787;" if ready else "color:#f0ad4e;")
        else:
            self.my_voice_status.setText("⚠️ Sample missing — upload a new recording")
            self.my_voice_status.setStyleSheet("color:#e35d6a;")

    def _on_use_my_voice_toggled(self, checked: bool):
        if checked:
            self.btn_use_my_voice.setText("✅ Using My Voice")
            self._update_my_voice_status()
            if self.isVisible():
                profile_name = self.my_voice_combo.currentData()
                profile = db.get_voice_profile(profile_name) if profile_name else None
                if profile and profile.get("provider", "openvoice") == "openvoice":
                    from modules.voice_cloning import openvoice_cloner
                    openvoice_cloner.preload_async()
        else:
            self.btn_use_my_voice.setText("✅ Use My Voice")
            self.my_voice_status.setText("")

    def _on_manage_voices(self):
        from ui.voice_profile_dialog import VoiceProfileDialog
        dlg = VoiceProfileDialog(parent=self)
        dlg.profilesChanged.connect(self._refresh_my_voice_combo)
        dlg.exec()
        self._refresh_my_voice_combo()

    # ================================================================== #
    # Engine status
    # ================================================================== #
    def _engine_status_text(self) -> str:
        return "🌐 Microsoft Edge Neural — Piseth / Sreymom (Internet required)"

    def refresh_api_key(self):
        key = db.get_setting("kiri_api_key", "")
        mode = db.get_setting("voice_generation_mode", "online") or "online"
        if mode not in {"online", "auto"}:
            mode = "online"
        self.tts.set_engine(mode)
        self.tts.set_api_key(key)
        self.engine_label.setText(self._engine_status_text())
        self.engine_label.setStyleSheet(
            "color:#7ee787;"
        )
        self._update_my_voice_status()

    # ================================================================== #
    # Generate
    # ================================================================== #
    def on_generate(self):
        text = self.text_input.toPlainText().strip()
        if not text:
            self.toast.show_message("Please enter text first.", error=True)
            return

        speed = self.speed_slider.value() / 100.0
        pitch = float(self.pitch_slider.value())
        pacing_options = dict(
            pacing_mode=self._pacing_mode_key(),
            hook_sentences=self.spin_hook_sentences.value(),
            hook_speed_boost=self.hook_boost_slider.value() / 100.0,
            dramatic_pause_ms=self.spin_pause_ms.value(),
        )

        self.on_stop()
        self._current_audio_path = None
        self._current_result = None
        for button in (self.btn_play, self.btn_pause, self.btn_stop,
                       self.btn_save_history, self.btn_download):
            button.setEnabled(False)

        self.btn_generate.setEnabled(False)
        self.btn_generate.setText("Generating...")
        self.status_label.setText("Generating voice, please wait...")

        # ── Route A: My Voice (custom profile) ──────────────────────────
        if self.btn_use_my_voice.isChecked():
            profile_name = self.my_voice_combo.currentData()
            profile = db.get_voice_profile(profile_name) if profile_name else None
            if not profile:
                self._reset_generate_btn()
                self.toast.show_message("No valid voice profile selected.", error=True)
                return
            # Pass progress_cb explicitly so Worker doesn't auto-inject it
            # at the wrong positional position inside generate().
            self._worker = Worker(
                self._clone_generate_wrapper,
                profile, text, speed, pitch,
                pacing_options=pacing_options,
            )

        # ── Route B: Standard AI voice + pacing ─────────────────────────
        elif pacing_options["pacing_mode"] == "normal":
            self._worker = Worker(
                self._generate_standard_voice,
                text,
                self.voice_combo.currentText(),
                speed, pitch,
                **pacing_options,
            )
        else:
            self._worker = Worker(
                self.tts.generate_with_pacing,
                text,
                self.voice_combo.currentText(),
                speed, pitch,
                **pacing_options,
            )

        self._worker.finished_ok.connect(self._on_generate_done)
        self._worker.failed.connect(self._on_generate_failed)
        self._worker.progress.connect(self.status_label.setText)
        self._worker.start()

    def _generate_standard_voice(self, text, voice_label, speed, pitch,
                                 progress_cb=None, **pacing_options):
        if pacing_options.get("pacing_mode", "normal") == "normal":
            from modules.voice_batch import generate_cached_voice
            return generate_cached_voice(
                text, self.tts, voice_label, speed, pitch, progress_cb,
                force=False, measure_duration=True,
            )
        return self.tts.generate_with_pacing(
            text, voice_label, speed, pitch, progress_cb=progress_cb, **pacing_options,
        )

    def _clone_generate_wrapper(self, profile: dict, text: str,
                                 speed: float, pitch: float,
                                 progress_cb=None, pacing_options=None):
        """
        Thin wrapper so Worker's progress_cb introspection works correctly
        and VoiceCloneEngine.generate() receives all args in the right order.
        """
        return voice_clone_engine.generate(
            text=text,
            profile=profile,
            speed=speed,
            pitch_semitones=pitch,
            progress_cb=progress_cb,
            **(pacing_options or {}),
        )

    def _reset_generate_btn(self):
        self.btn_generate.setEnabled(True)
        self.btn_generate.setText("Generate Voice")

    def _on_generate_done(self, result):
        self._current_audio_path = result.file_path
        self._current_result = result
        self._reset_generate_btn()
        self.btn_play.setEnabled(True)
        self.btn_pause.setEnabled(True)
        self.btn_stop.setEnabled(True)
        self.btn_save_history.setEnabled(True)
        self.btn_download.setEnabled(True)

        engine_map = {
            "khmer-vits":       "Khmer VITS (Local)",
            "mms-tts":          "Meta MMS Khmer (Local)",
            "khmer-tts":        "Khmer TTS Open Source (Local)",
            "azure-tts":        "Azure Speech",
            "edge-tts":         "Microsoft Edge",
            "kiri-clone":       f"Kiri Cloned Voice ({result.voice})",
            "openvoice-clone":  f"OpenVoice V2 Reference Voice  ({result.voice})",
            "seed-vc-clone":    f"Seed-VC Reference Voice ({result.voice})",
            "voxpocket-clone":  f"VoxPocket Khmer (experimental) ({result.voice})",
            "paced":            f"Smart Pacing ({self._pacing_mode_key()})",
            "story":            "Story (អានតាមសាច់រឿង)",
            "kiri-tts":         "Kiri TTS (Khmer AI)",
        }
        engine_name = engine_map.get(
            result.engine_used, f"Edge TTS  ({result.engine_used})"
        )
        self.status_label.setText(
            f"Done: {os.path.basename(result.file_path)} — {engine_name}"
        )
        self.toast.show_message(f"Voice generated! Engine: {engine_name}")
        # Auto-play through the clean _play_file path
        self._play_file(result.file_path)

    def _on_generate_failed(self, error_msg):
        self._reset_generate_btn()
        self.status_label.setText("Generation failed.")
        self.toast.show_message("Voice generation failed. See details.", error=True)
        dialog = QMessageBox(self)
        dialog.setWindowTitle("TTS Error")
        dialog.setIcon(QMessageBox.Icon.Critical)
        dialog.setText("Could not generate voice.")
        dialog.setInformativeText(_error_summary(error_msg))
        dialog.setDetailedText(error_msg)
        dialog.exec()

    # ================================================================== #
    # Transport
    # ================================================================== #
    def on_play(self):
        if self._current_audio_path:
            self._play_file(self._current_audio_path)

    def on_pause(self):
        if self.player:
            if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()
            else:
                self.player.play()

    def on_stop(self):
        if self.player:
            self.player.stop()

    # ================================================================== #
    # Download / Save
    # ================================================================== #
    def on_download(self):
        if not self._current_audio_path or \
                not os.path.exists(self._current_audio_path):
            self.toast.show_message(
                "No audio to download. Generate voice first.", error=True
            )
            return
        snippet = (
            self.text_input.toPlainText().strip()[:30]
            .replace(" ", "_").replace("/", "-")
        )
        ext = os.path.splitext(self._current_audio_path)[1] or ".mp3"
        suggested = f"khmer_voice_{snippet}{ext}" if snippet else f"khmer_voice{ext}"
        dest, _ = QFileDialog.getSaveFileName(
            self, "Download Voice File",
            os.path.join(os.path.expanduser("~"), "Downloads", suggested),
            "Audio Files (*.mp3 *.wav);;All Files (*)",
        )
        if not dest:
            return
        try:
            if not os.path.splitext(dest)[1]:
                dest += ext
            if os.path.splitext(dest)[1].lower() not in (".wav", ".mp3"):
                raise ValueError("Choose WAV or MP3 for the downloaded voice.")
            if os.path.splitext(dest)[1].lower() != ext.lower():
                from modules.voice_cloning import export_clone
                export_clone(self._current_audio_path, dest)
            elif os.path.abspath(dest) != os.path.abspath(self._current_audio_path):
                shutil.copy2(self._current_audio_path, dest)
            self.toast.show_message(f"Downloaded: {os.path.basename(dest)}")
            QMessageBox.information(
                self, "ទាញយកបានជោគជ័យ ✅",
                f"Voice file saved to:\n{dest}"
            )
        except Exception as exc:
            self.toast.show_message(f"Download failed: {exc}", error=True)
            QMessageBox.critical(self, "Download Error", str(exc))

    def on_save(self):
        if not self._current_audio_path:
            return
        text        = self.text_input.toPlainText().strip()
        voice_label = self._current_result.voice
        speed       = self._current_result.speed
        pitch       = self._current_result.pitch
        db.save_audio_record(
            text, voice_label, speed, pitch, self._current_audio_path
        )
        self.toast.show_message("Saved to audio history.")
        QMessageBox.information(
            self, "បញ្ចប់ដោយជោគជ័យ ✅", "Saved to audio history successfully!"
        )
