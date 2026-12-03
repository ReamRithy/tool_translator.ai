"""Sentence boundaries and restrained, punctuation-led narration cues."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class SpeechCue:
    text: str = ""
    speed_factor: float = 1.0
    pitch_semitones: float = 0.0
    pause_ms: int = 0


# Keep closing dialogue quotes with the sentence. A decimal point is not a
# sentence boundary, and repeated punctuation/ellipses form one ending.
_BOUNDARY = re.compile(r'(?:[។៕!?？！…]+|(?<!\d)\.+|\.+(?!\d))[។៕.!?？！…]*[\"\'”’»]*|\n+')


def split_sentences(text: str) -> list[str]:
    sentences = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        end = match.end()
        sentence = text[start:end].strip()
        if sentence:
            sentences.append(sentence)
        start = end
    if text[start:].strip():
        sentences.append(text[start:].strip())
    return sentences


def story_cues(text: str, dramatic_pause_ms: int = 700) -> list[SpeechCue]:
    """Preserve the script; infer delivery from punctuation, never rewrite it.

    These are delivery hints rather than an emotion/meaning classifier. Native
    TTS still handles word stress and the intonation within each sentence.
    """
    cues = []
    blocks = text.split("|||")
    for block_index, block in enumerate(blocks):
        sentences = split_sentences(block)
        position = 0
        for index, sentence in enumerate(sentences):
            ending = sentence.rstrip('"\'”’» ')
            if ending.endswith(("?", "？")):
                factor, pitch = 0.96, 1.2
            elif ending.endswith(("!", "！")):
                factor, pitch = 1.04, 1.5
            elif ending.endswith(("…", "...")):
                factor, pitch = 0.90, -0.7
            else:
                factor, pitch = 0.97, -0.2
            cues.append(SpeechCue(sentence, factor, pitch))
            position = block.find(sentence, position) + len(sentence)
            # The synthesizer supplies sentence-final breathing. Do not add
            # a second pause at every sentence; retain paragraph/explicit cues.
            if index < len(sentences) - 1:
                following = block[position:]
                if following.lstrip(" \t").startswith("\n"):
                    cues.append(SpeechCue(pause_ms=360))
        if block_index < len(blocks) - 1:
            cues.append(SpeechCue(pause_ms=dramatic_pause_ms))
    return cues
