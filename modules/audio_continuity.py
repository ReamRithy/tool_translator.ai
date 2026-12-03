"""Conservative PCM joins: preserve quiet speech and pauses inside an utterance."""

import wave

import numpy as np


def trim_outer_silence(source, destination, guard_ms=60):
    """Remove only near-digital silence at the edges; keep a breathing margin.

    Never remove an interior pause. The -66 dBFS peak threshold is deliberately
    much lower than a typical voice activity threshold to retain quiet endings.
    """
    with wave.open(str(source), "rb") as audio:
        params = audio.getparams()
        if params.sampwidth != 2 or params.comptype != "NONE":
            raise ValueError("Speech joining requires 16-bit PCM WAV audio.")
        samples = np.frombuffer(audio.readframes(params.nframes), dtype="<i2")
    frames = samples.reshape(-1, params.nchannels)
    audible = np.flatnonzero(np.max(np.abs(frames.astype(np.int32)), axis=1) > 16)
    if not len(audible):
        raise ValueError("The voice clip contains no audible speech.")
    guard = round(params.framerate * guard_ms / 1000)
    start = max(0, int(audible[0]) - guard)
    end = min(len(frames), int(audible[-1]) + 1 + guard)
    trimmed = frames[start:end].copy()
    # A tiny fade removes boundary clicks without crossfading spoken syllables.
    fade = min(round(params.framerate * 0.003), len(trimmed) // 2)
    if fade:
        ramp = np.linspace(0, 1, fade)[:, None]
        trimmed[:fade] = np.rint(trimmed[:fade] * ramp).astype("<i2")
        trimmed[-fade:] = np.rint(trimmed[-fade:] * ramp[::-1]).astype("<i2")
    with wave.open(str(destination), "wb") as output:
        output.setparams(params)
        output.writeframes(trimmed.astype("<i2", copy=False).tobytes())
    return len(trimmed) / params.framerate


def append_silence(output, frames):
    """Write a long silent gap without allocating the whole gap in memory."""
    frame_bytes = output.getnchannels() * output.getsampwidth()
    while frames > 0:
        count = min(frames, 48000)
        output.writeframesraw(b"\x00" * (count * frame_bytes))
        frames -= count


def append_pcm(output, source):
    with wave.open(str(source), "rb") as clip:
        if (clip.getframerate(), clip.getnchannels(), clip.getsampwidth()) != (
            output.getframerate(), output.getnchannels(), output.getsampwidth()
        ):
            raise ValueError("Speech clips must have matching PCM formats.")
        while True:
            block = clip.readframes(48000)
            if not block:
                break
            output.writeframesraw(block)
        return clip.getnframes()
