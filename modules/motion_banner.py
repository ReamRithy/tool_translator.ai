"""Motion advertising cards shared by the live preview and video exporter."""
from dataclasses import asdict, dataclass, fields, replace
from functools import lru_cache
import math
import os
import shutil
import subprocess
import tempfile

import numpy as np
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QLinearGradient, QPainterPath

VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

TEMPLATES = ("Modern White", "Luxury Gold", "Neon Glow", "Glass", "3D Product", "Minimal")
ANIMATIONS = ("Pop Up", "Slide In/Out", "3D Rotation", "Text Animation", "Light Sweep", "Floating", "Auto Switch", "Social Popup")
POSITIONS = ("Bottom center", "Bottom left", "Bottom right", "Top center", "Top left", "Top right", "Custom (drag)")
PALETTES = {
    "Modern White": ("#f9f7ef", "#e6eddb", "#16251b", "#75a933"),
    "Luxury Gold": ("#34240f", "#0f0d09", "#fff2c5", "#e3b75d"),
    "Neon Glow": ("#10172b", "#1b0c24", "#f6e9ff", "#bf5dff"),
    "Glass": ("#21454d", "#13242d", "#f0ffff", "#89eced"),
    "3D Product": ("#263a16", "#0a1c12", "#f3ffe7", "#a8dc57"),
    "Minimal": ("#f8f9f5", "#eceee6", "#1e3025", "#688d4a"),
}


@dataclass(frozen=True)
class MotionBannerConfig:
    enabled: bool = False
    template: str = "Modern White"
    image_paths: tuple = ()
    title: str = "Product name"
    phone: str = ""
    page: str = ""
    benefits: str = ""
    logo_path: str = ""
    animation: str = "Pop Up"
    speed: float = 1.0
    position: str = "Bottom center"
    width_pct: int = 85
    start: float = 0.0
    end: float = 20.0
    repeat_seconds: float = 0.0
    avoid_subtitles: bool = True
    copies: tuple = ()
    x_ratio: float | None = None
    y_ratio: float | None = None
    canvas_ratio: float = 0.
    banner_image_path: str = ""
    banner_video_path: str = ""
    bg_remove: bool = False
    bg_color: str = ""
    bg_similarity: float = 0.24
    bg_smoothness: float = 0.12
    bg_despill: bool = True

    def validated(self):
        start = max(0., float(self.start))
        end = max(start + .5, float(self.end))
        repeat = max(0., float(self.repeat_seconds))
        bg_color = (self.bg_color or "").strip()
        if bg_color and not QColor(bg_color).isValid():
            bg_color = ""
        return replace(self, template=self.template if self.template in TEMPLATES else TEMPLATES[0],
                       animation=self.animation if self.animation in ANIMATIONS else ANIMATIONS[0],
                       position=self.position if self.position in POSITIONS else POSITIONS[0],
                       image_paths=tuple(str(p) for p in self.image_paths if p),
                       width_pct=max(25, min(100, int(self.width_pct))),
                       speed=max(.25, min(3., float(self.speed))), start=start,
                       end=end, repeat_seconds=max(end - start, repeat) if repeat else 0., copies=tuple(self.copies),
                       x_ratio=None if self.x_ratio is None else max(0., min(1., float(self.x_ratio))),
                       y_ratio=None if self.y_ratio is None else max(0., min(1., float(self.y_ratio))),
                       bg_remove=bool(self.bg_remove),
                       bg_color=bg_color,
                       bg_similarity=max(0.05, min(0.60, float(self.bg_similarity))),
                       bg_smoothness=max(0.01, min(0.35, float(self.bg_smoothness))),
                       bg_despill=bool(self.bg_despill))

    def to_dict(self):
        return asdict(self.validated())

    @classmethod
    def from_dict(cls, data):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (data or {}).items() if k in names}).validated()

    def local_time(self, time):
        elapsed = time - self.start
        if elapsed < 0:
            return None
        duration = self.end - self.start
        if self.repeat_seconds >= duration:
            elapsed %= self.repeat_seconds
        return elapsed if elapsed < duration else None


def banner_instances(cfg):
    return (replace(cfg, copies=()), *(replace(MotionBannerConfig.from_dict(data), copies=()) for data in cfg.copies))


def banner_geometry(cfg, width, height):
    """Same bounds in output pixels and preview pixels, including motion padding."""
    card_w = max(48, round(width * cfg.width_pct / 100))
    card_h = max(25, round(card_w * .27))
    has_media = bool(cfg.banner_video_path or cfg.banner_image_path)
    if cfg.banner_video_path:
        vw, vh, _ = probe_video_info(cfg.banner_video_path)
        if vw > 0 and vh > 0:
            card_h = max(1, round(card_w * vh / vw))
    elif cfg.banner_image_path:
        uploaded = load_image(cfg.banner_image_path)
        if not uploaded.isNull():
            card_h = max(1, round(card_w * uploaded.height() / uploaded.width()))
    pad = max(4, round(card_w * .035))
    if has_media and card_h + pad * 2 > height * .95:
        scale = height * .95 / (card_h + pad * 2)
        card_w, card_h, pad = max(1, round(card_w * scale)), max(1, round(card_h * scale)), max(1, round(pad * scale))
    box_h = card_h + pad * 2
    margin = max(4, round(min(width, height) * .025))
    x = margin if "left" in cfg.position else width - card_w - margin if "right" in cfg.position else (width - card_w) / 2
    y = margin if "Top" in cfg.position else height - box_h - margin
    if cfg.position == "Custom (drag)" and cfg.x_ratio is not None and cfg.y_ratio is not None:
        x = cfg.x_ratio * max(0, width - card_w)
        y = cfg.y_ratio * max(0, height - box_h)
    return QRectF(max(0, x), max(0, y), card_w, box_h)


def banner_caption_anchor(anchor, cfg, width, height):
    """Reserve readable space above a lower banner in both preview and ASS."""
    if cfg.enabled and cfg.avoid_subtitles and ("Bottom" in cfg.position or cfg.position == "Custom (drag)"):
        rect = banner_geometry(cfg, width, height)
        if cfg.position == "Custom (drag)" and rect.top() < height * .5:
            return anchor
        return replace(anchor, y=min(anchor.y, max(.15, (rect.top() - height * .045) / height)))
    return anchor


@lru_cache(maxsize=24)
def _image(path, modified):
    return QImage(path)


def load_image(path):
    try:
        return _image(path, os.stat(path).st_mtime_ns)
    except OSError:
        return QImage()


def is_video_path(path: str) -> bool:
    return os.path.splitext(path or "")[1].lower() in VIDEO_EXTENSIONS


def _ffmpeg_path(ffmpeg=None) -> str:
    if ffmpeg:
        return ffmpeg
    try:
        from modules.video_processor import _ffmpeg_bin
        return _ffmpeg_bin()
    except Exception:
        return shutil.which("ffmpeg") or "ffmpeg"


def _ffprobe_path(ffmpeg=None) -> str:
    ff = _ffmpeg_path(ffmpeg)
    candidate = os.path.join(os.path.dirname(ff), "ffprobe.exe" if os.name == "nt" else "ffprobe")
    if os.path.isfile(candidate):
        return candidate
    return shutil.which("ffprobe") or "ffprobe"


@lru_cache(maxsize=24)
def _probe_video_cached(path: str, modified: int, ffprobe: str) -> tuple[int, int, float]:
    cmd = [
        ffprobe, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,duration:format=duration",
        "-of", "csv=p=0:s=,", path,
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, creationflags=flags)
    except Exception:
        return 0, 0, 0.0
    if proc.returncode != 0 or not proc.stdout.strip():
        return 0, 0, 0.0
    lines = [line.strip() for line in proc.stdout.strip().splitlines() if line.strip()]
    parts = [p.strip() for p in lines[0].split(",") if p.strip()]
    if len(parts) < 2:
        return 0, 0, 0.0
    try:
        w, h = int(parts[0]), int(parts[1])
    except ValueError:
        return 0, 0, 0.0
    duration = 0.0
    for candidate in (parts[2] if len(parts) > 2 else "", lines[1].split(",")[0] if len(lines) > 1 else ""):
        try:
            val = float(candidate)
            if math.isfinite(val) and val > 0:
                duration = val
                break
        except ValueError:
            pass
    return w, h, duration


def probe_video_info(path: str, ffmpeg=None) -> tuple[int, int, float]:
    """Return (width, height, duration_sec) for a banner video, or (0, 0, 0.0)."""
    if not path:
        return 0, 0, 0.0
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return 0, 0, 0.0
    return _probe_video_cached(os.path.abspath(path), mtime, _ffprobe_path(ffmpeg))


def _qimage_to_rgba(image: QImage) -> np.ndarray:
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = rgba.width(), rgba.height()
    buf = np.frombuffer(rgba.constBits().asstring(rgba.sizeInBytes()), dtype=np.uint8)
    return buf.reshape((h, rgba.bytesPerLine() // 4, 4))[:, :w, :].copy()


def _rgba_to_qimage(arr: np.ndarray) -> QImage:
    contiguous = np.ascontiguousarray(arr, dtype=np.uint8)
    h, w, _ = contiguous.shape
    img = QImage(contiguous.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return img.copy()


def detect_background_color(image: QImage) -> tuple[str, float]:
    """Detect the dominant outer-border background color and its uniformity (0..1).

    Samples an inset border ring (skipping any 1-2% player bezel) and finds the
    dominant quantized color cluster so blue/green/solid screens are detected
    reliably even when a clip has thin dark edge padding.
    """
    if image is None or image.isNull():
        return "", 0.0
    arr = _qimage_to_rgba(image)
    h, w, _ = arr.shape
    if h < 8 or w < 8:
        return "", 0.0
    inset_y = max(0, min(h // 10, round(h * 0.025)))
    inset_x = max(0, min(w // 10, round(w * 0.025)))
    strip_y = max(2, min(20, round(h * 0.04)))
    strip_x = max(2, min(20, round(w * 0.04)))
    inner = arr[inset_y:h - inset_y, inset_x:w - inset_x, :3]
    ih, iw, _ = inner.shape
    if ih < 4 or iw < 4:
        inner = arr[:, :, :3]
        ih, iw, _ = inner.shape
    sy = min(strip_y, max(1, ih // 4))
    sx = min(strip_x, max(1, iw // 4))
    borders = np.concatenate([
        inner[:sy, :, :].reshape(-1, 3),
        inner[-sy:, :, :].reshape(-1, 3),
        inner[:, :sx, :].reshape(-1, 3),
        inner[:, -sx:, :].reshape(-1, 3),
    ], axis=0)
    # Quantize to 16-level bins to find the dominant border color cluster.
    bins = (borders // 16).astype(np.int32)
    keys = bins[:, 0] * 256 + bins[:, 1] * 16 + bins[:, 2]
    vals, counts = np.unique(keys, return_counts=True)
    best_key = int(vals[np.argmax(counts)])
    seed = np.array([
        ((best_key >> 8) & 15) * 16 + 8,
        ((best_key >> 4) & 15) * 16 + 8,
        (best_key & 15) * 16 + 8,
    ], dtype=np.float32)
    borders_f = borders.astype(np.float32)
    dist = np.linalg.norm(borders_f - seed, axis=1)
    cluster = borders_f[dist <= 40.0]
    med = np.median(cluster, axis=0) if len(cluster) else seed
    refined_dist = np.linalg.norm(borders_f - med, axis=1)
    uniformity = float(np.mean(refined_dist <= 38.0))
    r, g, b = (int(round(v)) for v in np.clip(med, 0, 255))
    return f"#{r:02x}{g:02x}{b:02x}", uniformity


def key_background_rgba(arr: np.ndarray, key_rgb: tuple[float, float, float],
                        similarity: float = 0.24, smoothness: float = 0.12,
                        despill: bool = True) -> np.ndarray:
    """Remove a solid background color with smooth anti-aliased edges and spill removal.

    Uses YCbCr chroma distance for saturated keys (blue/green/red/etc.) so shadows
    and H.264 compression blocks key cleanly without eating skin tones, yellow, white,
    or black foreground content. Falls back to RGB distance for neutral keys (black/white/gray).
    """
    rgb = arr[:, :, :3].astype(np.float32) / 255.0
    old_a = arr[:, :, 3].astype(np.float32) / 255.0
    kr, kg, kb = (v / 255.0 for v in key_rgb)
    key_vec = np.array([kr, kg, kb], dtype=np.float32)
    key_sat = float(max(kr, kg, kb) - min(kr, kg, kb))

    if key_sat > 0.18:
        r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
        y = 0.299 * r + 0.587 * g + 0.114 * b
        cb = -0.168736 * r - 0.331264 * g + 0.5 * b
        cr = 0.5 * r - 0.418688 * g - 0.081312 * b
        ky = 0.299 * kr + 0.587 * kg + 0.114 * kb
        kcb = -0.168736 * kr - 0.331264 * kg + 0.5 * kb
        kcr = 0.5 * kr - 0.418688 * kg - 0.081312 * kb
        dc2 = (cb - kcb) ** 2 + (cr - kcr) ** 2
        dist = np.sqrt(dc2 + (0.28 * (y - ky)) ** 2)
        sim = max(0.02, float(similarity) * 0.65)
        blend = max(0.015, float(smoothness) * 0.55)
    else:
        dist = np.linalg.norm(rgb - key_vec, axis=2) / math.sqrt(3.0)
        sim = max(0.02, float(similarity) * 0.55)
        blend = max(0.015, float(smoothness) * 0.45)

    t = np.clip((dist - sim) / blend, 0.0, 1.0)
    alpha_key = t * t * (3.0 - 2.0 * t)
    new_a = old_a * alpha_key

    if despill:
        # Un-premultiply semi-transparent edge pixels to remove colored halo bleed.
        edge_mask = (alpha_key > 0.01) & (alpha_key < 0.995)
        if np.any(edge_mask):
            a_safe = np.maximum(alpha_key[edge_mask, None], 0.18)
            rgb[edge_mask] = np.clip((rgb[edge_mask] - (1.0 - alpha_key[edge_mask, None]) * key_vec) / a_safe, 0.0, 1.0)
        # Apply hue-specific spill suppression only within the soft border zone so
        # opaque foreground colors inside the subject keep their natural saturation.
        near_key = dist < (sim + blend * 2.8)
        if np.any(near_key):
            weight = np.clip(1.0 - (dist - sim) / max(blend * 2.8, 1e-4), 0.0, 1.0)
            if kb > max(kr, kg) + 0.15:
                limit = np.maximum(rgb[:, :, 0], rgb[:, :, 1]) + 0.02
                excess = np.maximum(0.0, rgb[:, :, 2] - limit)
                rgb[:, :, 2] = np.where(near_key, rgb[:, :, 2] - excess * weight, rgb[:, :, 2])
            elif kg > max(kr, kb) + 0.15:
                limit = np.maximum(rgb[:, :, 0], rgb[:, :, 2]) + 0.02
                excess = np.maximum(0.0, rgb[:, :, 1] - limit)
                rgb[:, :, 1] = np.where(near_key, rgb[:, :, 1] - excess * weight, rgb[:, :, 1])
            elif kr > max(kg, kb) + 0.15:
                limit = np.maximum(rgb[:, :, 1], rgb[:, :, 2]) + 0.02
                excess = np.maximum(0.0, rgb[:, :, 0] - limit)
                rgb[:, :, 0] = np.where(near_key, rgb[:, :, 0] - excess * weight, rgb[:, :, 0])

    out = np.empty_like(arr, dtype=np.uint8)
    out[:, :, :3] = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
    out[:, :, 3] = np.clip(np.round(new_a * 255.0), 0, 255).astype(np.uint8)
    return out


def _resolve_key_rgb(image: QImage, key_hex: str) -> tuple[float, float, float]:
    color = QColor(key_hex) if key_hex else QColor()
    if not color.isValid():
        detected, _ = detect_background_color(image)
        color = QColor(detected) if detected else QColor("#00ff00")
    return float(color.red()), float(color.green()), float(color.blue())


def key_background_qimage(image: QImage, key_hex: str = "", similarity: float = 0.24,
                          smoothness: float = 0.12, despill: bool = True) -> QImage:
    if image is None or image.isNull():
        return QImage()
    arr = _qimage_to_rgba(image)
    key_rgb = _resolve_key_rgb(image, key_hex)
    return _rgba_to_qimage(key_background_rgba(arr, key_rgb, similarity, smoothness, despill))


@lru_cache(maxsize=6)
def _load_video_preview_frames(path: str, modified: int, ffmpeg: str) -> tuple[float, tuple[QImage, ...]]:
    vw, vh, dur = probe_video_info(path, ffmpeg)
    if vw <= 0 or vh <= 0:
        return 0.0, ()
    max_w = 420
    tw = min(vw, max_w)
    tw = max(2, (tw // 2) * 2)
    th = max(2, (round(vh * tw / vw) // 2) * 2)
    fps = min(12.0, max(4.0, 96.0 / max(dur, 1.0))) if dur > 0 else 8.0
    max_frames = 96
    cmd = [
        ffmpeg, "-nostdin", "-v", "error", "-i", path,
        "-vf", f"fps={fps:.3f},scale={tw}:{th}:flags=bilinear",
        "-frames:v", str(max_frames),
        "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1",
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=30, creationflags=flags)
    except Exception:
        return 0.0, ()
    frame_bytes = tw * th * 4
    if proc.returncode != 0 or len(proc.stdout) < frame_bytes:
        return 0.0, ()
    count = len(proc.stdout) // frame_bytes
    frames = []
    for i in range(count):
        chunk = proc.stdout[i * frame_bytes:(i + 1) * frame_bytes]
        frames.append(QImage(chunk, tw, th, tw * 4, QImage.Format.Format_RGBA8888).copy())
    return fps, tuple(frames)


def load_banner_video_frame(path: str, local_time: float = 0.0, ffmpeg=None) -> QImage:
    if not path:
        return QImage()
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return QImage()
    fps, frames = _load_video_preview_frames(os.path.abspath(path), mtime, _ffmpeg_path(ffmpeg))
    if not frames:
        return QImage()
    index = int(max(0.0, float(local_time)) * fps) % len(frames)
    return frames[index]


@lru_cache(maxsize=48)
def _cached_keyed_image(kind: str, path: str, modified: int, frame_idx: int,
                        bg_color: str, sim_q: int, smooth_q: int, despill: bool, ffmpeg: str) -> QImage:
    if kind == "video":
        _, frames = _load_video_preview_frames(path, modified, ffmpeg)
        if not frames:
            return QImage()
        source = frames[frame_idx % len(frames)]
    else:
        source = _image(path, modified)
    if source.isNull():
        return QImage()
    return key_background_qimage(source, bg_color, sim_q / 100.0, smooth_q / 100.0, despill)


def get_banner_media_frame(cfg: MotionBannerConfig, elapsed: float = 0.0, ffmpeg=None) -> QImage:
    """Return the current preview frame (image or video), with background removal applied."""
    if cfg.banner_video_path:
        try:
            abs_path = os.path.abspath(cfg.banner_video_path)
            mtime = os.stat(abs_path).st_mtime_ns
        except OSError:
            return QImage()
        ff = _ffmpeg_path(ffmpeg)
        fps, frames = _load_video_preview_frames(abs_path, mtime, ff)
        if not frames:
            return QImage()
        idx = int(max(0.0, float(elapsed)) * fps) % len(frames)
        if not cfg.bg_remove:
            return frames[idx]
        return _cached_keyed_image(
            "video", abs_path, mtime, idx, cfg.bg_color,
            round(cfg.bg_similarity * 100), round(cfg.bg_smoothness * 100), cfg.bg_despill, ff,
        )
    if cfg.banner_image_path:
        try:
            abs_path = os.path.abspath(cfg.banner_image_path)
            mtime = os.stat(abs_path).st_mtime_ns
        except OSError:
            return QImage()
        if not cfg.bg_remove:
            return _image(abs_path, mtime)
        return _cached_keyed_image(
            "image", abs_path, mtime, 0, cfg.bg_color,
            round(cfg.bg_similarity * 100), round(cfg.bg_smoothness * 100), cfg.bg_despill, "",
        )
    return QImage()


def draw_product(p, rect, image_path="", rotation=1.):
    """A flat product photo rotates as a stylized card, not a fabricated 3D model."""
    p.save()
    p.translate(rect.center())
    p.scale(max(.08, abs(rotation)), 1.)
    rect = QRectF(-rect.width() / 2, -rect.height() / 2, rect.width(), rect.height())
    image = load_image(image_path) if image_path else QImage()
    if not image.isNull():
        scaled = image.size().scaled(round(rect.width()), round(rect.height()), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(-scaled.width() / 2, -scaled.height() / 2, scaled.width(), scaled.height())
        p.drawImage(target, image)
    else:
        # A neutral package illustration makes each template recognizable before upload.
        box = rect.adjusted(rect.width() * .18, 2, -rect.width() * .18, -2)
        g = QLinearGradient(box.topLeft(), box.bottomRight())
        g.setColorAt(0, QColor("#daed9d")); g.setColorAt(.6, QColor("#7ea942")); g.setColorAt(1, QColor("#2f622c"))
        p.setPen(QPen(QColor("#eff8c3"), .8)); p.setBrush(g)
        p.drawRoundedRect(box, 3, 3)
        p.setPen(QColor("#1c401c"))
        f = QFont("Segoe UI"); f.setPixelSize(max(5, round(box.width() * .19))); f.setBold(True); p.setFont(f)
        p.drawText(box.adjusted(2, box.height() * .15, -2, -box.height() * .3), Qt.AlignmentFlag.AlignCenter, "YOUR\nBRAND")
        p.setBrush(QColor("#f2f5cd")); p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(box.center().x() - box.width() * .28, box.bottom() - box.height() * .35, box.width() * .56, box.height() * .23))
    p.restore()


def render_banner_frame(config, width, height, elapsed=2.):
    """Render one transparent RGBA card; timeline gating happens at the caller."""
    cfg = config.validated()
    bounds = banner_geometry(cfg, width, height)
    w, h = round(bounds.width()), round(bounds.height())
    image = QImage(w, h, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    duration = cfg.end - cfg.start
    ramp = min(.65 / cfg.speed, duration * .3)
    enter = min(1., max(0., elapsed / ramp))
    leave = min(1., max(0., (duration - elapsed) / ramp))
    progress = min(1 - (1 - enter) ** 3, leave)
    p.setOpacity(progress)
    pad = max(4, round(w * .035))
    card = QRectF(1, pad, w - 2, h - pad * 2)
    if cfg.animation in ("Pop Up", "Social Popup", "3D Rotation"):
        p.translate(0, (1 - progress) * card.height())
    elif cfg.animation == "Slide In/Out":
        p.translate(-(1 - progress) * w, 0)
    elif cfg.animation == "Floating":
        p.translate(0, math.sin(elapsed * 2 * cfg.speed) * pad * .6)
    if cfg.banner_video_path or cfg.banner_image_path:
        uploaded = get_banner_media_frame(cfg, elapsed)
        if not uploaded.isNull():
            if cfg.animation == "3D Rotation":
                p.translate(w / 2, h / 2)
                p.scale(max(.08, abs(math.cos(elapsed * cfg.speed * 1.5))), 1.)
                p.translate(-w / 2, -h / 2)
            p.drawImage(QRectF(0, pad, w, h - pad * 2), uploaded)
        p.end()
        return image
    bg1, bg2, fg, accent = PALETTES[cfg.template]
    gradient = QLinearGradient(card.topLeft(), card.bottomRight())
    gradient.setColorAt(0, QColor(bg1)); gradient.setColorAt(1, QColor(bg2))
    p.setBrush(gradient); p.setPen(QPen(QColor(accent), max(1, w * .003)))
    p.drawRoundedRect(card, w * .035, w * .035)
    product = QRectF(w * .015, pad - w * .015, w * .22, card.height() + w * .025)
    paths = cfg.image_paths
    active = int(elapsed * cfg.speed / 5) % len(paths) if paths else 0
    rotation = math.cos(elapsed * cfg.speed * 1.5) if cfg.animation == "3D Rotation" or cfg.template == "3D Product" else 1.
    draw_product(p, product, paths[active] if paths else "", rotation)
    text = QRectF(w * .26, card.top() + card.height() * .08, w * .70, card.height() * .83)
    def line(value, y, size, color, bold=False):
        font = QFont("Leelawadee UI"); font.setPixelSize(max(6, round(size))); font.setBold(bold); p.setFont(font); p.setPen(QColor(color))
        value = p.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, round(text.width()))
        p.drawText(QRectF(text.left(), y, text.width(), card.height() * .3), Qt.AlignmentFlag.AlignVCenter, value)
    if cfg.animation != "Text Animation" or elapsed > .45 / cfg.speed:
        line(cfg.title, text.top(), w * .05, fg, True)
    if cfg.animation != "Text Animation" or elapsed > .9 / cfg.speed:
        line(("☎  " + cfg.phone) if cfg.phone else cfg.benefits, text.top() + card.height() * .30, w * .047, "#8f2528" if cfg.template in ("Modern White", "Minimal") else accent, True)
    social = cfg.benefits if cfg.benefits and int(elapsed * cfg.speed / 5) % 2 else cfg.page
    if cfg.animation != "Social Popup" or elapsed > 1.2 / cfg.speed:
        line(("●  " + social) if social else "", text.top() + card.height() * .60, w * .038, fg)
    if cfg.logo_path:
        logo = load_image(cfg.logo_path)
        if not logo.isNull():
            side = card.height() * .22
            p.drawImage(QRectF(card.right() - side - 4, card.top() + 3, side, side), logo)
    if cfg.animation == "Light Sweep" or cfg.template in ("Luxury Gold", "Neon Glow", "Glass"):
        p.save()
        clip = QPainterPath(); clip.addRoundedRect(card, w * .035, w * .035); p.setClipPath(clip)
        x = ((elapsed * cfg.speed * .35) % 1.4 - .2) * w
        sweep = QLinearGradient(x - w * .12, 0, x + w * .12, h)
        sweep.setColorAt(0, QColor(255, 255, 255, 0)); sweep.setColorAt(.5, QColor(255, 255, 255, 75)); sweep.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(card, sweep); p.restore()
    p.end()
    return image


def render_banner_clip(config, width, height, ffmpeg, destination, progress_cb=None, fps=24):
    """Encode only the transparent card area, with the same renderer as preview."""
    cfg = config.validated()
    if cfg.banner_video_path:
        vw, vh, _ = probe_video_info(cfg.banner_video_path, ffmpeg)
        if vw <= 0 or vh <= 0:
            raise ValueError("The uploaded banner video could not be opened: " + cfg.banner_video_path)
        return _render_video_banner_clip(cfg, width, height, ffmpeg, destination, progress_cb, fps)
    if cfg.banner_image_path and load_image(cfg.banner_image_path).isNull():
        raise ValueError("The uploaded banner image could not be opened: " + cfg.banner_image_path)
    geometry = banner_geometry(cfg, width, height)
    w, h = round(geometry.width()), round(geometry.height())
    frames = max(1, math.ceil((cfg.end - cfg.start) * fps))
    command = [ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgba", "-video_size", f"{w}x{h}",
               "-framerate", str(fps), "-i", "pipe:0", "-an", "-c:v", "qtrle", "-pix_fmt", "argb", destination]
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            for frame in range(frames):
                image = render_banner_frame(cfg, width, height, frame / fps)
                process.stdin.write(image.constBits().asstring(image.sizeInBytes()))
                if progress_cb and frame % (fps * 2) == 0:
                    progress_cb(f"Rendering motion banner: {round(frame / frames * 100)}%")
            process.stdin.close()
            if process.wait(timeout=120):
                errors.seek(0)
                raise RuntimeError(errors.read().decode("utf-8", "replace"))
        except BaseException:
            process.kill(); process.wait()
            raise
    return destination


def _render_video_banner_clip(cfg, width, height, ffmpeg, destination, progress_cb=None, fps=24):
    """Stream full-res frames from a banner video, apply identical keying & motion, and encode transparent MOV."""
    geometry = banner_geometry(cfg, width, height)
    w, h = max(2, round(geometry.width())), max(2, round(geometry.height()))
    pad = max(4, round(w * .035))
    inner_h = max(2, h - pad * 2)
    duration = cfg.end - cfg.start
    total_frames = max(1, math.ceil(duration * fps))
    raw_frame_bytes = w * inner_h * 4
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    dec_cmd = [
        ffmpeg, "-nostdin", "-v", "error", "-stream_loop", "-1", "-i", cfg.banner_video_path,
        "-vf", f"fps={fps},scale={w}:{inner_h}:flags=lanczos",
        "-frames:v", str(total_frames),
        "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1",
    ]
    enc_cmd = [
        ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgba", "-video_size", f"{w}x{h}",
        "-framerate", str(fps), "-i", "pipe:0", "-an", "-c:v", "qtrle", "-pix_fmt", "argb", destination,
    ]
    key_rgb = None
    if cfg.bg_remove:
        if cfg.bg_color and QColor(cfg.bg_color).isValid():
            c = QColor(cfg.bg_color)
            key_rgb = (float(c.red()), float(c.green()), float(c.blue()))

    with tempfile.TemporaryFile() as dec_err, tempfile.TemporaryFile() as enc_err:
        decoder = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=dec_err, creationflags=flags)
        encoder = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=enc_err, creationflags=flags)
        try:
            for frame_idx in range(total_frames):
                raw = decoder.stdout.read(raw_frame_bytes)
                if len(raw) < raw_frame_bytes:
                    break
                arr = np.frombuffer(raw, dtype=np.uint8).reshape((inner_h, w, 4)).copy()
                if cfg.bg_remove:
                    if key_rgb is None:
                        detected, _ = detect_background_color(_rgba_to_qimage(arr))
                        c = QColor(detected) if detected else QColor("#00ff00")
                        key_rgb = (float(c.red()), float(c.green()), float(c.blue()))
                    arr = key_background_rgba(arr, key_rgb, cfg.bg_similarity, cfg.bg_smoothness, cfg.bg_despill)

                elapsed = frame_idx / fps
                ramp = min(.65 / cfg.speed, duration * .3)
                enter = min(1., max(0., elapsed / ramp))
                leave = min(1., max(0., (duration - elapsed) / ramp))
                progress = min(1 - (1 - enter) ** 3, leave)

                canvas = QImage(w, h, QImage.Format.Format_RGBA8888)
                canvas.fill(Qt.GlobalColor.transparent)
                p = QPainter(canvas)
                p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
                p.setOpacity(progress)
                card_h = inner_h
                if cfg.animation in ("Pop Up", "Social Popup", "3D Rotation"):
                    p.translate(0, (1 - progress) * card_h)
                elif cfg.animation == "Slide In/Out":
                    p.translate(-(1 - progress) * w, 0)
                elif cfg.animation == "Floating":
                    p.translate(0, math.sin(elapsed * 2 * cfg.speed) * pad * .6)
                if cfg.animation == "3D Rotation":
                    p.translate(w / 2, h / 2)
                    p.scale(max(.08, abs(math.cos(elapsed * cfg.speed * 1.5))), 1.)
                    p.translate(-w / 2, -h / 2)
                p.drawImage(QRectF(0, pad, w, inner_h), _rgba_to_qimage(arr))
                p.end()

                encoder.stdin.write(canvas.constBits().asstring(canvas.sizeInBytes()))
                if progress_cb and frame_idx % (fps * 2) == 0:
                    progress_cb(f"Rendering video banner: {round(frame_idx / total_frames * 100)}%")
            decoder.stdout.close()
            encoder.stdin.close()
            decoder.wait(timeout=30)
            if encoder.wait(timeout=180):
                enc_err.seek(0)
                raise RuntimeError(enc_err.read().decode("utf-8", "replace"))
        except BaseException:
            decoder.kill(); decoder.wait()
            encoder.kill(); encoder.wait()
            raise
    return destination
