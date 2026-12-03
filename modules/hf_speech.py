"""Pinned, local-only Transformers VITS models; weights are CC BY-NC 4.0."""

from pathlib import Path
from threading import RLock, BoundedSemaphore
import hashlib
import tempfile

ROOT = Path(__file__).resolve().parent.parent
MODELS = {
    "mms-tts": ("facebook/mms-tts-khm", "d10bc04c97208d31fa61cf46074c02f12f887534",
                "0a0175ee25d009ac6e551c9050952426efe06ddc8c90465ddfd6e347e56df00c"),
    "khmer-tts": ("khmerttsopensource/khmer-tts", "c9380a9d1c817f2b21980d54f29f7a61b0d626f5",
                  "e691800bfdf718af491cdf53762091b3ec95be1a90b84a0b7782284d60b98076"),
}
FILES = ("config.json", "model.safetensors", "special_tokens_map.json", "tokenizer_config.json", "vocab.json", "README.md")
_LOCK = RLock()
_MODELS = {}
_SLOTS = BoundedSemaphore(2)


def ensure_model(engine, progress_cb=None):
    from huggingface_hub import hf_hub_download
    repo, revision, checksum = MODELS[engine]
    directory = ROOT / "models" / engine
    notify = progress_cb or (lambda message: None)
    for name in FILES:
        if not (directory / name).is_file():
            notify(f"Downloading {repo}: {name} (once)…")
            hf_hub_download(repo, name, revision=revision, local_dir=str(directory), token=False)
    digest = hashlib.sha256()
    with (directory / "model.safetensors").open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != checksum:
        raise RuntimeError(f"{repo} failed its integrity check. Restore models/{engine}/model.safetensors.")
    return directory


def synthesize_to_file(engine, text, out_path, speed=1.0, pitch=0.0, progress_cb=None):
    import numpy as np
    import soundfile as sf
    import torch
    from transformers import AutoTokenizer, VitsModel
    from modules.voice_cloning import export_clone
    from modules.speech_pacing import split_sentences

    notify = progress_cb or (lambda message: None)
    destination = Path(out_path).resolve()
    if destination.suffix.lower() not in {".wav", ".mp3"}:
        raise ValueError("Save synthesized speech as WAV or MP3.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        if engine not in _MODELS:
            directory = ensure_model(engine, notify)
            notify(f"Loading {MODELS[engine][0]} locally…")
            tokenizer = AutoTokenizer.from_pretrained(str(directory), local_files_only=True, trust_remote_code=False)
            model = VitsModel.from_pretrained(str(directory), local_files_only=True,
                                             use_safetensors=True, trust_remote_code=False).eval()
            model.requires_grad_(False)
            _MODELS[engine] = tokenizer, model
        tokenizer, model = _MODELS[engine]
    notify(f"Generating local speech: {MODELS[engine][0]}…")
    chunks = []
    # Bound the attention matrix for long narration, preserving all sentences.
    for sentence in split_sentences(text):
        for offset in range(0, len(sentence), 250):
            part = sentence[offset:offset + 250]
            inputs = tokenizer(part, return_tensors="pt")
            if not inputs["input_ids"].numel():
                continue
            with _SLOTS, torch.inference_mode():
                audio = model(**inputs).waveform[0].float().cpu().numpy()
            if audio.size:
                if chunks:
                    chunks.append(np.zeros(int(model.config.sampling_rate * .2), np.float32))
                chunks.append(audio)
    if not chunks:
        raise ValueError("The selected model could not read this text. Enter Khmer words.")
    audio = np.concatenate(chunks)
    if not np.isfinite(audio).all() or not np.any(audio):
        raise ValueError("The selected model produced no playable speech.")
    with tempfile.TemporaryDirectory(prefix="hf_tts_", dir=destination.parent) as temp:
        raw = Path(temp) / "raw.wav"
        ready = Path(temp) / ("ready" + destination.suffix.lower())
        sf.write(str(raw), audio, model.config.sampling_rate, subtype="PCM_16")
        export_clone(str(raw), str(ready), speed, pitch)
        ready.replace(destination)
