"""Turn aligned speech words into short cues without inventing timestamps."""

from dataclasses import dataclass
import math
import re
import unicodedata


MAX_CUE_SECONDS = 6.0
MAX_CUE_WIDTH = 84  # Up to two lines of roughly 42 Latin / 21 wide characters.
_SENTENCE_END = re.compile(r'''[.!?。！？។៕…]+["'”’）)\]»]*$''')
_PHRASE_END = re.compile(r'''[,，、;；:：]+["'”’）)\]»]*$''')


@dataclass(frozen=True)
class TimedWord:
    start: float
    end: float
    word: str


def _width(text):
    return sum(0 if unicodedata.combining(char) else
               2 if unicodedata.east_asian_width(char) in ("W", "F") else 1 for char in text)


def _is_cjk(char):
    return "\u2e80" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff"


def merge_fragmented_cues(cues):
    """Join adjacent short fragments without crossing sentences or pauses.

    Whisper can return a separate segment for just a few Chinese characters.
    Keep their real outer word boundaries, text, and the usual cue limits.
    """
    merged = []
    for start, end, text in cues:
        if merged:
            prev_start, prev_end, prev_text = merged[-1]
            # Chinese/Japanese characters do not need an inserted word space.
            separator = "" if _is_cjk(prev_text[-1]) or _is_cjk(text[0]) else " "
            joined = prev_text + separator + text
            if (0 <= start - prev_end <= 0.3
                    and min(prev_end - prev_start, end - start) < 1.2
                    and end - prev_start <= MAX_CUE_SECONDS
                    and _width(joined) <= MAX_CUE_WIDTH
                    and not _SENTENCE_END.search(prev_text)):
                merged[-1] = (prev_start, end, joined)
                continue
        merged.append((start, end, text))
    return merged


def phrase_cues(text, start, end, words):
    """Return (start, end, text) cues at punctuation, pauses and word boundaries.

    Long segments require word alignment. Dividing a paragraph into equal time
    slices would give the appearance of shorter captions while losing speech sync.
    """
    if not text.strip():
        return []
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (start, end)) or start < 0 or end <= start:
        raise ValueError("Speech segment has invalid start/end timestamps.")
    words = [word for word in words if word.word.strip()]
    if not words:
        if end - start <= MAX_CUE_SECONDS and _width(text) <= MAX_CUE_WIDTH:
            return [(start, end, text.strip())]
        raise ValueError("Word timestamps are missing for a long speech segment. Transcribe again with word alignment enabled.")
    if any(not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (w.start, w.end))
           or w.start < 0 or w.end < w.start for w in words):
        raise ValueError("Speech engine returned invalid word timestamps.")
    if any(a.start > b.start for a, b in zip(words, words[1:])):
        raise ValueError("Speech engine returned word timestamps out of order.")
    if re.sub(r"\s+", "", "".join(w.word for w in words)) != re.sub(r"\s+", "", text):
        raise ValueError("Word alignment does not cover the complete transcript. Transcribe again to retain all speech.")

    cues, group = [], []

    def flush(next_start=None):
        if not group:
            return
        cue_start = group[0].start
        cue_end = max(w.end for w in group)
        if next_start is not None:
            cue_end = min(cue_end, next_start)
        if cue_end <= cue_start:
            return
        cues.append((cue_start, cue_end, "".join(w.word for w in group).strip()))
        group.clear()

    for word in words:
        if group:
            duration = word.end - group[0].start
            gap = word.start - max(w.end for w in group)
            length = _width("".join(w.word for w in group) + word.word)
            if duration > MAX_CUE_SECONDS or gap >= .7 or length > MAX_CUE_WIDTH:
                flush(word.start)
        group.append(word)
        duration = max(w.end for w in group) - group[0].start
        tail = word.word.rstrip()
        if _SENTENCE_END.search(tail) or (
                _PHRASE_END.search(tail) and (duration >= 2 or _width("".join(w.word for w in group)) >= 42)):
            flush()
    flush()
    if group:
        # Some engines assign punctuation or a final token zero duration.
        tail = "".join(w.word for w in group)
        if cues:
            s, e, body = cues[-1]
            cues[-1] = s, max(e, max(w.end for w in group)), body + tail
        elif end - start <= MAX_CUE_SECONDS:
            cues.append((start, end, text.strip()))
        else:
            raise ValueError("Speech engine did not provide usable word timing for this segment.")
    return cues
