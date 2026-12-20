"""
voice_profile_dialog.py
------------------------
Dialog for creating and managing custom voice profiles.

Features:
  - Upload an existing audio file (WAV/MP3) as voice sample
  - Record directly from microphone (if sounddevice is installed)
  - Validate an 8-second reference and set profile name and base voice gender
  - List / delete saved profiles
  - Plays back the sample audio for preview
"""

import os
import uuid
import threading
import subprocess
import sys

from PyQt6.QtCore import Qt, QUrl, pyqtSignal, QThread, pyqtSlot
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QFileDialog,
    QListWidget, QListWidgetItem, QMessageBox, QGroupBox,
    QProgressBar, QSplitter, QWidget, QTextEdit,
)

from modules.database_manager import db
from modules.text_to_speech import VOICES_DIR, voice_clone_engine
from modules.voice_cloning import prepare_reference, PROJECT_ROOT
from modules.kiri_api import create_voice_clone
from ui.worker import Worker
from ui.widgets import ScrollablePage

# Optional: sounddevice for microphone recording
try:
    import sounddevice as sd
    import numpy as np
    import scipy.io.wavfile as _wavfile
    _HAS_SOUNDDEVICE = True
except ImportError:
    _HAS_SOUNDDEVICE = False


# ---------------------------------------------------------------------------
# Background recording thread
# ---------------------------------------------------------------------------
class _RecordThread(QThread):
    finished = pyqtSignal(str)   # emits saved wav path
    error    = pyqtSignal(str)

    def __init__(self, out_path: str, duration: int = 15, sample_rate: int = 44100):
        super().__init__()
        self.out_path    = out_path
        self.duration    = duration
        self.sample_rate = sample_rate
        self._stop_flag  = threading.Event()

    def stop_early(self):
        self._stop_flag.set()

    def run(self):
        try:
            import sounddevice as sd
            import numpy as np
            import scipy.io.wavfile as wavfile

            frames = []
            block  = int(self.sample_rate * 0.1)   # 100 ms chunks

            with sd.InputStream(samplerate=self.sample_rate,
                                 channels=1, dtype="int16") as stream:
                elapsed = 0
                while elapsed < self.duration and not self._stop_flag.is_set():
                    chunk, _ = stream.read(block)
                    frames.append(chunk.copy())
                    elapsed += block / self.sample_rate

            audio = np.concatenate(frames, axis=0)
            wavfile.write(self.out_path, self.sample_rate, audio)
            self.finished.emit(self.out_path)
        except Exception as exc:
            self.error.emit(str(exc))


# ---------------------------------------------------------------------------
# Main dialog
# ---------------------------------------------------------------------------
class VoiceProfileDialog(QDialog):
    """
    Open with:
        dlg = VoiceProfileDialog(parent=self)
        dlg.exec()
    After closing, call db.get_voice_profiles() to refresh the list.
    """

    profilesChanged = pyqtSignal()   # emitted when list changes

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("👤 My Voice Profiles")
        self.setMinimumSize(720, 520)
        self.resize(900, 680)
        self._record_thread  = None
        self._task_worker = None
        self._sample_path    = ""     # path of the sample currently staged
        self._loaded_profile = None

        self.player       = QMediaPlayer()
        self.audio_output = QAudioOutput()
        self.player.setAudioOutput(self.audio_output)

        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(16, 14, 16, 14)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(ScrollablePage(self._build_left()))
        splitter.addWidget(self._build_right())
        splitter.setSizes([420, 340])
        root.addWidget(splitter)

        # Bottom close button
        btn_close = QPushButton("Close")
        btn_close.setFixedWidth(100)
        btn_close.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

        self._refresh_profile_list()
        self._on_provider_changed()

    # ================================================================== #
    # Left panel — create / edit a profile
    # ================================================================== #
    def _build_left(self) -> QWidget:
        pane = QWidget()
        lay  = QVBoxLayout(pane)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)

        header = QLabel("➕ Create / Update Profile")
        header.setProperty("class", "cardTitle")
        lay.addWidget(header)

        guide = self.provider_guide = QLabel(
            "Kiri TTS clones your voice online using the API key in Settings.\n"
            "Upload or record 6–30 seconds (8 seconds recommended). Longer uploads are trimmed.\n"
            "Use one clear speaker, without music.\n"
            "Creating a Kiri clone uploads your recording to your Kiri account.\n"
            "Your plan must include API access; cloned speech uses Kiri credits."
        )
        guide.setWordWrap(True)
        self._kiri_guide = guide.text()
        lay.addWidget(guide)
        provider_row = QHBoxLayout()
        provider_row.addWidget(QLabel("Clone engine:"))
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("Kiri TTS API", "kiri")
        self.provider_combo.addItem("OpenVoice V2 (local)", "openvoice")
        self.provider_combo.addItem("Seed-VC (local, Fast / Quality)", "seed-vc")
        self.provider_combo.addItem("VoxPocket Khmer (local, experimental)", "voxpocket")
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        provider_row.addWidget(self.provider_combo)
        lay.addLayout(provider_row)
        base_row = QHBoxLayout()
        base_row.addWidget(QLabel("Khmer reading:"))
        self.base_engine_combo = QComboBox()
        self.base_engine_combo.addItem("Local Khmer VITS (offline)", "khmer-vits")
        self.base_engine_combo.addItem("Microsoft Edge (sends text online)", "edge-tts")
        self.base_engine_combo.currentIndexChanged.connect(self._on_provider_changed)
        base_row.addWidget(self.base_engine_combo)
        lay.addLayout(base_row)
        self.reference_text_label = QLabel("Exact words spoken in the voice sample:")
        self.reference_text_edit = QTextEdit()
        self.reference_text_edit.setMaximumHeight(62)
        self.reference_text_edit.setAccessibleName("VoxPocket reference transcript")
        self.reference_text_edit.setPlaceholderText("Type the exact words in the recording, in its original language.")
        lay.addWidget(self.reference_text_label)
        lay.addWidget(self.reference_text_edit)
        self.btn_setup = QPushButton("Set Up Voice Cloning")
        self.btn_setup.setProperty("class", "secondaryBtn")
        self.btn_setup.clicked.connect(self._on_setup_cloning)
        self.btn_setup.setToolTip(voice_clone_engine.availability()[1])
        self.btn_setup.setVisible(False)
        lay.addWidget(self.btn_setup)

        # Profile name
        row_name = QHBoxLayout()
        row_name.addWidget(QLabel("Profile Name:"))
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g.  My Voice, Dad, Narrator …")
        row_name.addWidget(self.name_input)
        lay.addLayout(row_name)

        # Gender
        row_gender = QHBoxLayout()
        row_gender.addWidget(QLabel("Gender:"))
        self.gender_combo = QComboBox()
        self.gender_combo.addItems(["neutral", "male", "female"])
        self.gender_combo.setToolTip(
            "Selects the Khmer pronunciation voice before reference voice conversion.\n"
            "The uploaded recording supplies the target voice."
        )
        row_gender.addWidget(self.gender_combo)
        row_gender.addStretch()
        lay.addLayout(row_gender)

        # Notes
        lay.addWidget(QLabel("Notes (optional):"))
        self.notes_input = QTextEdit()
        self.notes_input.setMaximumHeight(52)
        self.notes_input.setPlaceholderText("e.g.  Recorded in quiet room, 30 s sample …")
        lay.addWidget(self.notes_input)

        # ---- Voice Sample ----
        sample_box = self.sample_box = QGroupBox("🎤 Voice Sample  (8s supported · auto-trim)")
        sample_lay = QVBoxLayout(sample_box)

        self.sample_label = QLabel("No sample selected.")
        self.sample_label.setWordWrap(True)
        self.sample_label.setProperty("class", "pageSubtitle")
        sample_lay.addWidget(self.sample_label)

        btn_row = QHBoxLayout()

        self.btn_upload = QPushButton("📂 Upload Audio File")
        self.btn_upload.setProperty("class", "secondaryBtn")
        self.btn_upload.clicked.connect(self._on_upload_sample)
        btn_row.addWidget(self.btn_upload)

        self.btn_record = QPushButton("🎙 Record  (15 s)")
        self.btn_record.setProperty("class", "secondaryBtn")
        self.btn_record.setEnabled(_HAS_SOUNDDEVICE)
        self.btn_record.setToolTip(
            "Record 15 seconds from your default microphone.\n"
            "Install sounddevice + scipy to enable:\n"
            "  pip install sounddevice scipy"
            if not _HAS_SOUNDDEVICE else
            "Record 15 seconds from your default microphone."
        )
        self.btn_record.clicked.connect(self._on_record)
        btn_row.addWidget(self.btn_record)

        self.btn_stop_record = QPushButton("⏹ Stop")
        self.btn_stop_record.setProperty("class", "secondaryBtn")
        self.btn_stop_record.setVisible(False)
        self.btn_stop_record.clicked.connect(self._on_stop_record)
        btn_row.addWidget(self.btn_stop_record)

        btn_preview = QPushButton("▶ Preview")
        btn_preview.setProperty("class", "secondaryBtn")
        btn_preview.clicked.connect(self._on_preview_sample)
        btn_row.addWidget(btn_preview)

        sample_lay.addLayout(btn_row)

        self.record_progress = QProgressBar()
        self.record_progress.setRange(0, 150)   # 15 s × 10 ticks
        self.record_progress.setVisible(False)
        self.record_progress.setTextVisible(False)
        self.record_progress.setFixedHeight(6)
        sample_lay.addWidget(self.record_progress)

        lay.addWidget(sample_box)

        # Save button
        self.btn_save_profile = QPushButton("Clone with Kiri & Save Profile")
        self.btn_save_profile.clicked.connect(self._on_save_profile)
        lay.addWidget(self.btn_save_profile)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setProperty("class", "pageSubtitle")
        lay.addWidget(self.status_label)

        lay.addStretch()
        return pane

    # ================================================================== #
    # Right panel — saved profiles list
    # ================================================================== #
    def _build_right(self) -> QWidget:
        pane = QWidget()
        lay  = QVBoxLayout(pane)
        lay.setContentsMargins(8, 0, 0, 0)
        lay.setSpacing(8)

        header = QLabel("📋 Saved Profiles")
        header.setProperty("class", "cardTitle")
        lay.addWidget(header)

        self.profile_list = QListWidget()
        self.profile_list.setAlternatingRowColors(True)
        self.profile_list.itemClicked.connect(self._on_profile_selected)
        lay.addWidget(self.profile_list)

        btn_row = QHBoxLayout()

        btn_load = QPushButton("✏️ Load into Editor")
        btn_load.setProperty("class", "secondaryBtn")
        btn_load.clicked.connect(self._on_load_selected)
        btn_row.addWidget(btn_load)

        btn_delete = QPushButton("🗑 Delete")
        btn_delete.setProperty("class", "dangerBtn")
        btn_delete.clicked.connect(self._on_delete_selected)
        btn_row.addWidget(btn_delete)

        lay.addLayout(btn_row)
        return pane

    # ================================================================== #
    # Slots — sample management
    # ================================================================== #
    def _on_upload_sample(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Voice Sample",
            os.path.expanduser("~"),
            "Audio Files (*.wav *.mp3 *.m4a *.ogg *.flac);;All Files (*)",
        )
        if not path:
            return
        self.reference_text_edit.clear()
        self._stage_sample(path, copy=True)

    def _stage_sample(self, src_path: str, copy: bool = True):
        """Prepare and validate uploads off the GUI thread; retain the original."""
        if self._task_worker and self._task_worker.isRunning():
            return
        self.player.stop()
        self._sample_path = ""
        self.sample_label.setText("Checking the new recording…")
        self.sample_label.setStyleSheet("")
        dest = os.path.join(VOICES_DIR, f"sample_{uuid.uuid4().hex[:12]}.wav")
        self._set_busy(True)
        self._set_status("Checking recording and preparing the reference voice…")
        self._task_worker = Worker(prepare_reference, src_path, dest)
        self._task_worker.finished_ok.connect(self._on_sample_ready)
        self._task_worker.failed.connect(self._on_sample_error)
        self._task_worker.finished.connect(lambda: self._set_busy(False))
        self._task_worker.start()

    def _on_sample_error(self, error):
        self.sample_label.setText("Recording could not be used. Upload a new sample.")
        self.sample_label.setStyleSheet("color:#e35d6a;")
        self._set_status(error.splitlines()[-1], error=True)

    def _on_sample_ready(self, sample):
        self._sample_path = sample.file_path
        self.sample_label.setText(
            f"✅ {sample.duration_sec:.1f}s reference · {sample.audible_sec:.1f}s audible\n"
            f"{os.path.basename(sample.file_path)}"
        )
        self.sample_label.setStyleSheet("color:#7ee787;")
        self._set_status(" ".join(sample.warnings) or "Reference ready. Save the profile, then select Use My Voice.")

    def _set_busy(self, busy):
        self.btn_upload.setEnabled(not busy)
        self.btn_record.setEnabled(not busy and _HAS_SOUNDDEVICE)
        self.btn_save_profile.setEnabled(not busy)
        self.btn_setup.setEnabled(not busy)
        for widget in (self.provider_combo, self.base_engine_combo, self.name_input, self.gender_combo,
                       self.notes_input, self.profile_list, self.reference_text_edit):
            widget.setEnabled(not busy)
        direct = self.provider_combo.currentData() in ("kiri", "voxpocket")
        self.gender_combo.setEnabled(not busy and not direct)
        self.base_engine_combo.setEnabled(not busy and not direct)

    def _on_provider_changed(self):
        is_kiri = self.provider_combo.currentData() == "kiri"
        is_voxpocket = self.provider_combo.currentData() == "voxpocket"
        self.reference_text_label.setVisible(is_voxpocket)
        self.reference_text_edit.setVisible(is_voxpocket)
        if is_kiri:
            self.provider_guide.setText(self._kiri_guide)
        elif is_voxpocket:
            self.provider_guide.setText(
                "VoxPocket Khmer is an experimental local voice-cloning model.\n"
                "Upload or record 6–9 seconds of one clear speaker and type exactly what is spoken.\n"
                "It reads Khmer directly; the Khmer reading and gender controls are not used.\n"
                "Set Up downloads the model into a separate runtime. Generation can be slow on CPU."
            )
        else:
            engine = "Seed-VC" if self.provider_combo.currentData() == "seed-vc" else "OpenVoice V2"
            privacy = ("Text and recording stay on your computer. Khmer reading is generated locally."
                       if self.base_engine_combo.currentData() == "khmer-vits" else
                       "The recording stays on your computer. Edge receives the text for Khmer pronunciation.")
            self.provider_guide.setText(
                f"{engine} converts speech locally using your reference recording.\n"
                "Use one clear speaker without music; 8–30 seconds is recommended.\n"
                + privacy + "\nFirst setup downloads the model; quality conversion can be slow on CPU."
            )
        self.btn_setup.setVisible(not is_kiri)
        if not is_kiri:
            self.btn_setup.setToolTip(voice_clone_engine.availability({"provider": self.provider_combo.currentData()})[1])
        self.gender_combo.setEnabled(not is_kiri and not is_voxpocket)
        self.base_engine_combo.setEnabled(not is_kiri and not is_voxpocket)
        self.btn_record.setText("🎙 Record (8 s)" if is_voxpocket else "🎙 Record (15 s)")
        self.sample_box.setTitle("🎤 Voice Sample (6–9 s + exact transcript)" if is_voxpocket
                                else "🎤 Voice Sample (8s supported · auto-trim)")
        self.notes_input.setPlaceholderText("e.g. Recorded in a quiet room, 8 s sample…" if is_voxpocket
                                            else "e.g. Recorded in a quiet room, 30 s sample…")
        self.btn_save_profile.setText("Clone with Kiri & Save Profile" if is_kiri else "Save Local Profile")

    def _on_setup_cloning(self):
        if self._task_worker and self._task_worker.isRunning():
            return
        self._set_busy(True)
        self._set_status("Setting up voice cloning. The first setup downloads the voice model…")
        self._task_worker = Worker(self._run_setup, self.provider_combo.currentData())
        self._task_worker.progress.connect(lambda message: self._set_status(message[-200:]))
        self._task_worker.finished_ok.connect(lambda _: self._set_status("Voice cloning installed. You can now generate with your profile."))
        self._task_worker.failed.connect(lambda error: self._set_status(error.splitlines()[-1], error=True))
        self._task_worker.finished.connect(lambda: self._set_busy(False))
        self._task_worker.start()

    @staticmethod
    def _run_setup(provider="openvoice", progress_cb=None):
        script = {"seed-vc": "setup_seed_voice.py", "voxpocket": "setup_voxpocket.py"}.get(provider, "setup_voice_cloning.py")
        process = subprocess.Popen(
            [sys.executable, "-u", str(PROJECT_ROOT / "scripts" / script)],
            cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        last_lines = []
        for line in process.stdout:
            message = line.strip()
            if message:
                last_lines.append(message)
                last_lines = last_lines[-8:]
                if progress_cb:
                    progress_cb(message)
        if process.wait() != 0:
            raise RuntimeError("Setup failed: " + " ".join(last_lines))

    def done(self, result):
        if ((self._task_worker and self._task_worker.isRunning()) or
                (self._record_thread and self._record_thread.isRunning())):
            self._set_status("Please wait for the current operation to finish before closing.")
            return
        self.player.stop()
        super().done(result)

    def _on_preview_sample(self):
        if not self._sample_path or not os.path.exists(self._sample_path):
            self._set_status("No sample to preview.", error=True)
            return
        self.player.setSource(QUrl.fromLocalFile(self._sample_path))
        self.player.play()

    # ================================================================== #
    # Slots — recording
    # ================================================================== #
    def _on_record(self):
        if not _HAS_SOUNDDEVICE:
            QMessageBox.warning(
                self, "Missing Package",
                "Recording requires sounddevice and scipy.\n\n"
                "Install them with:\n"
                "  pip install sounddevice scipy\n\n"
                "Then restart the app.",
            )
            return

        out_path = os.path.join(VOICES_DIR, f"recorded_{uuid.uuid4().hex[:8]}.wav")
        self._record_duration = 8 if self.provider_combo.currentData() == "voxpocket" else 15
        self._record_thread = _RecordThread(out_path, duration=self._record_duration)
        self._record_thread.finished.connect(self._on_record_done)
        self._record_thread.error.connect(self._on_record_error)
        self._record_thread.start()

        self._set_busy(True)
        self.btn_stop_record.setVisible(True)
        self.record_progress.setVisible(True)
        self.record_progress.setValue(0)
        self.record_progress.setMaximum(self._record_duration * 10)
        self._set_status(f"🔴 Recording … speak now ({self._record_duration} s max)")

        # Animate the progress bar with a QTimer
        from PyQt6.QtCore import QTimer
        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(100)   # 100 ms tick
        self._rec_ticks = 0
        self._rec_timer.timeout.connect(self._on_record_tick)
        self._rec_timer.start()

    def _on_record_tick(self):
        self._rec_ticks += 1
        self.record_progress.setValue(self._rec_ticks)
        if self._rec_ticks >= self._record_duration * 10:
            self._rec_timer.stop()

    def _on_stop_record(self):
        if self._record_thread and self._record_thread.isRunning():
            self._record_thread.stop_early()
        if hasattr(self, "_rec_timer"):
            self._rec_timer.stop()

    @pyqtSlot(str)
    def _on_record_done(self, wav_path: str):
        if hasattr(self, "_rec_timer"):
            self._rec_timer.stop()
        self.btn_stop_record.setVisible(False)
        self.record_progress.setVisible(False)
        self.reference_text_edit.clear()
        self._stage_sample(wav_path, copy=False)

    def _on_record_error(self, error):
        if hasattr(self, "_rec_timer"):
            self._rec_timer.stop()
        self.btn_stop_record.setVisible(False)
        self.record_progress.setVisible(False)
        self._set_busy(False)
        self._set_status(f"Record error: {error}", error=True)

    # ================================================================== #
    # Slots — save / load / delete profiles
    # ================================================================== #
    def _on_save_profile(self):
        if self._task_worker and self._task_worker.isRunning():
            return
        name = self.name_input.text().strip()
        if not name:
            self._set_status("Please enter a profile name.", error=True)
            return
        provider = self.provider_combo.currentData()
        loaded = self._loaded_profile or {}
        reuse_id = (loaded.get("kiri_voice_id", "") if provider == "kiri"
                    and loaded.get("provider") == "kiri" and loaded.get("name") == name
                    and loaded.get("sample_path") == self._sample_path else "")
        if not reuse_id and (not self._sample_path or not os.path.exists(self._sample_path)):
            self._set_status("Please upload or record a voice sample first.", error=True)
            return
        reference_text = self.reference_text_edit.toPlainText().strip()
        if provider == "voxpocket":
            from modules.voxpocket import validate_reference, VoxPocketError
            try:
                validate_reference(self._sample_path, reference_text)
            except VoxPocketError as exc:
                self._set_status(str(exc), error=True)
                return

        profile = dict(
            name        = name,
            sample_path = self._sample_path,
            gender      = self.gender_combo.currentText(),
            pitch_offset= 0.0,
            speed_offset= 0.0,
            notes       = self.notes_input.toPlainText().strip(),
            provider    = provider,
            kiri_voice_id = reuse_id,
            base_engine = self.base_engine_combo.currentData(),
            reference_text = reference_text if provider == "voxpocket" else "",
            seed_checkpoint = (loaded.get("seed_checkpoint", "") if provider == "seed-vc"
                               and loaded.get("sample_path") == self._sample_path else ""),
            voxpocket_checkpoint = (loaded.get("voxpocket_checkpoint", "") if provider == "voxpocket"
                                    and loaded.get("sample_path") == self._sample_path
                                    and loaded.get("reference_text", "") == reference_text else ""),
        )
        if provider == "kiri" and not reuse_id:
            from modules.text_to_speech import KIRI_API_KEY
            key = db.get_setting("kiri_api_key", "") or KIRI_API_KEY or os.environ.get("KIRI_API_KEY", "")
            if not key:
                self._set_status("Save your Kiri API key in Settings before cloning a voice.", error=True)
                return
            self._set_busy(True)
            self._set_status("Uploading recording to Kiri…")
            self._task_worker = Worker(create_voice_clone, name, self._sample_path, key)
            self._task_worker.progress.connect(self._set_status)
            self._task_worker.finished_ok.connect(lambda voice_id: self._save_ready_profile(dict(profile, kiri_voice_id=voice_id)))
            self._task_worker.failed.connect(self._on_clone_error)
            self._task_worker.finished.connect(lambda: self._set_busy(False))
            self._task_worker.start()
            return
        self._save_ready_profile(profile)

    def _on_clone_error(self, error):
        message = error.strip().splitlines()[-1] if error.strip() else "Voice cloning failed. Please retry."
        message = message.removeprefix("modules.kiri_api.KiriAPIError: ")
        self._set_status(message, error=True)

    def _save_ready_profile(self, profile):
        # Retain the server id even if local persistence fails, so Save can
        # retry the local write without creating a second online clone.
        self._loaded_profile = profile
        try:
            db.save_voice_profile(**profile)
        except Exception:
            voice_id = profile.get("kiri_voice_id", "")
            self._set_status(f"Could not save profile locally. Kiri voice id: {voice_id}. Check your dashboard before retrying.", error=True)
            return
        self._set_status(f"✅ Profile '{profile['name']}' saved. Select Use My Voice to generate speech.")
        self._refresh_profile_list()
        self.profilesChanged.emit()

    def _on_profile_selected(self, item: QListWidgetItem):
        # Single-click just highlights; double-click or Load button populates the editor
        pass

    def _on_load_selected(self):
        if ((self._task_worker and self._task_worker.isRunning()) or
                (self._record_thread and self._record_thread.isRunning())):
            return
        item = self.profile_list.currentItem()
        if not item:
            return
        profile_name = item.data(Qt.ItemDataRole.UserRole)
        profile = db.get_voice_profile(profile_name)
        if not profile:
            return
        self._loaded_profile = profile
        self.provider_combo.setCurrentIndex(max(0, self.provider_combo.findData(profile.get("provider", "openvoice"))))
        self.base_engine_combo.setCurrentIndex(max(0, self.base_engine_combo.findData(profile.get("base_engine", "edge-tts"))))
        self.name_input.setText(profile["name"])
        idx = self.gender_combo.findText(profile.get("gender", "neutral"))
        if idx >= 0:
            self.gender_combo.setCurrentIndex(idx)
        self.notes_input.setPlainText(profile.get("notes") or "")
        self.reference_text_edit.setPlainText(profile.get("reference_text") or "")
        sample = profile.get("sample_path", "")
        self._sample_path = ""
        self.sample_label.setText("No sample selected.")
        if profile.get("provider") == "kiri" and profile.get("kiri_voice_id"):
            self._sample_path = sample
            self.sample_label.setText(f"Kiri voice: {profile['kiri_voice_id']}")
            self._set_status("Kiri clone ready. Upload a new sample with a new name to create another clone.")
        elif profile.get("provider") == "voxpocket" and profile.get("voxpocket_checkpoint") and sample and os.path.isfile(sample):
            self.player.stop()
            self._sample_path = sample
            self.sample_label.setText(f"Fine-tuned VoxPocket · {os.path.basename(sample)}")
            self._set_status("Fine-tuned VoxPocket voice loaded. A different recording or transcript will use the base model.")
        elif profile.get("seed_checkpoint") and sample and os.path.isfile(sample):
            self.player.stop()
            self._sample_path = sample
            self.sample_label.setText(f"Fine-tuned Seed-VC · {os.path.basename(sample)}")
            self._set_status("Fine-tuned voice loaded. A different recording will use the base model.")
        elif sample and os.path.exists(sample):
            self._stage_sample(sample)
        else:
            self._set_status("Sample file is missing. Upload a new recording.", error=True)

    def _on_delete_selected(self):
        if self._task_worker and self._task_worker.isRunning():
            return
        item = self.profile_list.currentItem()
        if not item:
            return
        profile_name = item.data(Qt.ItemDataRole.UserRole)
        reply = QMessageBox.question(
            self, "Delete Profile",
            f"Delete voice profile '{profile_name}'?\n\n"
            "The voice sample and any Kiri account clone are kept.\n"
            "Manage online clones in your Kiri dashboard.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        db.delete_voice_profile(profile_name)
        if self._loaded_profile and self._loaded_profile.get("name") == profile_name:
            self._loaded_profile = None
        self._refresh_profile_list()
        self.profilesChanged.emit()
        self._set_status(f"Deleted '{profile_name}'.")

    # ================================================================== #
    # Helpers
    # ================================================================== #
    def _refresh_profile_list(self):
        self.profile_list.clear()
        profiles = db.get_voice_profiles()
        for p in profiles:
            provider = {"kiri": "Kiri API", "seed-vc": "Seed-VC",
                        "voxpocket": "VoxPocket (experimental)"}.get(p.get("provider"), "OpenVoice")
            if p.get("provider") == "voxpocket" and p.get("voxpocket_checkpoint"):
                provider = "VoxPocket · Fine-tuned"
            elif p.get("provider") == "seed-vc" and p.get("seed_checkpoint"):
                provider = "Seed-VC · Fine-tuned"
            label = f"👤 {p['name']}  [{provider}]"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, p["name"])
            sample = p.get("sample_path", "")
            if p.get("provider") == "kiri":
                item.setToolTip(f"Kiri voice: {p.get('kiri_voice_id', '')}")
            elif sample and os.path.exists(sample):
                item.setToolTip(f"Sample: {sample}")
            else:
                item.setToolTip("⚠️ Sample file missing — upload a new recording to clone this voice.")
            self.profile_list.addItem(item)

        if not profiles:
            placeholder = QListWidgetItem("No profiles yet — create one on the left.")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.profile_list.addItem(placeholder)

    def _set_status(self, msg: str, error: bool = False):
        self.status_label.setText(msg)
        self.status_label.setStyleSheet(
            "color:#e35d6a;" if error else "color:#7ee787;"
        )
