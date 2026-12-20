"""Per-video terminology, subtitle/TTS audit, duration checks, and bounded auto-fit."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Callable, Optional
import wave

from modules.database_manager import DB_DIR
from modules.khmer_text_normalizer import prepare_tts_text
from modules.subtitle_audio import SAMPLE_RATE, _fingerprint, _frames, _prepare
from modules.translator import Translator, audit_translation
from modules.video_processor import _ffmpeg_bin
from modules.voice_batch import CACHE_DIR as VOICE_CACHE_DIR, generate_voice_batch

TERMINOLOGY_DIR = Path(DB_DIR) / "terminology"
DEFAULT_SAFE_MAX_TEMPO = 1.15


@dataclass
class ProjectTerminology:
    glossary: dict[str, str] = field(default_factory=dict)
    pronunciation_map: dict[str, str] = field(default_factory=dict)
    safe_max_tempo: float = DEFAULT_SAFE_MAX_TEMPO


def terminology_path(project_id: Optional[int]) -> Path:
    name = f"project_{int(project_id)}.json" if project_id else "default.json"
    return TERMINOLOGY_DIR / name


def load_project_terminology(project_id: Optional[int]) -> ProjectTerminology:
    path = terminology_path(project_id)
    if not path.is_file():
        return ProjectTerminology()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        glossary = {str(k).strip(): str(v).strip() for k, v in (data.get("glossary") or {}).items() if str(k).strip()}
        pron_map = {str(k).strip(): str(v).strip() for k, v in (data.get("pronunciation_map") or {}).items() if str(k).strip()}
        raw_tempo = data.get("safe_max_tempo", DEFAULT_SAFE_MAX_TEMPO)
        tempo = float(raw_tempo) if isinstance(raw_tempo, (int, float)) and 1.0 <= float(raw_tempo) <= 2.5 else DEFAULT_SAFE_MAX_TEMPO
        return ProjectTerminology(glossary=glossary, pronunciation_map=pron_map, safe_max_tempo=tempo)
    except (OSError, ValueError, TypeError):
        return ProjectTerminology()


def save_project_terminology(project_id: Optional[int], terminology: ProjectTerminology) -> Path:
    path = terminology_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "glossary": {str(k).strip(): str(v).strip() for k, v in terminology.glossary.items() if str(k).strip()},
        "pronunciation_map": {str(k).strip(): str(v).strip() for k, v in terminology.pronunciation_map.items() if str(k).strip()},
        "safe_max_tempo": round(float(terminology.safe_max_tempo), 2),
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def available_window_seconds(lines, row: int) -> float:
    """Actual non-overlapping window available for row's speech clip."""
    line = lines[row]
    start = getattr(line, "start", 0.0)
    end = getattr(line, "end", 0.0)
    if end <= start:
        return 0.0
    for idx, other in enumerate(lines):
        other_start = getattr(other, "start", 0.0)
        if idx != row and other_start > start and not getattr(other, "keep_original_audio", False):
            end = min(end, other_start)
    return max(0.05, end - start)


def measure_speech_duration(audio_path: str, cache_dir: Optional[Path] = None, ffmpeg: Optional[str] = None) -> float:
    """Measure trimmed speech duration (without outer silence) when FFmpeg is ready, else WAV/0."""
    if not audio_path or not Path(audio_path).is_file():
        return 0.0
    if audio_path.lower().endswith(".wav"):
        frames = _frames(audio_path)
        if frames:
            try:
                prepared = _prepare(
                    audio_path,
                    _fingerprint(audio_path),
                    Path(cache_dir or (VOICE_CACHE_DIR / "measure_cache")).mkdir(parents=True, exist_ok=True)
                    or Path(cache_dir or (VOICE_CACHE_DIR / "measure_cache")),
                    ffmpeg or _ffmpeg_bin(),
                )
                return _frames(prepared) / SAMPLE_RATE
            except Exception:
                return frames / SAMPLE_RATE
        try:
            with wave.open(audio_path, "rb") as wf:
                if wf.getframerate() > 0:
                    return wf.getnframes() / wf.getframerate()
        except (OSError, wave.Error):
            pass
    try:
        cache = Path(cache_dir or (VOICE_CACHE_DIR.parent / "subtitle_sync_cache"))
        cache.mkdir(parents=True, exist_ok=True)
        prepared = _prepare(audio_path, _fingerprint(audio_path), cache, ffmpeg or _ffmpeg_bin())
        frames = _frames(prepared)
        if frames > 0:
            return frames / SAMPLE_RATE
    except Exception:
        pass
    return 0.0


def audit_subtitle_lines(
    lines,
    *,
    glossary: Optional[dict[str, str]] = None,
    audio_paths: Optional[list] = None,
    max_tempo: float = DEFAULT_SAFE_MAX_TEMPO,
    cache_dir: Optional[Path] = None,
    ffmpeg: Optional[str] = None,
) -> list[int]:
    """Audit translation semantics and optional speech duration; return flagged row indices."""
    flagged: list[int] = []
    for row, line in enumerate(lines):
        if getattr(line, "keep_original_audio", False):
            line.review_status = ""
            line.review_note = ""
            line.measured_duration = 0.0
            continue

        notes: list[str] = []
        status = ""
        if getattr(line, "review_status", "") == "asr_uncertain" and getattr(line, "review_note", ""):
            notes.append(line.review_note)
            status = "asr_uncertain"

        trans_issues = audit_translation(getattr(line, "source_text", ""), getattr(line, "khmer_text", ""), glossary)
        if trans_issues:
            notes.extend(trans_issues)
            status = "needs_review"

        path = audio_paths[row] if (audio_paths and row < len(audio_paths)) else None
        if path and getattr(line, "end", 0.0) > getattr(line, "start", 0.0):
            dur = measure_speech_duration(path, cache_dir=cache_dir, ffmpeg=ffmpeg)
            line.measured_duration = dur
            slot = available_window_seconds(lines, row)
            if dur > 0 and slot > 0:
                ratio = dur / slot
                if ratio > max_tempo:
                    notes.append(f"សំឡេង {dur:.2f}s / ឈុត {slot:.2f}s ({ratio:.2f}× > {max_tempo:.2f}×)")
                    status = "too_fast"
        else:
            line.measured_duration = 0.0

        line.review_status = status
        line.review_note = "; ".join(dict.fromkeys(notes))
        if status:
            flagged.append(row)
    return flagged


def build_tts_inputs(lines, tts_engine, default_voice: str, pronunciation_map: Optional[dict[str, str]] = None) -> list[str]:
    """Compute final per-row TTS strings separating display khmer_text from tts_text/normalizer."""
    out: list[str] = []
    for line in lines:
        if getattr(line, "keep_original_audio", False):
            out.append("")
            continue
        voice_label = line.voice or default_voice
        eff = tts_engine.effective_engine(voice_label) if hasattr(tts_engine, "effective_engine") else getattr(tts_engine, "engine", "edge-tts")
        raw = line.tts_text or line.khmer_text or line.source_text
        out.append(prepare_tts_text(line.khmer_text or line.source_text, line.tts_text, eff, pronunciation_map) if (line.khmer_text or line.tts_text) else raw)
    return out


def auto_fit_subtitles(
    lines,
    audio_paths: list,
    translator: Optional[Translator],
    tts_engine,
    voice_label: str,
    speed: float,
    pitch: float,
    *,
    glossary: Optional[dict[str, str]] = None,
    pronunciation_map: Optional[dict[str, str]] = None,
    max_tempo: float = DEFAULT_SAFE_MAX_TEMPO,
    max_rounds: int = 2,
    cache_dir: Optional[Path] = None,
    voice_labels: Optional[list[str]] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[list[int], list[int]]:
    """Shorten over-tempo Khmer subtitles (up to max_rounds) and re-TTS only modified rows.

    Returns (shortened_rows, remaining_too_fast_rows).
    """
    notify = progress_cb or (lambda _msg: None)
    shortened: list[int] = []
    audit_subtitle_lines(lines, glossary=glossary, audio_paths=audio_paths, max_tempo=max_tempo, cache_dir=cache_dir)

    for round_no in range(1, max_rounds + 1):
        over_rows = [
            row for row, line in enumerate(lines)
            if not getattr(line, "keep_original_audio", False)
            and line.review_status == "too_fast"
            and line.measured_duration > 0
            and (line.khmer_text or "").strip()
        ]
        if not over_rows or translator is None:
            break
        notify(f"Auto-fit round {round_no}/{max_rounds}: checking {len(over_rows)} fast line(s)…")
        changed_rows: list[int] = []
        for row in over_rows:
            line = lines[row]
            slot = available_window_seconds(lines, row)
            target_sec = max(0.3, slot * max_tempo * 0.96)
            condensed = translator.condense_translation(
                line.source_text,
                line.khmer_text,
                target_sec,
                line.measured_duration,
                glossary=glossary,
            )
            if condensed and condensed != line.khmer_text:
                line.khmer_text = condensed
                line.tts_text = ""  # Re-derive spoken text from shortened subtitle
                changed_rows.append(row)
                if row not in shortened:
                    shortened.append(row)
        if not changed_rows:
            break
        sub_texts = [
            prepare_tts_text(lines[r].khmer_text, lines[r].tts_text,
                             tts_engine.effective_engine(voice_labels[r] if voice_labels else voice_label),
                             pronunciation_map)
            for r in changed_rows
        ]
        sub_voices = [voice_labels[r] if voice_labels else voice_label for r in changed_rows]
        batch = generate_voice_batch(
            sub_texts, tts_engine, voice_label, speed, pitch,
            progress_cb=notify, cache_dir=cache_dir, voice_labels=sub_voices,
        )
        for pos, row in enumerate(changed_rows):
            if batch.audio_paths[pos]:
                audio_paths[row] = batch.audio_paths[pos]

        audit_subtitle_lines(lines, glossary=glossary, audio_paths=audio_paths, max_tempo=max_tempo, cache_dir=cache_dir)

    remaining = [
        row for row, line in enumerate(lines)
        if not getattr(line, "keep_original_audio", False) and line.review_status == "too_fast"
    ]
    return shortened, remaining
