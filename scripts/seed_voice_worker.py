"""Isolated, persistent Seed-VC inference worker; recordings never leave this process."""

from argparse import ArgumentParser, Namespace
import importlib.util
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
    os.environ.update(HF_HOME=str(MODELS), HF_HUB_OFFLINE="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
    sys.path.insert(0, str(ROOT / "vendor" / "seedvc_runtime"))
    sys.path.insert(0, str(RUNTIME))
    os.chdir(RUNTIME)
    import torch
    import numpy as np
    import soundfile as sf
    torch.set_num_threads(min(8, os.cpu_count() or 4))
    torch.set_num_interop_threads(1)
    # Seed only uses DAC's actual quantizer/layers. Avoid its unrelated training
    # initializer and optional playback/UI imports in this inference process.
    dac_path = Path(importlib.util.find_spec("dac").origin).parent
    for name, path in (("dac", dac_path), ("dac.nn", dac_path / "nn")):
        package = types.ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package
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
    event("progress", message="Loading Seed-VC quality voice model locally…")
    models = inference.load_models(args)
    inference.load_models = lambda _args: models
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
    with tempfile.TemporaryDirectory(prefix="seed_worker_", dir=ROOT / "audio") as directory:
        directory = Path(directory)
        references = {}
        for raw in sys.stdin:
            try:
                request = json.loads(raw)
                if request.get("type") == "stop":
                    return
                source, reference = Path(request["source"]), Path(request["reference"])
                info = reference.stat()
                key = (str(reference.resolve()), info.st_size, info.st_mtime_ns)
                if key not in references:
                    samples, rate = sf.read(reference, dtype="float32", always_2d=True)
                    chunks = quality.speech_chunks(samples.mean(axis=1), rate, seconds=10, max_seconds=10,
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
                event("progress", message="Matching the reference voice (Seed-VC quality)…")
                inference.main(args)
                converted = directory / f"vc_speech_{references[key].stem}_1.0_25_0.7.wav"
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
