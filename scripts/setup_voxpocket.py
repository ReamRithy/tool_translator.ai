"""Install VoxPocket's isolated runtime and download only the main checkpoint."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".cache/voxpocket_runtime"
PYTHON = RUNTIME / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
MODEL_ID = "muyleanging/VoxPocket-TTS-Khmer"
MODEL_REVISION = "7c4390ed1813b56a5b4c36d5ec29ee6d12eccbcb"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-only", action="store_true", help="Internal: download model in the isolated environment")
    args = parser.parse_args()
    if args.download_only:
        from huggingface_hub import snapshot_download
        directory = ROOT / "models/voxpocket"
        revision = MODEL_REVISION
        print("Downloading VoxPocket main checkpoint; this may require several GB…", flush=True)
        (directory / "download.json").unlink(missing_ok=True)
        snapshot_download(MODEL_ID, revision=revision, local_dir=str(directory),
                          allow_patterns=["*.json", "*.safetensors", "*.pth", "*.model", "*.txt", "*.md", "LICENSE*"],
                          ignore_patterns=["checkpoints/*", "code/*"])
        for filename in ("config.json", "model.safetensors", "audiovae.pth", "tokenizer.json", "tokenizer_config.json"):
            if not (directory / filename).is_file():
                raise RuntimeError("Incomplete VoxPocket checkpoint: " + filename)
        # Import/load in the isolated environment before marking setup complete.
        sys.path.insert(0, str(ROOT / "scripts"))
        from voxpocket_worker import load_model
        load_model()
        (directory / "download.json").write_text(json.dumps({"model": MODEL_ID, "revision": revision}), encoding="utf-8")
        print("VoxPocket runtime and model are ready (experimental).", flush=True)
        return
    print("Creating optional VoxPocket runtime; the studio's existing packages are kept.", flush=True)
    if not PYTHON.is_file():
        venv.EnvBuilder(with_pip=True).create(RUNTIME)
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "PYTHONHOME")}
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run([str(PYTHON), "-m", "pip", "install", "-r", str(ROOT / "requirements-voxpocket.txt")],
                   check=True, cwd=str(ROOT), env=env, creationflags=flags)
    subprocess.run([str(PYTHON), str(Path(__file__).resolve()), "--download-only"],
                   check=True, cwd=str(ROOT), env=env, creationflags=flags)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
