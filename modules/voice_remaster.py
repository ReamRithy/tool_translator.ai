"""Consistent narration loudness and a softly ducked background for repaired dubs."""

import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from modules.video_processor import VideoProcessorError


def _run(ffmpeg, args):
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-y", *map(str, args)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise VideoProcessorError("Could not master dubbed audio: " + result.stderr.decode(errors="replace")[-1800:])
    return result


def master_narration(ffmpeg, source, output, progress_cb=None):
    """Two-pass loudness adjustment. Preserve pitch, speed and the complete phrase."""
    source, output = Path(source).resolve(), Path(output).resolve()
    if source == output:
        raise VideoProcessorError("Mastered narration must differ from its source.")
    if progress_cb:
        progress_cb("Measuring narration loudness…")
    result = _run(ffmpeg, ["-i", source, "-vn", "-af",
                          "loudnorm=I=-16:TP=-1.5:LRA=7:print_format=json", "-f", "null", "-"])
    log = result.stderr.decode(errors="replace")
    try:
        measured = json.loads(log[log.rfind("{"):log.rfind("}") + 1])
        for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset"):
            if not math.isfinite(float(measured[key])):
                raise ValueError("silent or invalid narration")
    except (ValueError, KeyError, TypeError) as exc:
        raise VideoProcessorError("Narration is silent or its loudness could not be measured.") from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    filters = (
        "loudnorm=I=-16:TP=-1.5:LRA=7:linear=true:"
        f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
        f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
        f"offset={measured['target_offset']},aresample=48000"
    )
    if progress_cb:
        progress_cb("Setting consistent narration volume without changing its voice…")
    with tempfile.TemporaryDirectory(prefix="voice_master_", dir=output.parent) as temporary:
        complete = Path(temporary) / "complete.wav"
        _run(ffmpeg, ["-i", source, "-vn", "-af", filters, "-ac", "2", "-c:a", "pcm_s16le", complete])
        os.replace(complete, output)
    return str(output)


def mix_narration(ffmpeg, voice, background, output, duration, background_volume=.45, progress_cb=None):
    """Duck only the sound bed while narration speaks, retaining effects in gaps."""
    if not math.isfinite(duration) or duration <= 0:
        raise VideoProcessorError("Dubbed duration must be positive and finite.")
    if not math.isfinite(background_volume) or not 0 <= background_volume <= 1:
        raise VideoProcessorError("Background volume must be between 0 and 1.")
    output = Path(output).resolve()
    if output in [Path(p).resolve() for p in (voice, background) if p]:
        raise VideoProcessorError("Mixed audio must differ from its input tracks.")
    output.parent.mkdir(parents=True, exist_ok=True)
    if progress_cb:
        progress_cb("Mixing clear narration with music and scene sounds…")
    with tempfile.TemporaryDirectory(prefix="dub_mix_", dir=output.parent) as temporary:
        complete = Path(temporary) / "complete.wav"
        if background and background_volume:
            graph = (
                f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={duration:.6f},"
                "asplit=2[narration][sidechain];"
                f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={background_volume:.6f},"
                f"apad=whole_dur={duration:.6f}[bed];"
                "[bed][sidechain]sidechaincompress=threshold=0.03:ratio=4:attack=15:release=250:"
                "makeup=1:link=average[ducked];"
                "[narration][ducked]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0,"
                "alimiter=limit=0.89:level=0:latency=1[mix]"
            )
            args = ["-i", voice, "-i", background, "-filter_complex", graph, "-map", "[mix]"]
        else:
            args = ["-i", voice, "-af", f"apad=whole_dur={duration:.6f},alimiter=limit=0.89:level=0:latency=1"]
        _run(ffmpeg, [*args, "-t", f"{duration:.6f}", "-ar", "48000", "-ac", "2",
                      "-c:a", "pcm_s16le", complete])
        os.replace(complete, output)
    return str(output)


def replace_video_audio(ffmpeg, video, audio, output, duration, progress_cb=None):
    """Copy the visual/subtitle streams and publish only a complete repaired video."""
    output = Path(output).resolve()
    if output in (Path(video).resolve(), Path(audio).resolve()):
        raise VideoProcessorError("Choose a repaired video different from the original files.")
    if not math.isfinite(duration) or duration <= 0:
        raise VideoProcessorError("Video duration must be positive and finite.")
    output.parent.mkdir(parents=True, exist_ok=True)
    if progress_cb:
        progress_cb("Saving repaired video with its original picture and subtitles…")
    with tempfile.TemporaryDirectory(prefix="dub_repair_", dir=output.parent) as temporary:
        complete = Path(temporary) / "complete.mp4"
        _run(ffmpeg, ["-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0", "-map", "0:s?",
                      "-map_metadata", "0", "-map_chapters", "0", "-c:v", "copy", "-c:s", "copy",
                      "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-t", f"{duration:.6f}",
                      "-movflags", "+faststart", complete])
        os.replace(complete, output)
    return str(output)
