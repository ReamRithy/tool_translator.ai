"""Short-reference voice conversion for Khmer speech using OpenVoice V2.

The base TTS supplies pronunciation and timing; OpenVoice transfers timbre.
Neither reference duration nor a successful conversion guarantees identity.
"""

import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from dataclasses import dataclass

import numpy as np

from modules.video_processor import _ffmpeg_bin

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = PROJECT_ROOT / "models" / "openvoice_v2" / "converter"
RUNTIME_DIR = PROJECT_ROOT / "vendor" / "OpenVoice"
REF_CACHE_DIR = PROJECT_ROOT / "audio" / ".ref_cache"
SAMPLE_RATE = 24000
MAX_REFERENCE_SECONDS = 30
REFERENCE_SCAN_SECONDS = 120
SETUP_COMMAND = r".\venv311\Scripts\python.exe scripts\setup_voice_cloning.py"


class VoiceCloningError(RuntimeError):
    pass


@dataclass(frozen=True)
class PreparedSample:
    file_path: str
    duration_sec: float
    audible_sec: float
    warnings: tuple[str, ...] = ()


def _run_ffmpeg(args):
    try:
        return subprocess.run(
            [_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", *args],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.CalledProcessError as exc:
        raise VoiceCloningError(
            "Could not process audio: " + exc.stderr.decode(errors="replace")[-600:]
        ) from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VoiceCloningError(f"Could not process audio: {exc}") from exc


def write_wav(path, samples, sample_rate=SAMPLE_RATE):
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())


def prepare_reference(src_path, dst_path) -> PreparedSample:
    """Decode audio and select up to 30 seconds from the first two minutes.

    8-second uploads work without a transcript. Energy checks cannot detect
    background music, multiple speakers, or prove that the input is speech.
    """
    if not src_path or not Path(src_path).is_file():
        raise VoiceCloningError("Voice sample is missing. Upload a new audio sample.")
    result = _run_ffmpeg([
        "-i", str(src_path), "-t", str(REFERENCE_SCAN_SECONDS), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-f", "s16le", "pipe:1",
    ])
    samples = np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0
    duration = samples.size / SAMPLE_RATE
    if duration < 6.0 - 0.02:
        raise VoiceCloningError(
            f"Sample is {duration:.1f}s. Upload at least 6 seconds of one clear speaker; 8 seconds is supported."
        )
    warnings = []
    samples -= np.mean(samples)
    frame_size = int(SAMPLE_RATE * 0.02)
    frames = samples[:samples.size // frame_size * frame_size].reshape(-1, frame_size)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    active = rms >= max(0.008, float(np.max(rms)) * 0.10)
    window_frames = int(MAX_REFERENCE_SECONDS / 0.02)
    selection_start = 0
    is_long = samples.size > MAX_REFERENCE_SECONDS * SAMPLE_RATE
    if is_long:
        # Prefer the window with the most audible content, so leading silence
        # cannot cause a good longer recording to be rejected. Energy is not
        # a speech classifier; music and additional speakers remain unsuitable.
        if active.size > window_frames:
            counts = np.concatenate(([0], np.cumsum(active, dtype=np.int64)))
            selection_start = int(np.argmax(counts[window_frames:] - counts[:-window_frames]))
        sample_start = selection_start * frame_size
        samples = samples[sample_start:sample_start + MAX_REFERENCE_SECONDS * SAMPLE_RATE]
        active = active[selection_start:selection_start + window_frames]
    audible = float(np.count_nonzero(active)) * 0.02
    if audible < 3.0:
        raise VoiceCloningError(
            "No usable reference section was found in the first two minutes. "
            "Record 8 seconds of clear speech with at least 3 seconds of audible content."
        )
    indices = np.flatnonzero(active)
    start = max(0, (int(indices[0]) - 5) * frame_size)
    end = min(samples.size, (int(indices[-1]) + 6) * frame_size)
    # A prepared profile is validated again at generation time. Keep enough
    # context that trimming cannot turn an accepted upload into a short one.
    minimum_frames = 6 * SAMPLE_RATE
    if end - start < minimum_frames:
        start = max(0, start - (minimum_frames - (end - start)) // 2)
        end = min(samples.size, start + minimum_frames)
        start = max(0, end - minimum_frames)
    prepared = samples[start:end]
    prepared_duration = prepared.size / SAMPLE_RATE
    if is_long:
        offset = selection_start * 0.02 + start / SAMPLE_RATE
        warnings.append(
            f"Long recording: automatically selected a {prepared_duration:.1f}s reference section "
            f"starting at {offset:.1f}s. The original file is unchanged."
        )
    if duration >= REFERENCE_SCAN_SECONDS:
        warnings.append("Only the first two minutes were checked for a reference section.")
    clipped = float(np.mean(np.abs(prepared) >= 0.995))
    if clipped > 0.01:
        warnings.append("Audio is clipped; a quieter recording may sound closer.")
    if audible < 5.0:
        warnings.append("Limited audible content; try a sample with fewer pauses.")
    write_wav(dst_path, prepared)
    return PreparedSample(str(dst_path), prepared_duration, audible, tuple(warnings))


def prepare_reference_cached(src_path, dst_path, *, cache_dir=None) -> PreparedSample:
    """Reuse prepared reference audio when the source file is unchanged."""
    if not src_path or not Path(src_path).is_file():
        raise VoiceCloningError("Voice sample is missing. Upload a new audio sample.")
    source = Path(src_path).resolve()
    stat = source.stat()
    key_material = f"{source}|{stat.st_mtime_ns}|{stat.st_size}".encode("utf-8")
    key = hashlib.sha256(key_material).hexdigest()
    directory = Path(cache_dir) if cache_dir else REF_CACHE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    cached_wav = directory / f"ref_{key}.wav"
    cached_meta = directory / f"ref_{key}.json"
    if cached_wav.is_file() and cached_meta.is_file():
        try:
            with wave.open(str(cached_wav), "rb") as wav:
                valid = wav.getframerate() == SAMPLE_RATE and wav.getnchannels() == 1 and wav.getnframes() > 0
            if valid:
                meta = json.loads(cached_meta.read_text(encoding="utf-8"))
                shutil.copyfile(cached_wav, dst_path)
                return PreparedSample(
                    str(dst_path),
                    float(meta["duration_sec"]),
                    float(meta["audible_sec"]),
                    tuple(meta.get("warnings", ())),
                )
        except (OSError, wave.Error, ValueError, KeyError, TypeError):
            pass

    with tempfile.TemporaryDirectory(prefix="ref_cache_", dir=directory) as temp:
        temp_wav = Path(temp) / "ref.wav"
        prepared = prepare_reference(src_path, temp_wav)
        temp_meta = Path(temp) / "ref.json"
        temp_meta.write_text(
            json.dumps({
                "duration_sec": prepared.duration_sec,
                "audible_sec": prepared.audible_sec,
                "warnings": list(prepared.warnings),
            }),
            encoding="utf-8",
        )
        os.replace(temp_wav, cached_wav)
        os.replace(temp_meta, cached_meta)
    shutil.copyfile(cached_wav, dst_path)
    return PreparedSample(str(dst_path), prepared.duration_sec, prepared.audible_sec, prepared.warnings)


def _source_sample_rate(src_path, default: int = SAMPLE_RATE) -> int:
    try:
        with wave.open(str(src_path), "rb") as wav:
            sr = int(wav.getframerate())
            if sr >= 16000:
                return sr
    except (OSError, wave.Error):
        pass
    return default


def export_clone(src_path, out_path, speed=1.0, pitch_semitones=0.0):
    """Encode the requested format and preserve duration when changing pitch."""
    if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
        raise VoiceCloningError("Voice speed must be between 0.5x and 2.0x.")
    if not math.isfinite(pitch_semitones) or not -12 <= pitch_semitones <= 12:
        raise VoiceCloningError("Voice pitch must be between -12 and +12 semitones.")
    suffix = Path(out_path).suffix.lower()
    if suffix not in (".wav", ".mp3"):
        raise VoiceCloningError("Cloned audio must be saved as WAV or MP3.")
    if abs(speed - 1.0) < 1e-6 and abs(pitch_semitones) < 1e-6 and suffix == ".wav":
        try:
            with wave.open(str(src_path), "rb") as wav:
                if wav.getsampwidth() == 2 and wav.getcomptype() == "NONE" and wav.getnframes() > 0:
                    shutil.copyfile(str(src_path), str(out_path))
                    return str(out_path)
        except (OSError, wave.Error):
            pass
    target_sr = _source_sample_rate(src_path, SAMPLE_RATE)
    factor = 2 ** (pitch_semitones / 12)
    tempo = speed / factor
    filters = [f"aresample={target_sr}", f"asetrate={target_sr}*{factor:.8f}", f"aresample={target_sr}"]
    while tempo < 0.5:
        filters.append("atempo=0.5")
        tempo /= 0.5
    while tempo > 2:
        filters.append("atempo=2")
        tempo /= 2
    filters.append(f"atempo={tempo:.8f}")
    codec = ["-c:a", "pcm_s16le"] if suffix == ".wav" else ["-c:a", "libmp3lame", "-b:a", "192k"]
    _run_ffmpeg(["-y", "-i", str(src_path), "-af", ",".join(filters), *codec, str(out_path)])
    return str(out_path)


def _file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_mono_audio(path, target_sr=SAMPLE_RATE) -> np.ndarray:
    """Decode audio quickly without librosa/numba startup overhead."""
    path = Path(path)
    if path.suffix.lower() == ".wav":
        try:
            import soundfile as sf
            audio, sr = sf.read(str(path), dtype="float32", always_2d=False)
            if audio.ndim > 1:
                audio = np.mean(audio, axis=1)
            if sr == target_sr and audio.size > 0:
                return np.ascontiguousarray(audio, dtype=np.float32)
        except Exception:
            pass
    result = _run_ffmpeg([
        "-i", str(path), "-vn", "-ac", "1", "-ar", str(target_sr), "-f", "s16le", "pipe:1",
    ])
    samples = np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0
    if samples.size == 0:
        raise VoiceCloningError("Audio file contains no samples.")
    return samples


class OpenVoiceCloner:
    """Lazy local model; serialize inference because the GUI uses workers."""

    def __init__(self, model_dir=None, cache_dir=None):
        self.model_dir = Path(model_dir) if model_dir else MODEL_DIR
        self.cache_dir = Path(cache_dir) if cache_dir else REF_CACHE_DIR
        self._converter = None
        self._spec_fn = None
        self._se_cache = {}
        self._preload_started = False
        self._lock = threading.Lock()

    def availability(self):
        if RUNTIME_DIR.is_dir() and str(RUNTIME_DIR) not in sys.path:
            sys.path.insert(0, str(RUNTIME_DIR))
            importlib.invalidate_caches()
        required = ("openvoice", "torch", "librosa", "soundfile", "inflect", "unidecode",
                    "eng_to_ipa", "pypinyin", "jieba", "cn2an")
        missing = [name for name in required if importlib.util.find_spec(name) is None]
        if missing:
            return False, "Install voice cloning: " + SETUP_COMMAND
        if not all((self.model_dir / name).is_file() for name in ("config.json", "checkpoint.pth")):
            return False, "Download voice model: " + SETUP_COMMAND
        return True, "OpenVoice V2 installed (model loads on first generation)"

    def require_available(self):
        ready, message = self.availability()
        if not ready:
            raise VoiceCloningError(message)

    def _load_converter(self, notify=None):
        if self._converter is not None:
            return self._converter
        import torch
        from openvoice.api import OpenVoiceBaseClass, ToneColorConverter
        from openvoice.mel_processing import spectrogram_torch

        device = "cuda:0" if torch.cuda.is_available() else "cpu"
        if device == "cpu":
            cpu_count = os.cpu_count() or 4
            torch.set_num_threads(min(12, max(1, cpu_count * 3 // 4)))
        if notify:
            notify(f"Loading OpenVoice V2 on {device}…")

        # Upstream forwards enable_watermark to a base initializer
        # that does not accept it. Initialize its conversion-only
        # state explicitly; no separate watermark model is needed.
        class LocalConverter(ToneColorConverter):
            def __init__(self, config_path, dev):
                OpenVoiceBaseClass.__init__(self, config_path, device=dev)
                self.watermark_model = None
                self.version = getattr(self.hps, "_version_", "v1")

        converter = LocalConverter(str(self.model_dir / "config.json"), device)
        converter.load_ckpt(str(self.model_dir / "checkpoint.pth"))
        self._converter = converter
        self._spec_fn = spectrogram_torch
        return converter

    def preload_async(self):
        """Warm up PyTorch and OpenVoice weights in the background without blocking UI."""
        if self._converter is not None or self._preload_started:
            return
        self._preload_started = True

        def _warm():
            try:
                ready, _ = self.availability()
                if not ready:
                    return
                with self._lock:
                    self._load_converter()
            except Exception:
                pass

        threading.Thread(target=_warm, daemon=True, name="OpenVoicePreload").start()

    def _extract_se_from_audio(self, converter, audio: np.ndarray):
        import torch
        hps = converter.hps
        y = torch.from_numpy(audio).to(converter.device).unsqueeze(0)
        spec = self._spec_fn(
            y, hps.data.filter_length, hps.data.sampling_rate,
            hps.data.hop_length, hps.data.win_length, center=False,
        ).to(converter.device)
        se = converter.model.ref_enc(spec.transpose(1, 2)).unsqueeze(-1)
        return se.detach(), spec

    def _get_target_se(self, converter, reference_path, notify):
        import torch
        digest = _file_sha256(reference_path)
        mem_key = (digest, converter.device)
        cached = self._se_cache.get(mem_key)
        if cached is not None:
            return cached
        safe_device = converter.device.replace(":", "_")
        disk_cache = self.cache_dir / f"se_{digest}_{safe_device}.pt"
        if disk_cache.is_file():
            try:
                tensor = torch.load(disk_cache, map_location=converter.device, weights_only=True)
                self._se_cache[mem_key] = tensor
                return tensor
            except Exception:
                pass
        notify("Extracting the reference speaker's voice…")
        ref_audio = _load_mono_audio(reference_path, converter.hps.data.sampling_rate)
        target_se, _ = self._extract_se_from_audio(converter, ref_audio)
        self._se_cache[mem_key] = target_se
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.cache_dir, prefix="se_", suffix=".pt", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            torch.save(target_se.cpu(), tmp_path)
            os.replace(tmp_path, disk_cache)
        except Exception:
            pass
        return target_se

    def convert(self, source_path, reference_path, out_path, progress_cb=None):
        self.require_available()
        notify = progress_cb or (lambda message: None)
        with self._lock:
            import torch
            try:
                converter = self._load_converter(notify)
                with torch.inference_mode():
                    target_se = self._get_target_se(converter, reference_path, notify)
                    notify("Extracting the Khmer base speaker's voice…")
                    src_audio = _load_mono_audio(source_path, converter.hps.data.sampling_rate)
                    source_se, spec = self._extract_se_from_audio(converter, src_audio)
                    spec_lengths = torch.LongTensor([spec.size(-1)]).to(converter.device)
                    notify("Converting Khmer speech to your reference voice…")
                    audio = converter.model.voice_conversion(
                        spec, spec_lengths, sid_src=source_se, sid_tgt=target_se, tau=0.3,
                    )[0][0, 0].data.cpu().float().numpy()
                    write_wav(out_path, audio, converter.hps.data.sampling_rate)
                if not Path(out_path).is_file() or Path(out_path).stat().st_size < 100:
                    raise VoiceCloningError("The voice model produced no audio.")
                return str(out_path)
            except VoiceCloningError:
                raise
            except Exception as exc:
                raise VoiceCloningError(
                    f"OpenVoice conversion failed: {exc}\nNo substitute voice was returned."
                ) from exc


openvoice_cloner = OpenVoiceCloner()
