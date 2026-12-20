"""Real FFmpeg mixing and cached AI separation orchestration regressions."""

from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from modules.background_audio import BackgroundAudioError, separate_background, _run_separator
from modules.video_processor import VideoProcessor, VideoProcessorError, _run
from modules.subtitle_generator import SubtitleGenerator, SubtitleLine


RATE = 44100


def tone(seconds, frequency, amplitude=.15):
    return amplitude * np.sin(2 * np.pi * frequency * np.arange(round(seconds * RATE)) / RATE)


def write_audio(path, samples):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(np.repeat(np.rint(samples * 32767).astype("<i2")[:, None], 2, axis=1).tobytes())


class BackgroundAudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.processor = VideoProcessor()
        self.cache = self.root / "cache"
        self.source = self.root / "original.wav"
        self.background = self.root / "background.wav"
        self.dub = self.root / "dub.wav"
        write_audio(self.source, tone(2, 330))
        write_audio(self.background, tone(2, 880))
        write_audio(self.dub, tone(.6, 440))

    def tearDown(self):
        self.temp.cleanup()

    def fake_separation(self, decoded, output, progress_cb):
        with wave.open(str(decoded)) as audio:
            self.assertEqual(audio.getframerate(), RATE)
            self.assertEqual(audio.getnchannels(), 2)
        shutil.copy2(self.background, output)

    def test_separation_reuses_content_cache_and_rebuilds_for_changed_source(self):
        with patch("modules.background_audio.importlib.util.find_spec", return_value=object()), \
                patch("modules.background_audio._run_separator", side_effect=self.fake_separation) as run:
            first = separate_background(self.source, self.processor.ffmpeg, self.cache)
            again = separate_background(self.source, self.processor.ffmpeg, self.cache)
            self.assertEqual(first, again)
            run.assert_called_once()
            write_audio(self.source, tone(2, 660))
            changed = separate_background(self.source, self.processor.ffmpeg, self.cache)
            self.assertNotEqual(first, changed)
            self.assertEqual(run.call_count, 2)
        self.assertEqual(list(self.cache.glob("separate_*")), [])

    def test_missing_dependency_gives_install_instruction(self):
        with patch("modules.background_audio.importlib.util.find_spec", return_value=None):
            with self.assertRaisesRegex(BackgroundAudioError, "requirements-background.txt") as error:
                separate_background(self.source, self.processor.ffmpeg, self.cache)
        self.assertIn(sys.executable, str(error.exception))
        self.assertIn(str(Path(__file__).resolve().parent.parent / "requirements-background.txt"),
                      str(error.exception))

    def test_missing_dependency_command_targets_app_python_even_when_path_has_spaces(self):
        executable = r"C:\My Python\venv\Scripts\python.exe"
        with patch("modules.background_audio.importlib.util.find_spec", return_value=None), \
                patch("modules.background_audio.sys.executable", executable):
            with self.assertRaises(BackgroundAudioError) as error:
                separate_background(self.source, self.processor.ffmpeg, self.cache)
        self.assertIn(f'"{executable}" -m pip install -r ', str(error.exception))

    def test_failed_separation_never_caches_a_partial_track(self):
        def fail(decoded, output, progress_cb):
            Path(output).write_bytes(b"partial")
            raise BackgroundAudioError("separation failed")
        with patch("modules.background_audio.importlib.util.find_spec", return_value=object()), \
                patch("modules.background_audio._run_separator", side_effect=fail):
            with self.assertRaises(BackgroundAudioError):
                separate_background(self.source, self.processor.ffmpeg, self.cache)
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_corrupted_cache_is_rebuilt(self):
        with patch("modules.background_audio.importlib.util.find_spec", return_value=object()), \
                patch("modules.background_audio._run_separator", side_effect=self.fake_separation) as run:
            cached = separate_background(self.source, self.processor.ffmpeg, self.cache)
            Path(cached).write_bytes(b"broken")
            separate_background(self.source, self.processor.ffmpeg, self.cache)
            self.assertEqual(run.call_count, 2)

    def test_child_failure_is_reported_even_if_it_created_a_valid_file(self):
        child = Mock()
        child.stdout = iter(["Background AI: loading model\n", "model failed\n"])
        child.wait.return_value = 1
        with patch("modules.background_audio.subprocess.Popen") as popen:
            popen.return_value.__enter__.return_value = child
            with self.assertRaisesRegex(BackgroundAudioError, "model failed"):
                _run_separator(self.source, self.background, None)

    def make_video(self):
        video = self.root / "source.mp4"
        _run([self.processor.ffmpeg, "-nostdin", "-y", "-f", "lavfi", "-i",
              "color=c=blue:s=160x160:r=10", "-i", str(self.source), "-t", "2",
              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(video)])
        return str(video)

    def decode(self, video):
        decoded = self.root / "decoded.wav"
        _run([self.processor.ffmpeg, "-nostdin", "-y", "-i", str(video), "-vn",
              "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(decoded)])
        with wave.open(str(decoded)) as audio:
            return np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(float) / 32768

    def amplitude(self, samples, frequency, start=.1, end=.5):
        window = samples[round(start * RATE):round(end * RATE)]
        axis = np.arange(len(window)) / RATE
        return 2 * abs(np.sum(window * np.exp(-2j * np.pi * frequency * axis))) / len(window)

    def test_mix_keeps_voice_background_gaps_volume_and_soft_subtitles(self):
        video = self.make_video()
        subtitles = self.root / "captions.srt"
        SubtitleGenerator().export_srt([SubtitleLine(1, .2, 1.25, "one", "មួយ")], str(subtitles))
        amplitudes = []
        for gain in (.25, .75):
            output = self.root / f"mixed_{gain}.mp4"
            with patch("modules.background_audio.separate_background", return_value=str(self.background)):
                self.processor.merge_audio_into_video(
                    video, str(self.dub), str(output), srt_path=str(subtitles), burn_subtitles=False,
                    normalize_audio=False, preserve_background=True, background_volume=gain,
                )
            samples = self.decode(output)
            self.assertGreater(self.amplitude(samples, 440), .1)
            self.assertLess(self.amplitude(samples, 330), .003)  # no original speech track
            self.assertGreater(self.amplitude(samples, 880, 1, 1.5), .025)  # ambience during speech gap
            self.assertLess(self.amplitude(samples, 440, 1, 1.5), .003)
            self.assertGreaterEqual(self.processor.get_duration(str(output)), 1.95)
            amplitudes.append(self.amplitude(samples, 880))
            extracted = self.root / "captions_exported.srt"
            _run([self.processor.ffmpeg, "-y", "-i", str(output), "-map", "0:s:0", str(extracted)])
            parsed = SubtitleGenerator().parse_srt(str(extracted))
            self.assertAlmostEqual(parsed[0].start, .2, delta=.002)
            self.assertEqual(parsed[0].source_text, "មួយ")
        self.assertAlmostEqual(amplitudes[1] / amplitudes[0], 3, delta=.15)

    def test_disabled_or_muted_background_never_runs_ai(self):
        video = self.make_video()
        with patch("modules.background_audio.separate_background") as separate:
            for enabled, gain in ((False, .5), (True, 0)):
                self.processor.merge_audio_into_video(
                    video, str(self.dub), str(self.root / "voice_only.mp4"),
                    burn_subtitles=False, preserve_background=enabled, background_volume=gain,
                )
            separate.assert_not_called()

    def test_narration_ducks_background_and_scene_gaps_recover(self):
        video = self.make_video()
        output = self.root/"ducked.mp4"
        with patch("modules.background_audio.separate_background",return_value=str(self.background)):
            self.processor.merge_audio_into_video(
                video,str(self.dub),str(output),burn_subtitles=False,normalize_audio=False,
                preserve_background=True,background_volume=.5,duck_background=True,
            )
        samples=self.decode(output)
        during=self.amplitude(samples,880,.15,.5)
        gap=self.amplitude(samples,880,1.2,1.7)
        self.assertGreater(self.amplitude(samples,440,.15,.5),.1)
        self.assertLess(during,gap*.6)
        self.assertAlmostEqual(gap,.075,delta=.008)

    def test_background_does_not_cut_voice_that_extends_past_video(self):
        video = self.make_video()
        write_audio(self.dub, tone(3, 440))
        output = self.root / "extended.mp4"
        with patch("modules.background_audio.separate_background", return_value=str(self.background)):
            self.processor.merge_audio_into_video(
                video, str(self.dub), str(output), burn_subtitles=False, normalize_audio=False,
                preserve_background=True,
            )
        samples = self.decode(output)
        self.assertGreaterEqual(self.processor.get_duration(str(output)), 2.95)
        self.assertGreater(self.amplitude(samples, 440, 2.5, 2.8), .1)
        self.assertLess(self.amplitude(samples, 880, 2.5, 2.8), .003)

    def test_background_with_loudness_normalization_and_burned_subtitles(self):
        video = self.make_video()
        subtitles = self.root / "captions.srt"
        SubtitleGenerator().export_srt([SubtitleLine(1, .2, 1.25, "one", "មួយ")], str(subtitles))
        output = self.root / "burned.mp4"
        with patch("modules.background_audio.separate_background", return_value=str(self.background)):
            self.processor.merge_audio_into_video(
                video, str(self.dub), str(output), srt_path=str(subtitles),
                burn_subtitles=True, preserve_background=True,
            )
        samples = self.decode(output)
        self.assertGreater(self.amplitude(samples, 440), .1)
        self.assertGreater(self.amplitude(samples, 880, 1, 1.5), .05)

    def test_separation_failure_preserves_existing_export(self):
        video = self.make_video()
        output = self.root / "previous.mp4"
        output.write_bytes(b"previous complete export")
        with patch("modules.background_audio.separate_background", side_effect=BackgroundAudioError("offline")):
            with self.assertRaisesRegex(VideoProcessorError, "offline"):
                self.processor.merge_audio_into_video(video, str(self.dub), str(output), preserve_background=True)
        self.assertEqual(output.read_bytes(), b"previous complete export")

    def test_invalid_gain_is_rejected(self):
        for gain in (-.1, 1.1, float("nan")):
            with self.assertRaisesRegex(VideoProcessorError, "Background volume"):
                self.processor.merge_audio_into_video("unused.mp4", str(self.dub), background_volume=gain)

    def test_original_reactions_return_in_gaps_without_doubling_background(self):
        # Source contains dialogue/reactions (330 Hz) AND music (880 Hz).
        write_audio(self.source, tone(2, 330) + tone(2, 880))
        video = self.make_video()
        output = self.root / "reactions.mp4"
        with patch("modules.background_audio.separate_background", return_value=str(self.background)):
            self.processor.merge_audio_into_video(
                video, str(self.dub), str(output), burn_subtitles=False, normalize_audio=False,
                preserve_background=True, background_volume=.5, dialogue_intervals=[(0, .6)],
            )
        samples = self.decode(output)
        self.assertLess(self.amplitude(samples, 330), .003)  # original dialogue removed
        self.assertGreater(self.amplitude(samples, 440), .1)  # Khmer voice retained
        self.assertGreater(self.amplitude(samples, 330, 1, 1.5), .06)  # original reaction restored
        self.assertAlmostEqual(self.amplitude(samples, 880),
                               self.amplitude(samples, 880, 1, 1.5), delta=.008)

    def test_selected_original_row_works_with_background_disabled(self):
        video = self.make_video()
        output = self.root / "selected_original.mp4"
        with patch("modules.background_audio.separate_background") as separator:
            self.processor.merge_audio_into_video(
                video, str(self.dub), str(output), burn_subtitles=False, normalize_audio=False,
                original_audio_ranges=[(.8, 1.6)],
            )
        separator.assert_not_called()
        samples = self.decode(output)
        self.assertGreater(self.amplitude(samples, 330, 1, 1.5), .12)
        self.assertLess(self.amplitude(samples, 330, .1, .5), .003)
        self.assertLess(self.amplitude(samples, 330, 1.7, 1.9), .003)

    def test_all_original_rows_need_no_tts_audio(self):
        video = self.make_video()
        silence = self.processor.build_dubbed_track([], 2, str(self.root / "silence.wav"))
        output = self.root / "all_original.mp4"
        self.processor.merge_audio_into_video(video, silence, str(output), burn_subtitles=False,
                                              normalize_audio=False, dialogue_intervals=[])
        self.assertGreater(self.amplitude(self.decode(output), 330), .12)

    def test_invalid_original_ranges_preserve_previous_export(self):
        output = self.root / "previous.mp4"
        output.write_bytes(b"previous")
        for ranges in ([(-1, 2)], [(1, 1)], [(float("nan"), 2)]):
            with self.assertRaises(VideoProcessorError):
                self.processor.merge_audio_into_video("unused.mp4", str(self.dub), str(output),
                                                      original_audio_ranges=ranges)
        self.assertEqual(output.read_bytes(), b"previous")

    def test_separator_retries_in_safe_single_thread_mode_on_child_crash(self):
        failed_child = Mock()
        failed_child.stdout = iter(["Background AI: loading separation model…\n", "0%| | 0.0/141.75\n"])
        failed_child.wait.return_value = -1073741819

        def recover(*_args, **kwargs):
            self.assertEqual(kwargs["env"]["OMP_NUM_THREADS"], "1")
            self.assertEqual(kwargs["env"]["KHMER_DEMUCS_FORCE_CPU"], "1")
            shutil.copy2(self.background, self.root / "recovered_bg.wav")
            ok_child = Mock()
            ok_child.stdout = iter(["Background AI: chunk complete\n"])
            ok_child.wait.return_value = 0
            ctx = Mock()
            ctx.__enter__ = Mock(return_value=ok_child)
            ctx.__exit__ = Mock(return_value=False)
            return ctx

        first_ctx = Mock()
        first_ctx.__enter__ = Mock(return_value=failed_child)
        first_ctx.__exit__ = Mock(return_value=False)
        out_path = self.root / "recovered_bg.wav"
        calls = 0

        def fake_popen(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return first_ctx
            return recover(*args, **kwargs)

        with patch("modules.background_audio.subprocess.Popen", side_effect=fake_popen) as popen:
            _run_separator(self.source, out_path, None)
        self.assertEqual(popen.call_count, 2)
        self.assertTrue(out_path.is_file())


if __name__ == "__main__":
    unittest.main()
