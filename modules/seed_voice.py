"""Serialized quality voice conversion in a persistent isolated child process."""

import atexit
from collections import deque
import json
import os
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
import tempfile
from threading import Lock, Thread
import time
import wave

from modules.voice_cloning import VoiceCloningError

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models" / "seed_vc"
CONVERSION_VERSION = "seed-vc-51383efd-25steps-cfg0.7-v1"


class SeedVoiceCloner:
    def __init__(self):
        self._lock = Lock()
        self._process = None
        self._lines = None

    def availability(self):
        required = [ROOT / "vendor/Seed-VC/inference.py", ROOT / "vendor/seedvc_runtime/transformers/__init__.py",
                    MODELS / "quality.yml", MODELS / "download.json"]
        ready = all(path.is_file() for path in required)
        return ready, ("Seed-VC quality voice conversion installed (local)." if ready else
                       r"Set up quality cloning: .\venv311\Scripts\python.exe scripts\setup_seed_voice.py")

    def require_available(self):
        ready, message = self.availability()
        if not ready:
            raise VoiceCloningError(message)

    def _start(self):
        self.require_available()
        if self._process is not None and self._process.poll() is None:
            return
        self._lines = Queue()
        self._process = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "scripts/seed_voice_worker.py")],
            cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        process, lines = self._process, self._lines
        def read():
            for line in process.stdout:
                lines.put(line.rstrip())
            lines.put(None)
        Thread(target=read, daemon=True, name="SeedVoiceOutput").start()

    def convert(self, source_path, reference_path, out_path, progress_cb=None):
        source, reference, output = map(lambda path: Path(path).resolve(), (source_path, reference_path, out_path))
        if not source.is_file() or not reference.is_file():
            raise VoiceCloningError("Source speech or reference recording is missing.")
        if output in (source, reference):
            raise VoiceCloningError("Choose a converted output different from the source/reference audio.")
        notify = progress_cb or (lambda message: None)
        output.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, tempfile.TemporaryDirectory(prefix="seed_result_", dir=output.parent) as temporary:
            self._start()
            staged = Path(temporary) / "complete.wav"
            self._process.stdin.write(json.dumps({"source": str(source), "reference": str(reference),
                                                  "output": str(staged)}) + "\n")
            self._process.stdin.flush()
            tail = deque(maxlen=10)
            deadline = time.monotonic() + 3600
            while True:
                try:
                    line = self._lines.get(timeout=30)
                except Empty:
                    if time.monotonic() > deadline:
                        self.close()
                        raise VoiceCloningError("Local voice conversion timed out; no partial output was published.")
                    notify("Seed-VC is processing locally…")
                    continue
                if line is None:
                    raise VoiceCloningError("Seed-VC worker stopped. " + "\n".join(tail)[-1200:])
                if not line.startswith("STUDIO_SEED "):
                    tail.append(line)
                    continue
                event = json.loads(line[len("STUDIO_SEED "):])
                if event["type"] == "progress":
                    notify(event["message"])
                elif event["type"] == "error":
                    self.close()
                    raise VoiceCloningError("Seed-VC conversion failed: " + event["message"])
                elif event["type"] == "done":
                    try:
                        with wave.open(str(staged), "rb") as audio:
                            if audio.getnframes() == 0 or audio.getsampwidth() != 2:
                                raise ValueError("empty or invalid PCM output")
                    except (OSError, wave.Error, ValueError) as exc:
                        raise VoiceCloningError("Seed-VC returned incomplete audio.") from exc
                    os.replace(staged, output)
                    return str(output)

    def close(self):
        process = self._process
        self._process = None
        if process is not None and process.poll() is None:
            try:
                process.stdin.write('{"type":"stop"}\n')
                process.stdin.flush()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                process.terminate()


seed_voice_cloner = SeedVoiceCloner()
atexit.register(seed_voice_cloner.close)
