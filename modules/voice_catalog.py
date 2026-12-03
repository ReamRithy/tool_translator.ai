"""Selectable Khmer voices and their actual synthesis providers."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Voice:
    engine: str
    speaker: str
    gender: str = "unknown"


# Microsoft publishes these exact Khmer voice IDs. Do not rename another
# speaker to Nimol or create extra voices using pitch/rate offsets.
VOICES = {
    "Piseth (ប្រុស)": Voice("edge-tts", "km-KH-PisethNeural", "male"),
    "Sreymom (ស្រី)": Voice("edge-tts", "km-KH-SreymomNeural", "female"),
}
DEFAULT_VOICE = next(iter(VOICES))


def voice_for(label):
    try:
        return VOICES[label]
    except KeyError:
        raise ValueError("Choose an available voice from the voice menu.") from None


def speaker_voices(selected, speakers):
    """Keep speaker 1 on the selected voice; use distinct voices in its provider."""
    engine = voice_for(selected).engine
    pool = [selected] + [label for label, voice in VOICES.items()
                         if voice.engine == engine and label != selected]
    assigned = {}
    for speaker in speakers:
        if speaker and speaker not in assigned:
            assigned[speaker] = pool[len(assigned) % len(pool)]
    return [assigned.get(speaker, selected) for speaker in speakers]
