"""Cached, parallel PCM preparation with speech anchored to subtitle windows."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import math
import os
from pathlib import Path
import subprocess
import tempfile
import wave

from modules.audio_continuity import append_pcm, append_silence, trim_outer_silence

SAMPLE_RATE = 48000
PREPARE_WORKERS = 4
# Fit automatically by default. Callers can still supply an explicit limit.
MAX_SYNC_TEMPO = None
FAST_SYNC_TEMPO = 2.5
CACHE_VERSION = 1


class SubtitleSyncError(RuntimeError):
    def __init__(self, message, issues=None):
        super().__init__(message)
        self.issues = issues or {}


def _frames(path):
    try:
        with wave.open(str(path), "rb") as audio:
            if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getcomptype()) != (SAMPLE_RATE, 1, 2, "NONE"):
                return 0
            frames = audio.getnframes()
            return frames if Path(path).stat().st_size >= 44 + frames * 2 else 0
    except (OSError, EOFError, wave.Error):
        return 0


def _fingerprint(path):
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise SubtitleSyncError("A voice clip is missing or unreadable. Generate the missing line again.") from exc
    return digest.hexdigest()


def _issue_message(prefix, issues):
    entries = sorted(issues.items())
    summary = "; ".join(f"row {row + 1}: {message}" for row, message in entries[:6])
    if len(entries) > 6:
        summary += f"; and {len(entries) - 6} more. See the affected rows in the table."
    return prefix + summary


def _run(ffmpeg, arguments):
    try:
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
             "-threads", "1", "-filter_threads", "1", *map(str, arguments)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SubtitleSyncError("Could not prepare a voice clip. Generate that line again or check FFmpeg.") from exc


def _prepare(source, digest, directory, ffmpeg):
    destination = directory / f"pcm{CACHE_VERSION}_{digest}.wav"
    if _frames(destination):
        return destination
    with tempfile.TemporaryDirectory(prefix="prepare_", dir=directory) as temporary:
        temporary = Path(temporary)
        decoded = temporary / "decoded.wav"
        trimmed = temporary / "trimmed.wav"
        if _frames(source):
            decoded = Path(source)
        else:
            _run(ffmpeg, ["-i", source, "-vn", "-ar", SAMPLE_RATE, "-ac", "1", "-c:a", "pcm_s16le", decoded])
        try:
            trim_outer_silence(decoded, trimmed)
        except (ValueError, OSError, wave.Error) as exc:
            raise SubtitleSyncError("The voice clip has no usable audio. Generate the line again.") from exc
        os.replace(trimmed, destination)
    return destination


def _tempo_chain(tempo):
    filters = []
    while tempo > 2:
        filters.append("atempo=2")
        tempo /= 2
    filters.append(f"atempo={tempo:.9f}")
    return ",".join(filters)


def _fit(prepared, digest, available_frames, directory, ffmpeg, max_tempo):
    frames = _frames(prepared)
    if frames <= available_frames:
        return prepared, 1.0
    required = frames / available_frames
    if max_tempo is not None and required > max_tempo:
        raise SubtitleSyncError(
            f"Speech is {frames / SAMPLE_RATE:.2f}s but its subtitle has only "
            f"{available_frames / SAMPLE_RATE:.2f}s ({required:.2f}x needed). "
            "Shorten this Khmer translation or increase Voice Speed, then regenerate the line."
        )
    destination = directory / f"fit{CACHE_VERSION}_{digest}_{available_frames}.wav"
    fitted_frames = _frames(destination)
    if 0 < fitted_frames <= available_frames:
        return destination, frames / fitted_frames
    # WSOLA may add a few frames. Leave a small margin, then verify rather
    # than cutting the ending or pushing subsequent lines later.
    margin = min(round(0.02 * SAMPLE_RATE), max(1, round(available_frames * 0.02)))
    tempo = frames / max(1, available_frames - margin)
    if max_tempo is not None:
        tempo = min(max_tempo, tempo)
    with tempfile.TemporaryDirectory(prefix="fit_", dir=directory) as temporary:
        adjusted = Path(temporary) / "adjusted.wav"
        # WSOLA atempo preserves natural pitch for moderate speedups, but drops
        # frames or hits a minimum buffer floor (~20ms) at extreme ratios.
        if max_tempo is not None or tempo <= 60.0:
            for _ in range(6):
                _run(ffmpeg, ["-i", prepared, "-af", _tempo_chain(tempo), "-c:a", "pcm_s16le", adjusted])
                fitted_frames = _frames(adjusted)
                if 0 < fitted_frames <= available_frames:
                    os.replace(adjusted, destination)
                    return destination, frames / fitted_frames
                if not fitted_frames or (max_tempo is not None and tempo >= max_tempo):
                    break
                tempo *= fitted_frames / available_frames * 1.003
                if max_tempo is not None:
                    tempo = min(max_tempo, tempo)
                elif tempo > 120.0:
                    break
        if max_tempo is None:
            exact_tempo = frames / max(1, available_frames - margin)
            for _ in range(3):
                _run(
                    ffmpeg,
                    ["-i", prepared, "-af", f"asetrate={SAMPLE_RATE}*{exact_tempo:.9f},aresample={SAMPLE_RATE}",
                     "-c:a", "pcm_s16le", adjusted],
                )
                fitted_frames = _frames(adjusted)
                if 0 < fitted_frames <= available_frames:
                    os.replace(adjusted, destination)
                    return destination, frames / fitted_frames
                if not fitted_frames:
                    break
                exact_tempo *= max(1.01, fitted_frames / available_frames * 1.01)
    raise SubtitleSyncError("Speech cannot fit this subtitle without cutting words. Shorten the translation and regenerate the line.")


def build_synced_track(segments, total_duration, out_path, ffmpeg, cache_dir,
                       progress_cb=None, max_tempo=MAX_SYNC_TEMPO):
    """segments: (start, end, path), in table order. No cue may drift or lose words."""
    notify = progress_cb or (lambda message: None)
    if not math.isfinite(total_duration) or total_duration <= 0:
        raise SubtitleSyncError("Invalid video duration.")
    if max_tempo is not None and (not math.isfinite(max_tempo) or max_tempo < 1):
        raise SubtitleSyncError("Invalid subtitle synchronization speed limit.")
    output_path = Path(out_path).resolve()
    if output_path.suffix.lower() != ".wav":
        raise SubtitleSyncError("Build the dubbed track as a WAV file.")
    cues = []
    issues = {}
    for row, (start, end, source) in enumerate(segments):
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            issues[row] = "Invalid subtitle start/end time."
            continue
        if Path(source).resolve() == output_path:
            raise SubtitleSyncError("The dubbed output must differ from the source clips.")
        cues.append((round(start * SAMPLE_RATE), round(end * SAMPLE_RATE), source, row))
    cues.sort(key=lambda cue: cue[0])
    total_frames = round(total_duration * SAMPLE_RATE)
    windows = []
    for position, (start, end, source, row) in enumerate(cues):
        next_start = cues[position + 1][0] if position + 1 < len(cues) else total_frames
        end = min(end, next_start, total_frames)
        if end <= start:
            issues[row] = "Subtitle has no available time (duplicate start, overlap, or beyond video end)."
        else:
            windows.append((start, end, source, row))
    if issues:
        raise SubtitleSyncError(_issue_message("Subtitle timing needs correction: ", issues), issues)
    if not windows:
        raise SubtitleSyncError("No subtitle voice clips to merge.")
    directory = Path(cache_dir)
    directory.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    digests = {source: _fingerprint(source) for _, _, source, _ in windows}
    sources = {digest: source for source, digest in digests.items()}
    prepared = {}
    with ThreadPoolExecutor(max_workers=min(PREPARE_WORKERS, len(sources))) as pool:
        futures = {pool.submit(_prepare, source, digest, directory, ffmpeg): digest
                   for digest, source in sources.items()}
        for future in as_completed(futures):
            digest = futures[future]
            try:
                prepared[digest] = future.result()
            except SubtitleSyncError as exc:
                for _, _, source, row in windows:
                    if digests[source] == digest:
                        issues[row] = str(exc)
    if issues:
        raise SubtitleSyncError(_issue_message("Voice preparation failed: ", issues), issues)

    # Fit independent cues concurrently, reusing repeated audio/window pairs.
    fits = {}
    groups = {}
    for start, end, source, row in windows:
        groups.setdefault((digests[source], end - start), []).append(row)
    with ThreadPoolExecutor(max_workers=min(PREPARE_WORKERS, len(groups))) as pool:
        futures = {pool.submit(_fit, prepared[digest], digest, frames, directory, ffmpeg, max_tempo): (digest, frames)
                   for digest, frames in groups}
        for future in as_completed(futures):
            key = futures[future]
            try:
                fits[key] = future.result()
            except SubtitleSyncError as exc:
                for row in groups[key]:
                    issues[row] = str(exc)
    if issues:
        raise SubtitleSyncError(_issue_message("Cannot synchronize subtitles: ", issues), issues)

    with tempfile.TemporaryDirectory(prefix="sync_track_", dir=output_path.parent) as temporary:
        assembled = Path(temporary) / "complete.wav"
        with wave.open(str(assembled), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(SAMPLE_RATE)
            cursor = 0
            for start, end, source, row in windows:
                adjusted, tempo = fits[digests[source], end - start]
                append_silence(output, start - cursor)
                cursor = start + append_pcm(output, adjusted)
                if cursor > end:
                    raise SubtitleSyncError(f"Row {row + 1} exceeds its subtitle window. No partial track was published.", {row: "Audio exceeds subtitle end."})
                notify(f"Subtitle {row + 1}/{len(segments)} synchronized: {start / SAMPLE_RATE:.3f}s, tempo {tempo:.2f}x, no timing drift")
                if tempo > FAST_SYNC_TEMPO:
                    notify(f"Subtitle {row + 1}: automatically fitted at {tempo:.2f}x. This line will sound fast; a shorter translation can improve readability.")
            append_silence(output, total_frames - cursor)
        os.replace(assembled, output_path)
    return str(output_path)
