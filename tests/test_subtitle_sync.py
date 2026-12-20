"""Real audio regressions for subtitle windows, prepared caches and MP4 captions."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

from modules.video_processor import VideoProcessor, VideoProcessorError, _run
from modules.subtitle_generator import SubtitleGenerator, SubtitleLine, _format_timestamp
from modules.text_to_speech import TextToSpeech
import modules.subtitle_audio as sync

RATE = 48000


def tone(seconds, frequency=220, rate=RATE):
    return 0.25 * np.sin(2 * np.pi * frequency * np.arange(round(seconds * rate)) / rate)


def write_audio(path, samples, rate=RATE):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(np.rint(samples * 32767).astype("<i2").tobytes())


def read_audio(path):
    with wave.open(str(path), "rb") as audio:
        return np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(float) / 32768


def frequency(samples, rate=RATE):
    return np.fft.rfftfreq(len(samples), 1 / rate)[np.argmax(np.abs(np.fft.rfft(samples)))]


class SubtitleSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cache = self.root / "cache"
        self.processor = VideoProcessor()
        self.output = self.root / "dubbed.wav"

    def tearDown(self):
        self.temp.cleanup()

    def clip(self, name, samples):
        path = self.root / (name + ".wav")
        write_audio(path, samples)
        return str(path)

    def build(self, segments, duration=4):
        return self.processor.build_dubbed_track(segments, duration, str(self.output), cache_dir=self.cache)

    def test_long_speech_keeps_final_syllable_and_later_voice_starts_at_exact_subtitle(self):
        first = self.clip("long", np.concatenate([tone(1.8), tone(0.6, 880)]))
        second = self.clip("later", tone(.4, 440))
        self.build([(.2, 1.4, first), (2, 2.5, second)])
        samples = read_audio(self.output)
        self.assertEqual(len(samples), 4 * RATE)
        self.assertLess(np.max(np.abs(samples[:round(.19 * RATE)])), .001)
        self.assertAlmostEqual(frequency(samples[round(1.20 * RATE):round(1.32 * RATE)]), 880, delta=12)
        self.assertLess(np.max(np.abs(samples[round(1.41 * RATE):round(1.99 * RATE)])), .001)
        self.assertAlmostEqual(frequency(samples[round(2.02 * RATE):round(2.25 * RATE)]), 440, delta=8)
        self.assertEqual(list(self.root.glob("sync_track_*")), [])

    def test_short_speech_is_not_slowed_down_and_scene_gap_is_preserved(self):
        first = self.clip("short", tone(.3))
        second = self.clip("second", tone(.3, 440))
        self.build([(0, 1, first), (2, 3, second)])
        samples = read_audio(self.output)
        self.assertLess(np.max(np.abs(samples[round(.33 * RATE):round(1.99 * RATE)])), .001)
        self.assertAlmostEqual(frequency(samples[round(2.04 * RATE):round(2.20 * RATE)]), 440, delta=8)

    def test_overlapping_caption_ends_cannot_push_the_next_voice_later(self):
        first = self.clip("overlap", tone(1.5))
        second = self.clip("next", tone(.3, 440))
        self.build([(0, 2, first), (1, 2, second)], duration=3)
        samples = read_audio(self.output)
        self.assertAlmostEqual(frequency(samples[round(1.03 * RATE):round(1.2 * RATE)]), 440, delta=8)

    def test_explicit_tempo_limit_is_respected_without_destroying_previous_track(self):
        first = self.clip("too_long", tone(4))
        self.output.write_bytes(b"previous complete track")
        with self.assertRaisesRegex(VideoProcessorError, "Shorten this Khmer translation"):
            self.processor.build_dubbed_track([(0, 1, first)], 4, str(self.output),
                                               cache_dir=self.cache, max_tempo=2.5)
        self.assertEqual(self.output.read_bytes(), b"previous complete track")
        self.assertEqual(list(self.processor.last_sync_issues), [0])

    def test_reported_rows_2_21_59_63_fit_automatically_without_drift_or_new_requests(self):
        cases = {2: (5.10, 2.00), 21: (3.01, 1.10), 59: (1.69, .50), 63: (4.52, 1.60)}
        regular = self.clip("regular", tone(.15))
        segments = []
        for row in range(1, 65):
            start = (row - 1) * 3.0
            if row in cases:
                duration, window = cases[row]
                # A distinct final syllable proves the ending was retained.
                source = self.clip(f"reported_{row}", np.concatenate([tone(duration * .65), tone(duration * .35, 880)]))
            else:
                source, window = regular, 1.0
            segments.append((start, start + window, source))
        messages = []
        self.processor.build_dubbed_track(segments, 192, str(self.output),
                                          cache_dir=self.cache, progress_cb=messages.append)
        samples = read_audio(self.output)
        self.assertEqual(len(samples), 192 * RATE)
        for row, (_, window) in cases.items():
            with self.subTest(row=row):
                start = (row - 1) * 3.0
                end = start + window
                self.assertAlmostEqual(frequency(samples[round((end - .12) * RATE):round((end - .04) * RATE)]), 880, delta=20)
                self.assertLess(np.max(np.abs(samples[round((end + .01) * RATE):round((start + 2.99) * RATE)])), .001)
                self.assertAlmostEqual(frequency(samples[round((start + 3.02) * RATE):round((start + 3.12) * RATE)]), 220, delta=12)
                self.assertTrue(any(f"Subtitle {row}: automatically fitted" in message for message in messages))
        self.assertEqual(self.processor.last_sync_issues, {})
        with patch("modules.subtitle_audio._run", side_effect=AssertionError("Existing prepared speech must be reused")):
            self.processor.build_dubbed_track(segments, 192, str(self.output), cache_dir=self.cache)

    def test_ultra_tight_subtitle_window_fits_via_resampling_without_drift(self):
        long_speech = self.clip("long_tight", tone(4.0, 220))
        following = self.clip("following", tone(0.3, 440))
        # A 0.01s window (480 frames) exceeds WSOLA atempo limits; resampling must fit cleanly.
        self.build([(0.5, 0.51, long_speech), (1.0, 1.5, following)], duration=2.0)
        samples = read_audio(self.output)
        self.assertEqual(len(samples), 2 * RATE)
        self.assertLess(np.max(np.abs(samples[round(0.52 * RATE):round(0.99 * RATE)])), .001)
        self.assertAlmostEqual(frequency(samples[round(1.03 * RATE):round(1.25 * RATE)]), 440, delta=8)
        self.assertEqual(self.processor.last_sync_issues, {})

    def test_duplicate_starts_are_rejected_before_audio_work(self):
        source = self.clip("source", tone(.3))
        with patch("modules.subtitle_audio._run") as run:
            with self.assertRaisesRegex(VideoProcessorError, "no available time"):
                self.build([(0, 1, source), (0, 2, source)])
        run.assert_not_called()

    def test_decode_and_tempo_are_cached_but_changed_audio_invalidates_them(self):
        source = self.clip("source", tone(1.5))
        mp3 = self.root / "source.mp3"
        _run([self.processor.ffmpeg, "-y", "-i", source, str(mp3)])
        segments = [(0, 1, str(mp3))]
        with patch("modules.subtitle_audio._run", wraps=sync._run) as run:
            self.build(segments)
            self.assertGreaterEqual(run.call_count, 2)
        with patch("modules.subtitle_audio._run", side_effect=AssertionError("Cached audio should not run FFmpeg")):
            self.build(segments)
        # Explicit regeneration uses the same source path with new bytes.
        write_audio(source, tone(1.3, 440))
        _run([self.processor.ffmpeg, "-y", "-i", source, str(mp3)])
        with patch("modules.subtitle_audio._run", wraps=sync._run) as run:
            self.build(segments)
            self.assertGreaterEqual(run.call_count, 2)
        self.assertAlmostEqual(frequency(read_audio(self.output)[round(.1 * RATE):round(.8 * RATE)]), 440, delta=8)

    def test_changing_only_timing_reuses_decoded_speech(self):
        source = self.clip("source", tone(1.5))
        self.build([(0, 1, source)])
        with patch("modules.subtitle_audio._prepare", wraps=sync._prepare) as prepare, \
                patch("modules.subtitle_audio.trim_outer_silence", side_effect=AssertionError("Do not trim cached speech again")):
            self.build([(1, 2.5, source)])
        prepare.assert_called_once()

    def test_pitch_correction_preserves_duration_for_24khz_edge_mp3(self):
        source = self.root / "edge.wav"
        write_audio(source, tone(1.2, rate=24000), rate=24000)
        mp3 = self.root / "edge.mp3"
        _run([self.processor.ffmpeg, "-y", "-i", str(source), str(mp3)])
        tts = TextToSpeech(engine="edge-tts")
        tts._apply_pitch_shift(str(mp3), 3)
        decoded = self.root / "decoded.wav"
        _run([self.processor.ffmpeg, "-y", "-i", str(mp3), "-ar", str(RATE), "-c:a", "pcm_s16le", str(decoded)])
        samples = read_audio(decoded)
        self.assertAlmostEqual(len(samples) / RATE, 1.2, delta=.08)
        self.assertAlmostEqual(frequency(samples[round(.2 * RATE):round(.9 * RATE)]), 220 * 2 ** (3 / 12), delta=8)

    def test_srt_rounding_carries_across_seconds_and_minutes(self):
        self.assertEqual(_format_timestamp(.9996), "00:00:01,000")
        self.assertEqual(_format_timestamp(59.9996), "00:01:00,000")
        self.assertEqual(_format_timestamp(3599.9996), "01:00:00,000")

    def test_srt_formatting_does_not_become_spoken_or_displayed_markup(self):
        path = self.root / "styled.srt"
        path.write_text('1\n00:00:00,200 --> 00:00:01,250\n'
                        '<font face="Serif"><font color="#000000"><b>មួយ</b></font></font>'
                        '<br/>A &amp; B &lt; 3\n', encoding="utf-8")
        line = SubtitleGenerator().parse_srt(str(path))[0]
        self.assertEqual(line.source_text, "មួយ\nA & B < 3")
        self.assertEqual((line.start, line.end), (.2, 1.25))

    def test_export_clips_overlapping_caption_ends_without_mutating_original_times(self):
        lines = [SubtitleLine(1, 0, 2, "one", "មួយ"), SubtitleLine(2, 1, 3, "two", "ពីរ")]
        path = self.root / "captions.srt"
        SubtitleGenerator().export_srt(lines, str(path), limit_to_next_start=True)
        parsed = SubtitleGenerator().parse_srt(str(path))
        self.assertEqual([(line.start, line.end) for line in parsed], [(0, 1), (1, 3)])
        self.assertEqual(lines[0].end, 2)

    def test_soft_subtitle_mp4_keeps_exact_caption_times_and_video_copy(self):
        video = self.root / "video.mp4"
        _run([self.processor.ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=160x160:r=10",
              "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)])
        source = self.clip("voice", tone(.5))
        self.build([(.2, 1.25, source)], duration=3)
        subtitles = self.root / "captions.srt"
        SubtitleGenerator().export_srt([SubtitleLine(1, .2, 1.25, "one", "មួយ")], str(subtitles))
        output = self.root / "complete.mp4"
        with patch("modules.video_processor._run", wraps=_run) as run:
            self.processor.merge_audio_into_video(str(video), str(self.output), str(output),
                                                  srt_path=str(subtitles), burn_subtitles=False,
                                                  normalize_audio=False)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-c:v") + 1], "copy")
        self.assertEqual(command[command.index("-c:s") + 1], "mov_text")
        extracted = self.root / "extracted.srt"
        _run([self.processor.ffmpeg, "-y", "-i", str(output), "-map", "0:s:0", str(extracted)])
        parsed = SubtitleGenerator().parse_srt(str(extracted))
        self.assertAlmostEqual(parsed[0].start, .2, delta=.002)
        self.assertAlmostEqual(parsed[0].end, 1.25, delta=.002)
        self.assertEqual(parsed[0].source_text, "មួយ")
        decoded = self.root / "exported_audio.wav"
        _run([self.processor.ffmpeg, "-y", "-i", str(output), "-vn", "-ar", str(RATE),
              "-ac", "1", "-c:a", "pcm_s16le", str(decoded)])
        samples = read_audio(decoded)
        self.assertLess(np.max(np.abs(samples[:round(.18 * RATE)])), .003)
        self.assertGreater(np.max(np.abs(samples[round(.23 * RATE):round(.6 * RATE)])), .1)

    def test_modest_slowdown_preserves_pitch_exact_starts_and_breathing_gap(self):
        first = self.clip("brisk", tone(1.0, 220))
        second = self.clip("next", tone(0.5, 440))
        self.processor.build_dubbed_track(
            [(0.0, 2.0, first), (2.0, 3.0, second)],
            3.0, str(self.output), cache_dir=self.cache, min_tempo=0.88, breath_ms=60,
        )
        samples = read_audio(self.output)
        # Short first clip slowed gently within [0.88x, 1.0x], keeping exact pitch (220 Hz)
        self.assertAlmostEqual(frequency(samples[round(0.2 * RATE):round(1.05 * RATE)]), 220, delta=6)
        # Breathing gap before cue 2 at t=2.00s
        self.assertLess(np.max(np.abs(samples[round(1.945 * RATE):round(1.995 * RATE)])), .002)
        # Cue 2 still starts right at 2.00s and keeps 440 Hz pitch
        self.assertAlmostEqual(frequency(samples[round(2.03 * RATE):round(2.45 * RATE)]), 440, delta=8)


if __name__ == "__main__":
    unittest.main()
