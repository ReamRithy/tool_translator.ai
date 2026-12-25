"""Real PCM/FFmpeg regressions: no missing endings, overlap or forced slowdown."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

from modules.audio_continuity import trim_outer_silence
from modules.video_processor import VideoProcessor, VideoProcessorError, _run


RATE = 48000


def tone(seconds, frequency=220, amplitude=0.25):
    return amplitude * np.sin(2 * np.pi * frequency * np.arange(round(seconds * RATE)) / RATE)


def write_audio(path, signal):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(RATE)
        audio.writeframes(np.rint(signal * 32767).astype("<i2").tobytes())


def read_audio(path):
    with wave.open(str(path), "rb") as audio:
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
        return samples.reshape(-1, audio.getnchannels())[:, 0].astype(float) / 32768


def peak_frequency(samples):
    return np.fft.rfftfreq(len(samples), 1 / RATE)[np.argmax(np.abs(np.fft.rfft(samples)))]


class AudioContinuityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.processor = VideoProcessor()

    def tearDown(self):
        self.temp.cleanup()

    def clip(self, name, samples):
        path = self.root / (name + ".wav")
        write_audio(path, samples)
        return str(path)

    def test_long_phrase_keeps_ending_and_next_voice_waits_without_overlap(self):
        first = self.clip("first", np.concatenate([tone(2.5), tone(0.5, 880)]))
        second = self.clip("second", tone(0.5, 440))
        out = self.root / "dubbed.wav"
        self.processor.build_dubbed_track([(0, first), (0.6, second)], 1.5, str(out))
        samples = read_audio(out)
        self.assertGreater(len(samples) / RATE, 3.0)
        self.assertAlmostEqual(peak_frequency(samples[round(2.35 * RATE):round(2.55 * RATE)]), 880, delta=8)
        self.assertAlmostEqual(peak_frequency(samples[-round(0.25 * RATE):-round(0.05 * RATE)]), 440, delta=8)
        self.assertEqual(list(self.root.glob("dub_track_*")), [])

    def test_short_clip_keeps_normal_speed_and_real_scene_gaps(self):
        first = self.clip("first", tone(0.5))
        second = self.clip("second", tone(0.3, 440))
        out = self.root / "dubbed.wav"
        self.processor.build_dubbed_track([(0, first), (2, second)], 3, str(out))
        samples = read_audio(out)
        self.assertEqual(len(samples), 3 * RATE)
        self.assertLess(np.max(np.abs(samples[round(0.52 * RATE):round(1.98 * RATE)])), 0.001)
        self.assertGreater(np.max(np.abs(samples[round(2.05 * RATE):round(2.2 * RATE)])), 0.1)

    def test_outer_silence_trim_preserves_internal_pause_and_quiet_final_syllable(self):
        signal = np.concatenate([np.zeros(RATE // 2), tone(0.5), np.zeros(RATE // 4),
                                 tone(0.35, 880, 0.002), np.zeros(RATE // 2)])
        source = self.clip("quiet_ending", signal)
        output = self.root / "trimmed.wav"
        duration = trim_outer_silence(source, output)
        samples = read_audio(output)
        self.assertAlmostEqual(duration, 1.22, delta=0.01)
        self.assertLess(np.max(np.abs(samples[round(0.59 * RATE):round(0.79 * RATE)])), 0.0001)
        self.assertAlmostEqual(peak_frequency(samples[round(0.88 * RATE):round(1.08 * RATE)]), 880, delta=8)
        self.assertGreater(np.max(np.abs(samples[round(0.88 * RATE):round(1.08 * RATE)])), 0.001)

    def test_bad_clip_does_not_publish_partial_track_or_destroy_previous_output(self):
        first = self.clip("first", tone(0.5))
        out = self.root / "previous.wav"
        out.write_bytes(b"previous complete track")
        with self.assertRaises(VideoProcessorError):
            self.processor.build_dubbed_track([(0, first), (1, str(self.root / "missing.wav"))], 2, str(out))
        self.assertEqual(out.read_bytes(), b"previous complete track")
        self.assertEqual(list(self.root.glob("dub_track_*")), [])

    def test_pcm_duration_does_not_require_ffprobe(self):
        path = self.clip("duration", tone(0.375))
        with patch("modules.video_processor.subprocess.run", side_effect=AssertionError("No probe needed")):
            self.assertEqual(self.processor._get_clip_duration(path), 0.375)

    def test_no_arbitrary_thirty_second_clip_limit(self):
        first = self.clip("long", np.concatenate([tone(31), tone(0.5, 880)]))
        second = self.clip("later", tone(0.3, 440))
        out = self.root / "long_dubbed.wav"
        self.processor.build_dubbed_track([(0, first), (35, second)], 36, str(out))
        samples = read_audio(out)
        self.assertAlmostEqual(peak_frequency(samples[round(31.1 * RATE):round(31.4 * RATE)]), 880, delta=8)

    def make_video(self, seconds):
        path = self.root / "source.mp4"
        _run([self.processor.ffmpeg, "-nostdin", "-y", "-f", "lavfi", "-i",
              "color=c=blue:s=160x160:r=10", "-t", str(seconds), "-c:v", "libx264",
              "-pix_fmt", "yuv420p", str(path)])
        return str(path)

    def test_export_holds_final_frame_instead_of_cutting_final_words(self):
        video = self.make_video(1)
        audio = self.clip("voice", np.concatenate([tone(2), tone(0.5, 880)]))
        output = self.root / "complete.mp4"
        self.processor.merge_audio_into_video(video, audio, str(output), burn_subtitles=False)
        decoded = self.root / "decoded.wav"
        _run([self.processor.ffmpeg, "-nostdin", "-y", "-i", str(output), "-vn",
              "-ar", str(RATE), "-c:a", "pcm_s16le", str(decoded)])
        samples = read_audio(decoded)
        self.assertGreaterEqual(self.processor.get_duration(str(output)), 2.45)
        self.assertAlmostEqual(peak_frequency(samples[round(2.15 * RATE):round(2.35 * RATE)]), 880, delta=8)

    def test_short_voice_does_not_shorten_video_export(self):
        video = self.make_video(2)
        audio = self.clip("voice", tone(0.5))
        output = self.root / "complete.mp4"
        self.processor.merge_audio_into_video(video, audio, str(output), burn_subtitles=False)
        self.assertGreaterEqual(self.processor.get_duration(str(output)), 1.95)

    def test_compact_dead_silence_removes_long_split_holes_and_keeps_speech(self):
        from modules.audio_continuity import compact_dead_silence
        signal = np.concatenate([
            np.zeros(round(0.4 * RATE)),
            tone(0.4, 220),
            np.zeros(round(0.9 * RATE)),
            tone(0.4, 440),
            np.zeros(round(0.8 * RATE)),
            tone(0.3, 880),
            np.zeros(round(0.5 * RATE)),
        ])
        source = self.clip("choppy", signal)
        compacted = self.root / "smooth.wav"
        dur = compact_dead_silence(source, compacted)
        # 1.10s of speech + ~0.05s outer pads + 2 * 0.065s interior breaths ~= 1.28s (down from 3.70s!)
        self.assertLess(dur, 1.45)
        self.assertGreater(dur, 1.15)
        samples = read_audio(compacted)
        self.assertAlmostEqual(peak_frequency(samples[round(0.1 * RATE):round(0.35 * RATE)]), 220, delta=12)
        self.assertAlmostEqual(peak_frequency(samples[-round(0.25 * RATE):-round(0.05 * RATE)]), 880, delta=12)


if __name__ == "__main__":
    unittest.main()
