"""Install the local OpenVoice V2 converter without old upstream numpy pins.

Run with the same interpreter as the application. Downloads remain inside
the project. Only the converter is used: no MeloTTS or Whisper download.
"""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
REVISION = "74a1d147b17a8c3092dd5430504bd83ef6c7eb23"
SOURCE_URL = f"https://codeload.github.com/myshell-ai/OpenVoice/zip/{REVISION}"
MODEL_REVISION = "0ca21e94934d02c13c161296791a5a35972d019c"
MODEL_URL = f"https://huggingface.co/myshell-ai/OpenVoiceV2/resolve/{MODEL_REVISION}/converter"
CHECKPOINT_SHA256 = "9652c27e92b6b2a91632590ac9962ef7ae2b712e5c5b7f4c34ec55ee2b37ab9e"
RUNTIME = ROOT / "vendor" / "OpenVoice"
CONVERTER = ROOT / "models" / "openvoice_v2" / "converter"


def download(url, destination):
    request = urllib.request.Request(url, headers={"User-Agent": "KhmerAIVoiceStudio/1.0"})
    print(f"Downloading {url}", flush=True)
    with urllib.request.urlopen(request, timeout=60) as response, destination.open("wb") as output:
        received = 0
        last_update = time.monotonic()
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
            received += len(chunk)
            if time.monotonic() - last_update >= 3:
                print(f"Downloaded {received / 1024**2:.1f} MB", flush=True)
                last_update = time.monotonic()


def install_source(temp_dir):
    marker = RUNTIME / "REVISION"
    if marker.is_file() and marker.read_text().strip() == REVISION and (RUNTIME / "openvoice" / "api.py").is_file():
        print("OpenVoice runtime already downloaded.", flush=True)
        return
    archive = temp_dir / "source.zip"
    download(SOURCE_URL, archive)
    with zipfile.ZipFile(archive) as source:
        prefix = f"OpenVoice-{REVISION}/"
        for member in source.infolist():
            if not member.filename.startswith(prefix):
                continue
            relative = Path(member.filename[len(prefix):])
            if not relative.parts or relative.is_absolute() or ".." in relative.parts:
                continue
            if relative.parts[0] != "openvoice" and relative.as_posix() not in ("LICENSE", "README.md"):
                continue
            if member.is_dir():
                continue
            destination = RUNTIME / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open(member) as incoming, destination.open("wb") as output:
                shutil.copyfileobj(incoming, output)
    marker.write_text(REVISION + "\n")


def install_weights(temp_dir):
    if all((CONVERTER / name).is_file() for name in ("config.json", "checkpoint.pth")):
        digest = hashlib.sha256((CONVERTER / "checkpoint.pth").read_bytes()).hexdigest()
        if digest == CHECKPOINT_SHA256:
            json.loads((CONVERTER / "config.json").read_text(encoding="utf-8"))
            print("OpenVoice V2 weights already downloaded and verified.", flush=True)
            return
    CONVERTER.mkdir(parents=True, exist_ok=True)
    for name in ("config.json", "checkpoint.pth"):
        staged = temp_dir / name
        download(MODEL_URL + "/" + name, staged)
        if name.endswith(".json"):
            json.loads(staged.read_text(encoding="utf-8"))
        elif hashlib.sha256(staged.read_bytes()).hexdigest() != CHECKPOINT_SHA256:
            raise RuntimeError("Voice checkpoint checksum did not match the official model.")
        staged.replace(CONVERTER / name)
    (CONVERTER / "download.json").write_text(json.dumps({"source": MODEL_URL, "sha256": CHECKPOINT_SHA256}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-dependencies", action="store_true", help="Only download source and weights")
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        raise RuntimeError("Use Python 3.10 or newer (the project's venv311 is recommended).")
    if not args.skip_dependencies:
        subprocess.run([
            sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir",
            "-r", str(ROOT / "requirements-cloning.txt"),
        ], check=True)
        if importlib.util.find_spec("torch") is None:
            subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "torch>=2.1"], check=True)
    downloads = ROOT / "models"
    downloads.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="openvoice_setup_", dir=downloads) as temporary:
        temp_dir = Path(temporary)
        install_source(temp_dir)
        install_weights(temp_dir)
    sys.path.insert(0, str(ROOT))
    from modules.voice_cloning import openvoice_cloner
    openvoice_cloner.require_available()
    # Import the real API now to catch missing DLLs or incompatible packages.
    from openvoice.api import ToneColorConverter  # noqa: F401
    print("Voice cloning setup complete. Select your profile, Use My Voice, then Generate Voice.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Voice cloning setup failed: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
