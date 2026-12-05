"""Speech-only reference prompts for local voice conversion."""

import numpy as np


def speech_chunks(audio, sample_rate, *, seconds=8, max_seconds=30, notify=None):
    """Build a bounded speech prompt; report use of raw audio if VAD is unavailable."""
    audio = np.asarray(audio, dtype=np.float32)
    if not len(audio) or not np.isfinite(audio).all():
        raise ValueError("Voice audio is empty or contains invalid samples.")
    if float(np.sqrt(np.mean(audio ** 2))) < 1e-5:
        raise ValueError("Reference recording is silent.")
    selected = audio
    try:
        import librosa
        from faster_whisper.vad import get_speech_timestamps, VadOptions
        resampled = librosa.resample(audio, orig_sr=sample_rate, target_sr=16000)
        intervals = get_speech_timestamps(
            resampled, VadOptions(threshold=.55, min_speech_duration_ms=250,
                                 min_silence_duration_ms=200, speech_pad_ms=80), sampling_rate=16000,
        )
        if intervals:
            selected = np.concatenate([
                audio[round(item["start"] * sample_rate / 16000):round(item["end"] * sample_rate / 16000)]
                for item in intervals
            ])
        elif notify:
            notify("No clear speech detected in this reference; review the recording for music or noise.")
    except (ImportError, OSError, RuntimeError) as exc:
        if notify:
            notify("Speech detection unavailable; using the audible reference: " + str(exc).splitlines()[0][:120])
    # Uniform coverage is more representative than always taking the opening.
    limit = round(max_seconds * sample_rate)
    if len(selected) > limit:
        windows = 4
        size = limit // windows
        starts = np.linspace(0, len(selected) - size, windows).astype(int)
        selected = np.concatenate([selected[start:start + size] for start in starts])
    count = max(1, round(len(selected) / (seconds * sample_rate)))
    return [np.ascontiguousarray(chunk) for chunk in np.array_split(selected, count)
            if len(chunk) >= round(.15 * sample_rate)]
