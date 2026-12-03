"""Install/verify all local voice and speaker models and create voice previews."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from modules.hf_speech import ensure_model
    from modules.speaker_detection import ensure_model as ensure_speaker
    from modules.text_to_speech import TextToSpeech
    from modules.voice_catalog import VOICES
    for engine in ("mms-tts", "khmer-tts"):
        ensure_model(engine, print)
    ensure_speaker(print)
    output = ROOT / "models" / "voice_previews"
    output.mkdir(parents=True, exist_ok=True)
    tts = TextToSpeech(engine="auto")
    for index, (label, voice) in enumerate(VOICES.items()):
        if voice.engine not in {"khmer-vits", "mms-tts", "khmer-tts"}:
            continue
        result = tts.generate("សួស្តី! ខ្ញុំនិយាយភាសាខ្មែរ។", label,
                              out_path=str(output / f"voice_{index + 1:02}.wav"), progress_cb=print)
        if result.duration_sec <= .1:
            raise RuntimeError(f"No preview audio: {label}")
        print(f"READY: {label} — {result.duration_sec:.2f}s", flush=True)
    print("All 12 local voices and Auto Detect Speaker models are installed.", flush=True)


if __name__ == "__main__":
    main()
