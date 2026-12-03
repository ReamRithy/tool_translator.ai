"""Generate a real Khmer clone to verify a local installation end to end."""

import argparse
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from modules.text_to_speech import voice_clone_engine
from modules.voice_cloning import _run_ffmpeg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", required=True, help="Reference recording to use for the test")
    parser.add_argument("--text", default="សួស្តី នេះគឺជាការសាកល្បងសំឡេងរបស់ខ្ញុំ។")
    parser.add_argument("--out", default=str(ROOT / "exports" / "voice_clone_check.wav"))
    args = parser.parse_args()
    output = Path(args.out).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    # This check intentionally tests exactly eight seconds of reference audio.
    with tempfile.TemporaryDirectory(prefix="clone_check_", dir=ROOT / "audio") as directory:
        reference = Path(directory) / "eight_seconds.wav"
        _run_ffmpeg(["-y", "-i", str(Path(args.sample).resolve()), "-t", "8", "-vn",
                     "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(reference)])
        result = voice_clone_engine.generate(
            args.text, dict(name="Reference test", sample_path=str(reference)),
            out_path=str(output), progress_cb=lambda message: print(message, flush=True),
        )
    print(f"Engine: {result.engine_used}; duration: {result.duration_sec:.2f}s; file: {output}")


if __name__ == "__main__":
    main()
