"""Real canvas encoding and menu behavior, including source display geometry."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from modules.video_formats import VIDEO_FORMATS, validated_video_size
from modules.video_masks import VideoMask
from modules.video_processor import VideoProcessor, _run
from ui.video_format_picker import VideoFormatPicker, CustomVideoSizeDialog


class VideoFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.processor = VideoProcessor()
        self.source = str(self.root / "source.mp4")
        _run([self.processor.ffmpeg, "-y", "-f", "lavfi", "-i", "color=red:s=320x180:r=4",
              "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "0.5",
              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", self.source])

    def tearDown(self):
        self.temp.cleanup()

    def frame(self, path):
        result = _run([self.processor.ffmpeg, "-v", "error", "-i", str(path), "-frames:v", "1",
                       "-c:v", "png", "-f", "image2pipe", "pipe:1"])
        image = QImage.fromData(result.stdout)
        self.assertFalse(image.isNull())
        return image

    def test_all_presets_encode_the_exact_canvas_and_keep_original_audio(self):
        for preset in VIDEO_FORMATS:
            with self.subTest(ratio=preset.label):
                output = str(self.root / "resized.mp4")
                self.processor.export_formatted_video(self.source, output, video_size=preset.size)
                image = self.frame(output)
                self.assertEqual((image.width(), image.height()), preset.size)
                _run([self.processor.ffmpeg, "-v", "error", "-i", output,
                      "-map", "0:a:0", "-f", "null", "-"])
                self.assertAlmostEqual(self.processor.get_duration(output), .5, delta=.1)

    def test_fit_pads_and_fill_crops_without_stretching(self):
        for mode in ("fit", "fill"):
            output = str(self.root / f"{mode}.mp4")
            self.processor.export_formatted_video(self.source, output, video_size=(180, 320), video_fit=mode)
            image = self.frame(output)
            self.assertEqual((image.width(), image.height()), (180, 320))
            self.assertGreater(image.pixelColor(90, 160).red(), 240)
            if mode == "fit":
                self.assertLess(image.pixelColor(90, 10).red(), 5)
            else:
                self.assertGreater(image.pixelColor(90, 10).red(), 240)

    def test_anamorphic_source_uses_display_aspect_and_rotated_source_keeps_target_orientation(self):
        anamorphic = str(self.root / "anamorphic.mp4")
        _run([self.processor.ffmpeg, "-y", "-i", self.source, "-vf", "setsar=2", anamorphic])
        output = str(self.root / "square.mp4")
        self.processor.export_formatted_video(anamorphic, output, video_size=(320, 320))
        image = self.frame(output)
        self.assertLess(image.pixelColor(160, 100).red(), 5)
        self.assertGreater(image.pixelColor(160, 160).red(), 240)
        rotated = str(self.root / "rotated.mp4")
        _run([self.processor.ffmpeg, "-y", "-display_rotation", "90", "-i", self.source, "-c", "copy", rotated])
        self.processor.export_formatted_video(rotated, output, video_size=(180, 320))
        image = self.frame(output)
        self.assertEqual((image.width(), image.height()), (180, 320))
        self.assertGreater(image.pixelColor(90, 10).red(), 240)

    def test_resize_with_masks_dub_background_and_subtitles(self):
        srt = self.root / "captions.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:00,450\nCAPTION\n", encoding="utf-8")
        audio = str(self.root / "dub.wav")
        _run([self.processor.ffmpeg, "-y", "-i", self.source, "-vn", audio])
        for burn in (False, True):
            output = str(self.root / f"dubbed_{burn}.mp4")
            with patch("modules.background_audio.separate_background", return_value=audio):
                self.processor.merge_audio_into_video(
                    self.source, audio, output, srt_path=str(srt), burn_subtitles=burn,
                    video_masks=[VideoMask(0, .5, 1, .5, "solid")],
                    video_size=(320, 320), preserve_background=True,
                )
            image = self.frame(output)
            self.assertEqual((image.width(), image.height()), (320, 320))
            self.assertLess(image.pixelColor(20, 200).red(), 5)
            _run([self.processor.ffmpeg, "-v", "error", "-i", output, "-map", "0:a:0", "-f", "null", "-"])
            if not burn:
                result = _run([self.processor.ffmpeg, "-v", "error", "-i", output,
                               "-map", "0:s:0", "-f", "srt", "pipe:1"])
                self.assertIn(b"CAPTION", result.stdout)

    def test_original_preserves_size_and_invalid_custom_preserves_existing_export(self):
        output = str(self.root / "original.mp4")
        self.processor.export_formatted_video(self.source, output)
        image = self.frame(output)
        self.assertEqual((image.width(), image.height()), (320, 180))
        Path(output).write_bytes(b"existing export")
        for size in ((0, 1080), (1081, 1920), (8192, 1080), (True, 200), "16:9"):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.processor.export_formatted_video(self.source, output, video_size=size)
        self.assertEqual(Path(output).read_bytes(), b"existing export")
        with self.assertRaises(ValueError):
            validated_video_size((float("nan"), 200))

    def test_exported_video_with_overlays_uses_yuv420p_for_media_player_compatibility(self):
        import json
        import wave
        dub = self.root / "dub.wav"
        with wave.open(str(dub), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(48000)
            wav.writeframes(b"\x01\x00" * 48000)
        srt = self.root / "subs.srt"
        srt.write_text("1\n00:00:00,100 --> 00:00:00,900\nសួស្តី\n", encoding="utf-8")
        logo = self.root / "logo.png"
        from PyQt6.QtGui import QColor, QImage
        img = QImage(40, 40, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor("#ffffff"))
        img.save(str(logo), "PNG")
        out = self.root / "exported.mp4"
        self.processor.merge_audio_into_video(
            self.source,
            str(dub),
            str(out),
            srt_path=str(srt),
            burn_subtitles=True,
            text_motion={"enabled": True, "text": "សូមស្វាគមន៍", "direction": "right", "speed": 120, "start": 0.0, "end": 1.0},
            product_promo={"enabled": True, "image_path": str(logo), "position": "Top right", "width_pct": 18, "opacity_pct": 90, "start": 0.0, "end": 1.0},
        )
        probe = _run([
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,profile,pix_fmt",
            "-of", "json", str(out),
        ])
        stream = json.loads(probe.stdout.decode())["streams"][0]
        self.assertEqual(stream["codec_name"], "h264")
        self.assertEqual(stream["pix_fmt"], "yuv420p")
        self.assertNotIn("4:4:4", stream.get("profile", ""))


class VideoFormatMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_only_one_selection_and_cancel_custom_keeps_previous_size(self):
        picker = VideoFormatPicker()
        vertical = next(a for a in picker.menu().actions() if a.data() == (1080, 1920))
        vertical.trigger()
        self.assertEqual(picker.video_size, (1080, 1920))
        with patch.object(CustomVideoSizeDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            picker.custom_action.trigger()
        self.assertEqual(picker.video_size, (1080, 1920))
        self.assertEqual([a for a in picker.menu().actions() if a.isChecked()], [vertical])
        picker.original_action.trigger()
        self.assertIsNone(picker.video_size)
        picker.deleteLater()

    def test_custom_size_applies_only_on_accept_and_even_dimensions_required(self):
        picker = VideoFormatPicker()
        with patch.object(CustomVideoSizeDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
                patch.object(CustomVideoSizeDialog, "video_size", new_callable=unittest.mock.PropertyMock,
                             return_value=(720, 1280)):
            picker.custom_action.trigger()
        self.assertEqual(picker.video_size, (720, 1280))
        with patch.object(CustomVideoSizeDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            picker.custom_action.trigger()
        self.assertTrue(picker.custom_action.isChecked())
        dialog = CustomVideoSizeDialog((720, 1280))
        dialog.width_spin.setValue(721)
        self.assertFalse(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        dialog.width_spin.setValue(720)
        self.assertTrue(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        dialog.deleteLater()
        picker.deleteLater()
