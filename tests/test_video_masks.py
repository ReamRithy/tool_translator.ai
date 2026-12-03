"""Exercise masks against real encoded frames, audio and subtitle streams."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QDialog
from PyQt6.QtCore import QEventLoop, QTimer

from modules.video_masks import VideoMask, validated_masks
from modules.video_processor import VideoProcessor, VideoProcessorError, _run
from ui.video_mask_dialog import VideoMaskDialog


class VideoMaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.processor = VideoProcessor()
        self.source = str(self.root / "original.mp4")
        _run([self.processor.ffmpeg, "-nostdin", "-y", "-f", "lavfi", "-i",
              "testsrc2=s=320x180:r=10", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
              "-t", "1", "-c:v", "libx264", "-crf", "12", "-c:a", "aac", self.source])
        self.dub = str(self.root / "dub.wav")
        _run([self.processor.ffmpeg, "-nostdin", "-y", "-f", "lavfi", "-i",
              "sine=frequency=880:sample_rate=48000", "-t", "1", self.dub])

    def tearDown(self):
        self.temp.cleanup()

    def frame(self, video):
        proc = _run([self.processor.ffmpeg, "-v", "error", "-i", str(video), "-frames:v", "1",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
        return np.frombuffer(proc.stdout, np.uint8).reshape(180, 320, 3).astype(float)

    def test_multiple_masks_only_affect_selected_regions_and_keep_audio(self):
        output = str(self.root / "masked.mp4")
        masks = [VideoMask(.1, .1, .3, .3, "blur", 30), VideoMask(.65, .7, .3, .25, "solid")]
        self.processor.export_masked_video(self.source, output, masks)
        original, edited = self.frame(self.source), self.frame(output)
        # Texture is strongly reduced inside the blurred region.
        self.assertLess(edited[24:65, 38:122].var(), original[24:65, 38:122].var() * .65)
        self.assertLess(edited[132:166, 215:298].mean(), 3)
        self.assertLess(np.abs(original[80:115, 140:190] - edited[80:115, 140:190]).mean(), 7)
        audio = _run([self.processor.ffmpeg, "-v", "error", "-i", output,
                      "-map", "0:a:0", "-f", "null", "-"])
        self.assertEqual(audio.returncode, 0)
        self.assertAlmostEqual(self.processor.get_duration(output), 1, delta=.1)

    def test_masks_work_without_source_audio_and_at_frame_edges(self):
        silent = str(self.root / "silent.mp4")
        _run([self.processor.ffmpeg, "-y", "-i", self.source, "-an", "-c:v", "copy", silent])
        output = str(self.root / "silent_masked.mp4")
        self.processor.export_masked_video(silent, output, [VideoMask(0, .7, 1, .3)])
        self.assertEqual(self.frame(output).shape, (180, 320, 3))
        # Very small and full-frame blur rectangles must also be encodable.
        for mask in (VideoMask(.999, .999, .001, .001), VideoMask(0, 0, 1, 1)):
            self.assertFalse(QImage.fromData(self.processor.preview_mask_frame(silent, 0, [mask])).isNull())

    def test_masks_with_ai_background_soft_and_burned_subtitles(self):
        regular_srt = self.root / "captions.srt"
        regular_srt.write_text("1\n00:00:00,000 --> 00:00:00,900\nNEW CAPTION\n", encoding="utf-8")
        for burn in (False, True):
            output = str(self.root / f"dubbed_{burn}.mp4")
            with patch("modules.background_audio.separate_background", return_value=self.dub):
                self.processor.merge_audio_into_video(
                    self.source, self.dub, output, srt_path=str(regular_srt), burn_subtitles=burn,
                    video_masks=[VideoMask(0, .5, 1, .5, "solid")], preserve_background=True,
                )
            pixels = self.frame(output)
            self.assertLess(pixels[95:105, 10:30].mean(), 3)
            if burn:
                self.assertGreater(pixels[110:165].max(), 180)  # new caption drawn above cover
            else:
                extracted = str(self.root / "attached.srt")
                _run([self.processor.ffmpeg, "-y", "-i", output, "-map", "0:s:0", extracted])
                self.assertIn("NEW CAPTION", Path(extracted).read_text(encoding="utf-8"))

    def test_frame_preview_uses_export_mask_locations(self):
        mask = VideoMask(.65, .7, .3, .25, "solid")
        preview = QImage.fromData(self.processor.preview_mask_frame(self.source, .3, [mask]))
        self.assertFalse(preview.isNull())
        center = preview.pixelColor(round(preview.width() * .8), round(preview.height() * .8))
        self.assertLess(max(center.red(), center.green(), center.blue()), 3)

    def test_rotated_portrait_video_uses_displayed_coordinates(self):
        rotated = str(self.root / "rotated.mp4")
        _run([self.processor.ffmpeg, "-y", "-display_rotation", "90", "-i", self.source,
              "-c", "copy", rotated])
        mask = VideoMask(0, .7, 1, .3, "solid")
        preview = QImage.fromData(self.processor.preview_mask_frame(rotated, 0, [mask]))
        self.assertGreater(preview.height(), preview.width())
        output = str(self.root / "portrait_masked.mp4")
        self.processor.export_masked_video(rotated, output, [mask])
        encoded = QImage.fromData(self.processor.preview_mask_frame(output))
        self.assertGreater(encoded.height(), encoded.width())
        black = encoded.pixelColor(encoded.width() // 2, round(encoded.height() * .85))
        self.assertLess(max(black.red(), black.green(), black.blue()), 3)

    def test_failure_preserves_existing_export_and_source(self):
        output = self.root / "old.mp4"
        output.write_bytes(b"previous video")
        with patch("modules.video_processor._run", side_effect=VideoProcessorError("encode failed")):
            with self.assertRaisesRegex(VideoProcessorError, "encode failed"):
                self.processor.export_masked_video(self.source, str(output), [VideoMask()])
        self.assertEqual(output.read_bytes(), b"previous video")
        with self.assertRaisesRegex(VideoProcessorError, "different"):
            self.processor.export_masked_video(self.source, self.source, [VideoMask()])
        self.assertEqual(list(self.root.glob("video_masks_*")), [])

    def test_invalid_masks_fail_before_encoding(self):
        for kwargs in ({"x": float("nan")}, {"width": 0}, {"x": .9, "width": .5},
                       {"mode": "invalid"}, {"strength": 0}):
            with self.assertRaises(ValueError):
                VideoMask(**kwargs)
        with self.assertRaises(ValueError):
            validated_masks([VideoMask()] * 13)

    def wait_until(self, predicate):
        loop = QEventLoop()
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        timer.start()
        QTimer.singleShot(8000, loop.quit)
        loop.exec()
        timer.stop()
        self.assertTrue(predicate())

    def test_editor_keeps_cancelled_changes_local_and_closes_worker_safely(self):
        original_masks = [VideoMask()]
        dialog = VideoMaskDialog(self.processor, self.source, original_masks)
        dialog._add_logo()
        dialog.timer.stop()
        dialog._render()
        self.assertIsNotNone(dialog._worker)
        dialog.done(QDialog.DialogCode.Rejected)
        self.wait_until(lambda: dialog._worker is None)
        self.assertEqual(original_masks, [VideoMask()])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        dialog.deleteLater()

    def test_editor_frame_and_coordinate_clamping(self):
        dialog = VideoMaskDialog(self.processor, self.source, [VideoMask()])
        dialog.timer.stop()
        dialog._render()
        self.wait_until(lambda: dialog._worker is None)
        self.assertFalse(dialog.canvas.image.isNull())
        dialog.coords[0].setValue(99)
        self.assertLessEqual(dialog.masks[0].x + dialog.masks[0].width, 1)
        dialog.mode.setCurrentIndex(1)
        self.assertFalse(dialog.strength.isEnabled())
        dialog.timer.stop()
        dialog.reject()
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
