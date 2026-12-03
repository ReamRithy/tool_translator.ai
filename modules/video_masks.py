"""Resolution-independent masks shared by frame preview and final encoding."""

from dataclasses import dataclass, asdict
import math


@dataclass(frozen=True)
class VideoMask:
    x: float = 0.05
    y: float = 0.78
    width: float = 0.9
    height: float = 0.17
    mode: str = "blur"
    strength: int = 20

    def __post_init__(self):
        values = (self.x, self.y, self.width, self.height)
        if any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
            raise ValueError("Mask coordinates must be finite numbers.")
        if (self.x < 0 or self.y < 0 or self.width <= 0 or self.height <= 0
                or self.x + self.width > 1.000001 or self.y + self.height > 1.000001):
            raise ValueError("Mask must fit inside the video frame.")
        if self.mode not in ("blur", "solid"):
            raise ValueError("Mask mode must be blur or solid.")
        if not isinstance(self.strength, int) or not 1 <= self.strength <= 50:
            raise ValueError("Blur strength must be between 1 and 50.")

    def to_dict(self):
        return asdict(self)


def validated_masks(masks):
    result = tuple(m if isinstance(m, VideoMask) else VideoMask(**m) for m in (masks or ()))
    if len(result) > 12:
        raise ValueError("Use at most 12 masks per video.")
    return result


def mask_filter_graph(masks, tail_filters=()):
    """Return a complex filter graph ending at [masked]; captions go last.

    Work in 4:4:4 so odd-pixel crops and overlays retain the exact selected
    location; only the final frame is converted to encoder-compatible 4:2:0.
    Fractions refer to the displayed frame, after FFmpeg's automatic rotation.
    """
    masks = validated_masks(masks)
    graph = ["[0:v:0]format=yuv444p[mask0]"]
    for i, mask in enumerate(masks):
        source, target = f"mask{i}", f"mask{i + 1}"
        x, y, w, h = (f"{v:.8f}" for v in (mask.x, mask.y, mask.width, mask.height))
        if mask.mode == "solid":
            graph.append(f"[{source}]drawbox=x=iw*{x}:y=ih*{y}:"
                         f"w=iw*{w}:h=ih*{h}:color=black:t=fill[{target}]")
        else:
            graph.extend([
                f"[{source}]split[base{i}][crop{i}]",
                f"[crop{i}]crop=w='max(1,floor(iw*{w}))':h='max(1,floor(ih*{h}))':"
                f"x='floor(iw*{x})':y='floor(ih*{y})':exact=1,"
                # Bound the kernel to the crop. Gaussian blur in some FFmpeg
                # builds crashes on 1-pixel edge regions; boxblur supports them.
                f"boxblur=luma_radius='min({mask.strength},floor((min(w,h)-1)/2))':luma_power=3:"
                f"chroma_radius='min({mask.strength},floor((min(cw,ch)-1)/2))':chroma_power=3[blur{i}]",
                f"[base{i}][blur{i}]overlay=x='floor(main_w*{x})':"
                f"y='floor(main_h*{y})':format=yuv444[{target}]",
            ])
    graph.append(f"[mask{len(masks)}]" + ",".join([
        *tail_filters, "pad=ceil(iw/2)*2:ceil(ih/2)*2", "format=yuv420p",
    ]) + "[masked]")
    return ";".join(graph)
