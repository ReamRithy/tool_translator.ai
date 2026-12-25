"""
text_to_speech.py
-----------------
Fast, lean Khmer speech synthesis engine:
  - Primary online voices: Microsoft Edge Neural (km-KH-PisethNeural, km-KH-SreymomNeural)
  - Optional providers: Kiri TTS / Kiri Voice Clone, OpenVoice V2, local Khmer VITS, Azure, HF
  - Parallel story/hook pacing with single-pass FFmpeg assembly and zero per-clip loudnorm overhead
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
import math
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import threading
from time import sleep
from typing import Callable, Optional
import uuid
import wave

import requests as _requests

from modules.khmer_text_normalizer import normalize_for_kiri, normalize_for_tts, normalize_for_voxpocket
from modules.speech_pacing import split_sentences, story_cues
from modules.speech_retry import retry_after_seconds
from modules.video_processor import _ffmpeg_bin
from modules.voice_catalog import DEFAULT_VOICE, VOICES, voice_for, profile_for_label

try:
    import edge_tts  # noqa: F401
    _HAS_EDGE_TTS = True
except ImportError:
    _HAS_EDGE_TTS = False

AUDIO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "audio")
VOICES_DIR = os.path.join(AUDIO_DIR, "voices")
os.makedirs(VOICES_DIR, exist_ok=True)

KIRI_API_URL = "https://api.kiritts.com/v1/audio/speech"
KIRI_API_KEY = os.environ.get("KIRI_API_KEY", "")

KIRI_VOICES: dict[str, str] = {
    "ស្រី Bosba  (បូស្បា)": "Bosba",
    "ប្រុស Arun  (អារុណ)": "Arun",
}

_FEMALE_BASE = "km-KH-SreymomNeural"
_MALE_BASE = "km-KH-PisethNeural"

_EDGE_FALLBACK: dict[str, tuple[str, float, int, str]] = {
    "ស្រី Bosba  (បូស្បា)": (_FEMALE_BASE, 0.0, 0, "female"),
    "ប្រុស Arun  (អារុណ)": (_MALE_BASE, 0.0, 0, "male"),
    "Male 01 (PisethNeural)": (_MALE_BASE, 0.0, 0, "male"),
    "Female 01 (SreymomNeural)": (_FEMALE_BASE, 0.0, 0, "female"),
}
for _label, _voice in VOICES.items():
    _base = _voice.speaker if _voice.engine == "edge-tts" else (
        _MALE_BASE if _voice.gender == "male" else _FEMALE_BASE
    )
    _EDGE_FALLBACK.setdefault(_label, (_base, 0.0, 0, _voice.gender))

VOICE_PRESETS: dict[str, tuple[str, float, int, str]] = {
    label: (_MALE_BASE if voice.gender == "male" else _FEMALE_BASE, 0.0, 0, voice.gender)
    for label, voice in VOICES.items()
}


def _load_kiri_key_from_db() -> str:
    try:
        from modules.database_manager import db as _db
        return _db.get_setting("kiri_api_key", "")
    except Exception:
        return ""


class TextToSpeechError(Exception):
    pass


class SpeechServiceUnavailable(TextToSpeechError):
    """Service-wide failure that pauses/defers remaining subtitle batch lines."""

    def __init__(self, message, *, failure_kind="", retry_after=None, retryable=True, interrupted=False):
        super().__init__(message)
        self.failure_kind = failure_kind
        self.retry_after = retry_after
        self.retryable = retryable
        self.interrupted = interrupted


class EdgeSpeechUnavailable(SpeechServiceUnavailable):
    """Recoverable Edge TTS connection or empty-audio error."""


class _KiriPlanError(Exception):
    """Raised internally when the Kiri account lacks API access (HTTP 403)."""


@dataclass
class TTSResult:
    file_path: str
    voice: str
    speed: float
    pitch: float
    duration_sec: float = 0.0
    engine_used: str = ""
    speaker_id: str = ""


def _create_silence_wav(out_path: str, duration_ms: int) -> None:
    sample_rate = 48000
    n_samples = max(1, int(sample_rate * duration_ms / 1000))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_samples)


def _decode_segment_pcm(src_path: str, dst_wav: str, semitones: float = 0.0) -> str:
    cmd = [_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", src_path]
    if abs(semitones) > 0.01:
        factor = 2 ** (semitones / 12.0)
        cmd.extend([
            "-filter:a",
            f"aresample=48000,asetrate=48000*{factor:.6f},aresample=48000,atempo={1/factor:.6f}",
        ])
    cmd.extend(["-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", dst_wav])
    subprocess.run(
        cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return dst_wav


class VoiceCloneEngine:
    """Cloned voice synthesis via Kiri API or local OpenVoice V2 converter."""

    @staticmethod
    def label_from_profile_name(name: str) -> str:
        return f"👤 {name}"

    def availability(self, profile=None) -> tuple[bool, str]:
        if profile and profile.get("provider") == "voxpocket":
            from modules.voxpocket import voxpocket_engine
            return voxpocket_engine.availability(profile.get("voxpocket_checkpoint", ""))
        if profile and profile.get("provider") == "seed-vc":
            from modules.seed_voice import seed_voice_cloner
            return seed_voice_cloner.availability(profile.get("seed_checkpoint", ""))
        from modules.voice_cloning import openvoice_cloner
        return openvoice_cloner.availability()

    def _generate_voxpocket(self, text, profile, speed, pitch_semitones, out_path,
                            progress_cb, pacing_mode, hook_sentences,
                            hook_speed_boost, dramatic_pause_ms):
        from modules.voxpocket import voxpocket_engine, validate_reference
        from modules.voice_cloning import export_clone, VoiceCloningError
        if not text or not text.strip():
            raise TextToSpeechError("Enter Khmer text before generating speech.")
        if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
            raise TextToSpeechError("Voice speed must be between 0.5x and 2.0x.")
        if not math.isfinite(pitch_semitones) or not -12 <= pitch_semitones <= 12:
            raise TextToSpeechError("Voice pitch must be between -12 and +12 semitones.")
        sample = profile.get("sample_path", "")
        transcript = profile.get("reference_text", "")
        checkpoint = profile.get("voxpocket_checkpoint", "")
        destination = Path(out_path or os.path.join(AUDIO_DIR, f"voxpocket_{uuid.uuid4().hex[:10]}.wav")).resolve()
        if destination == Path(sample).resolve():
            raise TextToSpeechError("Choose an output different from the reference sample.")
        if destination.suffix.lower() not in (".wav", ".mp3"):
            raise TextToSpeechError("VoxPocket audio must be saved as WAV or MP3.")
        normalized = normalize_for_voxpocket(text) or text
        segments = []
        if pacing_mode == "story":
            segments = [(cue.text, max(.5, min(2., speed * cue.speed_factor)),
                         max(-12., min(12., pitch_semitones + cue.pitch_semitones)), cue.pause_ms)
                        for cue in story_cues(normalized, dramatic_pause_ms=dramatic_pause_ms)]
        else:
            blocks = normalized.split("|||") if "dramatic" in pacing_mode else [normalized]
            sentence_index = 0
            for index, block in enumerate(blocks):
                for sentence in split_sentences(block):
                    rate = min(2., speed + hook_speed_boost) if "hook" in pacing_mode and sentence_index < hook_sentences else speed
                    segments.append((sentence, rate, pitch_semitones, 0))
                    sentence_index += 1
                if index < len(blocks) - 1:
                    segments.append(("", speed, pitch_semitones, dramatic_pause_ms))
        if not any(part.strip() for part, _, _, _ in segments):
            raise TextToSpeechError("Enter Khmer words before generating speech.")
        if any(len(part) > 400 for part, _, _, _ in segments):
            raise TextToSpeechError("VoxPocket is experimental: split long text into sentences of at most 400 characters.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        notify = progress_cb or (lambda _: None)
        try:
            validate_reference(sample, transcript)
            with TemporaryDirectory(prefix="voxpocket_audio_", dir=destination.parent) as temporary:
                combined = Path(temporary) / "combined.wav"
                with wave.open(str(combined), "wb") as joined:
                    joined.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                    for index, (part, rate, pitch, pause) in enumerate(segments):
                        if not part:
                            joined.writeframes(b"\0\0" * max(0, int(pause * 48)))
                            continue
                        notify(f"VoxPocket [{index + 1}/{len(segments)}] generating locally…")
                        raw = Path(temporary) / "generated.wav"
                        adjusted, pcm = Path(temporary) / "adjusted.wav", Path(temporary) / "pcm.wav"
                        if checkpoint:
                            voxpocket_engine.synthesize(part, sample, transcript, raw, notify, checkpoint=checkpoint)
                        else:
                            voxpocket_engine.synthesize(part, sample, transcript, raw, notify)
                        export_clone(raw, adjusted, rate, pitch)
                        _decode_segment_pcm(str(adjusted), str(pcm))
                        from modules.audio_continuity import append_pcm, trim_outer_silence
                        trimmed = Path(temporary) / "trimmed.wav"
                        trim_outer_silence(pcm, trimmed)
                        append_pcm(joined, trimmed)
                from modules.voxpocket import apply_clarity_mastering, reference_needs_clarity_boost
                with wave.open(str(combined), "rb") as audio:
                    duration = audio.getnframes() / audio.getframerate()
                clarified = Path(temporary) / "clarified.wav"
                apply_clarity_mastering(
                    combined, clarified,
                    boost_clarity=reference_needs_clarity_boost(sample),
                )
                completed = Path(temporary) / ("complete" + destination.suffix.lower())
                export_clone(clarified, completed)
                os.replace(completed, destination)
            return TTSResult(str(destination), profile["name"], speed, pitch_semitones,
                             duration_sec=duration, engine_used="voxpocket-clone")
        except (VoiceCloningError, OSError, subprocess.SubprocessError, wave.Error) as exc:
            raise TextToSpeechError(str(exc)) from exc

    def generate(
        self,
        text: str,
        profile: dict,
        speed: float = 1.0,
        pitch_semitones: float = 0.0,
        out_path: Optional[str] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        pacing_mode: str = "normal",
        hook_sentences: int = 2,
        hook_speed_boost: float = 0.25,
        dramatic_pause_ms: int = 700,
    ) -> TTSResult:
        if profile.get("provider") == "voxpocket":
            return self._generate_voxpocket(text, profile, speed, pitch_semitones, out_path,
                                            progress_cb, pacing_mode, hook_sentences,
                                            hook_speed_boost, dramatic_pause_ms)
        if profile.get("provider") == "kiri":
            if out_path and profile.get("sample_path") and (
                os.path.realpath(out_path) == os.path.realpath(profile["sample_path"])
            ):
                raise TextToSpeechError("Choose an output file different from the reference sample.")
            voice_id = profile.get("kiri_voice_id", "")
            if not voice_id:
                raise TextToSpeechError("This Kiri profile has no voice id. Create the clone again.")
            tts = TextToSpeech(engine="kiri-clone")
            tts.kiri_voice_id = voice_id
            result = tts.generate_with_pacing(
                text, voice_id, speed, pitch_semitones, out_path=out_path,
                pacing_mode=pacing_mode, hook_sentences=hook_sentences,
                hook_speed_boost=hook_speed_boost, dramatic_pause_ms=dramatic_pause_ms,
                progress_cb=progress_cb,
            )
            result.voice = profile["name"]
            result.engine_used = "kiri-clone"
            return result

        from modules.voice_cloning import (
            VoiceCloningError, export_clone, openvoice_cloner, prepare_reference_cached,
        )
        converter = openvoice_cloner
        engine_used = "openvoice-clone"
        checkpoint = ""
        if profile.get("provider") == "seed-vc":
            from modules.seed_voice import seed_voice_cloner
            converter = seed_voice_cloner
            checkpoint = profile.get("seed_checkpoint", "")
            engine_used = "seed-vc-clone"

        if not text or not text.strip():
            raise TextToSpeechError("Please enter Khmer text to generate speech.")
        if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
            raise TextToSpeechError("Voice speed must be between 0.5x and 2.0x.")
        if not math.isfinite(pitch_semitones) or not -12 <= pitch_semitones <= 12:
            raise TextToSpeechError("Voice pitch must be between -12 and +12 semitones.")
        base_engine = profile.get("base_engine", "edge-tts")
        if base_engine not in ("edge-tts", "khmer-vits"):
            raise TextToSpeechError("Choose Local Khmer VITS or Microsoft Edge as the profile pronunciation engine.")
        if base_engine == "edge-tts" and not _HAS_EDGE_TTS:
            raise TextToSpeechError("Khmer voice cloning requires edge-tts. Install it and restart the app.")

        out_path = out_path or os.path.join(AUDIO_DIR, f"clone_{uuid.uuid4().hex[:10]}.wav")
        if os.path.splitext(out_path)[1].lower() not in (".wav", ".mp3"):
            raise TextToSpeechError("Cloned audio must be saved as WAV or MP3.")
        sample_path = profile.get("sample_path", "")
        if sample_path and os.path.realpath(sample_path) == os.path.realpath(out_path):
            raise TextToSpeechError("Choose an output file different from the reference sample.")

        notify = progress_cb or (lambda _msg: None)
        os.makedirs(AUDIO_DIR, exist_ok=True)
        try:
            converter.require_available()
            with TemporaryDirectory(prefix="voice_clone_", dir=AUDIO_DIR) as temp:
                if checkpoint:
                    # Training binds the exact prepared WAV to its weights. A second
                    # trim or PCM conversion here would change that fingerprint.
                    ready, message = converter.availability(checkpoint)
                    if not ready:
                        raise VoiceCloningError(message)
                    reference = sample_path
                else:
                    notify("Checking reference audio (8-second samples are supported)…")
                    sample = prepare_reference_cached(sample_path, os.path.join(temp, "reference.wav"))
                    for warning in sample.warnings:
                        notify(warning)
                    reference = sample.file_path

                base_voice = _MALE_BASE if profile.get("gender") == "male" else _FEMALE_BASE
                source = os.path.join(temp, "source.mp3" if pacing_mode == "normal" and base_engine == "edge-tts" else "source.wav")
                notify("Generating Khmer pronunciation before voice conversion…")
                tts = TextToSpeech(engine=base_engine)
                normalized = normalize_for_tts(text) or text

                def _gen_source(voice: str) -> None:
                    if base_engine == "khmer-vits":
                        from modules.khmer_vits import KhmerVitsError, CHECKPOINT, synthesize_to_file
                        if not CHECKPOINT.is_file():
                            raise TextToSpeechError("Local Khmer pronunciation model is missing. Run scripts/setup_khmer_vits.py first.")
                        speaker = "Arun" if voice == _MALE_BASE else "Bosba"
                        try:
                            if pacing_mode == "normal":
                                synthesize_to_file(normalized, speaker, source, progress_cb=progress_cb)
                            else:
                                label = next(label for label, name in KIRI_VOICES.items() if name == speaker)
                                tts.generate_with_pacing(
                                    text, label, out_path=source, pacing_mode=pacing_mode,
                                    hook_sentences=hook_sentences, hook_speed_boost=hook_speed_boost,
                                    dramatic_pause_ms=dramatic_pause_ms, progress_cb=progress_cb,
                                )
                        except KhmerVitsError as exc:
                            raise TextToSpeechError(str(exc)) from exc
                        return
                    if pacing_mode == "normal":
                        tts._generate_edge_tts(normalized, voice, 0, source, progress_cb)
                    else:
                        label = "Male 01 (PisethNeural)" if voice == _MALE_BASE else "Female 01 (SreymomNeural)"
                        tts.generate_with_pacing(
                            text, label, out_path=source, pacing_mode=pacing_mode,
                            hook_sentences=hook_sentences, hook_speed_boost=hook_speed_boost,
                            dramatic_pause_ms=dramatic_pause_ms, progress_cb=progress_cb,
                        )

                try:
                    _gen_source(base_voice)
                except EdgeSpeechUnavailable:
                    alternate = _FEMALE_BASE if base_voice == _MALE_BASE else _MALE_BASE
                    notify("Retrying base pronunciation with the alternate Khmer voice…")
                    _gen_source(alternate)

                converted = os.path.join(temp, "converted.wav")
                options = {"checkpoint": checkpoint} if checkpoint else {}
                converter.convert(source, reference, converted, progress_cb, **options)
                with wave.open(converted, "rb") as wf:
                    duration = wf.getnframes() / wf.getframerate() / speed
                export_clone(converted, out_path, speed, pitch_semitones)

            notify("Reference voice conversion ready.")
            return TTSResult(
                file_path=out_path, voice=profile["name"], speed=speed,
                pitch=pitch_semitones, duration_sec=duration, engine_used=engine_used,
            )
        except VoiceCloningError as exc:
            raise TextToSpeechError(str(exc)) from exc


voice_clone_engine = VoiceCloneEngine()


class TextToSpeech:
    """Fast Khmer speech synthesis controller."""

    def __init__(self, engine: str = "auto", api_key: str = "", request_timeout: int = 150):
        self.engine = engine
        self.api_key = api_key or KIRI_API_KEY or _load_kiri_key_from_db()
        self.request_timeout = request_timeout
        self.kiri_voice_id: Optional[str] = None
        self._kiri_rejected_key: Optional[str] = None
        self._http_local = threading.local()

    def set_engine(self, engine: str) -> None:
        self.engine = engine

    def set_api_key(self, key: str) -> None:
        global KIRI_API_KEY
        self.api_key = (key or "").strip()
        KIRI_API_KEY = self.api_key
        self._kiri_rejected_key = None

    def effective_engine(self, voice_label: str) -> str:
        profile = profile_for_label(voice_label)
        if profile is not None:
            return voice_for(voice_label).engine
        if self.engine == "kiri-clone":
            return "kiri-clone"
        selected = VOICES.get(voice_label)
        if selected:
            return selected.engine
        if self.engine == "auto":
            if voice_label in KIRI_VOICES:
                return "kiri-tts" if (self.api_key and self.api_key != self._kiri_rejected_key) else "edge-tts"
            return voice_for(voice_label).engine
        if self.engine == "online":
            return voice_for(voice_label).engine
        return self.engine

    def begin_batch_worker(self):
        if self.engine in {"kiri-tts", "kiri-clone"}:
            session = getattr(self._http_local, "session", None)
            if session is None:
                session = _requests.Session()
                self._http_local.session = session
            return session
        return None

    def engine_info(self) -> str:
        if self.engine == "online":
            return "Online Khmer Neural (Microsoft Edge — Fast)" if _HAS_EDGE_TTS else "Edge TTS missing"
        if self.engine == "khmer-vits":
            return "Khmer VITS (Local)"
        if self.engine == "azure-tts":
            return "Microsoft Azure Neural (khmer)"
        if _HAS_EDGE_TTS:
            return "Microsoft Edge Neural (Online)"
        return "No TTS engine available"

    def _resolve_target(self, voice_label: str) -> tuple[str, tuple[str, float, int, str]]:
        if self.engine == "kiri-clone":
            return "kiri-clone", (_FEMALE_BASE, 0.0, 0, "female")
        selected = VOICES.get(voice_label)
        if self.engine == "online":
            if selected is None:
                raise TextToSpeechError("Choose an available voice from the AI Voice menu.")
            return selected.engine, (selected.speaker, 0.0, 0, selected.gender)
        if self.engine == "auto":
            if selected is not None:
                return selected.engine, (selected.speaker, 0.0, 0, selected.gender)
            if voice_label in KIRI_VOICES:
                fallback = _EDGE_FALLBACK.get(voice_label, (_FEMALE_BASE, 0.0, 0, "female"))
                return ("kiri-tts" if self.api_key else "edge-tts"), fallback
            raise TextToSpeechError("Choose an available voice from the AI Voice menu.")
        if self.engine in {"khmer-vits", "azure-tts", "mms-tts", "khmer-tts", "kiri-tts"}:
            if selected and selected.engine == "edge-tts":
                return selected.engine, (selected.speaker, 0.0, 0, selected.gender)
            fallback = _EDGE_FALLBACK.get(voice_label, (_FEMALE_BASE, 0.0, 0, "female"))
            return self.engine, fallback
        if self.engine == "edge-tts":
            preset = _EDGE_FALLBACK.get(voice_label)
            if preset is None and selected is not None:
                preset = (selected.speaker, 0.0, 0, selected.gender)
            return "edge-tts", preset or (_FEMALE_BASE, 0.0, 0, "female")
        raise TextToSpeechError("No TTS engine available. Ensure edge-tts is installed.")

    # ------------------------------------------------------------------ #
    # Single-utterance synthesis
    # ------------------------------------------------------------------ #
    def generate(
        self,
        text: str,
        voice_label: str = DEFAULT_VOICE,
        speed: float = 1.0,
        pitch_semitones: float = 0.0,
        out_path: Optional[str] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        *,
        native_prosody: bool = False,
        apply_delivery: bool = False,
        measure_duration: bool = True,
    ) -> TTSResult:
        text = (text or "").strip()
        if not text:
            raise TextToSpeechError("Please enter Khmer text to generate speech.")
        try:
            profile = profile_for_label(voice_label)
        except ValueError as exc:
            raise TextToSpeechError(str(exc)) from exc
        if profile is not None:
            result = voice_clone_engine.generate(text, profile, speed, pitch_semitones,
                                                out_path=out_path, progress_cb=progress_cb)
            result.voice = voice_label
            return result
        if self.engine != "kiri-clone" and not _HAS_EDGE_TTS and self.engine in {"auto", "online", "edge-tts"}:
            raise TextToSpeechError("No TTS engine available. Ensure edge-tts is installed.")

        os.makedirs(AUDIO_DIR, exist_ok=True)
        out_path = out_path or os.path.join(AUDIO_DIR, f"tts_{uuid.uuid4().hex[:10]}.mp3")
        engine, preset = self._resolve_target(voice_label)
        edge_voice, pitch_offset, rate_offset_pct, _ = preset
        total_pitch = pitch_semitones + pitch_offset
        rate_pct = max(-50, min(100, int(round((speed - 1.0) * 100.0 + rate_offset_pct))))

        if engine == "edge-tts":
            if not _HAS_EDGE_TTS:
                raise TextToSpeechError("No TTS engine available. Ensure edge-tts is installed.")
            tts_text = normalize_for_tts(text) or text
            base_hz = 180 if edge_voice == _MALE_BASE else 220
            pitch_hz = int(round(base_hz * (2 ** (total_pitch / 12.0) - 1))) if native_prosody else 0
            post_pitch = 0.0 if native_prosody else total_pitch
            self._generate_edge_tts(
                tts_text, edge_voice, rate_pct, out_path, progress_cb,
                pitch_hz=pitch_hz, pitch_shift=post_pitch,
            )
            used = "edge-tts"

        elif engine in {"kiri-tts", "kiri-clone"}:
            if not self.api_key:
                self.api_key = _load_kiri_key_from_db() or os.environ.get("KIRI_API_KEY", "")
            tts_text = normalize_for_kiri(text) or text
            if engine == "kiri-tts" and (
                not self.api_key or self.api_key == self._kiri_rejected_key or voice_label not in KIRI_VOICES
            ):
                if voice_label in KIRI_VOICES and not self.api_key and not _HAS_EDGE_TTS:
                    raise TextToSpeechError("Kiri API key is missing and edge-tts is not installed.")
                if not _HAS_EDGE_TTS:
                    raise TextToSpeechError("Kiri API access is unavailable and edge-tts is not installed.")
                self._generate_edge_tts(
                    normalize_for_tts(text) or text, edge_voice, rate_pct, out_path,
                    progress_cb, pitch_shift=total_pitch,
                )
                used = "edge-tts"
            else:
                voice_id = (self.kiri_voice_id or voice_label) if engine == "kiri-clone" else KIRI_VOICES[voice_label]
                fmt = "wav" if out_path.lower().endswith(".wav") else "mp3"
                try:
                    if fmt == "mp3":
                        self._generate_kiri(tts_text, voice_id, out_path, progress_cb)
                    else:
                        self._generate_kiri(tts_text, voice_id, out_path, progress_cb, response_format=fmt)
                    used = engine
                    if (native_prosody or apply_delivery) and (abs(speed - 1.0) > 0.01 or abs(pitch_semitones) > 0.01):
                        from modules.voice_cloning import export_clone
                        ext = os.path.splitext(out_path)[1] or ".mp3"
                        tmp_delivery = f"{out_path}.delivery{ext}"
                        export_clone(out_path, tmp_delivery, speed, pitch_semitones)
                        os.replace(tmp_delivery, out_path)
                except _KiriPlanError:
                    self._kiri_rejected_key = self.api_key
                    if engine == "kiri-clone":
                        raise TextToSpeechError("Kiri clone API access is unavailable. Check your plan; no substitute voice was returned.")
                    if not _HAS_EDGE_TTS:
                        raise TextToSpeechError("Kiri plan lacks API access and edge-tts is not installed.")
                    self._generate_edge_tts(
                        normalize_for_tts(text) or text, edge_voice, rate_pct, out_path,
                        progress_cb, pitch_shift=total_pitch,
                    )
                    used = "edge-tts"

        elif engine == "khmer-vits":
            from modules.khmer_vits import KhmerVitsError, synthesize_to_file
            speaker = KIRI_VOICES.get(voice_label, voice_label)
            try:
                synthesize_to_file(
                    normalize_for_tts(text) or text, speaker, out_path,
                    speed, total_pitch, progress_cb,
                )
            except KhmerVitsError as exc:
                raise TextToSpeechError(str(exc)) from exc
            used = "khmer-vits"

        elif engine == "azure-tts":
            from modules.azure_speech import AzureSpeechError, synthesize_to_file
            try:
                synthesize_to_file(
                    normalize_for_tts(text) or text, edge_voice, out_path,
                    speed=speed, pitch_semitones=total_pitch, progress_cb=progress_cb,
                )
            except AzureSpeechError as exc:
                raise SpeechServiceUnavailable(str(exc), failure_kind=exc.failure_kind, retry_after=exc.retry_after) from exc
            used = "azure-tts"

        elif engine in {"mms-tts", "khmer-tts"}:
            from modules.hf_speech import HfSpeechError, synthesize_to_file
            try:
                synthesize_to_file(
                    normalize_for_tts(text) or text, engine, out_path,
                    speed=speed, pitch_semitones=total_pitch, progress_cb=progress_cb,
                )
            except HfSpeechError as exc:
                raise TextToSpeechError(str(exc)) from exc
            used = engine

        else:
            raise TextToSpeechError("No TTS engine available. Ensure edge-tts is installed.")

        dur = self._get_audio_duration(out_path) if measure_duration else 0.0
        return TTSResult(
            file_path=out_path, voice=voice_label, speed=speed,
            pitch=pitch_semitones, duration_sec=dur, engine_used=used,
        )

    # ------------------------------------------------------------------ #
    # Fast concurrent smart pacing / story narration
    # ------------------------------------------------------------------ #
    def generate_with_pacing(
        self,
        text: str,
        voice_label: str = DEFAULT_VOICE,
        speed: float = 1.0,
        pitch_semitones: float = 0.0,
        out_path: Optional[str] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        pacing_mode: str = "normal",
        hook_sentences: int = 2,
        hook_speed_boost: float = 0.25,
        dramatic_pause_ms: int = 700,
    ) -> TTSResult:
        raw_text = (text or "").strip()
        if not raw_text:
            raise TextToSpeechError("Please enter Khmer text to generate speech.")
        if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
            raise TextToSpeechError("Voice speed must be between 0.5x and 2.0x.")
        if not math.isfinite(pitch_semitones) or not -12 <= pitch_semitones <= 12:
            raise TextToSpeechError("Voice pitch must be between -12 and +12 semitones.")

        try:
            profile = profile_for_label(voice_label)
        except ValueError as exc:
            raise TextToSpeechError(str(exc)) from exc
        if profile is not None:
            result = voice_clone_engine.generate(
                raw_text, profile, speed, pitch_semitones, out_path=out_path, progress_cb=progress_cb,
                pacing_mode=pacing_mode, hook_sentences=hook_sentences,
                hook_speed_boost=hook_speed_boost, dramatic_pause_ms=dramatic_pause_ms,
            )
            result.voice = voice_label
            return result

        apply_story = pacing_mode == "story"
        apply_hook = "hook" in pacing_mode
        apply_dramatic = ("dramatic" in pacing_mode or apply_story) and "|||" in raw_text

        if apply_story:
            cues = story_cues(raw_text, dramatic_pause_ms=dramatic_pause_ms)
            segments_info = [
                {
                    "text": cue.text,
                    "speed": speed * cue.speed_factor,
                    "pitch": pitch_semitones + cue.pitch_semitones,
                    "pause_ms": cue.pause_ms,
                }
                for cue in cues
            ]
        elif apply_hook or apply_dramatic:
            raw_parts = raw_text.split("|||") if apply_dramatic else [raw_text]
            segments_info = []
            sentence_idx = 0
            for part_idx, part in enumerate(raw_parts):
                part = part.strip()
                if part:
                    for sent in split_sentences(part):
                        seg_speed = min(2.0, speed + hook_speed_boost) if (apply_hook and sentence_idx < hook_sentences) else speed
                        segments_info.append({"text": sent, "speed": seg_speed, "pitch": pitch_semitones, "pause_ms": 0})
                        sentence_idx += 1
                if part_idx < len(raw_parts) - 1:
                    segments_info.append({"text": "", "speed": speed, "pitch": pitch_semitones, "pause_ms": dramatic_pause_ms})
        else:
            segments_info = []

        if pacing_mode == "normal" or (not segments_info and not apply_story):
            return self.generate(
                raw_text, voice_label, speed, pitch_semitones,
                out_path=out_path, progress_cb=progress_cb,
            )
        import unicodedata
        if not any(unicodedata.category(c)[0] in "LN" for seg in segments_info for c in seg["text"]):
            raise TextToSpeechError("Please enter Khmer words before generating paced speech.")

        os.makedirs(AUDIO_DIR, exist_ok=True)
        out_path = out_path or os.path.join(AUDIO_DIR, f"tts_{pacing_mode}_{uuid.uuid4().hex[:10]}.wav")
        extension = os.path.splitext(out_path)[1].lower()
        if extension not in (".wav", ".mp3"):
            out_path += ".wav"
            extension = ".wav"

        engine, preset = self._resolve_target(voice_label)
        edge_voice, pitch_offset, rate_offset_pct, _ = preset
        unpatched_gen = "generate" not in self.__dict__ and type(self).generate is TextToSpeech.generate
        unpatched_edge = "_generate_edge_tts" not in self.__dict__ and type(self)._generate_edge_tts is TextToSpeech._generate_edge_tts
        unpatched_pitch = apply_story or ("_apply_pitch_shift" not in self.__dict__ and type(self)._apply_pitch_shift is TextToSpeech._apply_pitch_shift)

        with TemporaryDirectory(prefix="tts_pacing_", dir=os.path.dirname(os.path.abspath(out_path))) as tmp_dir:
            audio_files: list[Optional[str]] = [None] * len(segments_info)
            speech_entries = []

            for seg_idx, info in enumerate(segments_info):
                if info["pause_ms"] > 0:
                    sil = os.path.join(tmp_dir, f"seg_{seg_idx}.wav")
                    _create_silence_wav(sil, info["pause_ms"])
                    audio_files[seg_idx] = sil
                elif info["text"]:
                    seg_speed = max(0.5, min(2.0, info["speed"]))
                    seg_pitch = info.get("pitch", pitch_semitones)
                    tag = "📖 Story" if apply_story else ("🪝 Hook" if (apply_hook and seg_idx < hook_sentences) else "🗣")
                    speech_entries.append((seg_idx, info["text"], seg_speed, seg_pitch, f"{tag} [{seg_idx + 1}/{len(segments_info)}]…"))

            if engine == "edge-tts" and _HAS_EDGE_TTS and unpatched_gen and unpatched_edge and unpatched_pitch:
                from modules.edge_speech import EdgeSpeechError, synthesize_edge_segments

                edge_reqs = []
                decode_jobs = []
                for seg_idx, seg_text, seg_speed, seg_pitch, label_msg in speech_entries:
                    norm_txt = normalize_for_tts(seg_text) or seg_text
                    total_pitch = seg_pitch + pitch_offset
                    rate_pct = max(-50, min(100, int(round((seg_speed - 1.0) * 100.0 + rate_offset_pct))))
                    rate_str = f"{'+' if rate_pct >= 0 else ''}{rate_pct}%"
                    if apply_story:
                        base_hz = 180 if edge_voice == _MALE_BASE else 220
                        pitch_hz = int(round(base_hz * (2 ** (total_pitch / 12.0) - 1)))
                        pitch_str = f"{pitch_hz:+d}Hz"
                        post_pitch = 0.0
                    else:
                        pitch_str = "+0Hz"
                        post_pitch = total_pitch
                    seg_mp3 = os.path.join(tmp_dir, f"seg_{seg_idx}.mp3")
                    seg_pcm = os.path.join(tmp_dir, f"seg_{seg_idx}.wav")
                    edge_reqs.append((norm_txt, edge_voice, rate_str, pitch_str, seg_mp3, label_msg))
                    decode_jobs.append((seg_idx, seg_mp3, seg_pcm, post_pitch))

                if progress_cb:
                    progress_cb(f"Generating {len(edge_reqs)} segments concurrently ({edge_voice})…")
                try:
                    synthesize_edge_segments(edge_reqs, progress_cb, max_concurrency=8)
                except EdgeSpeechError as exc:
                    if exc.service_unavailable:
                        raise EdgeSpeechUnavailable(
                            str(exc), failure_kind=exc.failure_kind, retry_after=exc.retry_after,
                            interrupted=getattr(exc, "interrupted", False),
                        ) from exc
                    raise TextToSpeechError(str(exc)) from exc

                if len(decode_jobs) > 1:
                    with ThreadPoolExecutor(max_workers=min(8, len(decode_jobs))) as pool:
                        for seg_idx, pcm in pool.map(lambda j: (j[0], _decode_segment_pcm(j[1], j[2], j[3])), decode_jobs):
                            audio_files[seg_idx] = pcm
                elif decode_jobs:
                    s_idx, s_mp3, s_pcm, p_shift = decode_jobs[0]
                    audio_files[s_idx] = _decode_segment_pcm(s_mp3, s_pcm, p_shift)

            elif speech_entries:
                workers = 2 if engine in {"kiri-tts", "kiri-clone", "azure-tts"} else 4
                workers = min(workers, len(speech_entries))
                sessions = []
                lock = threading.Lock()

                def _init_worker():
                    s = self.begin_batch_worker()
                    if s is not None:
                        with lock:
                            sessions.append(s)

                def _run_entry(item):
                    seg_idx, seg_text, seg_speed, seg_pitch, label_msg = item
                    if progress_cb:
                        progress_cb(label_msg)
                    ext = ".wav" if engine == "khmer-vits" else ".mp3"
                    raw_seg = os.path.join(tmp_dir, f"raw_{seg_idx}{ext}")
                    pcm_seg = os.path.join(tmp_dir, f"seg_{seg_idx}.wav")
                    if unpatched_gen:
                        opts = {"native_prosody": True, "measure_duration": False} if apply_story else {"measure_duration": False}
                        self.generate(
                            seg_text, voice_label, seg_speed, seg_pitch,
                            out_path=raw_seg, progress_cb=progress_cb, **opts,
                        )
                    else:
                        self.generate(seg_text, voice_label, seg_speed, seg_pitch, raw_seg, progress_cb)
                    return seg_idx, _decode_segment_pcm(raw_seg, pcm_seg)

                if workers > 1 and unpatched_gen:
                    with ExitStack() as stack:
                        stack.callback(lambda: [s.close() for s in sessions])
                        pool = stack.enter_context(ThreadPoolExecutor(max_workers=workers, initializer=_init_worker))
                        for seg_idx, pcm in pool.map(_run_entry, speech_entries):
                            audio_files[seg_idx] = pcm
                else:
                    for item in speech_entries:
                        seg_idx, pcm = _run_entry(item)
                        audio_files[seg_idx] = pcm

            valid_files = [p for p in audio_files if p is not None]
            if not valid_files:
                raise TextToSpeechError("No audio segments were generated.")

            concat_list = os.path.join(tmp_dir, "concat.txt")
            with open(concat_list, "w", encoding="utf-8") as f:
                for p in valid_files:
                    f.write(f"file '{Path(p).name}'\n")

            if progress_cb:
                progress_cb("Joining segments …")

            completed = os.path.join(tmp_dir, "complete" + extension)
            codec = ["-c:a", "pcm_s16le"] if extension == ".wav" else ["-c:a", "libmp3lame", "-b:a", "192k"]
            subprocess.run(
                [_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                 "-f", "concat", "-safe", "1", "-i", concat_list, *codec, completed],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            os.replace(completed, out_path)

        dur = self._get_audio_duration(out_path)
        return TTSResult(
            file_path=out_path, voice=voice_label, speed=speed, pitch=pitch_semitones,
            duration_sec=dur, engine_used=("story" if apply_story else "paced"),
        )

    # ------------------------------------------------------------------ #
    # Provider helpers
    # ------------------------------------------------------------------ #
    def _generate_edge_tts(
        self,
        text: str,
        edge_voice: str,
        rate_pct: int,
        out_path: str,
        progress_cb: Optional[Callable[[str], None]],
        *,
        pitch_hz: int = 0,
        pitch_shift: float = 0.0,
    ) -> None:
        from modules.edge_speech import EdgeSpeechError, synthesize_edge

        if progress_cb:
            progress_cb(f"Edge TTS ({edge_voice}, rate={rate_pct:+d}%) …")
        rate_str = f"{'+' if rate_pct >= 0 else ''}{rate_pct}%"
        try:
            synthesize_edge(text, edge_voice, rate_str, out_path, progress_cb, pitch=f"{pitch_hz:+d}Hz")
        except EdgeSpeechError as exc:
            if exc.service_unavailable:
                raise EdgeSpeechUnavailable(
                    str(exc), failure_kind=exc.failure_kind, retry_after=exc.retry_after,
                    interrupted=getattr(exc, "interrupted", False),
                ) from exc
            raise TextToSpeechError(str(exc)) from exc

        if abs(pitch_shift) > 0.01 or not out_path.lower().endswith(".mp3"):
            self._postprocess_edge_audio(out_path, pitch_shift, progress_cb)
        if progress_cb:
            progress_cb(f"Edge TTS saved: {os.path.basename(out_path)}")

    def _generate_kiri(
        self,
        text: str,
        voice_name: str,
        out_path: str,
        progress_cb: Optional[Callable[[str], None]],
        response_format: str = "mp3",
    ) -> None:
        if progress_cb:
            progress_cb(f"Kiri TTS: '{voice_name}' …")
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload = {"model": "kiritts", "input": text, "voice": voice_name, "response_format": response_format}
        try:
            session = getattr(self._http_local, "session", None)
            post = session.post if session is not None else _requests.post
            resp = post(KIRI_API_URL, headers=headers, json=payload, timeout=(10, self.request_timeout))
        except _requests.exceptions.ReadTimeout as exc:
            raise SpeechServiceUnavailable(
                "Kiri did not confirm completion before timeout. Check your Kiri account before retrying.",
                failure_kind="connection", retryable=False,
            ) from exc
        except _requests.RequestException as exc:
            raise SpeechServiceUnavailable(
                "Kiri TTS network request failed. Check your connection and retry.", failure_kind="connection",
            ) from exc

        if resp.status_code == 401:
            raise SpeechServiceUnavailable("Kiri TTS: Invalid API key.", failure_kind="auth")
        if resp.status_code == 402:
            raise SpeechServiceUnavailable("Kiri TTS: Insufficient credits.", failure_kind="quota")
        if resp.status_code == 403:
            if self.engine == "kiri-clone":
                from modules.kiri_api import KiriAPIError, check_response
                try:
                    check_response(resp, self.api_key)
                except KiriAPIError as exc:
                    raise SpeechServiceUnavailable(str(exc), failure_kind="auth", retryable=False) from exc
            raise _KiriPlanError("plan_no_api")
        if resp.status_code != 200:
            from modules.kiri_api import KiriAPIError, check_response
            try:
                check_response(resp, self.api_key)
            except KiriAPIError as exc:
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise SpeechServiceUnavailable(
                        str(exc),
                        failure_kind="rate_limit" if resp.status_code == 429 else "connection",
                        retry_after=retry_after_seconds(resp.headers.get("Retry-After")),
                    ) from exc
                raise TextToSpeechError(str(exc)) from exc

        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "json" in ctype:
            try:
                data = resp.json()
                audio_url = data.get("audio_url") or data.get("url")
                if audio_url:
                    self._download_kiri_audio(audio_url, out_path, progress_cb)
                    return
                b64 = data.get("audio") or data.get("data")
                if b64 and isinstance(b64, str):
                    with open(out_path, "wb") as f:
                        f.write(base64.b64decode(b64))
                    return
            except TextToSpeechError:
                raise
            except Exception as exc:
                raise SpeechServiceUnavailable("Kiri returned an invalid audio response.", failure_kind="no_audio") from exc
            raise SpeechServiceUnavailable("Kiri returned JSON without audio.", failure_kind="no_audio")

        if not resp.content:
            raise SpeechServiceUnavailable("Kiri returned empty audio. Please retry.", failure_kind="no_audio")
        with open(out_path, "wb") as f:
            f.write(resp.content)

    def _download_kiri_audio(self, url: str, out_path: str, progress_cb: Optional[Callable[[str], None]] = None) -> None:
        for attempt in range(3):
            try:
                response = _requests.get(url, timeout=(10, 60))
                response.raise_for_status()
                if not response.content:
                    raise _requests.RequestException("Empty audio download")
                with open(out_path, "wb") as f:
                    f.write(response.content)
                return
            except _requests.RequestException as exc:
                resp = getattr(exc, "response", None)
                status = resp.status_code if resp is not None else None
                delay = (
                    max(2 * 2 ** attempt, retry_after_seconds(resp.headers.get("Retry-After")) or 0)
                    if resp is not None else 2 * 2 ** attempt
                )
                if attempt == 2 or (status is not None and 400 <= status < 500 and status not in (408, 429)) or delay > 60:
                    raise SpeechServiceUnavailable(
                        "Kiri created the audio, but its download failed. Speech was not submitted again.",
                        failure_kind="download", retryable=False,
                    ) from exc
                if progress_cb:
                    progress_cb(f"Retrying Kiri download in {delay:g}s…")
                sleep(delay)

    def _apply_pitch_shift(self, in_path: str, semitones: float, progress_cb=None) -> None:
        self._postprocess_edge_audio(in_path, semitones, progress_cb)

    def _postprocess_edge_audio(
        self, audio_path: str, semitones: float, progress_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        ext = os.path.splitext(audio_path)[1].lower() or ".mp3"
        tmp = f"{audio_path}.post{ext}"
        cmd = [_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", audio_path]
        if abs(semitones) > 0.01:
            if progress_cb:
                progress_cb(f"Pitch {semitones:+.1f} st …")
            factor = 2 ** (semitones / 12.0)
            cmd.extend([
                "-filter:a",
                f"aresample=48000,asetrate=48000*{factor:.6f},aresample=48000,atempo={1/factor:.6f}",
            ])
        if ext == ".wav":
            cmd.extend(["-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", tmp])
        else:
            cmd.extend(["-b:a", "192k", tmp])
        try:
            subprocess.run(
                cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            os.replace(tmp, audio_path)
        except Exception as exc:
            if progress_cb:
                progress_cb(f"Audio post-processing skipped: {exc}")
            if os.path.exists(tmp):
                os.remove(tmp)

    def _get_audio_duration(self, audio_path: str) -> float:
        if audio_path.lower().endswith(".wav"):
            try:
                with wave.open(audio_path, "rb") as wf:
                    rate = wf.getframerate()
                    if rate > 0:
                        return wf.getnframes() / rate
            except Exception:
                pass
        try:
            res = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", audio_path],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return float(res.stdout.decode().strip())
        except Exception:
            return 0.0
