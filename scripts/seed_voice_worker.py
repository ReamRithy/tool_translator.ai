"""Isolated, persistent Seed-VC inference worker; recordings never leave this process."""

from argparse import ArgumentParser, Namespace
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
import types

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "vendor" / "Seed-VC"
MODELS = ROOT / "models" / "seed_vc"
PREFIX = "STUDIO_SEED "


def event(kind, **fields):
    print(PREFIX + json.dumps({"type": kind, **fields}, ensure_ascii=False), flush=True)


def load_runtime():
    # Installed packages may be read-only. Keep librosa's JIT cache in the project.
    os.environ.setdefault("NUMBA_CACHE_DIR", str(ROOT / ".cache/numba"))
    os.environ.update(HF_HOME=str(MODELS), HF_HUB_OFFLINE="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
                      USE_TF="0", USE_FLAX="0", TOKENIZERS_PARALLELISM="false")
    sys.path.insert(0, str(ROOT / "vendor" / "seedvc_runtime"))
    sys.path.insert(0, str(RUNTIME))
    os.chdir(RUNTIME)
    import torch
    import numpy as np
    import soundfile as sf
    torch.set_num_threads(min(8, os.cpu_count() or 4))
    torch.set_num_interop_threads(1)
    if torch.cuda.is_available():
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    # Seed only uses DAC's actual quantizer/layers. Avoid its unrelated training
    # initializer and optional playback/UI imports in this inference process.
    dac_path = Path(importlib.util.find_spec("dac").origin).parent
    for name, path in (("dac", dac_path), ("dac.nn", dac_path / "nn")):
        package = types.ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package
    import transformers
    # Transformers 4.x eagerly initializes every model package. This worker
    # only needs Whisper/AutoFeatureExtractor, so load those subpackages lazily.
    if "transformers.models" not in sys.modules:
        package = types.ModuleType("transformers.models")
        package.__path__ = [str(Path(transformers.__file__).parent / "models")]
        package.__spec__ = importlib.util.spec_from_loader("transformers.models", loader=None, is_package=True)
        sys.modules["transformers.models"] = package
        transformers.models = package
    # Whisper audio inference does not use TorchVision or its PyAV decoder.
    import transformers.utils.import_utils as transformer_imports
    transformer_imports._torchvision_available = False
    from transformers import WhisperModel
    original = WhisperModel.from_pretrained
    def load_whisper(*args, **kwargs):
        if not torch.cuda.is_available():
            kwargs["torch_dtype"] = torch.float32
        return original(*args, **kwargs)
    WhisperModel.from_pretrained = load_whisper
    import hf_utils
    hf_utils.load_custom_model_from_hf = lambda *args, **kwargs: str(MODELS / "speaker" / "campplus_cn_common.bin")
    import inference
    inference.torchaudio.save = lambda path, tensor, rate, **kwargs: sf.write(
        path, tensor.detach().cpu().numpy().T, rate, subtype="PCM_16")
    args = Namespace(fp16=torch.cuda.is_available(), f0_condition=False,
                     auto_f0_adjust=False, semi_tone_shift=0,
                     checkpoint=str(MODELS / "cfm" / "DiT_seed_v2_uvit_whisper_small_wavenet_bigvgan_pruned.pth"),
                     config=str(MODELS / "quality.yml"), length_adjust=1.0,
                     inference_cfg_rate=.7, diffusion_steps=25)
    device_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
    event("progress", message=f"Loading Seed-VC on {device_name}…")
    models = list(inference.load_models(args))
    from seed_feature_cache import TensorFunctionCache, short_whisper_semantic
    # Model weights already persist. Retain reference semantic/mel/style and
    # length-regulator outputs too, instead of re-encoding them for every row.
    full_semantic = TensorFunctionCache(models[1])
    short_semantic = TensorFunctionCache(short_whisper_semantic(models[1]))
    models[1] = lambda waves: (short_semantic if args.diffusion_steps < 25 else full_semantic)(waves)
    for index in (4, 5):
        models[index] = TensorFunctionCache(models[index])
    models[0].length_regulator = TensorFunctionCache(models[0].length_regulator)
    inference.load_models = lambda _args: models
    # Only Silero VAD is needed here. Avoid initializing the unrelated PyAV
    # decoder/Whisper transcription package in this dedicated conversion worker.
    vad_spec = importlib.util.find_spec("faster_whisper")
    if vad_spec and "faster_whisper" not in sys.modules:
        package = types.ModuleType("faster_whisper")
        package.__path__ = list(vad_spec.submodule_search_locations)
        package.__spec__ = vad_spec
        sys.modules["faster_whisper"] = package
    spec = importlib.util.spec_from_file_location("studio_voice_quality", ROOT / "modules" / "voice_quality.py")
    quality = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(quality)
    return inference, args, quality, np, sf


def main():
    parser = ArgumentParser()
    parser.add_argument("--prepare", action="store_true")
    args_cli = parser.parse_args()
    inference, args, quality, np, sf = load_runtime()
    event("ready")
    if args_cli.prepare:
        return
    import librosa
    from seed_finetune import FineTunedWeights
    weights = FineTunedWeights(inference.load_models(args)[0].cfm, args.checkpoint)
    with tempfile.TemporaryDirectory(prefix="seed_worker_", dir=ROOT / "audio") as directory:
        directory = Path(directory)
        references = {}
        for raw in sys.stdin:
            try:
                request = json.loads(raw)
                if request.get("type") == "stop":
                    return
                source, reference = Path(request["source"]), Path(request["reference"])
                steps = int(request.get("diffusion_steps", 8))
                prompt_seconds = int(request.get("reference_seconds", 6))
                if steps not in (8, 15, 25) or prompt_seconds not in (6, 8, 10):
                    raise ValueError("Choose Fast, Balanced or Quality for Seed-VC.")
                # Reference preparation creates a new temporary path per line;
                # identical audio content must still reuse the same prompt.
                key = (hashlib.sha256(reference.read_bytes()).hexdigest(), prompt_seconds)
                checkpoint = request.get("seed_checkpoint", "")
                if checkpoint and checkpoint != weights.active:
                    event("progress", message="Loading fine-tuned Seed-VC voice…")
                weights.select(checkpoint, key[0])
                if key not in references:
                    samples, rate = sf.read(reference, dtype="float32", always_2d=True)
                    chunks = quality.speech_chunks(samples.mean(axis=1), rate, seconds=prompt_seconds, max_seconds=prompt_seconds,
                                                   notify=lambda message: event("progress", message=message))
                    if not chunks:
                        raise ValueError("Reference recording has no usable voice.")
                    prompt = directory / f"reference_{len(references)}.wav"
                    sf.write(prompt, np.concatenate(chunks), rate, subtype="PCM_16")
                    references[key] = prompt
                samples, rate = sf.read(source, dtype="float32", always_2d=True)
                mono = samples.mean(axis=1)
                # Extra context lets the vocoder finish the last syllable. Only
                # the added silence is removed after conversion, retaining timing.
                safe_source = directory / "speech.wav"
                sf.write(safe_source, np.pad(mono, (0, round(.1 * rate))), rate, subtype="PCM_16")
                args.source, args.target, args.output = str(safe_source), str(references[key]), str(directory)
                args.diffusion_steps = steps
                engine = "Fine-tuned Seed-VC" if checkpoint else "Seed-VC"
                event("progress", message=f"Matching reference voice ({engine} {request.get('mode', 'fast')}, {steps} steps)…")
                inference.main(args)
                converted = directory / f"vc_speech_{references[key].stem}_1.0_{steps}_0.7.wav"
                result, result_rate = sf.read(converted, dtype="float32")
                result = librosa.resample(result, orig_sr=result_rate, target_sr=rate)
                # Seed's mel frame rounding is below a frame. Reject meaningful
                # truncation; never publish a clipped phrase as successful audio.
                if len(result) < len(mono) - round(.025 * rate):
                    raise ValueError("Voice conversion was too short; no partial audio was published.")
                result = np.pad(result, (0, max(0, len(mono) - len(result))))[:len(mono)]
                if not np.isfinite(result).all() or np.max(np.abs(result)) < 1e-6:
                    raise ValueError("Voice model returned invalid or silent audio.")
                peak = float(np.max(np.abs(result)))
                if peak > .98:
                    result *= .98 / peak
                sf.write(request["output"], result, rate, subtype="PCM_16")
                event("done", output=request["output"])
            except Exception as exc:
                traceback.print_exc()
                event("error", message=str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    try:
        main()
    except Exception as exc:
        traceback.print_exc()
        event("error", message=str(exc))
        sys.exit(1)
