"""Phrase caption geometry, 3-word chunking, animation styles, and ASS output shared by preview and export."""

from dataclasses import dataclass
import math
from pathlib import Path
import re

from modules.video_masks import validated_masks


CAPTION_FONT = "Leelawadee UI"
DEFAULT_WORDS_PER_CHUNK = 3

CAPTION_LANGUAGES = (
    ("Subtitle Khmer", "km"),
    ("Subtitle English", "en"),
)
DEFAULT_CAPTION_LANGUAGE = "km"

CAPTION_STYLES = (
    ("rounded_box_pop", "Rounded Box Pop"),
    ("fade_smooth", "Fade Smooth"),
    ("slide_up", "Slide Up"),
    ("karaoke_gold", "Karaoke Gold"),
    ("neon_glow", "Neon Glow"),
    ("bounce_in", "Bounce In"),
)
CAPTION_STYLE_IDS = {style_id for style_id, _ in CAPTION_STYLES}
DEFAULT_CAPTION_STYLE = "rounded_box_pop"


@dataclass(frozen=True)
class CaptionAnchor:
    x: float = .5
    y: float = .87
    width: float = .9


@dataclass(frozen=True)
class CaptionChunk:
    text: str
    words: tuple[str, ...]
    start: float
    end: float


def normalize_caption_style(style: str | None) -> str:
    value = (style or "").strip().lower()
    return value if value in CAPTION_STYLE_IDS else DEFAULT_CAPTION_STYLE


def normalize_caption_language(language: str | None) -> str:
    return "en" if (language or "").strip().lower() == "en" else "km"


def _is_khmer_char(ch: str) -> bool:
    code = ord(ch)
    return 0x1780 <= code <= 0x17FF


def _split_khmer_clusters(text: str) -> list[str]:
    """Split Khmer text into orthographic clusters without breaking coeng or vowel signs."""
    clusters: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        code = ord(ch)
        if not clusters:
            clusters.append(ch)
            i += 1
            continue
        # Punctuation marks stay attached to the preceding cluster.
        if code in (0x17D4, 0x17D5, 0x17D6, 0x17D7, 0x17D8, 0x17D9, 0x17DA):
            clusters[-1] += ch
            i += 1
            continue
        # Coeng (virama) joins with the following consonant inside the same cluster.
        if code == 0x17D2:
            clusters[-1] += ch
            i += 1
            if i < n:
                clusters[-1] += text[i]
                i += 1
            continue
        # Dependent vowels and signs attach to the base cluster.
        if (0x17B4 <= code <= 0x17D1) or code in (0x17D3, 0x17DD):
            clusters[-1] += ch
            i += 1
            continue
        clusters.append(ch)
        i += 1
    return clusters


def _tokenize_for_caption_chunks(text: str) -> tuple[list[str], bool]:
    """Return display units (approx. words) and whether Khmer tight-joining should be used."""
    raw = (text or "").strip()
    if not raw:
        return [], False
    space_tokens = [tok for tok in re.split(r"\s+", raw) if tok]
    has_khmer = any(_is_khmer_char(ch) for ch in raw)
    if not has_khmer:
        return space_tokens, False

    # Space-delimited Khmer phrases: keep short tokens intact, break very long unspaced
    # clauses into balanced ~3-cluster word-like segments so pops stay crisp at ~3 words.
    units: list[str] = []
    split_unspaced = False
    for tok in space_tokens:
        if any(_is_khmer_char(ch) for ch in tok):
            clusters = _split_khmer_clusters(tok)
            if len(clusters) > 9:
                split_unspaced = True
                # Approximate Khmer words (~2-3 clusters each) while balancing chunk lengths.
                group_count = max(2, math.ceil(len(clusters) / 3))
                step = len(clusters) / group_count
                start_idx = 0
                for g in range(1, group_count + 1):
                    end_idx = len(clusters) if g == group_count else round(g * step)
                    if end_idx > start_idx:
                        units.append("".join(clusters[start_idx:end_idx]))
                        start_idx = end_idx
                continue
        units.append(tok)
    return units, split_unspaced


def split_caption_chunks(text: str, start: float, end: float,
                         words_per_chunk: int = DEFAULT_WORDS_PER_CHUNK) -> list[CaptionChunk]:
    """Split a subtitle phrase into timed ~3-word pop chunks."""
    if not all(math.isfinite(v) for v in (start, end)) or end <= start:
        return []
    limit = max(1, int(words_per_chunk))
    units, _ = _tokenize_for_caption_chunks(text)
    if not units:
        return []
    groups = [tuple(units[i:i + limit]) for i in range(0, len(units), limit)]
    if len(groups) == 1:
        cleaned = " ".join(groups[0]) if not _needs_tight_join(text, groups[0]) else "".join(groups[0])
        return [CaptionChunk(text=cleaned, words=groups[0], start=start, end=end)]

    # Distribute total duration proportionally to each chunk's character weight.
    weights = [max(1, sum(len(w) for w in g)) for g in groups]
    total_weight = float(sum(weights))
    duration = end - start
    cursor = start
    chunks: list[CaptionChunk] = []
    for idx, (group, weight) in enumerate(zip(groups, weights)):
        chunk_end = end if idx == len(groups) - 1 else cursor + duration * (weight / total_weight)
        joined = " ".join(group) if not _needs_tight_join(text, group) else "".join(group)
        if chunk_end > cursor:
            chunks.append(CaptionChunk(text=joined, words=group, start=cursor, end=chunk_end))
        cursor = chunk_end
    return chunks


def _needs_tight_join(original_text: str, group: tuple[str, ...]) -> bool:
    """Keep original spacing behavior: avoid injecting spaces inside unspaced Khmer words."""
    if len(group) <= 1:
        return True
    has_spaces = bool(re.search(r"\s", original_text or ""))
    has_khmer = any(_is_khmer_char(ch) for part in group for ch in part)
    if has_khmer and not has_spaces:
        return True
    # Check if adjacent parts appear consecutively without space in the original phrase.
    joined_tight = "".join(group)
    if has_khmer and joined_tight in (original_text or ""):
        return True
    return False


def active_caption_chunk(text: str, start: float, end: float, position: float,
                         words_per_chunk: int = DEFAULT_WORDS_PER_CHUNK) -> tuple[CaptionChunk | None, int]:
    """Return (active_chunk, active_word_index) for a playback position."""
    chunks = split_caption_chunks(text, start, end, words_per_chunk=words_per_chunk)
    for chunk in chunks:
        if chunk.start <= position < chunk.end:
            span = max(1e-6, chunk.end - chunk.start)
            frac = max(0.0, min(0.9999, (position - chunk.start) / span))
            weights = [max(1, len(w)) for w in chunk.words]
            total = float(sum(weights))
            acc = 0.0
            active_idx = len(chunk.words) - 1
            for idx, weight in enumerate(weights):
                acc += weight / total
                if frac < acc:
                    active_idx = idx
                    break
            return chunk, active_idx
    return None, -1


def normalize_caption_position(position) -> tuple[float, float] | None:
    """Validate normalized (x, y) caption center coordinates inside the full video canvas."""
    if not position or len(position) != 2:
        return None
    try:
        x, y = float(position[0]), float(position[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return min(0.95, max(0.05, x)), min(0.96, max(0.04, y))


def manual_caption_anchor(x: float, y: float) -> CaptionAnchor:
    """Build a CaptionAnchor directly at user-dragged coordinates on the full video canvas."""
    cx, cy = normalize_caption_position((x, y)) or (0.5, 0.87)
    width = max(0.20, min(0.90, 2.0 * min(cx - 0.03, 0.97 - cx)))
    return CaptionAnchor(cx, cy, width)


def project_caption_position(position, source_size=None, output_size=None,
                             video_fit: str = "fit", ref_ratio: float | None = None) -> tuple[float, float] | None:
    """Map a dragged (x, y) position accurately when preview and export aspect ratios differ.

    - Same aspect ratio (e.g., dragged in 9:16 preview, exported as 9:16): returns (x, y) unchanged
      so placements inside black letterbox bars stay pixel-exact.
    - Different aspect ratio (e.g., dragged to bottom of 16:9 picture inside 9:16 preview, then
      exported as Original 16:9): remaps through the actual video picture rectangle so the subtitle
      stays glued to the exact same part of the video frame instead of drifting toward the center.
    """
    pos = normalize_caption_position(position)
    if pos is None:
        return None
    if not source_size or not output_size or not ref_ratio:
        return pos
    try:
        ref = float(ref_ratio)
        sw, sh = float(source_size[0]), float(source_size[1])
        ow, oh = float(output_size[0]), float(output_size[1])
    except (TypeError, ValueError, IndexError):
        return pos
    if not (math.isfinite(ref) and ref > 0 and sw > 0 and sh > 0 and ow > 0 and oh > 0):
        return pos
    out_ratio = ow / oh
    if abs(ref - out_ratio) <= 0.03:
        return pos
    from modules.video_formats import video_content_rect
    ref_w, ref_h = max(16, round(ref * 1000)), 1000
    rx, ry, rw, rh = video_content_rect((round(sw), round(sh)), (ref_w, ref_h), "fit")
    ox, oy, o_cw, o_ch = video_content_rect((round(sw), round(sh)), (round(ow), round(oh)), video_fit)
    if rw <= 0 or rh <= 0 or o_cw <= 0 or o_ch <= 0:
        return pos
    # Convert from reference preview canvas -> normalized picture coords -> export canvas.
    u = (pos[0] * ref_w - rx) / rw
    v = (pos[1] * ref_h - ry) / rh
    mapped_x = (ox + u * o_cw) / ow
    mapped_y = (oy + v * o_ch) / oh
    return normalize_caption_position((mapped_x, mapped_y)) or pos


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


def _rounded_rect_ass_path(width: float, height: float, radius: float) -> str:
    """Build an ASS vector drawing (\\p1) path for a rounded dark pill box in (0..w, 0..h)."""
    r = max(2.0, min(radius, width / 2.0, height / 2.0))
    k = r * 0.55228475  # cubic Bezier circle approximation
    x0, x1 = 0.0, float(width)
    y0, y1 = 0.0, float(height)
    def f(val):
        return f"{round(val):.0f}"
    return (
        f"m {f(x0 + r)} {f(y0)} "
        f"l {f(x1 - r)} {f(y0)} "
        f"b {f(x1 - r + k)} {f(y0)} {f(x1)} {f(y0 + r - k)} {f(x1)} {f(y0 + r)} "
        f"l {f(x1)} {f(y1 - r)} "
        f"b {f(x1)} {f(y1 - r + k)} {f(x1 - r + k)} {f(y1)} {f(x1 - r)} {f(y1)} "
        f"l {f(x0 + r)} {f(y1)} "
        f"b {f(x0 + r - k)} {f(y1)} {f(x0)} {f(y1 - r + k)} {f(x0)} {f(y1 - r)} "
        f"l {f(x0)} {f(y0 + r)} "
        f"b {f(x0)} {f(y0 + r - k)} {f(x0 + r - k)} {f(y0)} {f(x0 + r)} {f(y0)}"
    )


def _measure_text_box(text: str, font_size: float, max_width: float) -> tuple[float, float]:
    """Measure rendered pill size with Qt font metrics when available, with safe fallback."""
    pad_x = max(14.0, font_size * 0.65)
    pad_y = max(7.0, font_size * 0.30)
    try:
        import threading
        from PyQt6.QtWidgets import QApplication
        if QApplication.instance() is not None and threading.current_thread() is threading.main_thread():
            from PyQt6.QtGui import QFont, QTextDocument, QTextOption
            from PyQt6.QtCore import Qt
            font = QFont(CAPTION_FONT)
            font.setPixelSize(max(8, round(font_size)))
            font.setBold(True)
            doc = QTextDocument()
            doc.setDefaultFont(font)
            doc.setDocumentMargin(max(2.0, font_size * 0.08))
            option = QTextOption(Qt.AlignmentFlag.AlignHCenter)
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            doc.setDefaultTextOption(option)
            doc.setPlainText(text)
            doc.setTextWidth(-1)
            natural_w = doc.idealWidth()
            if any(_is_khmer_char(ch) for ch in text):
                # libass shapes Khmer tightly relative to Qt QTextDocument metrics.
                natural_w *= 0.62
            if natural_w > max_width:
                doc.setTextWidth(max_width)
                w = max_width + pad_x * 2
            else:
                w = max(font_size * 1.8, natural_w) + pad_x * 2
            h = max(font_size * 1.25, doc.size().height() * 0.88) + pad_y * 2
            return w, h
    except Exception:
        pass
    is_km = any(_is_khmer_char(ch) for ch in text)
    est_w = min(max_width, max(font_size * 1.8, len(text) * font_size * (0.36 if is_km else 0.52))) + pad_x * 2
    est_h = font_size * 1.38 + pad_y * 2
    return est_w, est_h


def _style_anim_tags(style: str, cx: float, cy: float, font_size: float) -> tuple[str, str]:
    """Return (position_and_anim_tag, box_anim_tag) for an ASS chunk event."""
    px, py = f"{cx:.1f}", f"{cy:.1f}"
    if style == "fade_smooth":
        tag = f"{{\\an5\\pos({px},{py})\\fad(180,180)}}"
        return tag, tag
    if style == "slide_up":
        shift = max(10.0, font_size * 0.55)
        tag = f"{{\\an5\\move({px},{cy + shift:.1f},{px},{py},0,180)\\fad(90,90)}}"
        return tag, tag
    if style == "bounce_in":
        tag = (
            f"{{\\an5\\pos({px},{py})\\fad(60,80)"
            f"\\fscx74\\fscy74\\t(0,110,\\fscx109\\fscy109)"
            f"\\t(110,180,\\fscx97\\fscy97)\\t(180,240,\\fscx100\\fscy100)}}"
        )
        return tag, tag
    if style == "neon_glow":
        tag = (
            f"{{\\an5\\pos({px},{py})\\fad(70,90)"
            f"\\fscx90\\fscy90\\t(0,120,\\fscx103\\fscy103)\\t(120,200,\\fscx100\\fscy100)}}"
        )
        return tag, tag
    # Default: rounded_box_pop (and karaoke_gold base)
    tag = (
        f"{{\\an5\\pos({px},{py})\\fad(65,80)"
        f"\\fscx88\\fscy88\\t(0,110,\\fscx103\\fscy103)\\t(110,180,\\fscx100\\fscy100)}}"
    )
    return tag, tag


def write_phrase_ass(lines, destination, size, anchor,
                     style: str = DEFAULT_CAPTION_STYLE,
                     words_per_chunk: int = DEFAULT_WORDS_PER_CHUNK,
                     use_khmer: bool = True):
    """Write animated 3-word-chunk ASS captions with rounded dark pill boxes."""
    style = normalize_caption_style(style)
    width, height = size
    font_size = caption_font_size(width, height)
    outline = max(1.0, font_size * (0.14 if style == "neon_glow" else 0.085))
    glow_color = "&H00FF5CB5&" if style == "neon_glow" else "&H00000000&"
    box_alpha = "&H36&" if style != "neon_glow" else "&H52&"
    box_color = "&H00120F0E&" if style != "neon_glow" else "&H001F0C18&"
    max_text_w = max(40.0, anchor.width * width - font_size * 1.2)
    left = round((anchor.x - anchor.width / 2) * width)
    right = round((1 - anchor.x - anchor.width / 2) * width)
    cx = anchor.x * width
    cy = anchor.y * height
    radius = max(6.0, font_size * 0.36)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: KhmerBox,{CAPTION_FONT},{font_size:.3f},{box_color},{box_color},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: Khmer,{CAPTION_FONT},{font_size:.3f},&H00FFFFFF,&H00FFFFFF,{glow_color},&H00000000,-1,0,0,0,100,100,0,0,1,{outline:.3f},0,5,{left},{right},0,1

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
        if use_khmer:
            content = (line.khmer_text or line.source_text).strip()
        else:
            content = (line.source_text or line.khmer_text).strip()
        if end <= start or not content:
            continue

        chunks = split_caption_chunks(content, start, end, words_per_chunk=words_per_chunk)
        for chunk in chunks:
            t_start = _ass_time(chunk.start)
            t_end = _ass_time(chunk.end)
            if t_start == t_end:
                continue
            box_w, box_h = _measure_text_box(chunk.text, font_size, max_text_w)
            text_tag, box_tag = _style_anim_tags(style, cx, cy, font_size)
            pill_path = _rounded_rect_ass_path(box_w, box_h, radius)
            # Layer 0: rounded translucent dark pill box matching the reference look.
            # Explicit \\an5\\pos + \\bord0\\shad0 keeps the vector pill centered behind text in libass.
            events.append(
                f"Dialogue: 0,{t_start},{t_end},KhmerBox,,0,0,0,,"
                f"{box_tag}{{\\bord0\\shad0\\1a{box_alpha}\\3a&HFF&\\p1}}{pill_path}{{\\p0}}\n"
            )
            if style == "karaoke_gold" and len(chunk.words) > 1:
                tight = _needs_tight_join(content, chunk.words)
                sep = "" if tight else " "
                weights = [max(1, len(w)) for w in chunk.words]
                total_w = float(sum(weights))
                span = chunk.end - chunk.start
                w_cursor = chunk.start
                for wi, weight in enumerate(weights):
                    w_end = chunk.end if wi == len(weights) - 1 else w_cursor + span * (weight / total_w)
                    ws, we = _ass_time(w_cursor), _ass_time(w_end)
                    if ws != we:
                        parts = []
                        for j, word in enumerate(chunk.words):
                            safe = _ass_text(word)
                            if j == wi:
                                parts.append(f"{{\\c&H004DD8FF&\\fscx106\\fscy106}}{safe}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}")
                            else:
                                parts.append(safe)
                        # Only pop on the first word of the chunk so the pill doesn't re-pop per word.
                        w_tag = f"{{\\an5\\pos({cx:.1f},{cy:.1f})}}" if wi > 0 else text_tag
                        events.append(
                            f"Dialogue: 1,{ws},{we},Khmer,,0,0,0,,{w_tag}{sep.join(parts)}\n"
                        )
                    w_cursor = w_end
            else:
                events.append(
                    f"Dialogue: 1,{t_start},{t_end},Khmer,,0,0,0,,{text_tag}{_ass_text(chunk.text)}\n"
                )

    Path(destination).write_text(header + "".join(events), encoding="utf-8-sig")
    return str(destination)
