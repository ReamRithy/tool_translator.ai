"""Persistent optional VoxPocket worker. Run only with its isolated runtime."""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
FINETUNED_DIR = ROOT / "models" / "voxpocket" / "finetuned"
_CHECKPOINT_RE = re.compile(r"^[0-9a-f]{64}$")


def emit(kind, **values):
    print("STUDIO_VOXPOCKET " + json.dumps({"type": kind, **values}, ensure_ascii=False), flush=True)


def _resolve_checkpoint(checkpoint: str):
    key = (checkpoint or "").strip().lower()
    if not key:
        return "", None, None, None
    if not _CHECKPOINT_RE.fullmatch(key):
        raise ValueError("Invalid VoxPocket checkpoint identifier.")
    weights = (FINETUNED_DIR / f"{key}.safetensors").resolve()
    config = (FINETUNED_DIR / f"{key}.json").resolve()
    if not weights.is_file() or not config.is_file():
        raise FileNotFoundError(f"VoxPocket fine-tuned checkpoint not found: {key}")
    meta = json.loads(config.read_text(encoding="utf-8"))
    lora_dict = meta.get("lora")
    if not isinstance(lora_dict, dict):
        raise ValueError(f"VoxPocket checkpoint config missing 'lora' section: {config}")
    return key, weights, lora_dict, json.dumps(lora_dict, sort_keys=True)


def load_model(lora_dict=None, lora_weights_path=None):
    from voxcpm import VoxCPM
    from voxcpm.model.voxcpm import LoRAConfig

    lora_cfg = LoRAConfig(**lora_dict) if lora_dict else None
    return VoxCPM.from_pretrained(
        hf_model_id=str(ROOT / "models/voxpocket"), load_denoiser=False,
        local_files_only=True, optimize=False,
        lora_config=lora_cfg, lora_weights_path=str(lora_weights_path) if lora_weights_path else None,
    )


DEFAULT_CFG_VALUE = 2.0
DEFAULT_INFERENCE_TIMESTEPS = 20


def _is_valid_audio(audio, np_mod) -> bool:
    return bool(audio.size and np_mod.isfinite(audio).all() and np_mod.max(np_mod.abs(audio)) >= 1e-6)


def synthesize(model, job):
    import numpy as np
    import soundfile as sf
    sample_rate = int(model.tts_model.sample_rate)
    text = job["text"]
    cfg_value = float(job.get("cfg_value", DEFAULT_CFG_VALUE))
    cfg_value = max(1.0, min(4.0, cfg_value))
    steps = int(job.get("inference_timesteps", DEFAULT_INFERENCE_TIMESTEPS))
    steps = max(4, min(40, steps))
    nonspace_len = len("".join(text.split()))
    max_expected_samples = round(max(2.6, nonspace_len / 11.0) * sample_rate) if nonspace_len >= 12 else 0

    best = None
    attempts = 3 if max_expected_samples else 1
    for _ in range(attempts):
        candidate = np.asarray(model.generate(
            text=text, prompt_wav_path=job["reference"], prompt_text=job["transcript"],
            cfg_value=cfg_value, inference_timesteps=steps, normalize=False, denoise=False,
            retry_badcase=True, retry_badcase_max_times=2,
        ), dtype=np.float32).reshape(-1)
        if _is_valid_audio(candidate, np):
            if not max_expected_samples or candidate.size <= max_expected_samples:
                best = candidate
                break
            if best is None or candidate.size < best.size:
                best = candidate
    if best is None:
        raise ValueError("The model returned empty, silent or invalid audio. Try a clearer reference.")
    sf.write(job["output"], best, sample_rate, subtype="PCM_16")


def main():
    model = None
    active_cfg_key = None
    active_ckpt = ""
    for line in sys.stdin:
        try:
            job = json.loads(line)
            ckpt, weights, lora_dict, cfg_key = _resolve_checkpoint(job.get("checkpoint", ""))
            if model is None:
                emit("progress", message="Loading VoxPocket Khmer locally (first load can be slow)…")
                model = load_model(lora_dict=lora_dict, lora_weights_path=weights)
                active_cfg_key = cfg_key
                active_ckpt = ckpt
            elif ckpt:
                if active_cfg_key != cfg_key:
                    import torch
                    del model
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                    emit("progress", message="Switching VoxPocket LoRA configuration…")
                    model = load_model(lora_dict=lora_dict, lora_weights_path=weights)
                    active_cfg_key = cfg_key
                    active_ckpt = ckpt
                elif active_ckpt != ckpt:
                    loaded, skipped = model.load_lora(str(weights))
                    if skipped:
                        raise RuntimeError(f"Failed to load LoRA weights cleanly: {skipped}")
                    active_ckpt = ckpt
                model.set_lora_enabled(True)
            elif active_cfg_key is not None:
                model.set_lora_enabled(False)
            synthesize(model, job)
            emit("done")
        except Exception as exc:
            emit("error", message=str(exc))


if __name__ == "__main__":
    main()
