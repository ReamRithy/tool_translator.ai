"""
speech_to_text.py
------------------
Speech recognition using Faster-Whisper (preferred, faster + lower memory)
with an OpenAI Whisper fallback. Returns plain text plus timestamped
segments (needed for subtitle generation).
"""

from dataclasses import dataclass
from typing import List, Optional, Callable
from modules.subtitle_segmentation import TimedWord, phrase_cues

try:
    from faster_whisper import WhisperModel
    _HAS_FASTER_WHISPER = True
except (ImportError, OSError, Exception):
    _HAS_FASTER_WHISPER = False

try:
    import whisper as openai_whisper
    _HAS_OPENAI_WHISPER = True
except (ImportError, OSError, Exception):
    _HAS_OPENAI_WHISPER = False


MODEL_SIZES = ["tiny", "base", "small", "medium", "large-v3"]


@dataclass
class Segment:
    start: float
    end: float
    text: str


@dataclass
class TranscriptionResult:
    text: str
    language: str
    segments: List[Segment]


class SpeechToTextError(Exception):
    pass


class SpeechToText:
    """
    Usage:
        stt = SpeechToText(model_size="tiny", engine="faster-whisper")
        result = stt.transcribe("audio.wav", progress_cb=lambda p: print(p))
    """

    def __init__(self, model_size: str = "tiny", engine: str = "faster-whisper", device: str = "cpu"):
        if model_size not in MODEL_SIZES:
            model_size = "tiny"
        self.model_size = model_size
        self.device = device
        self.engine = engine
        self._model = None

    # ------------------------------------------------------------------ #
    def _load_faster_whisper(self):
        if self._model is None:
            compute_type = "int8" if self.device == "cpu" else "float16"
            self._model = WhisperModel(self.model_size, device=self.device, compute_type=compute_type)
        return self._model

    def _load_openai_whisper(self):
        if self._model is None:
            self._model = openai_whisper.load_model(self.model_size, device=self.device)
        return self._model

    # ------------------------------------------------------------------ #
    def transcribe(self, audio_path: str, language: Optional[str] = None,
                    progress_cb: Optional[Callable[[str], None]] = None) -> TranscriptionResult:
        """
        language=None -> auto-detect.
        progress_cb receives short status strings for UI/log console updates.
        """
        if self.engine == "faster-whisper" and _HAS_FASTER_WHISPER:
            return self._transcribe_faster_whisper(audio_path, language, progress_cb)
        if _HAS_OPENAI_WHISPER:
            return self._transcribe_openai_whisper(audio_path, language, progress_cb)
        raise SpeechToTextError(
            "No speech-to-text engine available. Install one of:\n"
            "  pip install faster-whisper\n"
            "  pip install openai-whisper"
        )

    # ------------------------------------------------------------------ #
    def _transcribe_faster_whisper(self, audio_path, language, progress_cb):
        if progress_cb:
            progress_cb(f"Loading Faster-Whisper model '{self.model_size}'...")
        model = self._load_faster_whisper()

        if progress_cb:
            progress_cb("Transcribing audio (Faster-Whisper)...")
        segments_gen, info = model.transcribe(
            audio_path,
            language=language,
            beam_size=5,
            vad_filter=True,
            word_timestamps=True,
        )

        segments = []
        full_text_parts = []
        for seg in segments_gen:
            try:
                cues = phrase_cues(seg.text, seg.start, seg.end,
                                   [TimedWord(w.start, w.end, w.word) for w in (seg.words or [])])
            except ValueError as exc:
                raise SpeechToTextError(str(exc)) from exc
            segments.extend(Segment(*cue) for cue in cues)
            full_text_parts.append(seg.text.strip())
            if progress_cb:
                for start, end, text in cues:
                    progress_cb(f"[{start:.1f}s - {end:.1f}s] {text}")

        return TranscriptionResult(
            text=" ".join(full_text_parts).strip(),
            language=info.language if info else (language or "unknown"),
            segments=segments,
        )

    # ------------------------------------------------------------------ #
    def _transcribe_openai_whisper(self, audio_path, language, progress_cb):
        if progress_cb:
            progress_cb(f"Loading OpenAI Whisper model '{self.model_size}'...")
        model = self._load_openai_whisper()

        if progress_cb:
            progress_cb("Transcribing audio (OpenAI Whisper)...")
        result = model.transcribe(audio_path, language=language, word_timestamps=True)

        segments = []
        for segment in result.get("segments", []):
            try:
                cues = phrase_cues(segment["text"], segment["start"], segment["end"],
                                   [TimedWord(w["start"], w["end"], w["word"])
                                    for w in segment.get("words", [])])
            except ValueError as exc:
                raise SpeechToTextError(str(exc)) from exc
            segments.extend(Segment(*cue) for cue in cues)
            if progress_cb:
                for start, end, text in cues:
                    progress_cb(f"[{start:.1f}s - {end:.1f}s] {text}")
        return TranscriptionResult(
            text=result.get("text", "").strip(),
            language=result.get("language", language or "unknown"),
            segments=segments,
        )
