"""Download, verify and smoke-test the bundled Khmer VITS engine."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.khmer_vits import CHECKPOINT, MODEL_DIR, ensure_model
from modules.text_to_speech import TextToSpeech, KIRI_VOICES


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repair", action="store_true", help="Download a fresh checkpoint")
    args = parser.parse_args()
    if args.repair and CHECKPOINT.exists():
        CHECKPOINT.unlink()
    ensure_model(print)
    tts = TextToSpeech(engine="khmer-vits")
    for label, name in KIRI_VOICES.items():
        output = MODEL_DIR / f"preview_{name.lower()}.wav"
        result = tts.generate("សួស្តី! ខ្ញុំនិយាយភាសាខ្មែរ។", label,
                              out_path=str(output), progress_cb=print)
        if result.duration_sec <= 0:
            raise SystemExit(f"Empty preview: {name}")
        print(f"{name}: {result.duration_sec:.2f}s — {output}", flush=True)
    print("Khmer VITS is ready for offline use.", flush=True)


if __name__ == "__main__":
    main()
