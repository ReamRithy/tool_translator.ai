"""Local Khmer VITS inference from LykheangPeng/Khmer_VITs_TTS.

Code: MIT. Weights: CC BY-SA 4.0, derived from Digital Divide Data's
Khmer ASR Cultural Dataset. Bosba/Arun are app labels for dataset speakers.
"""

import hashlib
import os
from pathlib import Path
import sys
from threading import BoundedSemaphore, RLock

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = ROOT / "vendor" / "Khmer_VITs_TTS"
MODEL_DIR = ROOT / "models" / "khmer_vits"
MODEL_REPO = "Lykheang/khmer_vits_tts_v1"
MODEL_REVISION = "2f75978118265268e9a2a58f39f265d113c6e873"
MODEL_SHA256 = "492af9b4c4ed6a6b849ce0b5182949e8b5c6dbbcdd4d80a901350d8f93d12fd7"
CHECKPOINT = MODEL_DIR / "G_latest.pt"
SPEAKERS = {"Bosba": "f-adt2-0002", "Arun": "m-adt2-0002"}
SPEAKERS.update({speaker: speaker for speaker in (
    "f-adt1-0002", "m-adt1-0002", "m-adt1-0003", "m-adt1-0004",
    "f-adt1-0001", "f-adt2-0001", "m-adt1-0001", "m-adt2-0001")})
CACHE_ID = f"{MODEL_REPO}@{MODEL_REVISION}:bosba-f-adt2-0002:arun-m-adt2-0002:v1"
_LOCK = RLock()
_MODEL = None
_PARALLEL_LIMIT = None
_INFERENCE_SLOTS = None


class KhmerVitsError(RuntimeError):
    pass


def max_parallel_requests():
    """Share weights while bounding activation memory and CPU contention."""
    global _PARALLEL_LIMIT, _INFERENCE_SLOTS
    with _LOCK:
        if _PARALLEL_LIMIT is None:
            import torch
            if torch.cuda.is_available():
                free, _ = torch.cuda.mem_get_info()
                # Leave room for weights and the desktop; allow ~1 GiB per request.
                limit = max(1, min(8, (free - 512 * 1024**2) // 1024**3))
            else:
                limit = max(1, min(8, (os.cpu_count() or 2) // 2))
            _PARALLEL_LIMIT = int(limit)
            _INFERENCE_SLOTS = BoundedSemaphore(_PARALLEL_LIMIT)
        return _PARALLEL_LIMIT


def pacing_workers():
    from modules.database_manager import db
    try:
        requested = int(db.get_setting("voice_generation_workers", "8"))
    except (TypeError, ValueError):
        requested = 8
    return max(1, min(max_parallel_requests(), requested))


def _load_model(notify):
    global _MODEL
    # Only startup mutates the model. Evaluation inference reads shared weights.
    with _LOCK:
        if _MODEL is None:
            import torch
            checkpoint = ensure_model(notify)
            if not (SOURCE_DIR / "khmer_vits" / "inference.py").is_file():
                raise KhmerVitsError("Missing vendor/Khmer_VITs_TTS source. Restore the bundled source and restart.")
            if str(SOURCE_DIR) not in sys.path:
                sys.path.insert(0, str(SOURCE_DIR))
            from khmer_vits.inference import load_generator
            device = "cuda" if torch.cuda.is_available() else "cpu"
            if device == "cpu":
                # Several requests run together; nested CPU teams oversubscribe cores.
                torch.set_num_threads(1)
            notify(f"Loading Khmer VITS on {device.upper()}…")
            _MODEL = load_generator(str(checkpoint), device=device)
        return _MODEL


def ensure_model(progress_cb=None):
    notify = progress_cb or (lambda message: None)
    if not CHECKPOINT.is_file():
        from huggingface_hub import hf_hub_download
        notify("Downloading Khmer VITS model (159 MB, once)…")
        hf_hub_download(MODEL_REPO, CHECKPOINT.name, revision=MODEL_REVISION,
                        local_dir=str(MODEL_DIR), token=False)
    digest = hashlib.sha256()
    with CHECKPOINT.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != MODEL_SHA256:
        raise KhmerVitsError("Khmer VITS model failed its integrity check. Run scripts/setup_khmer_vits.py --repair.")
    return CHECKPOINT


def synthesize_to_file(text, voice_name, out_path, speed=1.0, pitch=0.0, progress_cb=None):
    """Run bounded concurrent inference with one shared, immutable eval model."""
    notify = progress_cb or (lambda message: None)
    if voice_name not in SPEAKERS:
        raise KhmerVitsError("Choose an available Khmer VITS speaker.")
    destination = Path(out_path).resolve()
    if destination.suffix.lower() not in {".wav", ".mp3"}:
        raise KhmerVitsError("Khmer VITS audio must be saved as WAV or MP3.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        import numpy as np
        import soundfile as sf
        import torch
        from tempfile import TemporaryDirectory
        from modules.voice_cloning import export_clone

        max_parallel_requests()
        generator, hp, tokenizer, speakers = _load_model(notify)
        from khmer_vits.inference import synthesize, split_sentences
        from khmer_vits.text import normalize_khmer
        speaker_id = SPEAKERS[voice_name]
        if speaker_id not in speakers:
            raise KhmerVitsError(f"The Khmer VITS checkpoint is missing speaker {speaker_id}.")
        notify(f"Khmer VITS: generating {voice_name} locally…")

        def infer(sentence):
            with _INFERENCE_SLOTS, torch.inference_mode():
                return synthesize(generator, tokenizer, hp, sentence,
                                  speaker=speakers.index(speaker_id), length_scale=1.0 / speed)

        sentences = split_sentences(normalize_khmer(text))
        if len(sentences) > 1:
            from concurrent.futures import ThreadPoolExecutor
            workers = min(pacing_workers(), len(sentences))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                parts = [part for part in pool.map(infer, sentences) if part.size]
            pause = np.zeros(int(0.25 * hp["sample_rate"]), np.float32)
            audio = np.concatenate([piece for part in parts for piece in (part, pause)][:-1]) if parts else np.zeros(0, np.float32)
        else:
            audio = infer(text)
        if audio.size == 0 or not np.isfinite(audio).all() or not np.any(audio):
            raise KhmerVitsError("Khmer VITS produced no speech. Please enter Khmer words.")
        # Encoding may overlap the next model request.
        with TemporaryDirectory(prefix="vits_", dir=destination.parent) as temp:
            raw = Path(temp) / "source.wav"
            ready = Path(temp) / ("ready" + destination.suffix.lower())
            sf.write(str(raw), audio, hp["sample_rate"], subtype="PCM_16")
            export_clone(str(raw), str(ready), speed=1.0, pitch_semitones=pitch)
            ready.replace(destination)
    except KhmerVitsError:
        raise
    except ImportError as exc:
        raise KhmerVitsError("Khmer VITS needs torch, numpy, soundfile and huggingface-hub. Install requirements.txt and restart.") from exc
    except Exception as exc:
        raise KhmerVitsError(f"Khmer VITS could not generate speech: {exc}") from exc
