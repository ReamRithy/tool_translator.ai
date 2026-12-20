"""Cached Demucs dialogue removal, isolated from the GUI in a child process.

FFmpeg decodes stereo PCM; SoundFile handles model I/O so this also works with
new torchaudio versions that no longer provide the legacy audio codecs.
"""

from collections import deque
import faulthandler
import gc
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import wave


ROOT = Path(__file__).resolve().parent.parent
MODEL = "htdemucs"
CACHE_VERSION = "htdemucs-background-v1"
DEFAULT_CPU_THREADS = 4
CHUNK_SECONDS = 30
OVERLAP_SECONDS = 2


class BackgroundAudioError(Exception):
    pass


def _valid_track(path):
    try:
        with wave.open(str(path), "rb") as audio:
            return audio.getnframes() > 0 and audio.getnchannels() == 2
    except (OSError, wave.Error, EOFError):
        return False


def _child_env(safe_mode: bool = False) -> dict[str, str]:
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "KMP_DUPLICATE_LIB_OK": "TRUE",
    }
    threads = "1" if safe_mode else str(min(DEFAULT_CPU_THREADS, max(1, os.cpu_count() or 2)))
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        if safe_mode or var not in env:
            env[var] = threads
    if safe_mode:
        env["KHMER_DEMUCS_FORCE_CPU"] = "1"
        env["KHMER_DEMUCS_SAFE_CHUNK_SEC"] = "15"
    return env


def _run_separator_once(decoded, output, progress_cb, *, safe_mode: bool = False):
    tail = deque(maxlen=20)
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "modules.background_audio", str(decoded), str(output)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=_child_env(safe_mode=safe_mode),
        text=True, encoding="utf-8", errors="replace", bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        for line in process.stdout:
            line = line.strip()
            if line:
                tail.append(line)
                if progress_cb and ("%" in line or line.startswith("Background AI:")):
                    progress_cb(line)
        result = process.wait()
    return result, list(tail)


def _run_separator(decoded, output, progress_cb):
    result, tail = _run_separator_once(decoded, output, progress_cb, safe_mode=False)
    if (result or not _valid_track(output)) and result != 0:
        if progress_cb:
            progress_cb("Background AI: retrying separation in safe single-thread mode…")
        retry_result, retry_tail = _run_separator_once(decoded, output, progress_cb, safe_mode=True)
        result = retry_result
        tail = (tail + retry_tail)[-20:]
    if result or not _valid_track(output):
        code_note = f" (exit code {result})" if result else ""
        raise BackgroundAudioError(
            f"AI background separation failed{code_note}. Check the Demucs installation and model download, "
            "then retry.\n" + "\n".join(tail)[-2000:]
        )


def separate_background(video_path, ffmpeg, cache_dir, progress_cb=None):
    """Return a stereo background WAV, publishing only a complete separation."""
    if progress_cb:
        progress_cb("Checking cached background music and sounds…")
    digest = hashlib.sha256(CACHE_VERSION.encode())
    with open(video_path, "rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / (digest.hexdigest() + ".wav")
    if _valid_track(cached):
        if progress_cb:
            progress_cb("Reusing separated background music and sounds.")
        return str(cached)
    if importlib.util.find_spec("demucs") is None:
        install_command = subprocess.list2cmdline([
            sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements-background.txt"),
        ])
        if os.name == "nt":
            install_command = "& " + install_command
        raise BackgroundAudioError(
            f"Background separation needs Demucs in this Python environment:\n{sys.executable}\n\n"
            f"Install it in PowerShell with:\n{install_command}\n\n"
            "Then restart the app and retry."
        )
    if progress_cb:
        progress_cb("Separating original voices from background music and sounds (AI). "
                    "First use may download model weights; CPU processing can take several minutes.")
    with tempfile.TemporaryDirectory(prefix="separate_", dir=cache_dir) as directory:
        decoded = Path(directory) / "source.wav"
        output = Path(directory) / "background.wav"
        decode = subprocess.run(
            [ffmpeg, "-nostdin", "-y", "-i", str(video_path), "-map", "0:a:0",
             "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(decoded)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if decode.returncode:
            raise BackgroundAudioError("Could not extract the original audio for background separation. "
                                       + decode.stderr.decode(errors="replace")[-1200:])
        _run_separator(decoded, output, progress_cb)
        os.replace(output, cached)
    if progress_cb:
        progress_cb("Background music and sounds ready (original voices reduced).")
    return str(cached)


def _separate_chunk(model, apply_model, torch, chunk_waveform, mean, std, device, non_vocal_indices):
    normalized = ((chunk_waveform - mean) / std)[None]
    try:
        with torch.inference_mode():
            stems = apply_model(
                model, normalized, device=device,
                shifts=0, split=True, overlap=0.25, segment=7, progress=True,
            )[0].cpu()
    except RuntimeError:
        if device == "cpu":
            raise
        print("Background AI: GPU separation unavailable; falling back to CPU…", flush=True)
        with torch.inference_mode():
            stems = apply_model(
                model, normalized, device="cpu",
                shifts=0, split=True, overlap=0.25, segment=7, progress=True,
            )[0].cpu()
    stems = stems * std + mean
    return stems[non_vocal_indices].sum(0).T.numpy()


def _separate_pcm(source, output):
    """Child-process entry point. Keep torch and its model out of the UI process."""
    import numpy as np
    import soundfile as sf
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    try:
        safe_threads = int(os.environ.get("OMP_NUM_THREADS") or min(DEFAULT_CPU_THREADS, max(1, os.cpu_count() or 2)))
    except ValueError:
        safe_threads = DEFAULT_CPU_THREADS
    torch.set_num_threads(max(1, safe_threads))
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass

    # Reuse an existing downloaded model, but keep all new downloads in the project.
    previous = Path(torch.hub.get_dir()) / "checkpoints"
    hub = ROOT / "models" / "demucs"
    checkpoints = hub / "checkpoints"
    checkpoints.mkdir(parents=True, exist_ok=True)
    weight = "955717e8-8726e21a.th"
    if (previous / weight).is_file() and not (checkpoints / weight).exists():
        shutil.copy2(previous / weight, checkpoints / weight)
    torch.hub.set_dir(str(hub))
    print("Background AI: loading separation model…", flush=True)
    model = get_model(MODEL)
    model.eval()
    samples, rate = sf.read(source, dtype="float32", always_2d=True)
    if rate != model.samplerate or samples.shape[1] != model.audio_channels:
        raise BackgroundAudioError("Background input must be stereo 44.1 kHz PCM.")
    waveform = torch.from_numpy(samples.T.copy())
    reference = waveform.mean(0)
    mean, std = reference.mean(), reference.std()
    del reference
    if not torch.isfinite(std) or std < 1e-8:
        background = samples
    else:
        force_cpu = os.environ.get("KHMER_DEMUCS_FORCE_CPU") == "1"
        device = "cpu" if force_cpu or not torch.cuda.is_available() else "cuda"
        non_vocal_indices = [i for i, name in enumerate(model.sources) if name != "vocals"]
        try:
            chunk_seconds = max(10, int(os.environ.get("KHMER_DEMUCS_SAFE_CHUNK_SEC") or CHUNK_SECONDS))
        except ValueError:
            chunk_seconds = CHUNK_SECONDS
        chunk_samples = chunk_seconds * rate
        overlap_samples = OVERLAP_SECONDS * rate
        total_samples = waveform.shape[1]
        print(f"Background AI: removing original voices on {device}…", flush=True)
        if total_samples <= chunk_samples + overlap_samples:
            background = _separate_chunk(
                model, apply_model, torch, waveform, mean, std, device, non_vocal_indices
            )
        else:
            step = max(rate, chunk_samples - overlap_samples)
            total_chunks = ((total_samples - 1) // step) + 1
            out_buf = np.zeros((total_samples, samples.shape[1]), dtype=np.float32)
            weight_buf = np.zeros((total_samples, 1), dtype=np.float32)
            chunk_idx = 0
            start = 0
            while start < total_samples:
                chunk_idx += 1
                end = min(total_samples, start + chunk_samples)
                print(f"Background AI: processing part {chunk_idx}/{total_chunks}…", flush=True)
                piece = _separate_chunk(
                    model, apply_model, torch, waveform[:, start:end], mean, std, device, non_vocal_indices
                )
                piece_len = end - start
                w = np.ones((piece_len, 1), dtype=np.float32)
                if start > 0:
                    fade_in = min(overlap_samples, piece_len // 2)
                    if fade_in > 0:
                        w[:fade_in, 0] = np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
                if end < total_samples:
                    fade_out = min(overlap_samples, piece_len // 2)
                    if fade_out > 0:
                        w[-fade_out:, 0] = np.linspace(1.0, 0.0, fade_out, dtype=np.float32)
                out_buf[start:end] += piece * w
                weight_buf[start:end] += w
                del piece, w
                gc.collect()
                if end >= total_samples:
                    break
                start += step
            background = out_buf / np.maximum(weight_buf, 1e-6)
    peak = float(np.max(np.abs(background)))
    if peak > 0.99:
        background = background * (0.99 / peak)
    sf.write(output, background, rate, subtype="PCM_16")


if __name__ == "__main__":
    faulthandler.enable(all_threads=True)
    try:
        _separate_pcm(sys.argv[1], sys.argv[2])
    except BaseException as exc:
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
        sys.stdout.flush()
        raise SystemExit(1) from exc
