"""
subtitle_generator.py
----------------------
Builds SRT subtitle files from Whisper segments (source language and/or
translated Khmer), supports parsing an uploaded SRT for editing, and
exports SRT / TXT.
"""

import os
import re
import html
from dataclasses import dataclass, field
from typing import List

from modules.speech_to_text import Segment
from modules.original_audio import is_sound_cue


SUBTITLE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "subtitles")


@dataclass
class SubtitleLine:
    index: int
    start: float
    end: float
    source_text: str
    khmer_text: str = ""
    voice: str = ""
    emotion: str = "Normal"
    speed: float = 1.0
    status: str = "Pending"
    speaker_id: str = ""
    keep_original_audio: bool = False
    tts_text: str = ""
    review_status: str = ""
    review_note: str = ""
    measured_duration: float = 0.0
    english_text: str = ""


def _format_timestamp(seconds: float) -> str:
    if seconds < 0:
        seconds = 0
    # Carry rounding through seconds/minutes (never emit an invalid ,1000).
    whole_seconds, millis = divmod(round(seconds * 1000), 1000)
    hours, remainder = divmod(whole_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _parse_timestamp(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


class SubtitleGenerator:
    def __init__(self):
        os.makedirs(SUBTITLE_DIR, exist_ok=True)

    # ------------------------------------------------------------------ #
    def from_segments(self, segments: List[Segment]) -> List[SubtitleLine]:
        return [
            SubtitleLine(
                index=i + 1,
                start=s.start,
                end=s.end,
                source_text=s.text,
                keep_original_audio=is_sound_cue(s.text),
                review_status=("asr_uncertain" if getattr(s, "low_confidence", False) else ""),
                review_note=getattr(s, "confidence_note", ""),
            )
            for i, s in enumerate(segments)
        ]

    # ------------------------------------------------------------------ #
    def apply_translations(self, lines: List[SubtitleLine], khmer_texts: List[str]) -> List[SubtitleLine]:
        for line, khmer in zip(lines, khmer_texts):
            line.khmer_text = khmer
        return lines

    # ------------------------------------------------------------------ #
    def export_srt(self, lines: List[SubtitleLine], file_path: str, use_khmer: bool = True,
                   *, limit_to_next_start: bool = False, use_english: bool = False) -> str:
        ordered = sorted(lines, key=lambda line: line.start) if limit_to_next_start else lines
        with open(file_path, "w", encoding="utf-8") as f:
            for index, line in enumerate(ordered):
                if line.keep_original_audio:
                    text = line.source_text
                elif use_english:
                    text = line.english_text or line.source_text
                elif use_khmer and line.khmer_text:
                    text = line.khmer_text
                else:
                    text = line.source_text
                f.write(f"{line.index}\n")
                end = min(line.end, ordered[index + 1].start) if limit_to_next_start and index + 1 < len(ordered) else line.end
                f.write(f"{_format_timestamp(line.start)} --> {_format_timestamp(end)}\n")
                f.write(f"{text.strip()}\n\n")
        return file_path

    # ------------------------------------------------------------------ #
    def export_txt(self, lines: List[SubtitleLine], file_path: str, use_khmer: bool = True) -> str:
        with open(file_path, "w", encoding="utf-8") as f:
            for line in lines:
                text = line.khmer_text if (use_khmer and line.khmer_text and not line.keep_original_audio) else line.source_text
                f.write(text.strip() + "\n")
        return file_path

    # ------------------------------------------------------------------ #
    def parse_srt(self, file_path: str) -> List[SubtitleLine]:
        with open(file_path, "r", encoding="utf-8-sig") as f:
            content = f.read()

        blocks = re.split(r"\n\s*\n", content.strip())
        lines: List[SubtitleLine] = []
        for block in blocks:
            rows = [r for r in block.splitlines() if r.strip()]
            if len(rows) < 2:
                continue
            try:
                idx = int(rows[0].strip())
            except ValueError:
                continue
            time_match = re.match(r"(.+?)\s*-->\s*(.+)", rows[1])
            if not time_match:
                continue
            start = _parse_timestamp(time_match.group(1))
            end = _parse_timestamp(time_match.group(2))
            text = "\n".join(rows[2:]).strip()
            # MP4 subtitle extraction can wrap text in nested font tags. The
            # editor and TTS use plain text, rather than speaking that markup.
            text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
            text = re.sub(r"</?(?:font|b|i|u|s)\b[^>]*>", "", text, flags=re.IGNORECASE)
            text = html.unescape(text)
            lines.append(SubtitleLine(index=idx, start=start, end=end, source_text=text,
                                      keep_original_audio=is_sound_cue(text)))
        return lines
