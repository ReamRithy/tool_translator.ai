"""Cached Demucs dialogue removal, isolated from the GUI in a child process.

FFmpeg decodes stereo PCM; SoundFile handles model I/O so this also works with
new torchaudio versions that no longer provide the legacy audio codecs.
"""

from collections import deque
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


class BackgroundAudioError(Exception):
    pass


def _valid_track(path):
    try:
        with wave.open(str(path), "rb") as audio:
            return audio.getnframes() > 0 and audio.getnchannels() == 2
    except (OSError, wave.Error, EOFError):
        return False


def _run_separator(decoded, output, progress_cb):
    tail = deque(maxlen=20)
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "modules.background_audio", str(decoded), str(output)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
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
    if result or not _valid_track(output):
        raise BackgroundAudioError(
            "AI background separation failed. Check the Demucs installation and model download, "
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


def _separate_pcm(source, output):
    """Child-process entry point. Keep torch and its model out of the UI process."""
    import numpy as np
    import soundfile as sf
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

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
    if not torch.isfinite(std) or std < 1e-8:
        background = samples
    else:
        device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"Background AI: removing original voices on {device}…", flush=True)
        with torch.inference_mode():
            stems = apply_model(
                model, ((waveform - mean) / std)[None], device=device,
                shifts=0, split=True, overlap=0.25, segment=7, progress=True,
            )[0].cpu()
        # Sum the non-vocal stems, matching Demucs' two-stem vocal removal.
        stems = stems * std + mean
        indices = [i for i, name in enumerate(model.sources) if name != "vocals"]
        background = stems[indices].sum(0).T.numpy()
    peak = float(np.max(np.abs(background)))
    if peak > 0.99:
        background = background * (0.99 / peak)
    sf.write(output, background, rate, subtype="PCM_16")


if __name__ == "__main__":
    _separate_pcm(sys.argv[1], sys.argv[2])
