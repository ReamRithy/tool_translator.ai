"""Fast parallel subtitle voice batcher with atomic file caching."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from time import monotonic, sleep
import weakref

from modules.speech_retry import VoiceRetryPolicy
from modules.voice_catalog import profile_cache_identity
from modules.text_to_speech import (
    AUDIO_DIR,
    SpeechServiceUnavailable,
    TTSResult,
    TextToSpeech,
    TextToSpeechError,
)

CACHE_DIR = Path(AUDIO_DIR) / "subtitle_cache"
CACHE_VERSION = 3
MAX_WORKERS = 8
DEFAULT_WORKERS = 8
INITIAL_EDGE_WORKERS = 8
KIRI_WORKERS = 2

_cache_locks = weakref.WeakValueDictionary()
_cache_locks_guard = threading.Lock()


def _cache_lock(path: Path) -> threading.Lock:
    with _cache_locks_guard:
        key = str(path.resolve())
        lock = _cache_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _cache_locks[key] = lock
        return lock


@dataclass
class VoiceBatchResult:
    audio_paths: list
    errors: dict
    reused: int = 0
    recovered: int = 0
    deferred: set = field(default_factory=set)
    attempts: dict = field(default_factory=dict)
    report_path: str = ""
    voices: list = field(default_factory=list)
    speakers: list = field(default_factory=list)


def _usable_audio(path) -> bool:
    try:
        p = Path(path)
        if p.stat().st_size < 512:
            return False
        with p.open("rb") as f:
            header = f.read(12)
        return (
            header.startswith(b"ID3")
            or (len(header) >= 2 and header[0] == 255 and (header[1] & 224) == 224)
            or (header[:4] == b"RIFF" and header[8:12] == b"WAVE")
        )
    except (OSError, TypeError, IndexError):
        return False


def _cache_key(text, voice_label, speed, pitch, engine, mode, api_key, rejected_key=None) -> tuple[str, str]:
    key_hash = ""
    if engine in {"kiri-tts", "kiri-clone"} and api_key:
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    elif engine == "khmer-vits":
        from modules.khmer_vits import CACHE_ID
        key_hash = hashlib.sha256(str(CACHE_ID).encode("utf-8")).hexdigest()[:12]
    elif engine == "azure-tts":
        from modules.azure_speech import credentials
        az_key, az_region = credentials()
        key_hash = hashlib.sha256(f"{az_region}:{az_key}".encode("utf-8")).hexdigest()[:12]
    identity = profile_cache_identity(voice_label)
    ext = ".wav" if engine in {"khmer-vits", "azure-tts", "openvoice-clone", "seed-vc-clone"} else ".mp3"
    payload = "|".join([
        f"v{CACHE_VERSION}", text, voice_label,
        f"{float(speed):.3f}", f"{float(pitch):.2f}",
        engine, mode, key_hash,
    ])
    if identity:
        payload += "|" + identity
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"{digest}{ext}", ext


def _write_single_clip(tts, text, voice_label, speed, pitch, path: Path, ext: str, force: bool, notify) -> bool:
    lock = _cache_lock(path)
    with lock:
        if not force and _usable_audio(path):
            return False
        temp_fd, temp_name = tempfile.mkstemp(prefix="voice_tmp_", suffix=ext, dir=path.parent)
        os.close(temp_fd)
        temp_path = Path(temp_name)
        try:
            if isinstance(tts, TextToSpeech):
                tts.generate(text, voice_label, speed, pitch, str(temp_path), notify, measure_duration=False)
            else:
                tts.generate(text, voice_label, speed, pitch, str(temp_path), notify)
            if not _usable_audio(temp_path):
                raise SpeechServiceUnavailable("The speech service returned an incomplete audio file.", failure_kind="no_audio")
            temp_path.replace(path)
            return True
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass


def generate_voice_batch(
    texts,
    tts,
    voice_label,
    speed=1.0,
    pitch=0.0,
    progress_cb=None,
    *,
    cache_dir=None,
    force=False,
    max_workers=None,
    retry_policy=None,
    voice_labels=None,
):
    """Synthesize unique subtitle lines concurrently and cache completed clips immediately."""
    notify = progress_cb or (lambda _msg: None)
    directory = Path(cache_dir) if cache_dir is not None else CACHE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    texts = [(t or "").strip() for t in texts]
    result = VoiceBatchResult([None] * len(texts), {})
    labels = list(voice_labels) if voice_labels is not None else [voice_label] * len(texts)
    if len(labels) != len(texts):
        raise TextToSpeechError("Each subtitle must have exactly one assigned voice.")
    result.voices = labels

    if not getattr(tts, "api_key", "") and getattr(tts, "engine", "") in {"kiri-tts", "kiri-clone"}:
        from modules.text_to_speech import _load_kiri_key_from_db
        tts.api_key = _load_kiri_key_from_db() or os.environ.get("KIRI_API_KEY", "")

    policy = retry_policy or VoiceRetryPolicy()
    try:
        worker_cap = int(max_workers) if max_workers is not None else DEFAULT_WORKERS
    except (TypeError, ValueError):
        worker_cap = DEFAULT_WORKERS
    worker_cap = max(1, min(MAX_WORKERS, worker_cap))

    groups: dict[tuple[str, str], tuple[Path, str, list[int]]] = {}
    for idx, text in enumerate(texts):
        if not text:
            continue
        label = labels[idx]
        eff_engine = tts.effective_engine(label) if isinstance(tts, TextToSpeech) else getattr(tts, "engine", "edge-tts")
        filename, ext = _cache_key(
            text, label, speed, pitch, eff_engine,
            getattr(tts, "engine", eff_engine),
            getattr(tts, "api_key", ""),
            getattr(tts, "_kiri_rejected_key", None),
        )
        cache_path = directory / filename
        key = (text, label)
        if key not in groups:
            groups[key] = (cache_path, ext, [idx])
        else:
            groups[key][2].append(idx)

    pending = []
    for (text, label), (cache_path, ext, indices) in groups.items():
        if not force and _usable_audio(cache_path):
            path_str = str(cache_path)
            for idx in indices:
                result.audio_paths[idx] = path_str
            result.reused += len(indices)
        else:
            pending.append((text, label, cache_path, ext, indices))

    if pending:
        pending.sort(key=lambda item: -len(item[0]))
        engines = {tts.effective_engine(label) if isinstance(tts, TextToSpeech) else getattr(tts, "engine", "edge-tts") for _, label, _, _, _ in pending}

        def _service_limit() -> int:
            if "seed-vc-clone" in engines:
                return 1
            if "openvoice-clone" in engines:
                return min(worker_cap, 2)
            if engines == {"khmer-vits"}:
                from modules.khmer_vits import max_parallel_requests
                return min(worker_cap, max_parallel_requests())
            kiri_active = bool(engines & {"kiri-tts", "kiri-clone"})
            api_key = getattr(tts, "api_key", None)
            if kiri_active and api_key and getattr(tts, "_kiri_rejected_key", None) == api_key:
                kiri_active = False
            if getattr(tts, "engine", "") == "kiri-clone":
                kiri_active = True
            return min(KIRI_WORKERS, worker_cap) if kiri_active else worker_cap

        is_vits = engines == {"khmer-vits"}
        is_kiri = bool(engines & {"kiri-tts", "kiri-clone"}) and _service_limit() < worker_cap
        limit = (
            min(_service_limit(), len(pending))
            if (is_vits or is_kiri)
            else min(_service_limit(), 4, len(pending))
        )
        max_pool = min(worker_cap, len(pending))
        notify(f"Voice cache: {result.reused}/{len(texts)} ready; generating {len(pending)} unique lines ({max_pool} max workers)…")

        attempts_by_path: dict[str, int] = {}
        active_sessions = []
        session_lock = threading.Lock()
        cooldown_until = 0.0
        consecutive_outages = 0
        probe_failures = 0
        throttled = False
        successes = 0
        outage_reason: Optional[str] = None
        last_errors: dict[str, str] = {}

        def _init_worker():
            if is_kiri and isinstance(tts, TextToSpeech):
                sess = tts.begin_batch_worker()
                if sess is not None:
                    with session_lock:
                        active_sessions.append(sess)

        with ExitStack() as stack:
            stack.callback(lambda: [s.close() for s in active_sessions])
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=max_pool, initializer=_init_worker))
            active: dict = {}
            queue = list(pending)
            completed = result.reused

            def _submit():
                if not queue or outage_reason is not None:
                    return False
                wait_sec = cooldown_until - monotonic()
                if wait_sec > 0:
                    sleep(wait_sec)
                item = queue.pop(0)
                text, label, cache_path, ext, _ = item
                attempts_by_path[str(cache_path)] = attempts_by_path.get(str(cache_path), 0) + 1
                fut = pool.submit(
                    _write_single_clip, tts, text, label, speed, pitch, cache_path, ext, force,
                    lambda msg, line_no=item[4][0] + 1: notify(f"Line {line_no}: {msg}"),
                )
                active[fut] = item
                return True

            while len(active) < limit and _submit():
                pass

            while active:
                done, _ = wait(active.keys(), return_when=FIRST_COMPLETED)
                for fut in done:
                    item = active.pop(fut)
                    text, label, cache_path, ext, indices = item
                    key_str = str(cache_path)
                    try:
                        wrote = fut.result()
                        consecutive_outages = 0
                        probe_failures = 0
                        successes += 1
                        path_str = str(cache_path)
                        for idx in indices:
                            result.audio_paths[idx] = path_str
                            result.attempts[idx] = attempts_by_path[key_str]
                        if not wrote:
                            result.reused += len(indices)
                        elif attempts_by_path[key_str] > 1:
                            result.recovered += len(indices)
                        completed += len(indices)
                        notify(f"Voice ready: line {indices[0] + 1} ({completed}/{len(texts)})")
                    except Exception as exc:
                        message = str(exc)
                        last_errors[key_str] = message
                        kind = getattr(exc, "failure_kind", "")
                        retryable = isinstance(exc, SpeechServiceUnavailable) and getattr(exc, "retryable", True)
                        attempt_no = attempts_by_path[key_str]
                        delay = policy.delay(exc, attempt_no) if retryable else 0.0

                        if kind in {"auth", "quota"} or not retryable:
                            if kind in {"auth", "quota"} or (isinstance(exc, SpeechServiceUnavailable) and not retryable):
                                outage_reason = message
                        elif delay > policy.max_automatic_wait:
                            wait_msg = f"Waiting for speech service ({int(round(delay))}s). {message}"
                            last_errors[key_str] = wait_msg
                            message = wait_msg
                            outage_reason = wait_msg
                        elif attempt_no < policy.max_attempts and isinstance(exc, SpeechServiceUnavailable):
                            if kind != "no_audio":
                                consecutive_outages += 1
                                cooldown_until = max(cooldown_until, monotonic() + delay)
                                if throttled:
                                    probe_failures += 1
                                    if probe_failures >= policy.recovery_probes:
                                        outage_reason = message
                                        for idx in indices:
                                            result.errors[idx] = message
                                            result.attempts[idx] = attempt_no
                                        continue
                                elif consecutive_outages >= policy.failure_threshold:
                                    throttled = True
                                    limit = 1
                            queue.append(item)
                            continue

                        for idx in indices:
                            result.errors[idx] = message
                            result.attempts[idx] = attempt_no
                        completed += len(indices)
                        notify(f"Voice failed on line {indices[0] + 1}: {message}")

                if outage_reason is None:
                    limit = (
                        1 if (throttled or consecutive_outages > 0)
                        else (_service_limit() if is_vits else min(_service_limit(), 4 + 2 * (successes // 2)))
                    )
                    while len(active) < limit and _submit():
                        pass

            if outage_reason is not None:
                for _, _, cache_path, _, indices in queue:
                    for idx in indices:
                        if idx not in result.attempts:
                            result.deferred.add(idx)
                        result.errors[idx] = last_errors.get(str(cache_path), f"Deferred: {outage_reason}")

    # Write clean atomic report without raw texts or secrets
    report = {
        "engine": getattr(tts, "engine", ""),
        "total": len(texts),
        "ready": sum(bool(p) for p in result.audio_paths),
        "reused": result.reused,
        "recovered": result.recovered,
        "errors": {str(i + 1): msg for i, msg in result.errors.items()},
        "waiting_rows": [i + 1 for i in sorted(result.deferred)],
        "attempts": {str(i + 1): n for i, n in result.attempts.items()},
    }
    secret = getattr(tts, "api_key", "")
    if secret:
        report_json = json.dumps(report, ensure_ascii=False, indent=2).replace(secret, "[redacted]")
    else:
        report_json = json.dumps(report, ensure_ascii=False, indent=2)
    try:
        with tempfile.NamedTemporaryFile("w", dir=directory, prefix="report_", suffix=".json", encoding="utf-8", delete=False) as h:
            h.write(report_json)
            tmp_report = h.name
        report_path = directory / "last_batch_report.json"
        os.replace(tmp_report, report_path)
        result.report_path = str(report_path)
    except OSError:
        pass
    return result


def generate_cached_voice(
    text,
    tts,
    voice_label,
    speed=1.0,
    pitch=0.0,
    progress_cb=None,
    *,
    cache_dir=None,
    retry_policy=None,
    force=True,
    measure_duration=False,
):
    """Single-line cached voice helper used by VoicePage and row regeneration."""
    batch = generate_voice_batch(
        [text], tts, voice_label, speed, pitch, progress_cb,
        cache_dir=cache_dir, force=force, retry_policy=retry_policy,
    )
    if batch.errors:
        raise TextToSpeechError(batch.errors[0])
    if not batch.audio_paths[0]:
        raise TextToSpeechError("Please enter words to read.")
    path = batch.audio_paths[0]
    engine = tts.effective_engine(voice_label) if isinstance(tts, TextToSpeech) else getattr(tts, "engine", "edge-tts")
    duration = tts._get_audio_duration(path) if measure_duration else 0.0
    return TTSResult(path, voice_label, speed, pitch, duration_sec=duration, engine_used=engine)
