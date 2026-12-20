"""Enable NVIDIA inference without replacing the studio's CPU PyTorch packages."""
import json
import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / ".cache/seed_cuda_runtime"
PYTHON = DIRECTORY / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main():
    print("Preparing a separate CUDA runtime for Seed-VC…", flush=True)
    if not PYTHON.is_file():
        venv.EnvBuilder(with_pip=True, system_site_packages=True).create(DIRECTORY)
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "PYTHONHOME")}
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run([str(PYTHON), "-u", "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
                    "torch==2.8.0", "torchvision==0.23.0", "torchaudio==2.8.0",
                    "--index-url", "https://download.pytorch.org/whl/cu128"],
                   env=env, check=True, cwd=str(ROOT), creationflags=flags)
    check = subprocess.run([str(PYTHON), "-c",
        "import torch,json; assert torch.cuda.is_available(), 'NVIDIA CUDA unavailable'; "
        "assert (torch.ones(2,device='cuda')*2).sum().item()==4; "
        "print(json.dumps({'torch':torch.__version__,'gpu':torch.cuda.get_device_name(0)}))"],
        env=env, check=True, capture_output=True, text=True, encoding="utf-8", creationflags=flags)
    marker = json.loads(check.stdout.strip())
    (DIRECTORY / "ready.json").write_text(json.dumps(marker), encoding="utf-8")
    print("CUDA ready: " + marker["gpu"], flush=True)


if __name__ == "__main__":
    main()
