"""Export both overlays without captions, and verify their visible time window."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

from modules.overlay_effects import (
    ProductPromoConfig, TextMotionConfig,
    render_motion_text_image, render_product_promo_image,
)
from modules.video_processor import VideoProcessor, _run


def _write_test_logo(path: Path) -> str:
    logo = QImage(120, 60, QImage.Format.Format_ARGB32_Premultiplied)
    logo.fill(Qt.GlobalColor.transparent)
    painter = QPainter(logo)
    painter.fillRect(20, 10, 80, 40, QColor("#ff5500"))
    painter.end()
    logo.save(str(path), "PNG")
    return str(path)


class OverlayExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_logo_overlay_renders_pure_image_without_card_or_text(self):
        self.assertTrue(render_product_promo_image(ProductPromoConfig(enabled=True, title="Coffee"), 1280).isNull())
        with tempfile.TemporaryDirectory() as temporary:
            logo_path = _write_test_logo(Path(temporary) / "logo.png")
            rendered = render_product_promo_image(
                ProductPromoConfig(enabled=True, image_path=logo_path, width_pct=20, opacity_pct=80),
                1000,
            )
            self.assertFalse(rendered.isNull())
            self.assertEqual((rendered.width(), rendered.height()), (200, 100))
            # Transparent corner around the logo must remain transparent (no dark card or border).
            self.assertEqual(rendered.pixelColor(0, 0).alpha(), 0)
            center = rendered.pixelColor(100, 50)
            self.assertGreater(center.red(), 150)
            self.assertAlmostEqual(center.alpha(), round(255 * 0.8), delta=2)

    def test_motion_opacity_changes_text_alpha_and_keeps_background_transparent(self):
        self.assertEqual(TextMotionConfig.from_dict({"text": "Rithy"}).opacity_pct, 100)
        for opacity in (0, 40, 100):
            config = TextMotionConfig(text="Rithy", opacity_pct=opacity)
            self.assertEqual(TextMotionConfig.from_dict(config.to_dict()), config)
            image = render_motion_text_image(config, 1024, 576)
            alpha = max(image.pixelColor(x, y).alpha()
                        for y in range(image.height()) for x in range(image.width()))
            self.assertAlmostEqual(alpha, round(255 * opacity / 100), delta=1)
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0)

    def test_both_overlays_export_without_subtitles_and_disappear_after_end(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            logo_path = _write_test_logo(root / "logo.png")
            processor = VideoProcessor()
            video, audio, output = (str(root / name) for name in ("source.mp4", "voice.wav", "output.mp4"))
            _run([processor.ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=10",
                  "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", video])
            _run([processor.ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                  "-t", "2", audio])
            processor.merge_audio_into_video(
                video, audio, output, burn_subtitles=False,
                text_motion=TextMotionConfig(enabled=True, text="Welcome", start=0, end=1).to_dict(),
                product_promo=ProductPromoConfig(enabled=True, image_path=logo_path, start=0, end=1).to_dict(),
            )
            frames = []
            for name, seconds in (("during", 0.8), ("after", 1.6)):
                path = str(root / (name + ".png"))
                _run([processor.ffmpeg, "-y", "-ss", str(seconds), "-i", output,
                      "-frames:v", "1", path])
                frames.append(QImage(path))
            self.assertFalse(frames[0].isNull())
            self.assertEqual(frames[0].size(), frames[1].size())
            # Top-right promo and left-moving-text regions must change back
            # to the plain blue source after their configured end time.
            for x1, y1, x2, y2 in ((500, 5, 635, 100), (0, 130, 110, 220)):
                changed = sum(
                    abs(frames[0].pixelColor(x, y).red() - frames[1].pixelColor(x, y).red()) > 25
                    for x in range(x1, x2, 3) for y in range(y1, y2, 3)
                )
                self.assertGreater(changed, 20)

    def test_logo_stays_inside_letterboxed_video_frame_on_9_16_export(self):
        from modules.video_formats import video_content_rect

        # Landscape 16:9 inside portrait 9:16 fit mode
        self.assertEqual(video_content_rect((1920, 1080), (1080, 1920), "fit"), (0, 656, 1080, 608))
        # Portrait 9:16 inside landscape 16:9 fit mode
        self.assertEqual(video_content_rect((1080, 1920), (1920, 1080), "fit"), (656, 0, 608, 1080))
        # Fill mode uses the full output canvas
        self.assertEqual(video_content_rect((1920, 1080), (1080, 1920), "fill"), (0, 0, 1080, 1920))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            logo_path = _write_test_logo(root / "logo.png")
            processor = VideoProcessor()
            video, audio, output, frame_path = (
                str(root / name) for name in ("source.mp4", "voice.wav", "output.mp4", "frame.png")
            )
            _run([processor.ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=10",
                  "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", video])
            _run([processor.ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                  "-t", "1", audio])
            processor.merge_audio_into_video(
                video, audio, output, burn_subtitles=False,
                video_size=(360, 640), video_fit="fit",
                product_promo=ProductPromoConfig(
                    enabled=True, image_path=logo_path, position="Top right",
                    width_pct=20, opacity_pct=100, start=0, end=1,
                ).to_dict(),
            )
            _run([processor.ffmpeg, "-y", "-ss", "0.5", "-i", output, "-frames:v", "1", frame_path])
            frame = QImage(frame_path)
            self.assertEqual((frame.width(), frame.height()), (360, 640))

            # Top-right black letterbox bar must remain clean (no logo shifted upward).
            cx, cy, cw, ch = video_content_rect((640, 360), (360, 640), "fit")
            self.assertGreater(cy, 150)
            bar_logo_pixels = sum(
                frame.pixelColor(x, y).red() > 150
                for x in range(260, 358, 2) for y in range(2, cy - 4, 2)
            )
            self.assertEqual(bar_logo_pixels, 0)

            # Top-right corner of the actual video content rectangle must contain the logo.
            video_logo_pixels = sum(
                frame.pixelColor(x, y).red() > 150
                for x in range(cx + cw - 100, cx + cw, 2) for y in range(cy, cy + 80, 2)
            )
            self.assertGreater(video_logo_pixels, 50)

            # Verify margin scales proportionally between preview and export sizes.
            promo = ProductPromoConfig(position="Top right")
            px_small, py_small = promo.corner_xy(300, 169, 54, 27)
            px_large, py_large = promo.corner_xy(1080, 608, 194, 97)
            self.assertAlmostEqual(py_small / 169, py_large / 608, delta=0.005)
            self.assertAlmostEqual(px_small / 300, px_large / 1080, delta=0.005)


if __name__ == "__main__":
    unittest.main()
