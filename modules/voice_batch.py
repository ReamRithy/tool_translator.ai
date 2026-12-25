"""Fast parallel subtitle voice batcher with atomic file caching."""

from collections import deque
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
from typing import Optional
import weakref

from modules.speech_retry import VoiceRetryPolicy, speech_request_budget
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
INITIAL_EDGE_WORKERS = 6
REAL_EDGE_MAX_WORKERS = 6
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
    speeds: list = field(default_factory=list)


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
    ext = ".wav" if engine in {"khmer-vits", "azure-tts", "openvoice-clone", "seed-vc-clone", "voxpocket-clone"} else ".mp3"
    payload = "|".join([
        f"v{CACHE_VERSION}", text, voice_label,
        f"{float(speed):.3f}", f"{float(pitch):.2f}",
        engine, mode, key_hash,
    ])
    if identity:
        payload += "|" + identity
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"{digest}{ext}", ext


def _write_single_clip(tts, text, voice_label, speed, pitch, path: Path, ext: str, force: bool, notify,
                       request_concurrency=1, base_cache_path: Optional[Path] = None,
                       split_on_interrupted: bool = False) -> bool:
    lock = _cache_lock(path)
    with lock:
        if not force and _usable_audio(path):
            return False
        temp_fd, temp_name = tempfile.mkstemp(prefix="voice_tmp_", suffix=ext, dir=path.parent)
        os.close(temp_fd)
        temp_path = Path(temp_name)
        try:
            if (not force and base_cache_path is not None and base_cache_path != path
                    and abs(float(speed) - 1.0) > 1e-4 and _usable_audio(base_cache_path)):
                from modules.voice_cloning import export_clone
                notify("Applying voice speed from cached audio…")
                export_clone(base_cache_path, temp_path, speed=float(speed), pitch_semitones=0.0)
                if _usable_audio(temp_path):
                    temp_path.replace(path)
                    return True
            with speech_request_budget(
                max_attempts=1,
                max_concurrency=request_concurrency,
                split_on_interrupted=split_on_interrupted,
            ):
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
    speeds=None,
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
    if speeds is not None:
        speed_list = [float(s) for s in speeds]
        if len(speed_list) != len(texts):
            raise TextToSpeechError("Each subtitle must have a valid voice speed.")
    else:
        speed_list = [float(speed)] * len(texts)
    result.voices = labels
    result.speeds = speed_list

    if not getattr(tts, "api_key", "") and getattr(tts, "engine", "") in {"kiri-tts", "kiri-clone"}:
        from modules.text_to_speech import _load_kiri_key_from_db
        tts.api_key = _load_kiri_key_from_db() or os.environ.get("KIRI_API_KEY", "")

    custom_policy = retry_policy is not None
    policy = retry_policy or VoiceRetryPolicy()
    interrupted_max_attempts = policy.max_attempts if custom_policy else min(policy.max_attempts, 3)
    try:
        worker_cap = int(max_workers) if max_workers is not None else DEFAULT_WORKERS
    except (TypeError, ValueError):
        worker_cap = DEFAULT_WORKERS
    worker_cap = max(1, min(MAX_WORKERS, worker_cap))

    _POST_TEMPO_ENGINES = {
        "voxpocket-clone", "seed-vc-clone", "openvoice-clone",
        "khmer-vits", "kiri-tts", "kiri-clone", "mms-tts", "khmer-tts",
    }
    groups: dict[tuple[str, str, float], tuple[Path, str, list[int], Optional[Path]]] = {}
    for idx, text in enumerate(texts):
        if not text:
            continue
        label = labels[idx]
        row_speed = speed_list[idx]
        eff_engine = tts.effective_engine(label) if isinstance(tts, TextToSpeech) else getattr(tts, "engine", "edge-tts")
        filename, ext = _cache_key(
            text, label, row_speed, pitch, eff_engine,
            getattr(tts, "engine", eff_engine),
            getattr(tts, "api_key", ""),
            getattr(tts, "_kiri_rejected_key", None),
        )
        cache_path = directory / filename
        base_path: Optional[Path] = None
        if abs(row_speed - 1.0) > 1e-4 and eff_engine in _POST_TEMPO_ENGINES:
            base_name, _ = _cache_key(
                text, label, 1.0, pitch, eff_engine,
                getattr(tts, "engine", eff_engine),
                getattr(tts, "api_key", ""),
                getattr(tts, "_kiri_rejected_key", None),
            )
            base_path = directory / base_name
        key = (text, label, round(row_speed, 3))
        if key not in groups:
            groups[key] = (cache_path, ext, [idx], base_path)
        else:
            groups[key][2].append(idx)

    pending = []
    for (text, label, row_speed), (cache_path, ext, indices, base_path) in groups.items():
        if not force and _usable_audio(cache_path):
            path_str = str(cache_path)
            for idx in indices:
                result.audio_paths[idx] = path_str
            result.reused += len(indices)
        else:
            pending.append((text, label, cache_path, ext, indices, row_speed, base_path))

    if pending:
        pending.sort(key=lambda item: -len(item[0]))
        engines = {tts.effective_engine(label) if isinstance(tts, TextToSpeech) else getattr(tts, "engine", "edge-tts") for _, label, _, _, _, _, _ in pending}

        def _service_limit() -> int:
            if "voxpocket-clone" in engines:
                return 1
            if "seed-vc-clone" in engines:
                # Two producers overlap Khmer base speech with the single
                # serialized converter; no concurrent model inference occurs.
                return min(worker_cap, 2)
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
            if kiri_active:
                return min(KIRI_WORKERS, worker_cap)
            if isinstance(tts, TextToSpeech) and "edge-tts" in engines:
                return min(REAL_EDGE_MAX_WORKERS, worker_cap)
            return worker_cap

        is_vits = engines == {"khmer-vits"}
        is_kiri = bool(engines & {"kiri-tts", "kiri-clone"}) and _service_limit() < worker_cap
        limit = (
            min(_service_limit(), len(pending))
            if (is_vits or is_kiri)
            else min(_service_limit(), INITIAL_EDGE_WORKERS, len(pending))
        )
        max_pool = min(worker_cap, len(pending))
        if engines & {"seed-vc-clone", "voxpocket-clone"}:
            max_pool = min(max_pool, _service_limit())
        detail = " (one converter, overlapping base speech)" if "seed-vc-clone" in engines else ""
        notify(f"Voice cache: {result.reused}/{len(texts)} ready; generating {len(pending)} unique lines ({max_pool} max workers){detail}…")

        attempts_by_path: dict[str, int] = {}
        active_sessions = []
        session_lock = threading.Lock()
        cooldown_until = 0.0
        consecutive_outages = 0
        consecutive_interrupted = 0
        no_audio_attempt1_streak = 0
        no_audio_retry_keys: set[str] = set()
        probe_failures = 0
        throttled = False
        adaptive_limit = limit
        healthy_streak = 0
        recovering = False
        outage_reason: Optional[str] = None
        last_errors: dict[str, str] = {}
        last_submit_at = 0.0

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
                nonlocal last_submit_at
                if not queue or outage_reason is not None:
                    return False
                wait_sec = cooldown_until - monotonic()
                if wait_sec > 0:
                    return False
                if not custom_policy and isinstance(tts, TextToSpeech) and "edge-tts" in engines and len(active) > 0:
                    since_last = monotonic() - last_submit_at
                    if since_last < 0.04:
                        sleep(0.04 - since_last)
                item = queue.pop(0)
                text, label, cache_path, ext, _, row_speed, base_path = item
                attempts_by_path[str(cache_path)] = attempts_by_path.get(str(cache_path), 0) + 1
                attempt_no = attempts_by_path[str(cache_path)]
                if attempt_no > 1:
                    limit_attempts = (
                        interrupted_max_attempts
                        if last_errors.get(f"interrupted:{cache_path}")
                        else policy.max_attempts
                    )
                    notify(f"Line {item[4][0] + 1}: Retrying missing speech ({attempt_no}/{limit_attempts})…")
                last_submit_at = monotonic()
                # Recover Edge 1006 phrase drops transparently via Khmer-safe split on attempt 1+
                # in real runs (custom_policy tests keep explicit batch-level retry behavior).
                use_split = not custom_policy and isinstance(tts, TextToSpeech) and "edge-tts" in engines
                fut = pool.submit(
                    _write_single_clip, tts, text, label, row_speed, pitch, cache_path, ext, force,
                    lambda msg, line_no=item[4][0] + 1: notify(f"Line {line_no}: {msg}"),
                    max(1, worker_cap // max_pool), base_path, use_split,
                )
                active[fut] = item
                return True

            while active or (queue and outage_reason is None):
                while len(active) < limit and _submit():
                    pass
                if not active:
                    # Drain completed work before waiting; a cooldown must not
                    # delay saving successful clips or hide another failure.
                    wait_sec = cooldown_until - monotonic()
                    if wait_sec > 0:
                        sleep(wait_sec)
                    continue
                done, _ = wait(active.keys(), return_when=FIRST_COMPLETED)
                for fut in done:
                    item = active.pop(fut)
                    text, label, cache_path, ext, indices, row_speed, base_path = item
                    key_str = str(cache_path)
                    try:
                        wrote = fut.result()
                        consecutive_outages = 0
                        consecutive_interrupted = 0
                        no_audio_attempt1_streak = 0
                        no_audio_retry_keys.clear()
                        probe_failures = 0
                        healthy_streak += 1
                        growth_interval = max(4, adaptive_limit * 2) if recovering else 2
                        if not throttled and healthy_streak >= growth_interval:
                            adaptive_limit = min(_service_limit(), adaptive_limit + (1 if recovering else 2))
                            healthy_streak = 0
                            if adaptive_limit >= _service_limit():
                                recovering = False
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
                        interrupted_err = bool(getattr(exc, "interrupted", False))
                        if interrupted_err:
                            last_errors[f"interrupted:{key_str}"] = "1"
                        retryable = isinstance(exc, SpeechServiceUnavailable) and getattr(exc, "retryable", True)
                        attempt_no = attempts_by_path[key_str]
                        max_line_attempts = interrupted_max_attempts if interrupted_err else policy.max_attempts
                        delay = policy.delay(exc, attempt_no) if retryable else 0.0

                        if kind in {"auth", "quota"} or not retryable:
                            if kind in {"auth", "quota"} or (isinstance(exc, SpeechServiceUnavailable) and not retryable):
                                outage_reason = message
                        elif delay > policy.max_automatic_wait:
                            wait_msg = f"Waiting for speech service ({int(round(delay))}s). {message}"
                            last_errors[key_str] = wait_msg
                            message = wait_msg
                            outage_reason = wait_msg
                        elif attempt_no < max_line_attempts and isinstance(exc, SpeechServiceUnavailable):
                            if interrupted_err:
                                consecutive_interrupted += 1
                                healthy_streak = 0
                                if consecutive_interrupted >= max(32, policy.failure_threshold * 8):
                                    outage_reason = message
                                    for idx in indices:
                                        result.errors[idx] = message
                                        result.attempts[idx] = attempt_no
                                    continue
                                if consecutive_interrupted >= 6:
                                    previous_limit = adaptive_limit
                                    adaptive_limit = max(2, adaptive_limit - 1)
                                    backoff = min(1.5, 0.35 * (consecutive_interrupted - 5))
                                    cooldown_until = max(cooldown_until, monotonic() + backoff)
                                    if adaptive_limit < previous_limit:
                                        notify(f"Speech recovery: adjusting to {adaptive_limit} parallel request(s)…")
                            elif kind == "no_audio":
                                if policy.connection_delay > 0:
                                    if attempt_no == 1:
                                        no_audio_attempt1_streak += 1
                                        if no_audio_attempt1_streak >= 7:
                                            adaptive_limit = 1
                                            recovering = True
                                            queue.insert(0, item)
                                            continue
                                    elif attempt_no >= 2:
                                        no_audio_retry_keys.add(key_str)
                                        if len(no_audio_retry_keys) >= 3:
                                            previous_limit = adaptive_limit
                                            healthy_streak = 0
                                            recovering = True
                                            adaptive_limit = 1
                                            backoff = min(
                                                6.0,
                                                max(1.0, policy.connection_delay * (2 ** min(3, len(no_audio_retry_keys) - 3))),
                                            )
                                            cooldown_until = max(cooldown_until, monotonic() + backoff)
                                            if throttled:
                                                probe_failures += 1
                                                if probe_failures >= policy.recovery_probes:
                                                    outage_reason = message
                                                    for idx in indices:
                                                        result.errors[idx] = message
                                                        result.attempts[idx] = attempt_no
                                                    continue
                                            elif len(no_audio_retry_keys) >= policy.failure_threshold:
                                                throttled = True
                                            if adaptive_limit < previous_limit:
                                                notify(f"Speech recovery: reducing to {adaptive_limit} parallel request(s); retrying missing lines…")
                            else:
                                previous_limit = adaptive_limit
                                healthy_streak = 0
                                consecutive_outages += 1
                                server_wait = getattr(exc, "retry_after", None)
                                is_rate_limit = kind == "rate_limit"
                                if is_rate_limit or server_wait or consecutive_outages >= 2:
                                    recovering = True
                                    adaptive_limit = 1 if is_rate_limit else max(1, adaptive_limit // 2)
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
                                    adaptive_limit = 1
                                if adaptive_limit < previous_limit:
                                    notify(f"Speech recovery: reducing to {adaptive_limit} parallel request(s); retrying missing lines…")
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
                        else min(_service_limit(), adaptive_limit)
                    )

            if outage_reason is not None:
                for _, _, cache_path, _, indices, _, _ in queue:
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
