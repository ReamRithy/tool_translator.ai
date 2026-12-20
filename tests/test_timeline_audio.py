"""Verify non-destructive edits and the actual samples exported by FFmpeg."""

from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np

from modules.timeline_audio import SoundClip, TimelineAudioError, save_timeline, load_timeline, render_sound_mix
from modules.video_processor import VideoProcessor, _run


class TimelineAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.processor = VideoProcessor()
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.tone = cls.root / "sound effect.wav"
        t = np.arange(48000) / 48000
        pcm = (.12 * np.sin(2 * math.pi * 440 * t) * 32767).astype('<i2')
        with wave.open(str(cls.tone), "wb") as audio:
            audio.setparams((1, 2, 48000, 0, "NONE", ""))
            audio.writeframes(pcm.tobytes())
        cls.video = cls.root / "silent.mp4"
        _run([cls.processor.ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=navy:s=160x90:r=10",
              "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.video)])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def samples(self, path):
        with wave.open(str(path), "rb") as audio:
            samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype='<i2') / 32768
            return samples.reshape(-1, audio.getnchannels()).mean(axis=1)

    def rms(self, samples, start, end):
        data = samples[round(start * 48000):round(end * 48000)]
        return float(np.sqrt(np.mean(data ** 2)))

    def test_split_preserves_source_time_speed_volume_and_fades(self):
        clip = SoundClip(str(self.tone), 1, start=2, source_in=.1, source_out=.9,
                         speed=2, volume=.4, fade_in=.1, fade_out=.1)
        left, right = clip.split(2.2)
        self.assertAlmostEqual(left.source_out, .5)
        self.assertAlmostEqual(right.source_in, .5)
        self.assertAlmostEqual(left.end, right.start)
        self.assertAlmostEqual(left.duration + right.duration, clip.duration)
        self.assertEqual(left.volume, right.volume)
        self.assertNotEqual(left.id, right.id)
        self.assertEqual((left.fade_out, right.fade_in), (0, 0))
        self.assertEqual(clip.source_out, .9)

    def test_invalid_values_never_reach_ffmpeg(self):
        for changes in ({"source_in": -.1}, {"source_out": 2}, {"speed": 0}, {"start": float('nan')},
                        {"volume": 2}, {"fade_out": 2}, {"track": 16}):
            with self.subTest(changes=changes), self.assertRaises(TimelineAudioError):
                SoundClip(str(self.tone), 1, **changes)

    def test_save_reload_retains_every_clip_property_and_relative_media(self):
        clip = SoundClip(str(self.tone), 1, start=4.5, source_in=.1, source_out=.8, volume=.35,
                         speed=.75, fade_in=.05, fade_out=.1, track=3, muted=True)
        project = self.root / "project" / "sounds.json"
        save_timeline(project, [clip])
        self.assertIn("..", project.read_text())
        self.assertEqual(load_timeline(project), [clip])

    def test_mix_obeys_absolute_start_trim_speed_and_fades(self):
        output = self.root / "trimmed.wav"
        clip = SoundClip(str(self.tone), 1, start=.6, source_in=.2, source_out=.8, speed=2,
                         volume=.5, fade_in=.08, fade_out=.08)
        render_sound_mix(self.processor.ffmpeg, [clip], 2, output)
        data = self.samples(output)
        self.assertAlmostEqual(len(data) / 48000, 2, places=3)
        self.assertLess(self.rms(data, .1, .5), .0001)
        self.assertGreater(self.rms(data, .71, .79), .025)
        self.assertLess(self.rms(data, 1, 1.2), .0001)
        self.assertLess(self.rms(data, .6, .62), self.rms(data, .71, .79) * .5)
        self.assertLess(self.rms(data, .88, .9), self.rms(data, .71, .79) * .5)

    def test_overlapping_tracks_add_at_user_volume_and_muted_clips_stay_silent(self):
        clip = SoundClip(str(self.tone), 1, start=.2, volume=.25)
        solo = self.root / "solo.wav"
        layered = self.root / "layered.wav"
        render_sound_mix(self.processor.ffmpeg, [clip], 1.5, solo)
        render_sound_mix(self.processor.ffmpeg, [clip, replace(clip, id="second", track=1),
                                                replace(clip, id="muted", track=2, muted=True)], 1.5, layered)
        a = self.rms(self.samples(solo), .3, .8)
        b = self.rms(self.samples(layered), .3, .8)
        self.assertAlmostEqual(b / a, 2, delta=.02)

    def test_silent_video_exports_sound_effects_and_holds_final_frame(self):
        clip = SoundClip(str(self.tone), 1, start=1.5, volume=.5)
        output = self.root / "sound-video.mp4"
        self.processor.export_timeline_video(str(self.video), str(output), [clip])
        self.assertAlmostEqual(self.processor.get_duration(str(output)), 2.5, delta=.12)
        decoded = self.root / "export-audio.wav"
        _run([self.processor.ffmpeg, "-y", "-i", str(output), "-vn", "-ar", "48000", "-c:a", "pcm_s16le", str(decoded)])
        data = self.samples(decoded)
        self.assertLess(self.rms(data, .2, .8), .001)
        self.assertGreater(self.rms(data, 1.7, 2.2), .025)

    def test_dubbed_export_includes_effect_and_preserves_base_audio(self):
        clip = SoundClip(str(self.tone), 1, start=.5, source_out=.5, volume=.5)
        output = self.root / "dub-sound.mp4"
        self.processor.merge_audio_into_video(str(self.video), str(self.tone), str(output),
                                              normalize_audio=False, sound_effects=[clip])
        decoded = self.root / "dub-sound.wav"
        _run([self.processor.ffmpeg, "-y", "-i", str(output), "-vn", "-ar", "48000", "-c:a", "pcm_s16le", str(decoded)])
        data = self.samples(decoded)
        self.assertGreater(self.rms(data, .1, .4), .05)
        self.assertGreater(self.rms(data, .6, .9), self.rms(data, .1, .4) * 1.3)

    def test_voice_normalization_does_not_boost_quiet_sound_effects(self):
        silence = self.root / "silence.wav"
        with wave.open(str(silence), "wb") as audio:
            audio.setparams((1, 2, 48000, 0, "NONE", ""))
            audio.writeframes(bytes(48000 * 2))
        clip = SoundClip(str(self.tone), 1, start=.2, source_out=.6, volume=.2)
        levels = []
        for normalize in (False, True):
            output = self.root / f"quiet-effects-{normalize}.mp4"
            self.processor.merge_audio_into_video(str(self.video), str(silence), str(output),
                                                  normalize_audio=normalize, sound_effects=[clip])
            decoded = output.with_suffix('.wav')
            _run([self.processor.ffmpeg, "-y", "-i", str(output), "-vn", "-ar", "48000",
                  "-c:a", "pcm_s16le", str(decoded)])
            levels.append(self.rms(self.samples(decoded), .3, .7))
        self.assertGreater(levels[0], .005)
        self.assertAlmostEqual(levels[1] / levels[0], 1, delta=.03)

    def test_export_timeline_video_preserves_original_audio(self):
        from modules.timeline_audio import media_has_audio

        voiced_video = self.root / "voiced.mp4"
        _run([self.processor.ffmpeg, "-y", "-i", str(self.video), "-i", str(self.tone),
              "-c:v", "copy", "-c:a", "aac", "-shortest", str(voiced_video)])
        self.assertFalse(media_has_audio(self.processor.ffmpeg, str(self.video)))
        self.assertTrue(media_has_audio(self.processor.ffmpeg, str(voiced_video)))

        output = self.root / "voiced-export.mp4"
        self.processor.export_timeline_video(str(voiced_video), str(output))
        decoded = self.root / "voiced-export.wav"
        _run([self.processor.ffmpeg, "-y", "-i", str(output), "-vn", "-ar", "48000",
              "-c:a", "pcm_s16le", str(decoded)])
        self.assertGreater(self.rms(self.samples(decoded), .1, .8), .05)


if __name__ == "__main__":
    unittest.main()
