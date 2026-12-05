"""Install optional Seed-VC quality conversion in an isolated local runtime."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

import requests

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "vendor" / "Seed-VC"
PACKAGES = ROOT / "vendor" / "seedvc_runtime"
MODELS = ROOT / "models" / "seed_vc"
REVISION = "51383efd921027683c89e5348211d93ff12ac2a8"
CFM_WEIGHT = "DiT_seed_v2_uvit_whisper_small_wavenet_bigvgan_pruned.pth"
CFM_CONFIG = "config_dit_mel_seed_uvit_whisper_small_wavenet.yml"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url, path, expected=None):
    if path.is_file() and (not expected or sha256(path) == expected):
        print(f"Using {path.name}", flush=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".download")
    for attempt in range(3):
        try:
            fresh = url + ("&" if "?" in url else "?") + "local_download=" + str(time.time_ns())
            offset = partial.stat().st_size if partial.exists() else 0
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            with requests.get(fresh, headers=headers, stream=True, timeout=(20, 60)) as response:
                response.raise_for_status()
                append = response.status_code == 206 and offset > 0
                received = offset if append else 0
                last = time.monotonic()
                with partial.open("ab" if append else "wb") as output:
                    for block in response.iter_content(1024 * 1024):
                        output.write(block)
                        received += len(block)
                        if time.monotonic() - last >= 5:
                            print(f"{path.name}: {received / 1024**2:.1f} MB", flush=True)
                            last = time.monotonic()
            if expected and sha256(partial) != expected:
                partial.unlink()
                raise RuntimeError(f"Checksum mismatch for {path.name}.")
            partial.replace(path)
            print(f"Ready: {path.name}", flush=True)
            return
        except (requests.RequestException, RuntimeError) as exc:
            if attempt == 2:
                raise
            print(f"Retrying {path.name}: {type(exc).__name__}", flush=True)


def install_source():
    marker = RUNTIME / "REVISION"
    if (RUNTIME / "inference.py").is_file():
        if marker.is_file() and marker.read_text().strip() == REVISION:
            return
        result = subprocess.run(["git", "-C", str(RUNTIME), "rev-parse", "HEAD"], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip() == REVISION:
            marker.write_text(REVISION)
            return
        raise RuntimeError("Existing Seed-VC runtime has a different revision; keep it and choose a separate install directory.")
    with tempfile.TemporaryDirectory(dir=ROOT / "vendor") as temporary:
        archive = Path(temporary) / "source.zip"
        download(f"https://codeload.github.com/Plachtaa/seed-vc/zip/{REVISION}", archive)
        with zipfile.ZipFile(archive) as source:
            prefix = f"seed-vc-{REVISION}/"
            for entry in source.infolist():
                if not entry.filename.startswith(prefix) or entry.is_dir():
                    continue
                relative = Path(entry.filename[len(prefix):])
                if not relative.parts or relative.is_absolute() or ".." in relative.parts:
                    continue
                if relative.suffix not in {".py", ".json", ".yml", ".yaml"} and relative.name != "LICENSE":
                    continue
                target = RUNTIME / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(entry) as incoming, target.open("wb") as output:
                    shutil.copyfileobj(incoming, output)
        marker.write_text(REVISION)


def install_models():
    manifest = {"source_revision": REVISION, "files": []}
    sets = [
        ("Plachta/Seed-VC", "cfm", [CFM_WEIGHT, CFM_CONFIG]),
        ("nvidia/bigvgan_v2_22khz_80band_256x", "bigvgan", ["config.json", "bigvgan_generator.pt"]),
        ("openai/whisper-small", "whisper", ["config.json", "preprocessor_config.json", "model.safetensors"]),
        ("funasr/campplus", "speaker", ["campplus_cn_common.bin"]),
    ]
    for repo, directory, names in sets:
        response = requests.get(f"https://huggingface.co/api/models/{repo}",
                                params={"blobs": "true", "local_check": time.time_ns()}, timeout=30)
        response.raise_for_status()
        metadata = response.json()
        revision = metadata["sha"]
        siblings = {item["rfilename"]: item for item in metadata["siblings"]}
        for name in names:
            expected = siblings[name].get("lfs", {}).get("sha256")
            target = MODELS / directory / name
            # Reuse validated weights already fetched by the initial comparison.
            if not target.exists():
                candidates = list((RUNTIME / "checkpoints").glob(f"**/snapshots/*/{name}"))
                if name == "campplus_cn_common.bin":
                    candidates += [RUNTIME / name]
                for candidate in candidates:
                    if candidate.is_file() and (not expected or sha256(candidate) == expected):
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(candidate, target)
                        break
            download(f"https://huggingface.co/{repo}/resolve/{revision}/{name}", target, expected)
            manifest["files"].append({"repo": repo, "revision": revision, "name": name, "sha256": sha256(target)})
    import yaml
    config = yaml.safe_load((MODELS / "cfm" / CFM_CONFIG).read_text())
    config["model_params"]["vocoder"]["name"] = str(MODELS / "bigvgan")
    config["model_params"]["speech_tokenizer"]["name"] = str(MODELS / "whisper")
    (MODELS / "quality.yml").write_text(yaml.safe_dump(config), encoding="utf-8")
    (MODELS / "download.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-dependencies", action="store_true")
    args = parser.parse_args()
    if not args.skip_dependencies:
        subprocess.run([sys.executable, "-m", "pip", "install", "--target", str(PACKAGES),
                        "--no-deps", "-r", str(ROOT / "requirements-seed-voice.txt")], check=True)
    install_source()
    install_models()
    print("Seed-VC files installed and checksums verified.", flush=True)


if __name__ == "__main__":
    main()
