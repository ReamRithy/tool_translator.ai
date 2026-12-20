"""Video canvas presets and shared FFmpeg sizing filters."""

from dataclasses import dataclass


@dataclass(frozen=True)
class VideoFormat:
    label: str
    width: int
    height: int
    usage: str

    @property
    def size(self):
        return self.width, self.height


VIDEO_FORMATS = (
    VideoFormat("16:9", 1920, 1080, "YouTube · Landscape"),
    VideoFormat("4:3", 1440, 1080, "Classic / TV"),
    VideoFormat("2.35:1", 1880, 800, "Cinema widescreen"),
    VideoFormat("2:1", 1920, 960, "Wide video"),
    VideoFormat("1.85:1", 1850, 1000, "Cinema"),
    VideoFormat("9:16", 1080, 1920, "TikTok · Reels · Shorts · Stories"),
    VideoFormat("3:4", 1080, 1440, "Portrait"),
    VideoFormat("5.8-inch", 900, 1950, "Phone screen · 9:19.5"),
    VideoFormat("1:1", 1080, 1080, "Instagram · Facebook square"),
    VideoFormat("4:5", 1080, 1350, "Instagram · Facebook feed"),
)


def validated_video_size(size):
    if size is None:
        return None
    if not isinstance(size, (tuple, list)) or len(size) != 2:
        raise ValueError("Video size must contain a width and height.")
    if any(type(value) is not int or not 16 <= value <= 4096 or value % 2 for value in size):
        raise ValueError("Width and height must be even numbers from 16 to 4096 pixels.")
    return tuple(size)


def video_size_filters(size=None, fit="fit"):
    size = validated_video_size(size)
    if fit not in ("fit", "fill"):
        raise ValueError("Video sizing must be fit or fill.")
    if size is None:
        return []
    width, height = size
    # Convert anamorphic pixels to square pixels before fitting the canvas.
    filters = ["scale=w='max(2,trunc(iw*sar/2)*2)':h=ih", "setsar=1"]
    mode = "decrease" if fit == "fit" else "increase"
    filters.append(f"scale={width}:{height}:force_original_aspect_ratio={mode}:force_divisible_by=2")
    if fit == "fit":
        filters.append(f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black")
    else:
        filters.append(f"crop={width}:{height}:(iw-ow)/2:(ih-oh)/2")
    return [*filters, "setsar=1", "format=yuv420p"]


def video_content_rect(source_size, output_size=None, fit="fit"):
    """Return (x, y, width, height) of the displayed video frame inside output_size.

    Matches video_size_filters(..., fit='fit') letterboxing/pillarboxing so
    overlays anchored to the video content stay on the exact same pixels in
    export as in PreviewStage (which uses VideoPreview.content_rect()).
    """
    if not output_size:
        sw, sh = source_size
        return 0, 0, int(sw), int(sh)
    ow, oh = int(output_size[0]), int(output_size[1])
    if fit == "fill" or not source_size:
        return 0, 0, ow, oh
    sw, sh = float(source_size[0]), float(source_size[1])
    if sw <= 0 or sh <= 0 or (round(sw) == ow and round(sh) == oh):
        return 0, 0, ow, oh
    scale = min(ow / sw, oh / sh)
    cw = max(2, min(ow, int(round(sw * scale / 2.0)) * 2))
    ch = max(2, min(oh, int(round(sh * scale / 2.0)) * 2))
    return (ow - cw) // 2, (oh - ch) // 2, cw, ch
