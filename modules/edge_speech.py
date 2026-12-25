"""Fast async Edge TTS client with Khmer cluster chunking and bounded retries."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import unicodedata
from xml.sax.saxutils import escape

import aiohttp
import edge_tts
from edge_tts.exceptions import (
    ConnectionClosedBeforeAudio,
    EdgeTTSException,
    IncompleteAudio,
    NoAudioReceived,
)

from modules.audio_continuity import trim_outer_silence
from modules.speech_pacing import split_sentences
from modules.speech_retry import VoiceRetryPolicy, current_speech_budget, retry_after_seconds
from modules.video_processor import _ffmpeg_bin

MAX_REQUEST_BYTES = 1800
RECOVERY_REQUEST_BYTES = 450
MIN_REQUEST_BYTES = 160
MAX_ATTEMPTS = 2
CHUNK_CONCURRENCY = 8
CONNECT_TIMEOUT_SEC = 4
RECEIVE_TIMEOUT_SEC = 8
SAVE_TIMEOUT_SEC = 12


class EdgeSpeechError(RuntimeError):
    def __init__(self, message, *, service_unavailable=False, failure_kind="", retry_after=None, interrupted=False):
        super().__init__(message)
        self.service_unavailable = service_unavailable
        self.failure_kind = failure_kind
        self.retry_after = retry_after
        self.interrupted = interrupted


def clean_speech_text(text):
    text = unicodedata.normalize("NFC", text or "")
    cleaned = []
    for ch in text:
        code = ord(ch)
        if ch.isspace() or ch == "\u200b":
            cleaned.append(" ")
        elif 0x20 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF:
            if unicodedata.category(ch) != "Cf":
                cleaned.append(ch)
    normalized = " ".join("".join(cleaned).split())
    if not any(unicodedata.category(c)[0] in "LN" for c in normalized):
        raise EdgeSpeechError("Please enter words to read. The text contains only spaces or symbols.")
    return normalized


def split_speech_text(text, max_bytes=MAX_REQUEST_BYTES):
    """Split text within UTF-8 XML byte budget while keeping Khmer clusters intact."""
    if max_bytes < 32:
        raise ValueError("Speech request size must be at least 32 bytes.")
    text = clean_speech_text(text)
    clusters = []
    for ch in text:
        if clusters and (unicodedata.category(ch).startswith("M") or clusters[-1].endswith("\u17d2")):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    sizes = [len(escape(cluster).encode("utf-8")) for cluster in clusters]
    if any(size > max_bytes for size in sizes):
        raise EdgeSpeechError("The text contains an unusually long character sequence. Please check the pasted text.")

    chunks = []
    start = 0
    while start < len(clusters):
        end, used, boundary = start, 0, None
        while end < len(clusters) and used + sizes[end] <= max_bytes:
            used += sizes[end]
            if clusters[end] in {" ", "\u17d4", "\u17d5", ".", "!", "?", ";", ":", ",", "\n"}:
                boundary = end + 1
            end += 1
        split_at = boundary if (end < len(clusters) and boundary is not None and boundary > start) else end
        chunk = "".join(clusters[start:split_at]).strip()
        if chunk and any(unicodedata.category(c)[0] in "LN" for c in chunk):
            chunks.append(chunk)
        start = split_at
    return chunks


def _khmer_clusters(text):
    clusters = []
    for ch in text:
        if clusters and (unicodedata.category(ch).startswith("M") or clusters[-1].endswith("\u17d2")):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


_KHMER_SPLIT_WORDS = (
    "ប៉ុន្តែ", "ដោយសារ", "ប្រសិន", "បន្ទាប់", "ស្រាប់តែ", "ជាមួយ",
    "ដើម្បី", "ភ្លាម", "រហូត", "កំពុង", "ព្រោះ", "ហើយ", "ដែល",
    "ត្រូវ", "របស់", "ក្នុង", "និង", "បាន", "មិន", "ដោយ", "ក៏",
    "នៅ", "ពី", "ទៅ",
)


def _split_phrase_halves(text):
    """Split a phrase into two intact halves (preferring spaces or Khmer word boundaries)."""
    text = (text or "").strip()
    if not text:
        return []
    words = text.split()
    if len(words) >= 2:
        mid_chars = len(text) / 2.0
        best_idx, best_diff, acc = 1, float("inf"), 0
        for i, word in enumerate(words[:-1], 1):
            acc += len(word) + 1
            diff = abs(acc - mid_chars)
            if diff < best_diff:
                best_diff = diff
                best_idx = i
        left = " ".join(words[:best_idx]).strip()
        right = " ".join(words[best_idx:]).strip()
        if left and right:
            return [left, right]
    # Prefer common Khmer connector/word boundaries near the middle before falling back
    # to orthographic cluster halving, so words stay intact for natural pronunciation.
    mid_pos = len(text) / 2.0
    best_pos, best_dist = None, float("inf")
    min_pos = max(2, int(len(text) * 0.22))
    max_pos = min(len(text) - 2, int(len(text) * 0.78))
    for marker in _KHMER_SPLIT_WORDS:
        start = min_pos
        while True:
            idx = text.find(marker, start, max_pos + len(marker))
            if idx == -1 or idx >= max_pos:
                break
            dist = abs(idx - mid_pos)
            if dist < best_dist:
                best_dist = dist
                best_pos = idx
            start = idx + 1
    if best_pos is not None:
        left = text[:best_pos].strip()
        right = text[best_pos:].strip()
        if (left and right
                and right[0] != "\u17d2"
                and not unicodedata.category(right[0]).startswith("M")
                and any(unicodedata.category(c)[0] in "LN" for c in left)
                and any(unicodedata.category(c)[0] in "LN" for c in right)):
            return [left, right]
    clusters = _khmer_clusters(text)
    if len(clusters) < 4:
        return []
    mid = len(clusters) // 2
    left = "".join(clusters[:mid]).strip()
    right = "".join(clusters[mid:]).strip()
    if (left and right
            and any(unicodedata.category(c)[0] in "LN" for c in left)
            and any(unicodedata.category(c)[0] in "LN" for c in right)):
        return [left, right]
    return []


def _recovery_chunks(text, *, allow_small=False):
    sentences = [p for p in split_sentences(text) if any(unicodedata.category(c)[0] in "LN" for c in p)]
    if len(sentences) > 1:
        return sentences
    size = len(escape(text).encode("utf-8"))
    if size > MIN_REQUEST_BYTES:
        return split_speech_text(text, RECOVERY_REQUEST_BYTES if size > RECOVERY_REQUEST_BYTES else MIN_REQUEST_BYTES)
    if allow_small:
        return _split_phrase_halves(text)
    return []


def _classify_error(exc, voice, attempt):
    interrupted = isinstance(exc, (ConnectionClosedBeforeAudio, IncompleteAudio))
    no_audio = isinstance(exc, NoAudioReceived) and not interrupted
    rate_limited = isinstance(exc, aiohttp.ClientResponseError) and exc.status == 429
    access_denied = isinstance(exc, aiohttp.ClientResponseError) and exc.status in {401, 403}
    retry_after = (
        retry_after_seconds((exc.headers or {}).get("Retry-After"))
        if isinstance(exc, aiohttp.ClientResponseError)
        else None
    )
    server_wait = isinstance(exc, aiohttp.ClientResponseError) and exc.status >= 500 and retry_after is not None
    if access_denied:
        detail = f"The Edge speech service denied access (HTTP {exc.status}). Check service access, proxy or firewall settings."
        kind = "auth"
    elif rate_limited:
        detail = "The speech service is rate-limiting requests (HTTP 429). Completed audio is saved; try the missing lines later."
        kind = "rate_limit"
    elif interrupted:
        detail = (
            "Microsoft closed the connection before complete speech arrived. "
            "Completed lines are saved; Generate Voice can retry the missing lines."
        )
        kind = "connection"
    elif no_audio:
        detail = (
            "Microsoft completed this request without audio. The selected voice may be "
            "temporarily unavailable or unable to read this passage. "
            "Other subtitle lines can still be generated; retry or edit this line."
        )
        kind = "no_audio"
    elif isinstance(exc, asyncio.TimeoutError):
        detail = "The speech request timed out. Check your connection and try again."
        kind = "connection"
    else:
        detail = "Could not reach the speech service. Check your internet connection, proxy or firewall."
        kind = "connection"
    return (
        EdgeSpeechError(
            f"Online speech failed for {voice} after {attempt + 1} "
            f"{'attempt' if attempt == 0 else 'attempts'}. {detail}",
            service_unavailable=True,
            failure_kind=kind,
            retry_after=retry_after,
            interrupted=interrupted,
        ),
        no_audio,
        rate_limited or server_wait or access_denied,
    )


async def _save_part(text, voice, rate, destination, notify, pitch="+0Hz", semaphore=None):
    budget = current_speech_budget()
    max_attempts = budget.max_attempts if budget is not None else MAX_ATTEMPTS

    async def _run_attempts():
        for attempt in range(max_attempts):
            destination.unlink(missing_ok=True)
            try:
                communicate = edge_tts.Communicate(
                    text,
                    voice,
                    rate=rate,
                    pitch=pitch,
                    connect_timeout=CONNECT_TIMEOUT_SEC,
                    receive_timeout=RECEIVE_TIMEOUT_SEC,
                    max_retries=0,
                )
                await asyncio.wait_for(communicate.save(str(destination)), timeout=SAVE_TIMEOUT_SEC)
                if not destination.is_file() or destination.stat().st_size < 512:
                    raise NoAudioReceived("The service returned an empty audio file.")
                return
            except (EdgeTTSException, aiohttp.ClientError, asyncio.TimeoutError, ConnectionError) as exc:
                destination.unlink(missing_ok=True)
                err, no_audio, immediate_stop = _classify_error(exc, voice, attempt)
                split_now = no_audio and len(_recovery_chunks(text)) > 1
                if attempt == max_attempts - 1 or split_now or immediate_stop:
                    raise err from exc
                delay = max(0.08, VoiceRetryPolicy().delay(err, attempt + 1))
                notify(f"Speech retry ({attempt + 2}/{max_attempts})…")
                await asyncio.sleep(delay)
            except ValueError as exc:
                raise EdgeSpeechError(f"Invalid speech request: {exc}") from exc

    if semaphore is not None:
        async with semaphore:
            await _run_attempts()
    else:
        await _run_attempts()


async def _save_phrase_tree(phrase, voice, rate, pitch, temp, name, notify, semaphore, depth=0):
    part = temp / f"{name}.mp3"
    budget = current_speech_budget()
    try:
        await _save_part(phrase, voice, rate, part, notify, pitch, semaphore=semaphore)
        return [part]
    except EdgeSpeechError as exc:
        can_split_no_audio = exc.failure_kind == "no_audio"
        can_split_interrupted = bool(exc.interrupted) and (
            (budget is not None and budget.split_on_interrupted) or (budget is None and depth >= 0)
        )
        if not (can_split_no_audio or can_split_interrupted) or depth >= 3:
            raise
        smaller = _recovery_chunks(phrase, allow_small=can_split_interrupted)
        if len(smaller) < 2:
            raise
        notify("Recovering passage in shorter phrases…")
        tasks = [
            asyncio.create_task(
                _save_phrase_tree(sub, voice, rate, pitch, temp, f"{name}_{idx:05d}", notify, semaphore, depth + 1)
            )
            for idx, sub in enumerate(smaller)
        ]
        nested = await asyncio.gather(*tasks)
        parts = []
        for group in nested:
            parts.extend(group)
        return parts


def _prepare_part_wav(args):
    index, part, temp = args
    decoded = temp / f"decoded_{index:05d}.wav"
    joined = temp / f"joined_{index:05d}.wav"
    try:
        subprocess.run(
            [_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
             "-i", str(part), "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(decoded)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        trim_outer_silence(decoded, joined, guard_ms=22, threshold=80)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise EdgeSpeechError("Could not prepare a complete speech passage for joining.") from exc
    return joined


def _assemble_edge_parts(parts, destination, temp):
    if len(parts) == 1:
        parts[0].replace(destination)
        return
    workers = min(CHUNK_CONCURRENCY, len(parts))
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            prepared = list(pool.map(_prepare_part_wav, [(i, p, temp) for i, p in enumerate(parts)]))
    else:
        prepared = [_prepare_part_wav((0, parts[0], temp))]
    playlist = temp / "parts.txt"
    playlist.write_text("".join(f"file '{part.name}'\n" for part in prepared), encoding="ascii")
    assembled = temp / "complete.mp3"
    try:
        subprocess.run(
            [_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
             "-f", "concat", "-safe", "1", "-i", str(playlist),
             "-c:a", "libmp3lame", "-b:a", "192k", str(assembled)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.CalledProcessError as exc:
        raise EdgeSpeechError("Could not assemble speech audio: " + exc.stderr.decode(errors="replace")[-400:]) from exc
    except subprocess.TimeoutExpired as exc:
        raise EdgeSpeechError("Assembling the speech audio timed out. Please try a shorter text.") from exc
    except OSError as exc:
        raise EdgeSpeechError("Could not start FFmpeg to assemble speech. Reinstall imageio-ffmpeg or configure FFmpeg.") from exc
    if not assembled.is_file() or assembled.stat().st_size < 512:
        raise EdgeSpeechError("The speech service produced no playable audio.")
    assembled.replace(destination)


def synthesize_edge(text, voice, rate, out_path, progress_cb=None, *, pitch="+0Hz"):
    """Synthesize text into a single complete MP3 without redundant FFmpeg work."""
    chunks = split_speech_text(text)
    notify = progress_cb or (lambda _msg: None)
    destination = Path(out_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="edge_speech_", dir=destination.parent) as directory:
        temp = Path(directory)

        async def _synthesize():
            budget = current_speech_budget()
            concurrency = min(CHUNK_CONCURRENCY, budget.max_concurrency) if budget else CHUNK_CONCURRENCY
            semaphore = asyncio.Semaphore(concurrency)
            tasks = []
            for idx, chunk in enumerate(chunks):
                notify(f"Generating Khmer speech {idx + 1}/{len(chunks)} ({voice})…")
                tasks.append(
                    asyncio.create_task(
                        _save_phrase_tree(chunk, voice, rate, pitch, temp, f"part_{idx:05d}", notify, semaphore)
                    )
                )
            nested = await asyncio.gather(*tasks)
            return [p for group in nested for p in group]

        parts = asyncio.run(_synthesize())
        _assemble_edge_parts(parts, destination, temp)


def synthesize_edge_segments(segments, progress_cb=None, *, max_concurrency=CHUNK_CONCURRENCY):
    """Synthesize multiple independent Edge TTS segments concurrently in one loop."""
    if not segments:
        return
    notify = progress_cb or (lambda _msg: None)
    prepared = []
    for idx, (text, voice, rate, pitch, out_path, label) in enumerate(segments):
        chunks = split_speech_text(text)
        dest = Path(out_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        prepared.append((idx, chunks, voice, rate, pitch, dest, label))

    base_dir = prepared[0][5].parent
    with tempfile.TemporaryDirectory(prefix="edge_batch_", dir=base_dir) as directory:
        temp = Path(directory)

        async def _run_all():
            budget = current_speech_budget()
            concurrency = max(1, max_concurrency)
            if budget is not None:
                concurrency = min(concurrency, budget.max_concurrency)
            semaphore = asyncio.Semaphore(concurrency)

            async def _run_one(item_idx, chunks, voice, rate, pitch, label):
                if label:
                    notify(label)
                tasks = [
                    asyncio.create_task(
                        _save_phrase_tree(
                            chunk, voice, rate, pitch, temp,
                            f"seg_{item_idx:05d}_part_{c_idx:03d}", notify, semaphore,
                        )
                    )
                    for c_idx, chunk in enumerate(chunks)
                ]
                nested = await asyncio.gather(*tasks)
                return [p for group in nested for p in group]

            tasks = [
                asyncio.create_task(_run_one(idx, chunks, voice, rate, pitch, label))
                for idx, chunks, voice, rate, pitch, _, label in prepared
            ]
            return await asyncio.gather(*tasks)

        part_groups = asyncio.run(_run_all())
        for (_, _, _, _, _, dest, _), parts in zip(prepared, part_groups):
            _assemble_edge_parts(parts, dest, temp)
