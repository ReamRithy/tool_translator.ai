"""Optional VoxPocket inference in a serialized, isolated Python runtime."""
import atexit
from collections import deque
import json
import os
from pathlib import Path
from queue import Queue, Empty
import re
import subprocess
from threading import Lock, Thread
import time
import tempfile
import wave

from modules.voice_cloning import VoiceCloningError

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "muyleanging/VoxPocket-TTS-Khmer"
MODEL_REVISION = "7c4390ed1813b56a5b4c36d5ec29ee6d12eccbcb"
MODEL_DIR = ROOT / "models" / "voxpocket"
FINETUNED_DIR = MODEL_DIR / "finetuned"
RUNTIME_DIR = ROOT / ".cache" / "voxpocket_runtime"
RUNTIME_PYTHON = RUNTIME_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
WORKER_SCRIPT = ROOT / "scripts/voxpocket_worker.py"
CACHE_VERSION = "voxpocket-voxcpm2.0.3-cfg2-10steps-clarity-v3"
MODEL_FILES = ("config.json", "model.safetensors", "audiovae.pth", "tokenizer.json", "tokenizer_config.json")
_CHECKPOINT_RE = re.compile(r"^[0-9a-f]{64}$")


class VoxPocketError(VoiceCloningError):
    pass


def validate_reference(path, transcript):
    if not isinstance(transcript, str) or not transcript.strip():
        raise VoxPocketError("VoxPocket needs the exact words spoken in the reference recording.")
    try:
        with wave.open(str(path), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
            valid = audio.getnchannels() == 1 and audio.getsampwidth() == 2
    except (OSError, wave.Error) as exc:
        raise VoxPocketError("Upload a clear 6–9 second reference WAV in Manage Profiles.") from exc
    if not valid or not 5.98 <= duration <= 9.02:
        raise VoxPocketError("VoxPocket requires a 6–9 second mono recording and its exact transcript; upload a shorter sample.")


def clean_checkpoint(checkpoint: str = "") -> str:
    key = (checkpoint or "").strip().lower()
    if key and not _CHECKPOINT_RE.fullmatch(key):
        raise VoxPocketError("Invalid VoxPocket fine-tuned checkpoint key.")
    return key


def checkpoint_paths(checkpoint: str = "") -> tuple[Path, Path]:
    key = clean_checkpoint(checkpoint)
    if not key:
        raise VoxPocketError("No VoxPocket fine-tuned checkpoint key provided.")
    root = FINETUNED_DIR.resolve()
    weights = (root / f"{key}.safetensors").resolve()
    config = (root / f"{key}.json").resolve()
    if weights.parent != root or config.parent != root or not weights.is_file() or not config.is_file():
        raise VoxPocketError("Fine-tuned VoxPocket weights are missing. Restore the checkpoint or re-save the voice profile.")
    return weights, config


def cache_identity(checkpoint: str = ""):
    try:
        revision = json.loads((MODEL_DIR / "download.json").read_text(encoding="utf-8"))["revision"]
    except (OSError, ValueError, KeyError, TypeError):
        revision = "not-installed"
    key = (checkpoint or "").strip().lower()
    if _CHECKPOINT_RE.fullmatch(key):
        return f"{CACHE_VERSION}:{revision}:lora:{key}"
    return f"{CACHE_VERSION}:{revision}"


class VoxPocketEngine:
    def __init__(self):
        self._lock = Lock()
        self._process = None
        self._lines = None

    def availability(self, checkpoint: str = ""):
        ready = RUNTIME_PYTHON.is_file() and all((MODEL_DIR / name).is_file()
                                               for name in (*MODEL_FILES, "download.json"))
        if ready:
            try:
                manifest = json.loads((MODEL_DIR / "download.json").read_text(encoding="utf-8"))
                ready = manifest.get("model") == MODEL_ID and manifest.get("revision") == MODEL_REVISION
            except (OSError, ValueError, AttributeError):
                ready = False
        if not ready:
            return False, "Set up VoxPocket: python scripts/setup_voxpocket.py"
        if checkpoint:
            try:
                checkpoint_paths(checkpoint)
            except VoxPocketError as exc:
                return False, str(exc)
            return True, "VoxPocket Khmer fine-tuned ready (local)."
        return True, "VoxPocket Khmer installed (experimental, local)."

    def _start(self):
        ready, message = self.availability()
        if not ready:
            raise VoxPocketError(message)
        if self._process is not None and self._process.poll() is None:
            return
        env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "PYTHONHOME")}
        env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        self._process = subprocess.Popen(
            [str(RUNTIME_PYTHON), "-u", str(WORKER_SCRIPT)],
            cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._lines = Queue()
        process, lines = self._process, self._lines

        def read():
            for line in process.stdout:
                lines.put(line.rstrip())
            lines.put(None)

        Thread(target=read, daemon=True, name="VoxPocketOutput").start()

    def synthesize(self, text, reference, transcript, output, progress_cb=None, checkpoint=""):
        validate_reference(reference, transcript)
        ckpt_key = clean_checkpoint(checkpoint)
        if ckpt_key:
            checkpoint_paths(ckpt_key)
        if not text or not text.strip():
            raise VoxPocketError("Enter Khmer text before generating speech.")
        destination = Path(output).resolve()
        if destination == Path(reference).resolve():
            raise VoxPocketError("Choose an output different from the reference recording.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        notify = progress_cb or (lambda _: None)
        with self._lock, tempfile.TemporaryDirectory(prefix="voxpocket_", dir=destination.parent) as temporary:
            staged = Path(temporary) / "complete.wav"
            self._start()
            try:
                payload = {"text": text, "reference": str(Path(reference).resolve()),
                           "transcript": transcript, "output": str(staged)}
                if ckpt_key:
                    payload["checkpoint"] = ckpt_key
                self._process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self._process.stdin.flush()
                tail = deque(maxlen=8)
                deadline = time.monotonic() + 1800
                while time.monotonic() < deadline:
                    try:
                        line = self._lines.get(timeout=5)
                    except Empty:
                        notify("VoxPocket is generating locally…")
                        continue
                    if line is None:
                        raise VoxPocketError("VoxPocket worker stopped. " + "\n".join(tail)[-800:])
                    if not line.startswith("STUDIO_VOXPOCKET "):
                        tail.append(line)
                        continue
                    event = json.loads(line[len("STUDIO_VOXPOCKET "):])
                    if event["type"] == "progress":
                        notify(event["message"])
                    elif event["type"] == "error":
                        raise VoxPocketError("VoxPocket: " + event["message"])
                    elif event["type"] == "done":
                        with wave.open(str(staged), "rb") as audio:
                            if not audio.getnframes() or audio.getsampwidth() != 2 or audio.getnchannels() != 1:
                                raise VoxPocketError("VoxPocket returned empty or invalid audio.")
                        os.replace(staged, destination)
                        return str(destination)
                raise VoxPocketError("VoxPocket timed out. No partial audio was saved.")
            except (OSError, ValueError, wave.Error, VoxPocketError) as exc:
                self.close()
                raise VoxPocketError(str(exc)) from exc

    def close(self):
        process, self._process = self._process, None
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            if process.stdin:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()


voxpocket_engine = VoxPocketEngine()
atexit.register(voxpocket_engine.close)
