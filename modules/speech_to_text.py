"""
speech_to_text.py
------------------
Speech recognition using Faster-Whisper (preferred, faster + lower memory)
with an OpenAI Whisper fallback. Returns plain text plus timestamped
segments (needed for subtitle generation).
"""

from dataclasses import dataclass
import math
import os
from pathlib import Path
import unicodedata
from typing import List, Optional, Callable
from modules.subtitle_segmentation import TimedWord, phrase_cues, merge_fragmented_cues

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
DEFAULT_MODEL_SIZE = "medium"
_CUDA_DLL_HANDLES = []
SOURCE_LANGUAGES = {
    "Auto detect": None,
    "Chinese / 中文": "zh",
    "Khmer / ខ្មែរ": "km",
    "English": "en",
    "Thai / ไทย": "th",
    "Vietnamese / Tiếng Việt": "vi",
    "Japanese / 日本語": "ja",
    "Korean / 한국어": "ko",
    "French": "fr",
}


def normalize_model_size(value):
    return value if value in MODEL_SIZES else DEFAULT_MODEL_SIZE


def normalize_stt_device(value):
    return "cuda" if value == "cuda" else "cpu"


def _configure_cuda_runtime():
    """Use the project's installed CUDA DLLs without importing its separate torch."""
    if os.name != "nt":
        return
    runtime = Path(__file__).resolve().parents[1] / ".cache/seed_cuda_runtime/Lib/site-packages/torch/lib"
    if not (runtime / "cublas64_12.dll").is_file():
        return
    directory = str(runtime)
    paths = os.environ.get("PATH", "").split(os.pathsep)
    if directory not in paths:
        os.environ["PATH"] = os.pathsep.join([directory, *paths])
        # Keep handles alive for delayed DLL loads while the recognizer is used.
        if hasattr(os, "add_dll_directory"):
            _CUDA_DLL_HANDLES.append(os.add_dll_directory(directory))


@dataclass
class Segment:
    start: float
    end: float
    text: str
    low_confidence: bool = False
    confidence_note: str = ""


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
        stt = SpeechToText(model_size="medium", engine="faster-whisper")
        result = stt.transcribe("audio.wav", progress_cb=lambda p: print(p))
    """

    def __init__(self, model_size: str = DEFAULT_MODEL_SIZE, engine: str = "faster-whisper", device: str = "cpu"):
        self.model_size = normalize_model_size(model_size)
        self.device = device
        self.engine = engine
        self._model = None
        self._model_key = None

    def _prepare_model(self, engine):
        key = (engine, normalize_model_size(self.model_size), self.device)
        if self._model_key != key:
            # Release the old model before loading another multi-GB model.
            self._model = None
            self._model_key = None
        return key

    # ------------------------------------------------------------------ #
    def _load_faster_whisper(self):
        key = self._prepare_model("faster-whisper")
        if self.device == "cpu":
            compute_type = "int8"
        else:
            compute_type = "int8_float16" if "large" in key[1] else "float16"
        if self._model is None:
            if self.device == "cuda":
                _configure_cuda_runtime()
            self._model = WhisperModel(key[1], device=self.device, compute_type=compute_type)
            self._model_key = key
        return self._model

    def _load_openai_whisper(self):
        key = self._prepare_model("openai-whisper")
        if self._model is None:
            self._model = openai_whisper.load_model(key[1], device=self.device)
            self._model_key = key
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
            task="transcribe",
            beam_size=5,
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters={
                "threshold": 0.35,
                "min_silence_duration_ms": 350,
                "speech_pad_ms": 300,
                "max_speech_duration_s": 24,
            },
            no_speech_threshold=0.8,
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
            conf_note = _confidence_note(seg)
            low_conf = bool(conf_note)
            segments.extend(Segment(*cue, low_confidence=low_conf, confidence_note=conf_note) for cue in cues)
            full_text_parts.append(seg.text.strip())
            if progress_cb:
                for start, end, text in cues:
                    progress_cb(f"[{start:.1f}s - {end:.1f}s] {text}")

        detected_lang = info.language if info else (language or "unknown")
        rescued = self._rescue_missed_gaps(
            model, audio_path, segments,
            language or (info.language if info and getattr(info, "language", None) else None),
            progress_cb,
        )
        if rescued:
            segments.extend(rescued)
            segments.sort(key=lambda s: (s.start, s.end))
            full_text_parts = [s.text.strip() for s in segments if s.text.strip()]

        return TranscriptionResult(
            text=" ".join(full_text_parts).strip(),
            language=detected_lang,
            segments=_merge_fragments(segments),
        )

    def _rescue_missed_gaps(self, model, audio_path, segments, language, progress_cb):
        """Re-check long gaps that contain real speech skipped at 30s Whisper boundaries."""
        if not isinstance(audio_path, (str, os.PathLike)) or not os.path.isfile(audio_path):
            return []
        try:
            from faster_whisper.audio import decode_audio
            from faster_whisper.vad import VadOptions, get_speech_timestamps
        except Exception:
            return []
        try:
            audio = decode_audio(os.fspath(audio_path), sampling_rate=16000)
        except Exception:
            return []

        sr = 16000
        total_dur = len(audio) / sr
        gaps = []
        cursor = 0.0
        for seg in sorted(segments, key=lambda s: (s.start, s.end)):
            start = min(total_dur, max(0.0, seg.start))
            if start - cursor >= 1.6:
                gaps.append((cursor, start))
            cursor = min(total_dur, max(cursor, seg.end))
        if total_dur - cursor >= 1.6:
            gaps.append((cursor, total_dur))
        if not gaps:
            return []

        rescued = []
        vad_opts = VadOptions(threshold=0.35, min_speech_duration_ms=250,
                              max_speech_duration_s=24)
        windows = []
        for gs, ge in gaps:
            sl = audio[round(gs * sr) : round(ge * sr)]
            if len(sl) < round(0.6 * sr):
                continue
            speech_chunks = get_speech_timestamps(sl, vad_opts)
            speech_dur = sum((c["end"] - c["start"]) / sr for c in speech_chunks)
            if speech_dur < 0.55:
                continue
            # A wholly missed long passage must not hit the same 30s seek bug
            # again. Short gaps retain their surrounding audio for context.
            if ge - gs <= 24:
                windows.append((gs, ge))
            else:
                windows.extend((gs + c["start"] / sr, gs + c["end"] / sr)
                               for c in speech_chunks)
        for gs, ge in windows:
            sl = audio[round(gs * sr) : round(ge * sr)]
            if progress_cb:
                progress_cb(f"Recovering missed speech [{gs:.1f}s - {ge:.1f}s]…")
            gap_segs, _ = model.transcribe(
                sl,
                language=language,
                task="transcribe",
                beam_size=5,
                condition_on_previous_text=False,
                vad_filter=False,
                no_speech_threshold=0.75,
                word_timestamps=True,
            )
            recovered_end = gs
            for seg in gap_segs:
                avg_lp = getattr(seg, "avg_logprob", None)
                no_sp = getattr(seg, "no_speech_prob", None)
                compression = getattr(seg, "compression_ratio", None)
                if not _finite_number(avg_lp) or avg_lp < -1.0:
                    continue
                if _finite_number(no_sp) and no_sp > 0.7 and avg_lp < -0.5:
                    continue
                if _finite_number(compression) and compression > 2.4:
                    continue
                if not all(_finite_number(t) for t in (seg.start, seg.end)):
                    continue
                s_start = max(recovered_end, min(ge, gs + float(seg.start)))
                s_end = max(s_start, min(ge, gs + float(seg.end)))
                if s_end - s_start < 0.12 or not (seg.text or "").strip():
                    continue
                if seg.words and ("".join("".join(w.word for w in seg.words).split())
                                  != "".join(seg.text.split())):
                    continue
                words = []
                invalid_words = False
                untimed_tail = False
                for w in (seg.words or []):
                    if not all(_finite_number(t) for t in (w.start, w.end)) or w.end < w.start:
                        invalid_words = True
                        break
                    if (w.start == w.end and gs + w.start >= s_end - 0.02
                            and any(not c.isspace() and not unicodedata.category(c).startswith("P")
                                    for c in w.word)):
                        # Whisper can append unsupported words at the exact
                        # end of a clipped passage. Punctuation is still kept.
                        untimed_tail = True
                        continue
                    # Discard words already covered by another decoded segment
                    # or outside this gap, rather than repeating their text.
                    if gs + w.end <= s_start or gs + w.start > s_end:
                        continue
                    ws = max(s_start, min(s_end, gs + float(w.start)))
                    we = max(ws, min(s_end, gs + float(w.end)))
                    words.append(TimedWord(ws, we, w.word))
                if invalid_words or (seg.words and not words):
                    continue
                text = "".join(w.word for w in words) if seg.words else seg.text
                try:
                    cues = phrase_cues(text, s_start, s_end, words)
                except ValueError:
                    continue
                conf_note = _confidence_note(seg)
                if untimed_tail:
                    conf_note = "; ".join(filter(None, [conf_note, "ASR gap boundary: untimed words omitted; review"]))
                low_conf = bool(conf_note)
                for c_start, c_end, c_text in cues:
                    c_start = max(recovered_end, c_start)
                    if c_end <= c_start:
                        continue
                    rescued.append(Segment(c_start, c_end, c_text, low_confidence=low_conf, confidence_note=conf_note))
                    recovered_end = c_end
                    if progress_cb:
                        progress_cb(f"[{c_start:.1f}s - {c_end:.1f}s] {c_text}")
        return rescued

    # ------------------------------------------------------------------ #
    def _transcribe_openai_whisper(self, audio_path, language, progress_cb):
        if progress_cb:
            progress_cb(f"Loading OpenAI Whisper model '{self.model_size}'...")
        model = self._load_openai_whisper()

        if progress_cb:
            progress_cb("Transcribing audio (OpenAI Whisper)...")
        result = model.transcribe(
            audio_path, language=language, task="transcribe", beam_size=5,
            condition_on_previous_text=False, word_timestamps=True,
            fp16=self.device != "cpu",
        )

        segments = []
        for segment in result.get("segments", []):
            try:
                cues = phrase_cues(segment["text"], segment["start"], segment["end"],
                                   [TimedWord(w["start"], w["end"], w["word"])
                                    for w in segment.get("words", [])])
            except ValueError as exc:
                raise SpeechToTextError(str(exc)) from exc
            note = _confidence_note(segment)
            segments.extend(Segment(*cue, low_confidence=bool(note), confidence_note=note) for cue in cues)
            if progress_cb:
                for start, end, text in cues:
                    progress_cb(f"[{start:.1f}s - {end:.1f}s] {text}")
        return TranscriptionResult(
            text=result.get("text", "").strip(),
            language=result.get("language", language or "unknown"),
            segments=_merge_fragments(segments),
        )


def _finite_number(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def _confidence_note(segment):
    """Keep uncertain recognition visible with either Whisper backend."""
    def value(name):
        raw = segment.get(name) if isinstance(segment, dict) else getattr(segment, name, None)
        return raw if _finite_number(raw) else None

    notes = []
    logprob, silence, compression = (value(name) for name in
                                    ("avg_logprob", "no_speech_prob", "compression_ratio"))
    if logprob is not None and logprob < -1.0:
        notes.append(f"ASR low logprob ({logprob:.2f})")
    if silence is not None and silence > 0.6:
        notes.append(f"ASR possible non-speech ({silence:.2f})")
    if compression is not None and compression > 2.4:
        notes.append(f"ASR possible repetition ({compression:.2f})")
    return "; ".join(notes)


def _merge_fragments(segments):
    """Join short recognition fragments and retain every review marker."""
    merged = []
    for segment in segments:
        if merged:
            previous = merged[-1]
            cues = merge_fragmented_cues([
                (previous.start, previous.end, previous.text),
                (segment.start, segment.end, segment.text),
            ])
            if len(cues) == 1:
                notes = list(dict.fromkeys(n for n in
                             (previous.confidence_note, segment.confidence_note) if n))
                merged[-1] = Segment(*cues[0],
                                     low_confidence=previous.low_confidence or segment.low_confidence,
                                     confidence_note="; ".join(notes))
                continue
        merged.append(segment)
    return merged
