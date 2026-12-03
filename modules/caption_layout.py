"""Phrase caption geometry and ASS output shared by preview and export."""

from dataclasses import dataclass
import math
from pathlib import Path

from modules.video_masks import validated_masks


CAPTION_FONT = "Leelawadee UI"


@dataclass(frozen=True)
class CaptionAnchor:
    x: float = .5
    y: float = .87
    width: float = .9


def caption_anchor(masks=(), source_size=None, output_size=None, fit="fit"):
    """Place captions over a lower subtitle cover, ignoring small corner logos."""
    masks = validated_masks(masks)
    candidates = [mask for mask in masks
                  if mask.y + mask.height / 2 >= .5
                  and mask.width >= .2 and mask.width >= 1.5 * mask.height]
    selected = max(candidates, key=lambda mask: mask.width * mask.height, default=None)
    x, y = ((selected.x + selected.width / 2, selected.y + selected.height / 2)
            if selected else (.5, .87))
    if source_size and output_size and source_size != output_size:
        sw, sh = source_size
        ow, oh = output_size
        scale = min(ow / sw, oh / sh) if fit == "fit" else max(ow / sw, oh / sh)
        x = (x * sw * scale + (ow - sw * scale) / 2) / ow
        y = (y * sh * scale + (oh - sh * scale) / 2) / oh
    # A crop may remove the old caption completely. Keep the new text visible.
    x, y = min(.9, max(.1, x)), min(.92, max(.08, y))
    return CaptionAnchor(x, y, min(.9, 2 * min(x - .03, .97 - x)))


def caption_font_size(width, height):
    return max(8, min(height * .065, width * .045))


def _ass_time(seconds):
    centiseconds = max(0, round(seconds * 100))
    seconds, cs = divmod(centiseconds, 100)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02}:{sec:02}.{cs:02}"


def _ass_text(text):
    # Treat edited subtitle content as text, never as ASS drawing/style commands.
    return (text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
            .replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N"))


def write_phrase_ass(lines, destination, size, anchor):
    """Use existing cue times; never invent timing inside a translated phrase."""
    width, height = size
    font_size = caption_font_size(width, height)
    outline = max(1, font_size * .075)
    left = round((anchor.x - anchor.width / 2) * width)
    right = round((1 - anchor.x - anchor.width / 2) * width)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Khmer,{CAPTION_FONT},{font_size:.3f},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline:.3f},0,5,{left},{right},0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ordered = sorted(lines, key=lambda line: line.start)
    events = []
    for index, line in enumerate(ordered):
        start, end = line.start, line.end
        if not all(math.isfinite(value) for value in (start, end)) or start < 0 or end <= start:
            raise ValueError("Subtitle start/end times must be finite and increasing.")
        if index + 1 < len(ordered):
            end = min(end, ordered[index + 1].start)
        content = (line.khmer_text or line.source_text).strip()
        if end <= start or not content:
            continue
        text = _ass_text(content)
        position = f"{{\\pos({anchor.x * width:.3f},{anchor.y * height:.3f})}}"
        events.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Khmer,,0,0,0,,{position}{text}\n")
    Path(destination).write_text(header + "".join(events), encoding="utf-8-sig")
    return str(destination)
