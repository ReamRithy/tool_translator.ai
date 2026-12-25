"""Conservative PCM joins: preserve quiet speech and pauses inside an utterance."""

import wave

import numpy as np


def trim_outer_silence(source, destination, guard_ms=60, threshold=16):
    """Remove only near-digital silence at the edges; keep a breathing margin.

    Never remove an interior pause. The default -66 dBFS peak threshold (16) is
    deliberately low to retain quiet endings; pass a slightly higher threshold
    (e.g. 80 ~= -52 dBFS) when tightening multi-chunk TTS joins.
    """
    with wave.open(str(source), "rb") as audio:
        params = audio.getparams()
        if params.sampwidth != 2 or params.comptype != "NONE":
            raise ValueError("Speech joining requires 16-bit PCM WAV audio.")
        samples = np.frombuffer(audio.readframes(params.nframes), dtype="<i2")
    frames = samples.reshape(-1, params.nchannels)
    audible = np.flatnonzero(np.max(np.abs(frames.astype(np.int32)), axis=1) > threshold)
    if not len(audible):
        raise ValueError("The voice clip contains no audible speech.")
    guard = round(params.framerate * guard_ms / 1000)
    start = max(0, int(audible[0]) - guard)
    end = min(len(frames), int(audible[-1]) + 1 + guard)
    trimmed = frames[start:end].copy()
    # A tiny fade removes boundary clicks without crossfading spoken syllables.
    fade = min(round(params.framerate * 0.005), len(trimmed) // 2)
    if fade:
        ramp = np.linspace(0, 1, fade)[:, None]
        trimmed[:fade] = np.rint(trimmed[:fade] * ramp).astype("<i2")
        trimmed[-fade:] = np.rint(trimmed[-fade:] * ramp[::-1]).astype("<i2")
    with wave.open(str(destination), "wb") as output:
        output.setparams(params)
        output.writeframes(trimmed.astype("<i2", copy=False).tobytes())
    return len(trimmed) / params.framerate


def compact_dead_silence(source, destination, max_gap_ms=160, keep_gap_ms=65,
                         threshold=80, fade_ms=8):
    """Trim outer dead silence and shrink unnatural long interior silence gaps.

    Preserves short natural pauses (<= max_gap_ms) and quiet speech above threshold
    (~-52 dBFS by default). Adds smooth short fades at splice boundaries so joined
    TTS segments sound continuous instead of choppy with 0.8-1.0s holes.
    """
    with wave.open(str(source), "rb") as audio:
        params = audio.getparams()
        if params.sampwidth != 2 or params.comptype != "NONE":
            raise ValueError("Speech joining requires 16-bit PCM WAV audio.")
        raw = np.frombuffer(audio.readframes(params.nframes), dtype="<i2")
    frames = raw.reshape(-1, params.nchannels)
    sr = params.framerate
    win = max(1, round(sr * 0.01))
    nwin = len(frames) // win
    if nwin == 0:
        with wave.open(str(destination), "wb") as output:
            output.setparams(params)
            output.writeframes(frames.tobytes())
        return len(frames) / sr

    peaks = np.max(np.abs(frames[:nwin * win].reshape(nwin, win, params.nchannels).astype(np.int32)), axis=(1, 2))
    silent = peaks <= threshold
    if np.all(silent):
        raise ValueError("The voice clip contains no audible speech.")

    max_w = max(1, round(max_gap_ms / 10))
    keep_w = max(1, round(keep_gap_ms / 10))
    edge_w = max(1, round(25 / 10))
    fade = max(1, round(sr * fade_ms / 1000))

    pieces = []
    i = 0
    while i < nwin:
        j = i
        if not silent[i]:
            while j < nwin and not silent[j]:
                j += 1
            pieces.append(frames[i * win:j * win].copy())
        else:
            while j < nwin and silent[j]:
                j += 1
            length = j - i
            at_start = i == 0
            at_end = j == nwin
            if at_start:
                pad = min(length, edge_w)
                pieces.append(frames[(j - pad) * win:j * win].copy())
            elif at_end:
                pad = min(length, edge_w)
                pieces.append(frames[i * win:(i + pad) * win].copy())
            elif length > max_w:
                left_pad = keep_w // 2
                right_pad = keep_w - left_pad
                head = frames[i * win:(i + left_pad) * win].copy()
                tail = frames[(j - right_pad) * win:j * win].copy()
                fl = min(fade, len(head))
                if fl:
                    head[-fl:] = np.rint(head[-fl:] * np.linspace(1, 0, fl)[:, None]).astype("<i2")
                fr = min(fade, len(tail))
                if fr:
                    tail[:fr] = np.rint(tail[:fr] * np.linspace(0, 1, fr)[:, None]).astype("<i2")
                pieces.append(head)
                pieces.append(tail)
            else:
                pieces.append(frames[i * win:j * win].copy())
        i = j

    if nwin * win < len(frames) and not silent[-1]:
        pieces.append(frames[nwin * win:].copy())

    joined = np.concatenate(pieces, axis=0)
    with wave.open(str(destination), "wb") as output:
        output.setparams(params)
        output.writeframes(joined.astype("<i2", copy=False).tobytes())
    return len(joined) / sr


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
