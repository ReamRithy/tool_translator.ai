"""Shared layout, Qt rendering, and FFmpeg overlay math for Text Motion and Product Promo."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextOption,
)

MOTION_DIRECTIONS = ("up", "down", "left", "right")
PROMO_POSITIONS = ("Top right", "Top left", "Bottom right", "Bottom left")
CAPTION_FONT = "Leelawadee UI"


def parse_timecode_seconds(text: str, default: float = 0.0) -> float:
    raw = (text or "").strip()
    if not raw:
        return default
    parts = raw.split(":")
    try:
        if len(parts) == 1:
            value = float(parts[0])
        elif len(parts) == 2:
            value = int(parts[0]) * 60 + float(parts[1])
        elif len(parts) == 3:
            value = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        else:
            return default
        return max(0.0, value) if math.isfinite(value) else default
    except ValueError:
        return default


def format_timecode_hms(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 3600:02d}:{(total // 60) % 60:02d}:{total % 60:02d}"


@dataclass(frozen=True)
class TextMotionConfig:
    enabled: bool = False
    text: str = ""
    direction: str = "right"
    speed: int = 120
    start: float = 0.0
    end: float = 10.0
    y_ratio: float = 0.48
    opacity_pct: int = 100

    def validated(self) -> "TextMotionConfig":
        direction = self.direction if self.direction in MOTION_DIRECTIONS else "right"
        speed = max(20, min(400, int(round(self.speed))))
        start = max(0.0, float(self.start))
        end = max(start + 0.5, float(self.end))
        y_ratio = max(0.1, min(0.88, float(self.y_ratio)))
        opacity_pct = max(0, min(100, int(round(self.opacity_pct))))
        return TextMotionConfig(
            enabled=bool(self.enabled),
            text=(self.text or "").strip(),
            direction=direction,
            speed=speed,
            start=start,
            end=end,
            y_ratio=y_ratio,
            opacity_pct=opacity_pct,
        )

    def to_dict(self) -> dict:
        cfg = self.validated()
        return {
            "enabled": cfg.enabled,
            "text": cfg.text,
            "direction": cfg.direction,
            "speed": cfg.speed,
            "start": cfg.start,
            "end": cfg.end,
            "y_ratio": cfg.y_ratio,
            "opacity_pct": cfg.opacity_pct,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "TextMotionConfig":
        if not data:
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            text=str(data.get("text", "")),
            direction=str(data.get("direction", "right")),
            speed=int(data.get("speed", 120)),
            start=float(data.get("start", 0.0)),
            end=float(data.get("end", 10.0)),
            y_ratio=float(data.get("y_ratio", 0.48)),
            opacity_pct=int(data.get("opacity_pct", 100)),
        ).validated()

    def position_at(self, t: float, frame_w: float, frame_h: float, item_w: float, item_h: float) -> tuple[float, float]:
        elapsed = max(0.0, float(t) - self.start)
        if self.direction in ("left", "right"):
            span = max(1.0, frame_w + item_w)
            travel = (elapsed * self.speed) % span
            x = (-item_w + travel) if self.direction == "right" else (frame_w - travel)
            y = max(8.0, min(frame_h - item_h - 8.0, frame_h * self.y_ratio - item_h / 2.0))
            return x, y
        span = max(1.0, frame_h + item_h)
        travel = (elapsed * self.speed) % span
        y = (-item_h + travel) if self.direction == "down" else (frame_h - travel)
        x = max(8.0, (frame_w - item_w) / 2.0)
        return x, y

    def ffmpeg_xy_expr(self, frame_w: int, frame_h: int, item_w: int, item_h: int) -> tuple[str, str]:
        if self.direction in ("left", "right"):
            span = max(1, frame_w + item_w)
            dist = f"mod(max(0\\,t-{self.start:.3f})*{self.speed}\\,{span})"
            x_expr = f"-{item_w}+{dist}" if self.direction == "right" else f"{frame_w}-{dist}"
            y_val = max(8, min(frame_h - item_h - 8, round(frame_h * self.y_ratio - item_h / 2.0)))
            return x_expr, str(y_val)
        span = max(1, frame_h + item_h)
        dist = f"mod(max(0\\,t-{self.start:.3f})*{self.speed}\\,{span})"
        y_expr = f"-{item_h}+{dist}" if self.direction == "down" else f"{frame_h}-{dist}"
        x_val = max(8, round((frame_w - item_w) / 2.0))
        return str(x_val), y_expr


@dataclass(frozen=True)
class ProductPromoConfig:
    enabled: bool = False
    image_path: str = ""
    title: str = ""
    position: str = "Top right"
    width_pct: int = 18
    opacity_pct: int = 90
    start: float = 0.0
    end: float = 10.0

    def validated(self) -> "ProductPromoConfig":
        position = self.position if self.position in PROMO_POSITIONS else "Top right"
        width_pct = max(8, min(40, int(round(self.width_pct))))
        opacity_pct = max(10, min(100, int(round(self.opacity_pct))))
        start = max(0.0, float(self.start))
        end = max(start + 0.5, float(self.end))
        image_path = (self.image_path or "").strip()
        return ProductPromoConfig(
            enabled=bool(self.enabled),
            image_path=image_path,
            title=(self.title or "").strip(),
            position=position,
            width_pct=width_pct,
            opacity_pct=opacity_pct,
            start=start,
            end=end,
        )

    def to_dict(self) -> dict:
        cfg = self.validated()
        return {
            "enabled": cfg.enabled,
            "image_path": cfg.image_path,
            "title": cfg.title,
            "position": cfg.position,
            "width_pct": cfg.width_pct,
            "opacity_pct": cfg.opacity_pct,
            "start": cfg.start,
            "end": cfg.end,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "ProductPromoConfig":
        if not data:
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            image_path=str(data.get("image_path", "")),
            title=str(data.get("title", "")),
            position=str(data.get("position", "Top right")),
            width_pct=int(data.get("width_pct", 18)),
            opacity_pct=int(data.get("opacity_pct", 90)),
            start=float(data.get("start", 0.0)),
            end=float(data.get("end", 10.0)),
        ).validated()

    def corner_xy(self, frame_w: int, frame_h: int, card_w: int, card_h: int) -> tuple[int, int]:
        margin = max(10, round(min(frame_w, frame_h) * 0.025))
        left = "left" in self.position.lower()
        bottom = "bottom" in self.position.lower()
        x = margin if left else max(margin, frame_w - card_w - margin)
        y = max(margin, frame_h - card_h - margin) if bottom else margin
        return round(x), round(y)


def _shaped_khmer_doc(text: str, pixel_size: int, max_width: int, color: QColor, outline: bool = True) -> QTextDocument:
    font = QFont(CAPTION_FONT)
    font.setPixelSize(pixel_size)
    font.setBold(True)
    doc = QTextDocument()
    doc.setDefaultFont(font)
    doc.setDocumentMargin(2)
    option = QTextOption(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    option.setWrapMode(QTextOption.WrapMode.NoWrap if max_width <= 0 else QTextOption.WrapMode.WordWrap)
    doc.setDefaultTextOption(option)
    doc.setPlainText(text)
    if max_width > 0:
        doc.setTextWidth(max_width)
    cursor = QTextCursor(doc)
    cursor.select(QTextCursor.SelectionType.Document)
    fmt = QTextCharFormat()
    fmt.setForeground(color)
    if outline:
        pen = QPen(QColor(15, 10, 30, 200), max(1.0, pixel_size * 0.08))
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        fmt.setTextOutline(pen)
    cursor.mergeCharFormat(fmt)
    return doc


def render_motion_text_image(config: TextMotionConfig, frame_w: int, frame_h: int) -> QImage:
    """Render moving text on a transparent background for preview and export."""
    cfg = config.validated()
    text = cfg.text or "សូមស្វាគមន៍"
    pixel_size = max(14, min(52, round(frame_h * 0.068)))
    pad_x = max(14, round(pixel_size * 0.85))
    pad_y = max(8, round(pixel_size * 0.38))

    doc = _shaped_khmer_doc(text, pixel_size, 0, QColor("#ffffff"), outline=False)
    text_w = max(24, math.ceil(doc.idealWidth()))
    text_h = max(pixel_size + 4, math.ceil(doc.size().height()))
    width = min(max(80, frame_w - 24), text_w + pad_x * 2)
    height = text_h + pad_y * 2

    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(cfg.opacity_pct / 100.0)

    painter.translate(pad_x, pad_y)
    doc.drawContents(painter)
    painter.end()
    return image


def render_product_promo_image(config: ProductPromoConfig, frame_w: int) -> QImage:
    """Render uploaded Logo image (transparent background, no box or text) at width_pct% of frame_w."""
    cfg = config.validated()
    if not cfg.image_path or not os.path.isfile(cfg.image_path):
        return QImage()
    loaded = QImage(cfg.image_path)
    if loaded.isNull():
        return QImage()

    logo_w = max(24, round(frame_w * cfg.width_pct / 100.0))
    scaled = loaded.scaledToWidth(logo_w, Qt.TransformationMode.SmoothTransformation)
    if scaled.isNull():
        return QImage()

    image = QImage(scaled.width(), scaled.height(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setOpacity(cfg.opacity_pct / 100.0)
    painter.drawImage(0, 0, scaled)
    painter.end()
    return image
