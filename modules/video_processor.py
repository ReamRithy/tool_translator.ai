"""
video_processor.py
-------------------
FFmpeg-based video/audio pipeline:
    - extract_audio(video) -> wav
    - concat_audio_segments(list_of_mp3, timings) -> single dubbed track
    - merge_audio_into_video(video, dubbed_audio) -> new mp4
    - get_duration(media_path)

Uses the `ffmpeg` binary directly via subprocess for maximum compatibility
(falls back to the bundled imageio-ffmpeg binary if system ffmpeg is missing).
"""

import os
import math
import re
import subprocess
import tempfile
import uuid
import wave
from typing import Callable, List, Optional, Tuple

from modules.audio_continuity import append_pcm, append_silence, trim_outer_silence
from modules.video_masks import validated_masks, mask_filter_graph

try:
    import imageio_ffmpeg
    _BUNDLED_FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    _BUNDLED_FFMPEG = None


AUDIO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "audio")
VIDEO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "videos")
EXPORT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "exports")

SUPPORTED_VIDEO_EXT = (".mp4", ".mkv", ".avi", ".mov")
SUPPORTED_AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac")


class VideoProcessorError(Exception):
    pass


def _ffmpeg_bin() -> str:
    """Prefer system ffmpeg on PATH, fall back to imageio-ffmpeg's bundled binary."""
    from shutil import which
    if which("ffmpeg"):
        return "ffmpeg"
    if _BUNDLED_FFMPEG:
        return _BUNDLED_FFMPEG
    raise VideoProcessorError(
        "FFmpeg was not found. Install it system-wide (https://ffmpeg.org/download.html) "
        "or `pip install imageio-ffmpeg`."
    )


def _run(cmd: List[str], progress_cb: Optional[Callable[[str], None]] = None):
    if progress_cb:
        progress_cb("Running: " + " ".join(cmd))
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0:
        raise VideoProcessorError(proc.stderr.decode(errors="ignore")[-2000:]
                                  or f"FFmpeg exited with code {proc.returncode}.")
    return proc


class VideoProcessor:
    def __init__(self):
        os.makedirs(AUDIO_DIR, exist_ok=True)
        os.makedirs(VIDEO_DIR, exist_ok=True)
        os.makedirs(EXPORT_DIR, exist_ok=True)
        self.ffmpeg = _ffmpeg_bin()

    # ------------------------------------------------------------------ #
    def extract_audio(self, video_path: str, out_path: Optional[str] = None,
                       progress_cb: Optional[Callable[[str], None]] = None) -> str:
        out_path = out_path or os.path.join(AUDIO_DIR, f"extracted_{uuid.uuid4().hex[:10]}.wav")
        cmd = [self.ffmpeg, "-y", "-i", video_path, "-vn", "-acodec", "pcm_s16le",
               "-ar", "16000", "-ac", "1", out_path]
        if progress_cb:
            progress_cb("Extracting audio track...")
        _run(cmd, progress_cb)
        if progress_cb:
            progress_cb(f"Audio extracted: {out_path}")
        return out_path

    # ------------------------------------------------------------------ #
    def get_duration(self, media_path: str) -> float:
        cmd = [self.ffmpeg, "-i", media_path]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stderr = proc.stderr.decode(errors="ignore")
        import re
        match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", stderr)
        if not match:
            return 0.0
        h, m, s = match.groups()
        return int(h) * 3600 + int(m) * 60 + float(s)

    def get_display_size(self, video_path):
        """Read the first displayed frame, including rotation and pixel aspect."""
        import struct
        frame = _run([
            self.ffmpeg, "-v", "error", "-i", video_path, "-map", "0:v:0",
            "-frames:v", "1", "-vf", "scale=w='max(2,trunc(iw*sar/2)*2)':h=ih,setsar=1",
            "-c:v", "png", "-f", "image2pipe", "pipe:1",
        ]).stdout
        if not frame.startswith(b"\x89PNG\r\n\x1a\n") or len(frame) < 24:
            raise VideoProcessorError("Could not read video dimensions for subtitle placement.")
        return struct.unpack(">II", frame[16:24])

    # ------------------------------------------------------------------ #
    def build_dubbed_track(self, segments: List[Tuple[float, str]], total_duration: float,
                            out_path: Optional[str] = None,
                            progress_cb: Optional[Callable[[str], None]] = None,
                            *, cache_dir=None, max_tempo=None, min_tempo=None, breath_ms=0) -> str:
        """
        Build one continuous dubbed audio track from per-subtitle voice clips.

        Subtitle Studio supplies (start, end, audio_path) triples. These use
        cached preparation and strict subtitle-window synchronization.

        Legacy callers may supply (subtitle_start_sec, audio_file_path) pairs.
        total_duration: video length in seconds

        For legacy pairs, preserve complete utterances. Short clips keep their natural speed;
        crowded clips use at most 1.12x tempo and later clips wait for speech
        to finish. Exact subtitle timing yields to complete, intelligible words.
        """
        out_path = out_path or os.path.join(AUDIO_DIR, f"dubbed_{uuid.uuid4().hex[:10]}.wav")

        self.last_sync_issues = {}
        if segments and len(segments[0]) == 3:
            from modules.subtitle_audio import build_synced_track, SubtitleSyncError
            try:
                return build_synced_track(
                    segments, total_duration, out_path, self.ffmpeg,
                    cache_dir or os.path.join(AUDIO_DIR, "subtitle_sync_cache"), progress_cb,
                    max_tempo=max_tempo, min_tempo=min_tempo, breath_ms=breath_ms,
                )
            except SubtitleSyncError as exc:
                self.last_sync_issues = exc.issues
                raise VideoProcessorError(str(exc)) from exc

        if not math.isfinite(total_duration) or total_duration < 0:
            raise VideoProcessorError("Invalid video duration.")
        if any(not math.isfinite(start) or start < 0 for start, _ in segments):
            raise VideoProcessorError("Subtitle start times must be finite and nonnegative.")
        out_path = os.path.abspath(out_path)
        if os.path.splitext(out_path)[1].lower() != ".wav":
            raise VideoProcessorError("Build the dubbed track as a WAV file.")
        if any(os.path.realpath(path) == os.path.realpath(out_path) for _, path in segments):
            raise VideoProcessorError("The dubbed output must differ from the source clips.")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        sorted_seg = sorted(segments, key=lambda x: x[0])
        rate = 48000
        with tempfile.TemporaryDirectory(prefix="dub_track_", dir=os.path.dirname(out_path)) as temp:
            assembled = os.path.join(temp, "complete.wav")
            with wave.open(assembled, "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(rate)
                cursor = 0
                for index, (nominal_start, source) in enumerate(sorted_seg):
                    decoded = os.path.join(temp, "decoded.wav")
                    trimmed = os.path.join(temp, "trimmed.wav")
                    _run([self.ffmpeg, "-nostdin", "-y", "-i", source, "-vn",
                          "-ar", str(rate), "-ac", "2", "-c:a", "pcm_s16le", decoded])
                    try:
                        duration = trim_outer_silence(decoded, trimmed)
                    except ValueError as exc:
                        raise VideoProcessorError(f"Voice clip {index + 1}: {exc}") from exc
                    actual_frame = max(round(nominal_start * rate), cursor + round(0.04 * rate) if index else 0)
                    next_start = sorted_seg[index + 1][0] if index + 1 < len(sorted_seg) else total_duration
                    available = next_start - actual_frame / rate
                    tempo = min(1.12, max(1.0, duration / max(0.3, available)))
                    if tempo > 1.02:
                        adjusted = os.path.join(temp, "adjusted.wav")
                        _run([self.ffmpeg, "-nostdin", "-y", "-i", trimmed,
                              "-af", f"atempo={tempo:.6f}", "-c:a", "pcm_s16le", adjusted])
                    else:
                        adjusted = trimmed
                        tempo = 1.0
                    append_silence(output, actual_frame - cursor)
                    cursor = actual_frame + append_pcm(output, adjusted)
                    if progress_cb:
                        lag = actual_frame / rate - nominal_start
                        progress_cb(f"Voice {index + 1}/{len(sorted_seg)}: complete phrase, "
                                    f"tempo={tempo:.2f}x, timing shift={lag:.2f}s")
                append_silence(output, max(0, round(total_duration * rate) - cursor))
            # Never replace a previous complete track with a partial build.
            os.replace(assembled, out_path)
        if progress_cb and cursor / rate > total_duration + 0.05:
            progress_cb(f"Speech extends {cursor / rate - total_duration:.2f}s past the video; export will hold the last frame so the final words remain audible.")

        if progress_cb:
            progress_cb(f"Dubbed track ready: {out_path}")
        return out_path

    # ------------------------------------------------------------------ #
    def _get_clip_duration(self, audio_path: str) -> float:
        """Return duration in seconds via ffprobe."""
        try:
            with wave.open(str(audio_path), "rb") as audio:
                return audio.getnframes() / audio.getframerate()
        except (OSError, wave.Error, EOFError):
            pass
        try:
            from shutil import which
            probe = "ffprobe" if which("ffprobe") else self.ffmpeg.replace("ffmpeg", "ffprobe")
            result = subprocess.run(
                [probe, "-v", "error",
                 "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1",
                 audio_path],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
            )
            return float(result.stdout.decode().strip())
        except Exception:
            return self.get_duration(audio_path)

    # ------------------------------------------------------------------ #
    def merge_audio_into_video(self, video_path: str, dubbed_audio_path: str,
                                out_path: Optional[str] = None,
                                srt_path: Optional[str] = None,
                                burn_subtitles: bool = True,
                                progress_cb: Optional[Callable[[str], None]] = None,
                                *, normalize_audio: bool = True,
                                preserve_background: bool = False,
                                background_volume: float = 0.5,
                                video_masks=None, video_size=None,
                                video_fit="fit", sound_effects=None,
                                dialogue_intervals=None, original_audio_ranges=None,
                                duck_background: bool = False,
                                text_motion=None, product_promo=None, motion_banner=None,
                                caption_style: str = "rounded_box_pop",
                                caption_language: str = "km",
                                caption_position=None,
                                caption_ref_ratio=None) -> str:
        """
        Mux dubbed audio into the video, optionally burning Khmer subtitles.

        srt_path        : path to the .srt file (Khmer text) to burn in
        burn_subtitles  : if True and srt_path exists, burn subtitles into video
        preserve_background : remove original vocals with Demucs, then mix its
                              background stem with the dubbed voice
        background_volume : background gain from 0 (muted) to 1 (original level)
        dialogue_intervals : restore source sounds outside these dubbed windows (None disables)
        original_audio_ranges : explicitly keep source audio in these windows
        duck_background : gently lower the sound bed while narration speaks
        video_masks : normalized blur/solid rectangles applied before new captions
        video_size : optional (width, height) canvas in square pixels; None keeps source size
        video_fit : fit adds black bars; fill crops the center to cover the canvas
        """
        out_path = out_path or os.path.join(
            EXPORT_DIR, f"dubbed_{os.path.splitext(os.path.basename(video_path))[0]}.mp4"
        )
        out_path = os.path.abspath(out_path)
        if any(os.path.realpath(source) == os.path.realpath(out_path)
               for source in (video_path, dubbed_audio_path, srt_path) if source):
            raise VideoProcessorError("Choose an exported video different from its source files.")
        if sound_effects:
            from modules.timeline_audio import validated_clips
            sound_effects = validated_clips(sound_effects)
            if any(os.path.realpath(clip.source) == os.path.realpath(out_path) for clip in sound_effects):
                raise VideoProcessorError("Choose an exported video different from the source sound files.")
        if not math.isfinite(background_volume) or not 0 <= background_volume <= 1:
            raise VideoProcessorError("Background volume must be between 0 and 1.")
        from modules.original_audio import validated_ranges, restore_original_audio
        try:
            dialogue_intervals = validated_ranges(dialogue_intervals) if dialogue_intervals is not None else None
            original_audio_ranges = validated_ranges(original_audio_ranges or ())
        except (TypeError, ValueError) as exc:
            raise VideoProcessorError(str(exc)) from exc
        masks = validated_masks(video_masks)
        from modules.video_formats import video_size_filters
        sizing_filters = video_size_filters(video_size, video_fit)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="video_export_", dir=os.path.dirname(out_path)) as temporary:
            if sound_effects:
                from modules.timeline_audio import validated_clips, render_sound_mix
                clips = validated_clips(sound_effects)
                mix_duration = max(self.get_duration(video_path), self._get_clip_duration(dubbed_audio_path),
                                   max((clip.end for clip in clips), default=0))
                if normalize_audio:
                    # Normalize the voice before adding effects. Normalizing the
                    # combined mix would boost quiet effects above their clip gain.
                    stats = _run([self.ffmpeg, "-hide_banner", "-i", dubbed_audio_path, "-vn",
                                  "-af", "volumedetect", "-f", "null", "-"])
                    peak = re.search(r"max_volume:\s*(-?(?:inf|\d+(?:\.\d+)?))", stats.stderr.decode(errors="replace"))
                    # Some FFmpeg builds produce non-finite samples when loudnorm
                    # receives digital silence. Keep silent/inaudible beds intact.
                    if peak and float(peak.group(1)) > -80:
                        normalized_voice = os.path.join(temporary, "normalized_voice.wav")
                        _run([self.ffmpeg, "-y", "-i", dubbed_audio_path, "-vn", "-af",
                              "loudnorm=I=-14:TP=-1.5:LRA=11,"
                              "alimiter=level_in=1:level_out=1:limit=0.95:attack=5:release=50:latency=1",
                              "-ar", "48000", "-c:a", "pcm_s16le", normalized_voice], progress_cb)
                        dubbed_audio_path = normalized_voice
                    normalize_audio = False
                mixed_path = os.path.join(temporary, "timeline.wav")
                render_sound_mix(self.ffmpeg, clips, mix_duration, mixed_path,
                                 base_audio=dubbed_audio_path, progress_cb=progress_cb)
                dubbed_audio_path = mixed_path
            # ── Build video filter chain ─────────────────────────────────────
            # If burning subtitles, re-encode video with subtitle overlay.
            # Use libass with an explicit Khmer style and cover-relative position.
            will_burn = burn_subtitles and srt_path and os.path.exists(srt_path)
            will_attach = not will_burn and srt_path and os.path.isfile(srt_path)
            video_duration = self.get_duration(video_path)
            audio_duration = self._get_clip_duration(dubbed_audio_path)
            if video_duration <= 0 or audio_duration <= 0:
                raise VideoProcessorError("Could not read the video or dubbed audio duration.")
            target_duration = max(video_duration, audio_duration)
            background_path = None
            if preserve_background and background_volume > 0 and dialogue_intervals != []:
                from modules.background_audio import separate_background, BackgroundAudioError
                try:
                    background_path = separate_background(
                        video_path, self.ffmpeg, os.path.join(AUDIO_DIR, "background_cache"), progress_cb,
                    )
                except BackgroundAudioError as exc:
                    raise VideoProcessorError(str(exc)) from exc
            if (dialogue_intervals is not None or original_audio_ranges) and (
                    not preserve_background or background_volume > 0):
                try:
                    background_path = restore_original_audio(
                        video_path, background_path, self.ffmpeg,
                        os.path.join(temporary, "preserved.wav"), video_duration,
                        dialogue_intervals=dialogue_intervals, original_ranges=original_audio_ranges,
                        progress_cb=progress_cb,
                    )
                except ValueError as exc:
                    raise VideoProcessorError(str(exc)) from exc
                if not preserve_background:
                    background_volume = 1.0
            video_filters = list(sizing_filters)

            # Escape Windows path separators for ffmpeg filter syntax
            def _esc(p: str) -> str:
                return p.replace("\\", "/").replace(":", "\\:")

            if will_burn:
                from modules.caption_layout import (
                    caption_anchor, manual_caption_anchor, normalize_caption_position,
                    project_caption_position, write_phrase_ass,
                )
                from modules.subtitle_generator import SubtitleGenerator
                source_size = self.get_display_size(video_path)
                output_size = tuple(video_size) if video_size else source_size
                custom_pos = project_caption_position(
                    caption_position,
                    source_size=source_size,
                    output_size=output_size,
                    video_fit=video_fit,
                    ref_ratio=caption_ref_ratio,
                )
                if custom_pos is not None:
                    # User dragged the subtitle to a custom spot: honor it without auto-shifting.
                    anchor = manual_caption_anchor(*custom_pos)
                else:
                    anchor = caption_anchor(masks, source_size, output_size, video_fit)
                    if motion_banner:
                        from modules.motion_banner import MotionBannerConfig, banner_caption_anchor, banner_instances
                        for instance in banner_instances(MotionBannerConfig.from_dict(motion_banner)):
                            anchor = banner_caption_anchor(anchor, instance, *output_size)
                captions = SubtitleGenerator().parse_srt(srt_path)
                ass_path = os.path.join(temporary, "captions.ass")
                write_phrase_ass(
                    captions, ass_path, output_size, anchor,
                    style=caption_style,
                    use_khmer=(caption_language != "en"),
                )
                if not sizing_filters:
                    video_filters.extend([
                        "scale=w='max(2,trunc(iw*sar/2)*2)':h='max(2,trunc(ih/2)*2)'", "setsar=1",
                    ])
                vf = f"ass='{_esc(ass_path)}'"
                video_filters.append(vf)
                if progress_cb:
                    progress_cb("Burning Khmer subtitles into video…")
            if audio_duration > video_duration:
                video_filters.append(f"tpad=stop_mode=clone:stop_duration={audio_duration - video_duration + 0.05:.6f}")
            vcodec_args = (["-vf", ",".join(video_filters), "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"]
                           if video_filters else ["-c:v", "copy"])

            # Audio filter — light loudness normalisation only
            af = (("loudnorm=I=-14:TP=-1.5:LRA=11,"
                   "alimiter=level_in=1:level_out=1:limit=0.95:attack=5:release=50:latency=1,")
                  if normalize_audio else "") + f"apad=whole_dur={target_duration:.6f}"

            # Normalize speech before mixing so a quiet scene does not boost the
            # background over the user's chosen gain. Do not auto-normalize amix.
            audio_args = ["-filter:a", af]
            audio_map = "1:a:0"
            if background_path:
                audio_map = "[mixed]"
                voice_graph = (f"[1:a:0]{af},asplit=2[voice][sidechain];" if duck_background
                               else f"[1:a:0]{af}[voice];")
                duck_graph = ("[background][sidechain]sidechaincompress=threshold=0.03:ratio=4:"
                              "attack=15:release=250:makeup=1:link=average[ducked];"
                              if duck_background else "")
                bed_label = "ducked" if duck_background else "background"
                audio_args = ["-filter_complex",
                              voice_graph +
                              f"[2:a:0]volume={background_volume:.6f},"
                              f"apad=whole_dur={target_duration:.6f}[background];" + duck_graph +
                              f"[voice][{bed_label}]amix=inputs=2:duration=longest:"
                              "dropout_transition=0:normalize=0,"
                              f"alimiter=limit={0.89 if duck_background else 0.95}:level=0:latency=1[mixed]"]
            video_map = "0:v:0"
            extra_inputs = []
            next_input_idx = (3 if background_path else 2) + (1 if will_attach else 0)
            complex_parts = []
            if masks:
                complex_parts.append(mask_filter_graph(masks, video_filters))
                video_map = "[masked]"
            elif video_filters and (text_motion or product_promo or motion_banner):
                complex_parts.append(f"[0:v:0]{','.join(video_filters)}[base_v]")
                video_map = "[base_v]"

            overlay_specs = []
            if text_motion or product_promo:
                from modules.overlay_effects import (
                    ProductPromoConfig, TextMotionConfig,
                    render_motion_text_image, render_product_promo_image,
                )
                from modules.video_formats import video_content_rect
                source_size = self.get_display_size(video_path)
                out_w, out_h = tuple(video_size) if video_size else source_size
                content_x, content_y, content_w, content_h = video_content_rect(
                    source_size, (out_w, out_h), video_fit
                )
                motion_cfg = TextMotionConfig.from_dict(text_motion) if isinstance(text_motion, dict) else text_motion
                if motion_cfg and motion_cfg.enabled:
                    m_img = render_motion_text_image(motion_cfg, content_w, content_h)
                    m_path = os.path.join(temporary, "motion_text.png")
                    m_img.save(m_path, "PNG")
                    mx, my = motion_cfg.ffmpeg_xy_expr(content_w, content_h, m_img.width(), m_img.height())
                    if content_x:
                        mx = f"{content_x}+({mx})"
                    if content_y:
                        my = f"{content_y}+({my})"
                    overlay_specs.append((
                        m_path,
                        f"overlay=x='{mx}':y='{my}':enable='between(t\\,{motion_cfg.start:.3f}\\,{motion_cfg.end:.3f})':format=auto",
                    ))
                promo_cfg = ProductPromoConfig.from_dict(product_promo) if isinstance(product_promo, dict) else product_promo
                if promo_cfg and promo_cfg.enabled:
                    p_img = render_product_promo_image(promo_cfg, content_w)
                    if not p_img.isNull():
                        p_path = os.path.join(temporary, "logo_overlay.png")
                        p_img.save(p_path, "PNG")
                        px, py = promo_cfg.corner_xy(content_w, content_h, p_img.width(), p_img.height())
                        px += content_x
                        py += content_y
                        overlay_specs.append((
                            p_path,
                            f"overlay=x={px}:y={py}:enable='between(t\\,{promo_cfg.start:.3f}\\,{promo_cfg.end:.3f})':format=auto",
                        ))

            for idx, (img_path, expr) in enumerate(overlay_specs):
                extra_inputs.extend(["-i", img_path])
                out_label = f"[ov_{idx}]"
                input_label = video_map if video_map.startswith("[") else f"[{video_map}]"
                complex_parts.append(f"{input_label}[{next_input_idx}:v]{expr}{out_label}")
                video_map = out_label
                next_input_idx += 1

            if motion_banner:
                from modules.motion_banner import MotionBannerConfig, banner_geometry, render_banner_clip, banner_instances
                for banner_index, banner in enumerate(banner_instances(MotionBannerConfig.from_dict(motion_banner))):
                    if banner.enabled:
                        out_w, out_h = tuple(video_size) if video_size else self.get_display_size(video_path)
                        clip_path = os.path.join(temporary, f"motion_banner_{banner_index}.mov")
                        render_banner_clip(banner, out_w, out_h, self.ffmpeg, clip_path, progress_cb)
                        rect = banner_geometry(banner, out_w, out_h)
                        # Pad a repeated cycle with transparency; the card animation stays identical.
                        repeat = banner.repeat_seconds >= banner.end - banner.start
                        extra_inputs.extend((["-stream_loop", "-1"] if repeat else []) + ["-i", clip_path])
                        cycle = banner.end - banner.start
                        source_label = f"[{next_input_idx}:v]"
                        if repeat:
                            # loop the visible clip, spacing each occurrence using timestamp remapping.
                            gap = banner.repeat_seconds - cycle
                            fps = 24
                            count = max(1, math.ceil(cycle * fps))
                            complex_parts.append(f"{source_label}setpts=PTS+floor(N/{count})*{gap:.6f}/TB+{banner.start:.6f}/TB[banner_v_{banner_index}]")
                        else:
                            complex_parts.append(f"{source_label}setpts=PTS+{banner.start:.6f}/TB[banner_v_{banner_index}]")
                        source_label = video_map if video_map.startswith("[") else f"[{video_map}]"
                        duration = banner.end - banner.start
                        enable = (f"gte(t\\,{banner.start:.6f})*lt(mod(t-{banner.start:.6f}\\,{banner.repeat_seconds:.6f})\\,{duration:.6f})"
                                  if repeat else f"between(t\\,{banner.start:.6f}\\,{banner.end:.6f})")
                        complex_parts.append(f"{source_label}[banner_v_{banner_index}]overlay=x={round(rect.x())}:y={round(rect.y())}:eof_action=pass:enable='{enable}':format=auto[banner_out_{banner_index}]")
                        video_map = f"[banner_out_{banner_index}]"
                        next_input_idx += 1

            if complex_parts:
                graph = ";".join(complex_parts)
                if background_path:
                    graph += ";" + audio_args[1]
                    audio_args = []
                vcodec_args = ["-filter_complex", graph, "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"]
            subtitle_index = 3 if background_path else 2
            cmd = [
                self.ffmpeg, "-y",
                "-i", video_path,
                "-i", dubbed_audio_path,
                *(["-i", background_path] if background_path else []),
                *(["-i", srt_path] if will_attach else []),
                *extra_inputs,
                "-map", video_map,
                "-map", audio_map,
                *(["-map", f"{subtitle_index}:s:0", "-c:s", "mov_text", "-metadata:s:s:0", "language=khm",
                   "-disposition:s:0", "default"] if will_attach else []),
                *vcodec_args,
                *audio_args,
                "-c:a", "aac",
                "-b:a", "192k",
                "-t", f"{target_duration:.6f}",
                "-ar", "48000",
                "-movflags", "+faststart",
                out_path,
            ]

            if progress_cb:
                progress_cb("Merging audio + video" + (" + subtitles" if will_burn else "") + "…")
            # Publish only a complete export/preview; preserve a previous result on failure.
            temporary_video = os.path.join(temporary, "complete" + os.path.splitext(out_path)[1])
            cmd[-1] = temporary_video
            _run(cmd, progress_cb)
            os.replace(temporary_video, out_path)

            if progress_cb:
                progress_cb(f"Export complete: {out_path}")
            return out_path

    def export_timeline_video(self, video_path, out_path, sound_effects=None, progress_cb=None,
                              *, srt_path=None, burn_subtitles=False, video_masks=None,
                              video_size=None, video_fit="fit", text_motion=None, product_promo=None, motion_banner=None,
                              caption_style="rounded_box_pop", caption_language="km",
                              caption_position=None, caption_ref_ratio=None):
        """Render sound editing over original audio, including silent source videos."""
        from modules.timeline_audio import validated_clips, media_has_audio, render_sound_mix
        clips = validated_clips(sound_effects)
        duration = max(self.get_duration(video_path), max((clip.end for clip in clips), default=0))
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="timeline_video_", dir=os.path.dirname(os.path.abspath(out_path))) as temp:
            mixed = os.path.join(temp, "audio.wav")
            base = video_path if media_has_audio(self.ffmpeg, video_path) else None
            render_sound_mix(self.ffmpeg, clips, duration, mixed, base_audio=base, progress_cb=progress_cb)
            return self.merge_audio_into_video(
                video_path, mixed, out_path, srt_path=srt_path, burn_subtitles=burn_subtitles,
                normalize_audio=False, video_masks=video_masks, video_size=video_size,
                video_fit=video_fit, text_motion=text_motion, product_promo=product_promo,
                motion_banner=motion_banner,
                caption_style=caption_style, caption_language=caption_language,
                caption_position=caption_position, caption_ref_ratio=caption_ref_ratio,
                progress_cb=progress_cb,
            )

    def preview_mask_frame(self, video_path, position=0, video_masks=None, progress_cb=None):
        """PNG bytes for the mask editor, using exactly the export filters."""
        if not math.isfinite(position) or position < 0:
            raise VideoProcessorError("Invalid preview position.")
        graph = mask_filter_graph(video_masks, ["scale=960:540:force_original_aspect_ratio=decrease"])
        proc = _run([self.ffmpeg, "-nostdin", "-v", "error", "-ss", f"{position:.3f}",
                     "-i", video_path, "-filter_complex", graph, "-map", "[masked]",
                     "-frames:v", "1", "-an", "-c:v", "png", "-f", "image2pipe", "pipe:1"])
        if not proc.stdout:
            raise VideoProcessorError("No frame at this time. Choose an earlier position.")
        return proc.stdout

    def export_masked_video(self, video_path, out_path, video_masks=None, progress_cb=None,
                            *, video_size=None, video_fit="fit"):
        """Standalone masking, retaining original audio without requiring TTS."""
        masks = validated_masks(video_masks)
        if not masks:
            raise VideoProcessorError("Add at least one enabled mask before exporting.")
        return self.export_formatted_video(video_path, out_path, video_masks=masks,
                                           video_size=video_size, video_fit=video_fit,
                                           progress_cb=progress_cb)

    def export_formatted_video(self, video_path, out_path, progress_cb=None,
                               *, video_size=None, video_fit="fit", video_masks=None):
        """Resize a video and retain its original audio; no generated voice needed."""
        from modules.video_formats import video_size_filters
        sizing_filters = video_size_filters(video_size, video_fit)
        masks = validated_masks(video_masks)
        out_path = os.path.abspath(out_path)
        if os.path.realpath(video_path) == os.path.realpath(out_path):
            raise VideoProcessorError("Choose an output different from the source video.")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="video_masks_", dir=os.path.dirname(out_path)) as temp:
            complete = os.path.join(temp, "complete.mp4")
            _run([self.ffmpeg, "-nostdin", "-y", "-i", video_path,
                  "-filter_complex", mask_filter_graph(masks, sizing_filters), "-map", "[masked]",
                  "-map", "0:a:0?", "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", complete], progress_cb)
            os.replace(complete, out_path)
        return out_path

    # ------------------------------------------------------------------ #
    def convert_audio(self, in_path: str, out_ext: str,
                       progress_cb: Optional[Callable[[str], None]] = None) -> str:
        """Convert an audio file to mp3 or wav for export."""
        out_path = os.path.join(EXPORT_DIR, f"{os.path.splitext(os.path.basename(in_path))[0]}.{out_ext}")
        cmd = [self.ffmpeg, "-y", "-i", in_path, out_path]
        _run(cmd, progress_cb)
        return out_path
