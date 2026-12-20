"""Motion advertising cards shared by the live preview and video exporter."""
from dataclasses import asdict, dataclass, fields, replace
from functools import lru_cache
import math
import os
import subprocess
import tempfile

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QLinearGradient, QPainterPath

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

    def validated(self):
        start = max(0., float(self.start))
        end = max(start + .5, float(self.end))
        repeat = max(0., float(self.repeat_seconds))
        return replace(self, template=self.template if self.template in TEMPLATES else TEMPLATES[0],
                       animation=self.animation if self.animation in ANIMATIONS else ANIMATIONS[0],
                       position=self.position if self.position in POSITIONS else POSITIONS[0],
                       image_paths=tuple(str(p) for p in self.image_paths if p),
                       width_pct=max(25, min(100, int(self.width_pct))),
                       speed=max(.25, min(3., float(self.speed))), start=start,
                       end=end, repeat_seconds=max(end - start, repeat) if repeat else 0., copies=tuple(self.copies),
                       x_ratio=None if self.x_ratio is None else max(0., min(1., float(self.x_ratio))),
                       y_ratio=None if self.y_ratio is None else max(0., min(1., float(self.y_ratio))))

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
    if cfg.banner_image_path:
        uploaded = load_image(cfg.banner_image_path)
        if not uploaded.isNull():
            card_h = max(1, round(card_w * uploaded.height() / uploaded.width()))
    pad = max(4, round(card_w * .035))
    if cfg.banner_image_path and card_h + pad * 2 > height * .95:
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
    if cfg.banner_image_path:
        uploaded = load_image(cfg.banner_image_path)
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
