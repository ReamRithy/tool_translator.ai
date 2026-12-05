"""Restore source sounds outside dubbed dialogue, with short click-free fades."""

from contextlib import ExitStack
import math
from pathlib import Path
import re
import subprocess
import tempfile
import wave


def is_sound_cue(text):
    """Only explicit sound annotations; never guess that spoken dialogue is noise."""
    parts = re.findall(r"\[([^\]]+)\]|\(([^)]+)\)|【([^】]+)】|（([^）]+)）", text)
    remainder = re.sub(r"\[[^\]]+\]|\([^)]+\)|【[^】]+】|（[^）]+）", "", text)
    if not parts or remainder.strip():
        return False
    labels = r"\b(?:screams?|screaming|grunts?|grunting|groans?|groaning|laughs?|laughing|laughter|crying|sobbing|fighting|fight|punches|gunshots?|explosions?|music|sfx|sound effects?)\b|惨叫|尖叫|呻吟|笑声|哭声|打斗|枪声|爆炸|音乐|ស្រែក|សើច|យំ|ប្រយុទ្ធ|តន្ត្រី"
    return all(re.search(labels, "".join(part), re.IGNORECASE) for part in parts)


def validated_ranges(ranges):
    """Sorted union; fail before doing audio work on malformed timestamps."""
    result = []
    for start, end in ranges:
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError("Original audio ranges need finite times with 0 <= start < end.")
        result.append((float(start), float(end)))
    merged = []
    for start, end in sorted(result):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def restore_original_audio(video, background, ffmpeg, output, duration, *,
                           dialogue_intervals=None, original_ranges=(), progress_cb=None):
    """Build a stereo bed: source in selected ranges, separated background elsewhere.

    None disables automatic gap restoration; [] restores the entire source.
    Explicit original ranges take priority even if a dialogue cue overlaps them.
    Process bounded PCM blocks so long videos do not fill RAM.
    """
    import numpy as np

    ranges = list(validated_ranges(original_ranges))
    if dialogue_intervals is not None:
        cursor = 0.0
        for start, end in validated_ranges(dialogue_intervals):
            if start > cursor:
                ranges.append((cursor, min(start, duration)))
            cursor = max(cursor, end)
            if cursor >= duration:
                break
        if cursor < duration:
            ranges.append((cursor, duration))
    ranges = validated_ranges((start, min(end, duration)) for start, end in ranges
                              if start < duration)
    rate = 44100
    if progress_cb:
        progress_cb("Keeping original fight sounds, reactions and selected dialogue…")
    with tempfile.TemporaryDirectory(prefix="original_audio_", dir=Path(output).parent) as temporary:
        decoded = str(Path(temporary) / "source.wav")
        result = subprocess.run(
            [ffmpeg, "-nostdin", "-y", "-i", str(video), "-map", "0:a:0", "-vn",
             "-ar", str(rate), "-ac", "2", "-c:a", "pcm_s16le", decoded],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            raise ValueError("Could not restore original audio. " + result.stderr.decode(errors="replace")[-1000:])
        with ExitStack() as stack:
            source = stack.enter_context(wave.open(decoded, "rb"))
            bed = stack.enter_context(wave.open(str(background), "rb")) if background else None
            if bed and (bed.getframerate(), bed.getnchannels(), bed.getsampwidth()) != (rate, 2, 2):
                raise ValueError("Separated background must be stereo 44.1 kHz 16-bit PCM.")
            target = stack.enter_context(wave.open(str(output), "wb"))
            target.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            offset = 0
            active = 0
            while raw := source.readframes(65536):
                samples = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32)
                count = len(samples)
                base = np.zeros_like(samples)
                if bed:
                    block = np.frombuffer(bed.readframes(count), dtype="<i2").reshape(-1, 2)
                    base[:len(block)] = block
                times = (offset + np.arange(count)) / rate
                weight = np.zeros(count, dtype=np.float32)
                while active < len(ranges) and ranges[active][1] <= offset / rate:
                    active += 1
                for start, end in ranges[active:]:
                    if start >= (offset + count) / rate:
                        break
                    # Fade inside the preserved interval, keeping dialogue suppressed.
                    fade_in = np.clip((times - start) / .015, 0, 1) if start > 0 else 1
                    fade_out = np.clip((end - times) / .015, 0, 1) if end < duration else 1
                    weight = np.maximum(weight, np.minimum(fade_in, fade_out))
                mixed = base + (samples - base) * weight[:, None]
                target.writeframes(np.clip(np.rint(mixed), -32768, 32767).astype("<i2").tobytes())
                offset += count
    return str(output)
