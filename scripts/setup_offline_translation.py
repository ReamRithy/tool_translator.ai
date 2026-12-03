"""Download and verify the local translator with the app's Python interpreter."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.offline_translation import MODEL_DIR, is_available, translate_batch
from modules.translator import Translator


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not is_available():
        raise SystemExit("Install requirements.txt using this interpreter, then run this script again.")
    sources = ["你好。", "谢谢你的帮助。", "我们明天见。"]
    results = translate_batch(sources, "zh-CN", lambda message: print(message, flush=True))
    if len(results) != len(sources) or not all(
            Translator.is_valid_khmer_translation(source, result) for source, result in zip(sources, results)):
        raise SystemExit("Offline translation smoke check failed; review the model installation.")
    for source, result in zip(sources, results):
        print(f"{source} → {result}", flush=True)
    print(f"Offline Chinese → Khmer translation ready: {MODEL_DIR}", flush=True)


if __name__ == "__main__":
    main()
